from app.core.database import get_engine
from app.core.errors import AppError
from app.repositories.v2 import one, rows

RULE_NODE = "check_rule"
RULE_EVENT = "scholarship.rule_evaluated"

_INPUTS = """
SELECT i.case_id, i.planned_rule_version_id AS rule_version_id,
       c.income, v.income_limit, v.award
FROM impact_batch_items i
JOIN impact_cases c USING (case_id)
JOIN impact_rule_versions v ON v.rule_version_id=i.planned_rule_version_id
WHERE i.run_id=:run
"""


def bound(conn, run_id):
    return bool(
        rows(conn, "SELECT 1 FROM impact_batch_items WHERE run_id=:run", run=run_id)
    )


def _evidence(item):
    return {
        "case_id": item["case_id"],
        "rule_version_id": str(item["rule_version_id"]),
        "actual_award": item["award"] if item["income"] <= item["income_limit"] else 0,
    }


def evaluate(run_id):
    with get_engine().connect() as conn:
        return _evidence(one(conn, _INPUTS, run=run_id))


def persist_result(conn, run_id, status, spans, events):
    if status != "SUCCESS":
        return
    items = rows(conn, _INPUTS, run=run_id)
    if not items:
        return
    graded = [event for event in events if event["event_name"] == RULE_EVENT]
    rule_spans = {
        span["span_id"]
        for span in spans
        if span["status"] == "SUCCESS"
        and span["attributes"].get("node_key") == RULE_NODE
    }
    expected = _evidence(items[0])
    if (
        len(graded) != 1
        or graded[0]["span_id"] not in rule_spans
        or graded[0]["attributes"] != expected
    ):
        raise AppError(
            422, "INVALID_RULE_EVIDENCE", "Run has no matching rule evaluation"
        )
    one(
        conn,
        """INSERT INTO impact_results(run_id,rule_version_id,span_id,actual_award)
        VALUES(:run,:version,:span,:award) RETURNING run_id""",
        run=run_id,
        version=items[0]["rule_version_id"],
        span=graded[0]["span_id"],
        award=expected["actual_award"],
    )
