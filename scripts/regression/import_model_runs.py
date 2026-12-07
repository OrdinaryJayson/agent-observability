"""Import a completed model capture and uniformly resample full runs offline."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import text

from app.contracts.v2 import RunStart, digest
from app.core.database import get_engine
from app.repositories.v2 import audit, encode, one, rows, system_event
from app.services import v2_analytics, v2_engine, v2_journal, v2_runs
from capture_model_runs import MODEL, SCHEMA

SCOPE = "model-capture:import"
WORKFLOW = "并行摘要与事实复核"
PROVIDER = "Lab inference"
ROLES = {
    "reader_a": "资料摘要 Agent A",
    "reader_b": "资料摘要 Agent B",
    "reviewer": "事实复核 Agent",
}
STEPS = (
    ("start", "接收资料", "START", None),
    ("read_a", "提炼材料 A", "LLM", "reader_a"),
    ("read_b", "提炼材料 B", "LLM", "reader_b"),
    ("merge", "合并两份摘要", "MERGE", None),
    ("review", "复核原文与摘要", "LLM", "reviewer"),
    ("end", "交付复核结果", "END", None),
)
EDGES = (
    ("start", "read_a"), ("start", "read_b"), ("read_a", "merge"),
    ("read_b", "merge"), ("merge", "review"), ("review", "end"),
)
SIDES = ("baseline", "candidate")


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Capture times require a timezone")
    return parsed.astimezone(timezone.utc)


def within(first, middle, last):
    return timestamp(first) <= timestamp(middle) <= timestamp(last)


def read_capture(path):
    header, *records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if header["schema"] != SCHEMA or header["model"] != MODEL:
        raise ValueError("Unknown capture schema or model")
    UUID(header["capture_id"])
    size = header["pairs"]
    if type(size) is not int or not 1 <= size <= 24:
        raise ValueError("Unsupported pair count")
    expected = {(n, side) for n in range(1, size + 1) for side in SIDES}
    by_pair = {(item["pair"], item["side"]): item for item in records}
    if set(by_pair) != expected or len(by_pair) != len(records):
        raise ValueError("Capture must have exactly one measurement on each side of every pair")
    trace_ids = {UUID(record["id"]).hex for record in records}
    if len(trace_ids) != len(records):
        raise ValueError("Repeated trace identity")
    response_ids = set()
    for record in records:
        calls = record["calls"]
        names = [call["node"] for call in calls]
        branches_ok = len(calls) >= 2 and not any(call["error"] for call in calls[:2])
        if names != (["read_a", "read_b", "review"] if branches_ok else ["read_a", "read_b"]):
            raise ValueError("Unexpected call sequence")
        for call in calls:
            if not within(record["start"], call["start"], call["end"]) or not within(call["start"], call["end"], record["end"]):
                raise ValueError("Call timestamps are inconsistent")
            if not call["error"] and (call["http_status"] != 200 or call["model"] != MODEL):
                raise ValueError("Successful call requires an observed model response")
            if response_id := call["response_id"]:
                if response_id in response_ids:
                    raise ValueError("Repeated inference response identity")
                response_ids.add(response_id)
        if branches_ok and max(timestamp(call["end"]) for call in calls[:2]) > timestamp(calls[2]["start"]):
            raise ValueError("Review began before both summaries completed")
    return header, by_pair


def definition(side):
    nodes = []
    for key, name, kind, role in STEPS:
        config = {}
        if kind == "LLM":
            output_limit = {"baseline": 96, "candidate": 160}[side] if key == "review" else 104
            config = {"duration_ms": 100, "failure_probability": 0, "max_retries": 0, "output_tokens": output_limit}
        nodes.append({"node_key": key, "name": name, "type": kind, "role_key": role, "config": config})
    value = {
        "schema_version": "2.0", "scenario": "PARALLEL_RETRIEVAL",
        "roles": [{"role_key": key, "name": name} for key, name in ROLES.items()],
        "nodes": nodes,
        "edges": [{"source": a, "target": b, "route": "ALWAYS"} for a, b in EDGES],
    }
    report = v2_engine.validate_workflow(value)
    if not report["valid"]:
        raise ValueError(f"Invalid workflow: {report['errors']}")
    return value


def add_resources(conn, captured_at):
    versions = {side: definition(side) for side in SIDES}
    workflow = one(
        conn,
        """INSERT INTO workflows(name,description,draft,created_at,updated_at)
        VALUES(:name,:description,CAST(:draft AS jsonb),:at,:at) RETURNING workflow_id""",
        name=WORKFLOW, description="同一模型并行摘要后复核。版本一要求一句结论，版本二要求逐条复核并说明边界。",
        draft=encode(versions["candidate"]), at=captured_at,
    )["workflow_id"]
    versions = {
        side: one(
            conn,
            """INSERT INTO workflow_versions(workflow_id,version_no,definition,definition_hash,created_at)
            VALUES(:workflow,:number,CAST(:definition AS jsonb),:hash,:at) RETURNING version_id,definition_hash""",
            workflow=workflow, number=number, definition=encode(versions[side]), hash=digest(versions[side]), at=captured_at,
        )
        for number, side in enumerate(SIDES, start=1)
    }
    bindings = {
        key: str(one(
            conn,
            """INSERT INTO agents(name,role,provider,model_name,created_at)
            VALUES(:name,:role,:provider,:model,:at) RETURNING agent_id""",
            name=name, role=key, provider=PROVIDER, model=MODEL, at=captured_at,
        )["agent_id"])
        for key, name in ROLES.items()
    }
    task = one(
        conn,
        """INSERT INTO tasks(title,description,scenario_type,created_at)
        VALUES(:title,:description,'PARALLEL_RETRIEVAL',:at) RETURNING task_id""",
        title="PostgreSQL 技术资料摘要与复核", description="双路摘要、汇合、事实复核的模型调用轨迹。",
        at=captured_at,
    )["task_id"]
    return task, workflow, versions, bindings


def journal_batch(record, run_id, definition_hash, bindings, provenance):
    first, last = record["start"], record["end"]
    calls = {call["node"]: call for call in record["calls"]}
    failure = next((call for call in calls.values() if call["error"]), None)
    error = "InferenceFailed" if failure else None
    error_summary = failure.get("error_message", error) if failure else None
    events, attempts, completed, node_states = [], [], [], {}
    ids, states = {}, {}

    def emit(kind, at, payload):
        events.append({"producer_event_id": str(uuid4()), "kind": kind, "payload": payload, "occurred_at": at})

    def start(name, kind, at, parent=None, key=None, role=None, attributes=None):
        span = uuid4().hex[:16]
        emit("span.started", at, {
            "span_id": span, "span_name": name, "operation_type": kind, "parent_span_id": parent,
            "agent_id": bindings.get(role), "node_key": key, "role_key": role, "attempt_no": 1,
            "start_time": at, "attributes": attributes or {},
        })
        return span

    def finish(span, at, error=None, call=None, *, message=None):
        emit("span.finished", at, {
            "span_id": span, "status": "ERROR" if error else "SUCCESS", "end_time": at,
            "input_tokens": call["input_tokens"] if call else None,
            "output_tokens": call["output_tokens"] if call else None,
            "provider": PROVIDER if call else None, "model_name": call["model"] if call else None,
            "tool_name": None, "error_type": error, "error_message": message or error,
        })
        completed.append(span)

    def span_event(span, name, at, *, severity="INFO", attributes=None, message=None):
        emit("span.event", at, {
            "event_id": str(uuid4()), "span_id": span, "event_name": name, "severity": severity,
            "message": message or name, "occurred_at": at, "attributes": attributes or {},
        })

    root = start(WORKFLOW, "WORKFLOW", first, attributes={
        "time_basis": "REALTIME", "definition_hash": definition_hash,
        "capture": provenance, "topic": record["topic"],
    })
    roles = {}
    for key, _, _, role in STEPS:
        if role and key in calls:
            roles[role] = start(ROLES[role], "AGENT", calls[key]["start"], root, role=role)

    for key, name, kind, role in STEPS:
        call = calls.get(key)
        if (kind == "LLM" and call is None) or (key == "merge" and "review" not in calls) or (key == "end" and failure):
            emit("node.skipped", last, {"node_key": key, "reason": "UpstreamInferenceFailed"})
            node_states[key] = {"state": "SKIPPED", "attempt_no": 0, "span_ids": [], "result": None}
            continue
        if call:
            start_at, end_at = call["start"], call["end"]
        elif key == "merge":
            start_at = max((calls[k]["end"] for k in ("read_a", "read_b")), key=timestamp)
            end_at = calls["review"]["start"]
        else:
            start_at = end_at = first if key == "start" else last
        attributes = {"capture_kind": provenance["kind"]}
        if call:
            attributes.update({k: call[k] for k in ("http_status", "finish_reason", "elapsed_ms")})
            if provenance["kind"] == "MEASURED":
                attributes["response_id"] = call["response_id"]
        span = start(name, kind if call else "WORKFLOW", start_at, roles.get(role, root), key, role, attributes)
        ids[key] = span
        for source, target in EDGES:
            if target == key and states.get(source) == "SUCCESS":
                emit("link.created", start_at, {"source_span_id": ids[source], "target_span_id": span, "link_type": "DEPENDS_ON"})
        span_event(span, "node.started", start_at)
        call_error = call["error"] if call else None
        if call and call["finish_reason"] == "length":
            span_event(span, "model.output_limited", end_at, severity="WARN", message="模型响应达到输出长度上限")
        if call_error:
            message = call.get("error_message", call_error)
            span_event(span, "node.failed", end_at, severity="ERROR", attributes={"error_type": call_error}, message=message)
        else:
            message = None
            span_event(span, "node.completed", end_at)
        finish(span, end_at, call_error, call, message=message)
        if role:
            finish(roles[role], end_at, call_error)
        state = states[key] = "ERROR" if call_error else "SUCCESS"
        node_states[key] = {"state": state, "attempt_no": 1, "span_ids": [span], "result": None}
        attempts.append({"node_key": key, "attempt_no": 1, "span_id": span, "state": state})

    elapsed = (timestamp(last) - timestamp(first)).total_seconds() * 1000
    span_event(root, "run.logical_completed", last, attributes={"logical_duration_ms": elapsed, "time_basis": "REALTIME"})
    finish(root, last, error, message=error_summary)
    events.sort(key=lambda event: timestamp(event["occurred_at"]))
    return {
        "protocol_version": "2.0", "run_id": str(run_id), "batch_id": str(uuid4()),
        "lease_epoch": 1, "expected_last_seq": 1, "events": events,
        "checkpoint": {
            "checkpoint_version": 1, "definition_hash": definition_hash, "clock_mode": "REALTIME",
            "logical_time_ms": elapsed, "node_states": node_states, "attempts": attempts,
            "open_spans": [], "completed_span_ids": completed, "resolved_routes": {}, "journal_seq": 1,
        },
        "terminal": {"status": "FAILED" if failure else "SUCCESS", "error_summary": error_summary},
    }


def add_run(conn, record, task, version, bindings, capture_id, original_run_id, *, kind="MEASURED", copy_index=0):
    start, end = timestamp(record["start"]), timestamp(record["end"])
    measured = kind == "MEASURED"
    run_id = original_run_id if measured else uuid4()
    origin = {
        "id": capture_id, "kind": kind,
        "original_run_id": str(original_run_id), "copy_index": copy_index,
        "input_key": f"Q{record['pair']:02d}", "topic": record["topic"],
    }
    trace = UUID(record["id"]).hex if measured else uuid4().hex
    config = RunStart(
        version_id=version["version_id"], agent_bindings=bindings,
        seed=record["pair"], max_parallelism=2,
    ).model_dump(mode="json")
    conn.execute(text("""INSERT INTO runs(run_id,task_id,trace_id,source_type,started_at,created_at)
        VALUES(:id,:task,:trace,:source,:at,:at)"""), {
        "id": run_id, "task": task, "trace": trace, "source": "REAL" if measured else "SIMULATED", "at": start,
    })
    conn.execute(text("""INSERT INTO run_executions(run_id,version_id,config,agent_bindings,
        execution_state,queued_at,execution_started_at,deadline_at,worker_id,lease_epoch,lease_expires_at)
        VALUES(:id,:version,CAST(:config AS jsonb),CAST(:bindings AS jsonb),'RUNNING',:at,:at,
        clock_timestamp()+interval '10 minutes','capture-import',1,clock_timestamp()+interval '5 minutes')"""), {
        "id": run_id, "version": version["version_id"], "config": encode({**config, "capture": origin}),
        "bindings": encode(bindings), "at": start,
    })
    system_event(conn, run_id, "run.started", {"execution_state": "RUNNING", "worker_id": "capture-import"}, 1, occurred_at=start)
    return run_id, journal_batch(record, run_id, version["definition_hash"], bindings, origin), end


def import_capture(header, records, multiplier):
    capture_id = str(UUID(header["capture_id"]))
    captured_from = min(timestamp(item["start"]) for item in records.values())
    captured_until = max(timestamp(item["end"]) for item in records.values())
    with get_engine().begin() as conn:
        payload = {"header": header, "runs": list(records.values()), "multiplier": multiplier}
        hashed, previous = v2_runs.idempotency(conn, SCOPE, capture_id, payload)
        if previous is not None:
            return previous
        task, workflow, versions, bindings = add_resources(conn, captured_from)
        batch = one(conn, """INSERT INTO regression_batches(title,baseline_version_id,candidate_version_id)
            VALUES(:title,:baseline,:candidate) RETURNING batch_id""",
            title=f"Qwen 实测对照 · {captured_from:%Y-%m-%d}",
            baseline=versions["baseline"]["version_id"], candidate=versions["candidate"]["version_id"],
        )["batch_id"]
        originals = {key: uuid4() for key in records}
        pending = []
        for number in range(1, header["pairs"] + 1):
            for side in SIDES:
                key = (number, side)
                pending.append(add_run(conn, records[key], task, versions[side], bindings, capture_id, originals[key]))
            conn.execute(text("""INSERT INTO regression_pairs(batch_id,input_key,seed,baseline_run_id,candidate_run_id)
                VALUES(:batch,:key,:number,:baseline,:candidate)"""), {
                "batch": batch, "key": f"Q{number:02d}", "number": number,
                "baseline": originals[(number, "baseline")], "candidate": originals[(number, "candidate")],
            })
        for run_id, journal, end in pending:
            v2_journal.commit_in_transaction(conn, "capture-import", journal, captured_end=end)
        for key, record in records.items():
            for copy_index in range(1, multiplier):
                _, journal, end = add_run(
                    conn, record, task, versions[key[1]], bindings, capture_id, originals[key],
                    kind="RESAMPLED", copy_index=copy_index,
                )
                v2_journal.commit_in_transaction(conn, "capture-import", journal, captured_end=end)
        counts = one(conn, """SELECT count(*) FILTER (WHERE r.source_type='REAL') AS measured_runs,
            count(*) FILTER (WHERE r.source_type='SIMULATED') AS resampled_runs,
            sum(s.span_count) AS span_count FROM run_executions e JOIN runs r USING(run_id)
            JOIN run_summaries s USING(run_id) WHERE e.config->'capture'->>'id'=:capture""", capture=capture_id)
        if (counts["measured_runs"], counts["resampled_runs"]) != (len(records), len(records) * (multiplier - 1)):
            raise ValueError("Imported run counts do not match capture")
        if len(rows(conn, "SELECT input_key FROM regression_pairs WHERE batch_id=:batch", batch=batch)) != header["pairs"]:
            raise ValueError("Imported regression pair count does not match capture")
        result = {
            "capture_id": capture_id, "batch_id": str(batch), "workflow_id": str(workflow), "task_id": str(task),
            "model": MODEL, "captured_from": captured_from.isoformat(), "captured_until": captured_until.isoformat(),
            "multiplier": multiplier, **{key: int(value) for key, value in counts.items()},
        }
        audit(conn, "model_capture.imported", "regression", batch, result)
        v2_runs.save_key(conn, SCOPE, capture_id, hashed, batch, result, status=201)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--multiplier", type=int, default=5, choices=range(1, 11), metavar="1..10")
    args = parser.parse_args()
    header, records = read_capture(args.source)
    result = import_capture(header, records, args.multiplier)
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    refreshed = v2_analytics.refresh()
    print(f"Aggregate watermark: {refreshed['watermark_max_seq']}", flush=True)


if __name__ == "__main__":
    main()
