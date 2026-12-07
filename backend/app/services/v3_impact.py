from uuid import uuid4

from sqlalchemy import text

from app.contracts.v2 import RunStart, WorkflowDefinition, digest
from app.core.database import get_engine, read_snapshot
from app.core.errors import AppError
from app.repositories.v2 import audit, encode, one, rows
from app.services import v2_engine, v2_runs
from app.services.v3_impact_runtime import RULE_NODE


_RULES = [
    ("grant-a", 1, "有效规则", 6000, 1200),
    ("grant-a", 2, "误录规则", 3000, 1200),
    ("grant-a", 3, "修正规则", 6000, 1200),
    ("grant-b", 1, "对照规则（未变更）", 5000, 1000),
]

# The reference awards are curated independently of the execution formula.
_CASES = [
    ("S01", "grant-a", 3200, 1200),
    ("S02", "grant-b", 2100, 1000),
    ("S03", "grant-b", 5500, 0),
    ("S04", "grant-a", 4200, 1200),
    ("S05", "grant-b", 4900, 1000),
    ("S06", "grant-b", 5100, 0),
    ("S07", "grant-a", 5100, 1200),
    ("S08", "grant-b", 5000, 1000),
    ("S09", "grant-b", 5200, 0),
    ("S10", "grant-a", 5900, 1200),
    ("S11", "grant-b", 3400, 1000),
    ("S12", "grant-b", 9000, 0),
]

IMPACT_SQL = """
SELECT i.case_id, i.run_id, x.rule_version_id, x.actual_award
FROM impact_results AS x
JOIN impact_batch_items AS i USING (run_id)
WHERE i.batch_id = :batch AND x.rule_version_id = :rule
ORDER BY i.case_id
"""

ITEM_SQL = """
SELECT i.case_id, i.run_id, i.rule_key, i.planned_rule_version_id,
       ex.retry_of_run_id, r.status AS run_status, ex.execution_state,
       r.error_summary, c.income, c.expected_award, x.actual_award,
       x.rule_version_id, x.span_id, x.actual_award = c.expected_award AS passed
FROM impact_batch_items AS i
JOIN impact_cases AS c USING (case_id)
JOIN runs AS r USING (run_id)
JOIN run_executions AS ex USING (run_id)
LEFT JOIN impact_results AS x USING (run_id)
WHERE i.batch_id = :batch
ORDER BY i.case_id
"""


def _definition():
    def node(key, name, operation, config):
        return {
            "node_key": key,
            "name": name,
            "type": operation,
            "role_key": None,
            "config": config,
        }

    work = {"duration_ms": 150, "failure_probability": 0, "max_retries": 0}
    keys = ["start", "open_case", RULE_NODE, "end"]
    return WorkflowDefinition.model_validate(
        {
            "schema_version": "2.0",
            "scenario": "RESEARCH_PIPELINE",
            "roles": [],
            "nodes": [
                node(keys[0], "开始", "START", {}),
                node(keys[1], "载入用例", "RETRIEVAL", work),
                node(keys[2], "读取规则并核算", "TOOL", work),
                node(keys[3], "结束", "END", {}),
            ],
            "edges": [
                {"source": left, "target": right, "route": "ALWAYS"}
                for left, right in zip(keys, keys[1:])
            ],
        }
    ).root


def _publish(conn):
    definition = _definition()
    report = v2_engine.validate_workflow(definition)
    if not report["valid"]:
        raise AppError(422, "WORKFLOW_INVALID", "Invalid impact workflow", report)
    task = one(
        conn, "INSERT INTO tasks(title) VALUES('奖学金规则核算') RETURNING task_id"
    )
    workflow = one(
        conn,
        """INSERT INTO workflows(name,description,draft,revision)
        VALUES('规则版本影响演示','固定用例与真实规则读取',CAST(:definition AS jsonb),2)
        RETURNING workflow_id""",
        definition=encode(definition),
    )
    version = one(
        conn,
        """INSERT INTO workflow_versions(workflow_id,version_no,definition,definition_hash)
        VALUES(:workflow,1,CAST(:definition AS jsonb),:hash) RETURNING version_id""",
        workflow=workflow["workflow_id"],
        definition=encode(definition),
        hash=digest(definition),
    )
    audit(
        conn,
        "workflow.published",
        "workflow",
        workflow["workflow_id"],
        {"version_id": str(version["version_id"])},
    )
    return task["task_id"], version["version_id"]


def _batch(conn, phase, rule_id, task_id, workflow_id, selections, source_batch=None):
    batch = one(
        conn,
        """INSERT INTO impact_batches(phase,source_batch_id,focus_rule_id,task_id,workflow_version_id)
        VALUES(:phase,:source,:rule,:task,:workflow) RETURNING batch_id""",
        phase=phase,
        source=source_batch,
        rule=rule_id,
        task=task_id,
        workflow=workflow_id,
    )["batch_id"]
    for case_id, rule_key, planned_version, previous in selections:
        accepted = v2_runs.start_in_transaction(
            conn,
            task_id,
            RunStart(
                version_id=workflow_id,
                agent_bindings={},
                unbound=True,
                max_parallelism=1,
                retry_of_run_id=previous,
            ),
            uuid4().hex,
        )
        conn.execute(
            text("""INSERT INTO impact_batch_items(batch_id,case_id,run_id,rule_key,planned_rule_version_id)
            VALUES(:batch,:case,:run,:rule,:version)"""),
            {
                "batch": batch,
                "case": case_id,
                "run": accepted["data"]["run_id"],
                "rule": rule_key,
                "version": planned_version,
            },
        )
    audit(
        conn,
        "impact.batch_queued",
        "impact_batch",
        batch,
        {"phase": phase, "case_count": len(selections)},
    )
    return batch


def setup():
    with get_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(90831001)"))
        existing = rows(
            conn, "SELECT phase,batch_id FROM impact_batches WHERE phase <> 'CORRECTED'"
        )
        if existing:
            return {row["phase"]: str(row["batch_id"]) for row in existing}
        versions = {}
        for key, revision, title, limit, award in _RULES:
            version = one(
                conn,
                """INSERT INTO impact_rule_versions(rule_key,revision,title,income_limit,award)
                VALUES(:key,:revision,:title,:limit,:award) RETURNING rule_version_id""",
                key=key,
                revision=revision,
                title=title,
                limit=limit,
                award=award,
            )
            versions[key, revision] = version["rule_version_id"]
        conn.execute(
            text("""INSERT INTO impact_cases(case_id,rule_key,income,expected_award)
            VALUES(:case,:key,:income,:expected)"""),
            [
                {"case": case_id, "key": key, "income": income, "expected": award}
                for case_id, key, income, award in _CASES
            ],
        )
        task, workflow = _publish(conn)
        result = {}
        for phase, revision in (("BASELINE", 1), ("INCORRECT", 2)):
            selected = [
                (case_id, key, versions[key, revision if key == "grant-a" else 1], None)
                for case_id, key, _, _ in _CASES
            ]
            result[phase] = str(
                _batch(
                    conn, phase, versions["grant-a", revision], task, workflow, selected
                )
            )
        return result


def workbench():
    with read_snapshot() as conn:
        versions = rows(
            conn, "SELECT * FROM impact_rule_versions ORDER BY rule_key,revision"
        )
        batches = rows(
            conn, "SELECT * FROM impact_batches ORDER BY created_at,batch_id"
        )
        for batch in batches:
            items = rows(conn, ITEM_SQL, batch=batch["batch_id"])
            batch["items"] = items
            batch["counts"] = {
                "total": len(items),
                "pending": sum(x["execution_state"] != "FINISHED" for x in items),
                "passed": sum(x["passed"] is True for x in items),
                "failed": sum(x["passed"] is False for x in items),
                "ungraded": sum(
                    x["execution_state"] == "FINISHED" and x["passed"] is None
                    for x in items
                ),
            }
        return {"versions": versions, "batches": batches}


def _affected(conn, batch):
    return rows(conn, IMPACT_SQL, batch=batch["batch_id"], rule=batch["focus_rule_id"])


def affected(batch_id):
    with read_snapshot() as conn:
        batch = one(
            conn, "SELECT * FROM impact_batches WHERE batch_id=:id", id=batch_id
        )
        return {
            "batch_id": batch_id,
            "rule_version_id": batch["focus_rule_id"],
            "items": _affected(conn, batch),
        }


def rerun(batch_id, case_ids, key):
    selected_ids = sorted(case_ids)
    scope = f"v3:impact:{batch_id}:rerun"
    with get_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(90831002)"))
        hashed, cached = v2_runs.idempotency(
            conn, scope, key, {"case_ids": selected_ids}
        )
        if cached is not None:
            return cached
        old = one(conn, "SELECT * FROM impact_batches WHERE batch_id=:id", id=batch_id)
        if old["phase"] != "INCORRECT":
            raise AppError(422, "INVALID_BATCH", "只能从误录批次发起定向重跑")
        items = rows(conn, ITEM_SQL, batch=batch_id)
        if not items or any(row["run_status"] != "SUCCESS" for row in items):
            raise AppError(409, "BATCH_NOT_READY", "请等待误录批次全部执行成功")
        actual = _affected(conn, old)
        if selected_ids != [row["case_id"] for row in actual]:
            raise AppError(
                409, "IMPACT_SCOPE_CHANGED", "确认范围与当前实际引用不一致，请重新查询"
            )
        existing = rows(
            conn,
            "SELECT batch_id FROM impact_batches WHERE source_batch_id=:id",
            id=batch_id,
        )
        if existing:
            correction = existing[0]["batch_id"]
        else:
            target = one(
                conn,
                """SELECT newer.rule_version_id, newer.rule_key FROM impact_rule_versions older
                JOIN impact_rule_versions newer ON newer.rule_key=older.rule_key AND newer.revision=3
                WHERE older.rule_version_id=:previous""",
                previous=old["focus_rule_id"],
            )
            selections = [
                (
                    row["case_id"],
                    target["rule_key"],
                    target["rule_version_id"],
                    row["run_id"],
                )
                for row in actual
            ]
            correction = _batch(
                conn,
                "CORRECTED",
                target["rule_version_id"],
                old["task_id"],
                old["workflow_version_id"],
                selections,
                source_batch=batch_id,
            )
        result = {"batch_id": str(correction), "case_ids": selected_ids}
        v2_runs.save_key(conn, scope, key, hashed, correction, result)
        return result
