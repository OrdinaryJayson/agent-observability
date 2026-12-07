"""Populate the business database via the existing Agent, workflow and run APIs."""

from contextlib import contextmanager
import os
from pathlib import Path
import sys
import time

from _common import ROOT, HttpClient, StateFile, ToolError, parser, run_cli
from _course_scenarios import ROLES, scenarios
from seed_demo import ensure_resource
from app.execution_v2.protocol import digest


DEFAULT_STATE = ROOT / "backend/var/v2/course-demo-state.json"
TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}


@contextmanager
def lock_state(path):
    """Serialize writers using the same state file, including on Windows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ToolError(f"Could not lock demo state: {path}") from exc
        yield


def publish(v2, state, key, scenario):
    workflow = ensure_resource(
        v2,
        state,
        f"workflow:{key}",
        "/workflows",
        {
            "name": f"演示 · {scenario.name}",
            "description": f"固定种子的模拟轨迹。{scenario.description}",
            "draft": scenario.baseline,
        },
    )
    workflow_id = workflow["workflow_id"]
    path = f"/workflows/{workflow_id}"
    versions = []
    for number, definition in enumerate((scenario.baseline, scenario.candidate()), 1):
        label = f"version:{key}:{number}"
        version = state.resource(label)
        if version is None:
            current = v2.request("GET", path)
            definition_hash = digest(definition)
            if digest(current["draft"]) != definition_hash:
                # A publish increments the revision; use the revision returned by GET/PATCH.
                current = v2.request(
                    "PATCH",
                    path,
                    {"draft": definition},
                    headers={"If-Match": f'"{current["revision"]}"'},
                )
            report = v2.request("POST", path + "/validate", {"draft": definition})
            if not report["valid"]:
                raise ToolError(f"Invalid workflow {key} v{number}: {report['errors']}")
            version = ensure_resource(
                v2,
                state,
                label,
                path + "/versions",
                {"expected_definition_hash": definition_hash},
                headers={"If-Match": f'"{current["revision"]}"'},
            )
        versions.append(version["version_id"])
    return {"workflow_id": workflow_id, "versions": versions}


def cancel_after_start(v2, run_id):
    path = f"/runs/{run_id}"
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        snapshot = v2.request("GET", path + "/snapshot", deadline=deadline)
        run = snapshot["run"]
        if run["status"] in TERMINAL or run["cancel_requested_at"]:
            return
        if any(
            node["node_key"] == "outline" and node["state"] == "SUCCESS"
            for node in snapshot["nodes"]
        ):
            v2.request("POST", path + "/cancel", {})
            return
        time.sleep(0.15)
    raise ToolError(f"Cancellation sample did not start: {run_id}")


def describe_run(v2, run_id, expected, deadline):
    path = f"/runs/{run_id}"
    run = v2.poll(path, timeout=max(0, deadline - time.monotonic()))
    snapshot = v2.request("GET", path + "/snapshot")
    if not snapshot["projection_complete"] or not snapshot["spans"]:
        raise ToolError(f"Run {run_id} lacks a complete, nonempty projection")
    if run["status"] != expected:
        raise ToolError(f"Run {run_id}: expected {expected}, got {run['status']}")
    return {
        "run_id": run_id,
        "status": run["status"],
        "spans": len(snapshot["spans"]),
        "events": snapshot["event_count"],
        "journal": snapshot["seq"],
        "retry_links": sum(
            link["link_type"] == "RETRY_OF" for link in snapshot["links"]
        ),
        "token_total": sum(
            (s["input_tokens"] or 0) + (s["output_tokens"] or 0)
            for s in snapshot["spans"]
        ),
        "skipped_nodes": [
            n["node_key"] for n in snapshot["nodes"] if n["state"] == "SKIPPED"
        ],
    }


def wait_batch(regression, key, batch):
    deadline = time.monotonic() + 330
    while time.monotonic() < deadline:
        result = regression.request(
            "GET", f"/regression/batches/{batch['batch_id']}", deadline=deadline
        )
        if result["metrics"]["complete"] == batch["pairs"]:
            for pair in result["pairs"]:
                for side in ("baseline", "candidate"):
                    if pair[f"{side}_ms"] is None:
                        raise ToolError(
                            f"Batch {key} input {pair['input_key']} {side} finished without execution"
                        )
            batch.update(
                metrics=result["metrics"],
                regressed=result["regressed"],
                aligned_nodes=len(result["aligned_nodes"]),
            )
            print(f"Batch {key} completed.", file=sys.stderr, flush=True)
            break
        time.sleep(2)
    else:
        raise ToolError(f"Regression batch timed out: {batch['batch_id']}")


def seed(state_path, api_url, summary):
    if not api_url.endswith("/api/v2"):
        raise ToolError("--base-url must end in /api/v2")
    root_url = api_url.removesuffix("/api/v2")
    state = StateFile(state_path)
    v1 = HttpClient(root_url + "/api/v1", state=state)
    v2 = HttpClient(api_url, state=state)
    regression = HttpClient(root_url + "/api/v4", state=state)
    v2.request("GET", "/capabilities")
    regression.request("GET", "/regression")
    state.bind({"base_url": api_url, "profile": "course-demo-1"})
    summary.update(state_file=str(state.path))

    agents = {
        key: ensure_resource(
            v1,
            state,
            f"agent:{key}",
            "/agents",
            {
                "name": name,
                "role": key,
                "provider": "simulated",
                "model_name": "mock-v2",
            },
        )["agent_id"]
        for key, name in ROLES.items()
    }
    definitions = scenarios()
    workflows = {
        key: publish(v2, state, key, entry) for key, entry in definitions.items()
    }
    summary.update(agents=agents, workflows=workflows, batches={}, runs={})

    for key, entry in definitions.items():
        baseline, candidate = workflows[key]["versions"]
        title = f"演示 · {entry.comparison}"
        result = regression.request(
            "POST",
            "/regression/batches",
            {
                "title": title,
                "baseline_version_id": baseline,
                "candidate_version_id": candidate,
                "seeds": list(entry.seeds),
            },
            identity=f"batch:{key}",
        )
        summary["batches"][key] = {
            "title": title,
            "batch_id": result["batch_id"],
            "pairs": len(entry.seeds),
        }
        print(
            f"Batch {key}: {result['batch_id']} ({len(entry.seeds)} pairs)",
            file=sys.stderr,
            flush=True,
        )
        # Keep one batch in the queue so a single Worker can claim it within the queue time limit.
        wait_batch(regression, key, summary["batches"][key])

    def queue(
        label,
        key,
        title,
        version,
        seed_number,
        *,
        parallelism=4,
        priority=1,
        retry=None,
    ):
        scenario = definitions[key]
        task = ensure_resource(
            v1,
            state,
            f"task:{title}",
            "/tasks",
            {
                "title": f"演示 · {title}",
                "description": scenario.description,
                "scenario_type": scenario.baseline["scenario"],
            },
        )
        bindings = {
            role["role_key"]: agents[role["role_key"]]
            for role in scenario.baseline["roles"]
        }
        result = v2.request(
            "POST",
            f"/tasks/{task['task_id']}/runs",
            {
                "version_id": workflows[key]["versions"][version - 1],
                "agent_bindings": bindings,
                "seed": seed_number,
                "mode": "REALTIME",
                "max_parallelism": parallelism,
                "priority": priority,
                "retry_of_run_id": retry,
            },
            identity=f"run:{label}",
        )
        return result["run_id"]

    # The cancellation sample is queued ahead of the rest and closed after its first LLM step.
    pending = {}
    cancelled = queue(
        "cancelled", "report", "中途停止多源报告", 2, 51, parallelism=1, priority=10
    )
    cancel_after_start(v2, cancelled)
    pending["cancelled"] = (cancelled, "CANCELLED")

    # Submit role-bound examples that stay on the first page of the run center.
    for version in (1, 2):
        for number in (51, 52):
            label = f"literature-v{version}-{number}"
            pending[label] = (
                queue(label, "literature", "文献综述与证据综合", version, number),
                "SUCCESS",
            )
        for name, number in (("local", 54), ("fallback", 51)):
            label = f"knowledge-{name}-v{version}"
            pending[label] = (
                queue(label, "knowledge", "知识库问答与溯源", version, number),
                "SUCCESS",
            )
    for number in (53, 54):
        label = f"literature-citations-{number}"
        pending[label] = (
            queue(label, "literature", "引用核验与综述更新", 2, number),
            "SUCCESS",
        )
    for number in (57, 56):
        label = f"knowledge-refs-{number}"
        pending[label] = (
            queue(label, "knowledge", "出处定位与补充检索", 2, number),
            "SUCCESS",
        )
    for parallelism in (1, 2, 4):
        label = f"report-parallel-{parallelism}"
        pending[label] = (
            queue(label, "report", "长报告并发度对照", 2, 51, parallelism=parallelism),
            "SUCCESS",
        )
    for label, version, number in (
        ("report-baseline", 1, 51),
        ("report-retry", 2, 55),
        ("report-retry-other", 2, 61),
    ):
        pending[label] = (
            queue(label, "report", "外部规范与本地资料对照", version, number),
            "SUCCESS",
        )
    for label, version, number in (
        ("search-baseline", 1, 60),
        ("search-clean", 2, 52),
        ("search-clean-other", 2, 53),
        ("search-retry", 2, 60),
        ("search-retry-other", 2, 64),
    ):
        pending[label] = (
            queue(label, "search", "双路检索与摘要", version, number),
            "SUCCESS",
        )

    task_title = "外部检索失败与重跑"
    failed = queue("search-failed", "search", task_title, 2, 51, priority=8)
    deadline = time.monotonic() + 540
    summary["runs"]["search-failed"] = describe_run(v2, failed, "FAILED", deadline)
    replayed = queue("search-rerun", "search", task_title, 2, 52, retry=failed)
    pending["search-rerun"] = (replayed, "SUCCESS")
    print(
        "Role-bound runs submitted; waiting for terminal projections.",
        file=sys.stderr,
        flush=True,
    )
    for label, (run_id, expected) in pending.items():
        summary["runs"][label] = describe_run(v2, run_id, expected, deadline)


def load(args, summary):
    state_path = args.state_file.resolve()
    with lock_state(state_path):
        seed(state_path, args.base_url, summary)


def main():
    cli = parser(__doc__)
    cli.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    return run_cli(load, cli.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
