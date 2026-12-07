"""Add controlled failure traces derived from an imported model capture."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from app.core.database import get_engine
from app.repositories.v2 import audit, rows
from app.services import v2_analytics, v2_journal, v2_runs
from app.services.model_capture import IMPORT_SCOPE
from import_model_runs import add_run, read_capture, timestamp

FAILURE_SCOPE = "model-capture:inject-failures"
FAULT_KIND = "FAULT_INJECTED"
CASES = (
    ("read_b", "InferenceTimeout", "提炼材料 B 调用超时"),
    ("read_a", "EmptyResponse", "提炼材料 A 返回空响应"),
    ("review", "InvalidResponse", "复核响应无法解析"),
)


def inject(record, node_key, error_type, message):
    # Preserve the source timings. An early branch fault prevents the review call.
    calls = [
        dict(call)
        for call in record["calls"]
        if node_key == "review" or call["node"] != "review"
    ]
    failed = next(call for call in calls if call["node"] == node_key)
    failed.update(
        error=error_type,
        error_message=message,
        http_status=None,
        finish_reason=None,
        response_id=None,
        input_tokens=None,
        output_tokens=None,
    )
    return {
        **record,
        "calls": calls,
        "end": max((call["end"] for call in calls), key=timestamp),
    }


def seed(header, records):
    capture_id = str(UUID(header["capture_id"]))
    successes = [
        record
        for record in records.values()
        if all(not call["error"] for call in record["calls"])
    ]
    successes.sort(
        key=lambda record: (timestamp(record["start"]), record["id"]), reverse=True
    )
    if not successes:
        raise ValueError("The capture contains no successful reference runs.")

    with get_engine().begin() as conn:
        hashed, previous = v2_runs.idempotency(
            conn, FAILURE_SCOPE, capture_id, {"version": 1}
        )
        if previous is not None:
            return previous
        imports = rows(
            conn,
            "SELECT resource_id FROM request_keys WHERE scope=:scope AND key=:capture",
            scope=IMPORT_SCOPE,
            capture=capture_id,
        )
        if not imports:
            raise ValueError("Import the capture into the project database first.")
        batch_id = imports[0]["resource_id"]
        originals = rows(
            conn,
            """SELECT r.run_id,r.trace_id,r.task_id,v.version_id,v.definition_hash,e.agent_bindings
            FROM runs r JOIN run_executions e USING(run_id) JOIN workflow_versions v USING(version_id)
            WHERE e.config->'capture'->>'id'=:capture AND e.config->'capture'->>'kind'='MEASURED'
              AND r.status='SUCCESS'""",
            capture=capture_id,
        )
        by_trace = {row["trace_id"]: row for row in originals}
        report = []
        for index, record in enumerate(successes[: 4 * len(CASES)]):
            original = by_trace.get(UUID(record["id"]).hex)
            if original is None:
                raise ValueError("A reference run does not match the imported capture.")
            node, error_type, message = CASES[index % len(CASES)]
            run_id, batch, end = add_run(
                conn,
                inject(record, node, error_type, message),
                original["task_id"],
                original,
                original["agent_bindings"],
                capture_id,
                original["run_id"],
                kind=FAULT_KIND,
            )
            v2_journal.commit_in_transaction(
                conn, "capture-import", batch, captured_end=end
            )
            report.append(
                {"run_id": str(run_id), "node_key": node, "error_type": error_type}
            )
        result = {
            "capture_id": capture_id,
            "fault_injected_runs": len(report),
            "runs": report,
        }
        audit(conn, "model_capture.failures_injected", "regression", batch_id, result)
        v2_runs.save_key(
            conn, FAILURE_SCOPE, capture_id, hashed, batch_id, result, status=201
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        result = seed(*read_capture(args.source))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    print(
        f"Aggregate watermark: {v2_analytics.refresh()['watermark_max_seq']}",
        flush=True,
    )


if __name__ == "__main__":
    main()
