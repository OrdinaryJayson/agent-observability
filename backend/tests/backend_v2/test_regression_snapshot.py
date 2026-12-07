"""Observe one diagnostic read while a real Worker commits a paired run."""

import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.api.regression import BatchRequest
from app.contracts.v2 import WorkflowDefinition, digest
from app.services import regression, v2_runs, v2_workflows
from app.worker.__main__ import execute

SEED = 42
WORKER = "regression-snapshot-worker"
# START and END are persisted but are not comparable diagnosis nodes.
DIAGNOSIS_NODES = {"search_a", "search_b", "merge"}


def publish_versions():
    draft = WorkflowDefinition.model_validate(regression._demo_definition()).root
    workflow = v2_workflows.create({"name": "Snapshot experiment", "draft": draft})
    workflow_id = workflow["workflow_id"]
    baseline = v2_workflows.publish(workflow_id, workflow["revision"], digest(draft))
    next(n for n in draft["nodes"] if n["node_key"] == "search_b")["config"][
        "duration_ms"
    ] = 320
    updated = v2_workflows.update(
        workflow_id, {"draft": draft}, workflow["revision"] + 1
    )
    candidate = v2_workflows.publish(workflow_id, updated["revision"], digest(draft))
    return baseline["version_id"], candidate["version_id"]


def observation(report):
    metrics = report["metrics"]
    return {
        "candidate_status": report["pairs"][0]["candidate_status"],
        "completed_pairs": metrics["complete"],
        "total_pairs": len(report["pairs"]),
        "successful_pairs": metrics["successful_pairs"],
        "node_keys": sorted(node["node_key"] for node in report["nodes"]),
    }


def terminal_evidence(db, run_id):
    # A new connection observes the commit before the original reader continues.
    with db.connect() as conn:
        return dict(
            conn.execute(
                text("""SELECT s.final_status, e.last_seq, s.journal_seq AS summary_seq,
                    j.seq AS terminal_seq, j.kind AS journal_event,
                    ARRAY(SELECT DISTINCT f.journal_seq FROM regression_node_facts f
                          WHERE f.run_id=s.run_id ORDER BY f.journal_seq) AS fact_seqs,
                    ARRAY(SELECT f.node_key FROM regression_node_facts f
                          WHERE f.run_id=s.run_id ORDER BY f.node_key) AS fact_keys
                    FROM run_summaries s JOIN run_executions e USING (run_id)
                    JOIN run_journal j ON (j.run_id,j.seq)=(e.run_id,e.last_seq)
                    WHERE s.run_id=:run"""),
                {"run": run_id},
            )
            .mappings()
            .one()
        )


def observe_interleaving(db, monkeypatch, versions, isolation):
    baseline_id, candidate_id = versions
    batch_id = UUID(
        regression.start(
            BatchRequest(
                title=f"Snapshot experiment: {isolation}",
                baseline_version_id=baseline_id,
                candidate_version_id=candidate_id,
                seeds=[SEED],
            ),
            f"snapshot-experiment-{isolation.lower().replace(' ', '-')}",
        )["batch_id"]
    )
    (pair,) = regression.inspect(batch_id)["pairs"]
    # Queue timestamps can tie. Identify the roles by ID, not claim order.
    owned = [v2_runs.claim(WORKER), v2_runs.claim(WORKER)]
    assert all(run is not None for run in owned)
    by_id = {run["run_id"]: run for run in owned}
    assert by_id.keys() == {pair["baseline_run_id"], pair["candidate_run_id"]}
    baseline = by_id[pair["baseline_run_id"]]
    candidate = by_id[pair["candidate_run_id"]]
    asyncio.run(execute(baseline, WORKER))

    rows = regression.rows
    staged = {}

    @contextmanager
    def read_committed():
        with db.connect().execution_options(isolation_level="READ COMMITTED") as conn:
            yield conn

    def commit_between_reads(conn, sql, **params):
        result = rows(conn, sql, **params)
        if sql == regression.PAIRS:
            assert not staged, "The experiment expects one pair-list query"
            (observed_pair,) = result
            assert observed_pair["baseline_status"] == "SUCCESS"
            assert observed_pair["candidate_status"] == "RUNNING"
            assert conn.get_isolation_level() == isolation
            staged["isolation"] = conn.get_isolation_level()
            asyncio.run(execute(candidate, WORKER))
            staged["terminal"] = terminal_evidence(db, candidate["run_id"])
        return result

    with monkeypatch.context() as interleave:
        # Use production read_snapshot as-is for the REPEATABLE READ arm.
        if isolation == "READ COMMITTED":
            interleave.setattr(regression, "read_snapshot", read_committed)
        interleave.setattr(regression, "rows", commit_between_reads)
        during = observation(regression.inspect(batch_id))

    return {
        "isolation": staged["isolation"],
        "batch_id": str(batch_id),
        "baseline_run_id": str(baseline["run_id"]),
        "candidate_run_id": str(candidate["run_id"]),
        "during_read": during,
        "after_refresh": observation(regression.inspect(batch_id)),
        "committed": staged["terminal"],
    }


def test_diagnosis_reads_one_snapshot_across_terminal_commit(db, monkeypatch):
    with db.connect() as conn:
        server_version = conn.scalar(text("SHOW server_version"))
    versions = publish_versions()
    rc, rr = [
        observe_interleaving(db, monkeypatch, versions, isolation)
        for isolation in ("READ COMMITTED", "REPEATABLE READ")
    ]
    assert rc["during_read"] == {
        "candidate_status": "RUNNING",
        "completed_pairs": 1,
        "total_pairs": 1,
        "successful_pairs": 1,
        "node_keys": sorted(DIAGNOSIS_NODES),
    }
    assert rr["during_read"] == {
        "candidate_status": "RUNNING",
        "completed_pairs": 0,
        "total_pairs": 1,
        "successful_pairs": 0,
        "node_keys": [],
    }
    for run in (rc, rr):
        assert run["after_refresh"] == {
            **rc["during_read"],
            "candidate_status": "SUCCESS",
        }
        terminal = run["committed"]
        assert terminal["final_status"] == "SUCCESS"
        assert terminal["journal_event"] == "run.finished"
        assert (
            terminal["last_seq"] == terminal["terminal_seq"] == terminal["summary_seq"]
        )
        assert terminal["fact_seqs"] == [terminal["summary_seq"]]
        assert DIAGNOSIS_NODES <= set(terminal["fact_keys"])

    result = {
        "postgresql": server_version,
        "seed": SEED,
        "read_path": "app.services.regression.inspect",
        "write_path": "app.worker.__main__.execute",
        "interleaving": [
            "Reader selects pair states",
            "Worker commits the candidate; another connection confirms the terminal Journal, summary and facts",
            "Reader selects aggregates and, if complete, diagnosis nodes",
            "New reader refreshes the batch",
        ],
        "trials": [rc, rr],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if output := os.getenv("REGRESSION_SNAPSHOT_EVIDENCE"):
        Path(output).write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
