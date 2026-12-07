"""Paired workflow regression batches and evidence-backed diagnosis."""

from copy import deepcopy
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.contracts.v2 import RunStart, WorkflowDefinition, digest
from app.core.database import get_engine, read_snapshot
from app.core.errors import AppError
from app.execution_v2.engine import node_random
from app.repositories.v2 import audit, encode, journal, one, rows
from app.services import model_capture, regression_facts, v2_engine, v2_runs


BATCH_FIELDS = "b.*,w.name AS workflow,v.version_no AS baseline_version,c.version_no AS candidate_version"
BATCH_SOURCE = """
FROM regression_batches b JOIN workflow_versions v ON v.version_id=b.baseline_version_id
JOIN workflow_versions c ON c.version_id=b.candidate_version_id JOIN workflows w ON w.workflow_id=v.workflow_id
"""
BATCHES = f"SELECT {BATCH_FIELDS} {BATCH_SOURCE}"
PAIRS = """
SELECT p.*,a.status AS baseline_status,b.status AS candidate_status,
       x.execution_duration_ms AS baseline_ms,y.execution_duration_ms AS candidate_ms,
       x.queue_duration_ms AS baseline_queue_ms,y.queue_duration_ms AS candidate_queue_ms
FROM regression_pairs p JOIN runs a ON a.run_id=p.baseline_run_id
JOIN runs b ON b.run_id=p.candidate_run_id
LEFT JOIN run_summaries x ON x.run_id=a.run_id LEFT JOIN run_summaries y ON y.run_id=b.run_id
WHERE p.batch_id=:batch ORDER BY p.input_key
"""

# Both diagnosis paths use the same population, pair alignment and percentile SQL.
PAIR_SCOPE = """
selected_pairs AS MATERIALIZED (
    SELECT p.* FROM regression_pairs p
    JOIN run_summaries b ON b.run_id=p.baseline_run_id AND b.final_status='SUCCESS'
    JOIN run_summaries c ON c.run_id=p.candidate_run_id AND c.final_status='SUCCESS'
    WHERE p.batch_id=:batch
), fact_runs AS (
    SELECT f.run_id,s.journal_seq FROM (
        SELECT baseline_run_id AS run_id FROM selected_pairs
        UNION ALL SELECT candidate_run_id FROM selected_pairs
    ) f JOIN run_summaries s USING (run_id)
)
"""
NODE_METRICS = """
SELECT b.node_key,count(*) AS samples,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY b.duration_us)/1000 AS baseline_p95_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY c.duration_us)/1000 AS candidate_p95_ms,
       count(*) FILTER (WHERE b.attempts>1) AS baseline_retries,
       count(*) FILTER (WHERE c.attempts>1) AS candidate_retries,
       count(*) FILTER (WHERE b.errors>0) AS baseline_errors,
       count(*) FILTER (WHERE c.errors>0) AS candidate_errors,
       count(*) FILTER (WHERE c.join_target IS NOT NULL AND c.duration_us-b.duration_us>=20000
           AND c.join_margin_us>coalesce(b.join_margin_us,0)+20000) AS observed_wait_pairs
"""
NODE_QUERY = f"""
{NODE_METRICS}
FROM selected_pairs p JOIN node_source b ON b.run_id=p.baseline_run_id
JOIN node_source c ON c.run_id=p.candidate_run_id AND c.node_key=b.node_key
WHERE b.node_key=ANY(CAST(:nodes AS text[])) GROUP BY b.node_key ORDER BY b.node_key
"""
FACT_NODE_SOURCE = """node_source AS (
    SELECT f.* FROM fact_runs s JOIN regression_node_facts f USING (run_id,journal_seq)
)"""
# Keep each side tied to its own terminal snapshot. Direct joins let the planner
# filter both fact scans and project only the metrics used by the aggregate.
PAIRED_FACT_QUERY = f"""
{NODE_METRICS}
FROM regression_pairs p
JOIN run_summaries bs ON bs.run_id=p.baseline_run_id AND bs.final_status='SUCCESS'
JOIN run_summaries cs ON cs.run_id=p.candidate_run_id AND cs.final_status='SUCCESS'
JOIN regression_node_facts b ON b.run_id=bs.run_id AND b.journal_seq=bs.journal_seq
JOIN regression_node_facts c ON c.run_id=cs.run_id AND c.journal_seq=cs.journal_seq
    AND c.node_key=b.node_key
WHERE p.batch_id=:batch AND b.node_key=ANY(CAST(:nodes AS text[]))
    AND c.node_key=ANY(CAST(:nodes AS text[]))
GROUP BY b.node_key ORDER BY b.node_key
"""
EVIDENCE_QUERY = """
SELECT p.input_key,p.baseline_run_id,p.candidate_run_id,b.sample_span_id AS baseline_span_id,
       c.sample_span_id AS candidate_span_id,failure.event_id AS candidate_event_id,
       b.duration_us/1000.0 AS baseline_ms,
       c.duration_us/1000.0 AS candidate_ms,c.attempts,c.backoff_ms,c.join_target,
       c.join_margin_us/1000.0 AS join_margin_ms,
       coalesce(c.join_margin_us>coalesce(b.join_margin_us,0)+20000
           AND c.duration_us-b.duration_us>=20000,false) AS observed_wait
FROM selected_pairs p JOIN node_source c ON c.run_id=p.candidate_run_id AND c.node_key=:node
JOIN node_source b ON b.run_id=p.baseline_run_id AND b.node_key=c.node_key
LEFT JOIN LATERAL (
    SELECT e.event_id FROM span_events e
    WHERE e.run_id=c.run_id AND e.span_id=c.sample_span_id AND e.event_name='node.failed'
    ORDER BY e.occurred_at,e.event_id LIMIT 1
) failure ON c.errors>0
ORDER BY observed_wait DESC,c.duration_us-b.duration_us DESC,p.input_key LIMIT 5
"""


def diagnosis_sql(*, raw=False, evidence=False):
    if not raw and not evidence:
        return PAIRED_FACT_QUERY
    source = regression_facts.rollup() if raw else FACT_NODE_SOURCE
    return f"WITH {PAIR_SCOPE}, {source} " + (
        EVIDENCE_QUERY if evidence else NODE_QUERY
    )


def _versions(conn, baseline_id, candidate_id):
    versions = [
        one(conn, "SELECT * FROM workflow_versions WHERE version_id=:v", v=i)
        for i in (baseline_id, candidate_id)
    ]
    if (
        baseline_id == candidate_id
        or versions[0]["workflow_id"] != versions[1]["workflow_id"]
    ):
        raise AppError(422, "VALIDATION_ERROR", "请选择同一工作流的两个不同版本。")
    return versions


def align(baseline, candidate):
    def signature(definition):
        roles = {r["role_key"]: r for r in definition["roles"]}
        return {
            n["node_key"]: (
                n["type"],
                n["name"],
                roles.get(n["role_key"]),
                sorted(
                    (e["source"], e["target"], e["route"])
                    for e in definition["edges"]
                    if n["node_key"] in (e["source"], e["target"])
                ),
            )
            for n in definition["nodes"]
            if n["type"] not in {"START", "END"}
        }

    a, b = signature(baseline), signature(candidate)
    keys = sorted(k for k in a.keys() & b.keys() if a[k] == b[k])
    return keys, sorted((a.keys() | b.keys()) - set(keys))


def _create(conn, title, baseline_id, candidate_id, seeds, *, demo=False):
    _versions(conn, baseline_id, candidate_id)
    batch = one(
        conn,
        """INSERT INTO regression_batches(title,baseline_version_id,candidate_version_id,is_demo)
        VALUES(:title,:a,:b,:demo) RETURNING batch_id""",
        title=title,
        a=baseline_id,
        b=candidate_id,
        demo=demo,
    )["batch_id"]
    task = one(
        conn, "INSERT INTO tasks(title) VALUES(:title) RETURNING task_id", title=title
    )["task_id"]
    pairs = []
    for number, seed in enumerate(seeds, 1):
        run_ids = [
            v2_runs.start_in_transaction(
                conn,
                task,
                RunStart(
                    version_id=version,
                    agent_bindings={},
                    unbound=True,
                    seed=seed,
                ),
                uuid4().hex,
            )["data"]["run_id"]
            for version in (baseline_id, candidate_id)
        ]
        pairs.append(
            {
                "batch": batch,
                "key": f"Q{number:02d}",
                "seed": seed,
                "a": run_ids[0],
                "b": run_ids[1],
            }
        )
    conn.execute(
        text("""INSERT INTO regression_pairs(batch_id,input_key,seed,baseline_run_id,candidate_run_id)
        VALUES(:batch,:key,:seed,:a,:b)"""),
        pairs,
    )
    audit(conn, "regression.queued", "regression", batch, {"pairs": len(pairs)})
    return {"batch_id": str(batch)}


def start(body, key):
    with get_engine().begin() as conn:
        hashed, saved = v2_runs.idempotency(
            conn, "regression:create", key, body.model_dump(mode="json")
        )
        if saved is not None:
            return saved
        result = _create(
            conn,
            body.title,
            body.baseline_version_id,
            body.candidate_version_id,
            body.seeds,
        )
        v2_runs.save_key(
            conn, "regression:create", key, hashed, result["batch_id"], result
        )
        return result


def _demo_definition():
    keys = ["start", "search_a", "search_b", "merge", "end"]
    names = ["开始", "本地索引检索", "外部资料检索", "合并检索结果", "结束"]
    types = ["START", "RETRIEVAL", "RETRIEVAL", "MERGE", "END"]
    configs = [
        {},
        {"duration_ms": 100, "failure_probability": 0, "max_retries": 0},
        {"duration_ms": 260, "failure_probability": 0, "max_retries": 1},
        {},
        {},
    ]
    edges = [
        ("start", "search_a"),
        ("start", "search_b"),
        ("search_a", "merge"),
        ("search_b", "merge"),
        ("merge", "end"),
    ]
    return {
        "schema_version": "2.0",
        "scenario": "RESEARCH_PIPELINE",
        "roles": [],
        "nodes": [
            {
                "node_key": key,
                "name": name,
                "type": kind,
                "config": config,
                "role_key": None,
            }
            for key, name, kind, config in zip(keys, names, types, configs)
        ],
        "edges": [{"source": a, "target": b, "route": "ALWAYS"} for a, b in edges],
    }


def demo(key):
    with get_engine().begin() as conn:
        hashed, saved = v2_runs.idempotency(conn, "regression:demo", key, {})
        if saved is not None:
            return saved
        baseline = _demo_definition()
        candidate = deepcopy(baseline)
        candidate["nodes"][1]["config"]["duration_ms"] = 165
        candidate["nodes"][2]["config"]["failure_probability"] = 0.35
        workflow = one(
            conn,
            """INSERT INTO workflows(name,description,draft,revision)
            VALUES('双路资料检索','受控 Agent 检索工作负载',CAST(:draft AS jsonb),3) RETURNING workflow_id""",
            draft=encode(candidate),
        )["workflow_id"]
        ids = []
        for number, definition in enumerate((baseline, candidate), 1):
            definition = WorkflowDefinition.model_validate(definition).root
            ids.append(
                one(
                    conn,
                    """INSERT INTO workflow_versions(workflow_id,version_no,definition,definition_hash)
                VALUES(:id,:number,CAST(:definition AS jsonb),:hash) RETURNING version_id""",
                    id=workflow,
                    number=number,
                    definition=encode(definition),
                    hash=digest(definition),
                )["version_id"]
            )
        # Fixed populations: six first-attempt failures that recover and eighteen clean runs.
        seeds = range(1, 200)
        retries = [
            s
            for s in seeds
            if node_random(s, "search_b", 1).random()
            < 0.35
            <= node_random(s, "search_b", 2).random()
        ][:6]
        clean = [s for s in seeds if node_random(s, "search_b", 1).random() >= 0.35][
            :18
        ]
        result = _create(
            conn, "双路检索 · 版本回归", *ids, sorted(retries + clean), demo=True
        )
        v2_runs.save_key(
            conn, "regression:demo", key, hashed, result["batch_id"], result
        )
        return result


def library():
    with read_snapshot() as conn:
        capture = model_capture.receipt(conn)
        return {
            **({"latest_capture_batch_id": capture["batch_id"]} if capture else {}),
            "batches": rows(
                conn,
                f"""SELECT {BATCH_FIELDS},
                  NOT EXISTS(SELECT 1 FROM regression_pairs p
                    JOIN runs a ON a.run_id=p.baseline_run_id
                    JOIN runs c ON c.run_id=p.candidate_run_id
                    WHERE p.batch_id=b.batch_id AND (a.status='RUNNING' OR c.status='RUNNING')) AS is_complete
                  {BATCH_SOURCE}
                  ORDER BY is_complete DESC,b.created_at DESC,b.batch_id DESC LIMIT 30""",
            ),
            "versions": rows(
                conn,
                """SELECT v.version_id,v.workflow_id,v.version_no,w.name
                    FROM workflow_versions v JOIN workflows w USING (workflow_id)
                    WHERE w.archived_at IS NULL ORDER BY w.name,w.workflow_id,v.version_no DESC""",
            ),
        }


def _aligned(conn, batch):
    versions = _versions(
        conn, batch["baseline_version_id"], batch["candidate_version_id"]
    )
    return align(*(v["definition"] for v in versions))


def inspect(batch_id):
    with read_snapshot() as conn:
        batch = one(conn, BATCHES + " WHERE b.batch_id=:batch", batch=batch_id)
        capture = model_capture.receipt(conn, batch_id=batch_id)
        if capture:
            batch["capture"] = capture
        aligned, excluded = _aligned(conn, batch)
        pairs = rows(conn, PAIRS, batch=batch_id)
        metrics = one(
            conn,
            """WITH pairs AS ("""
            + PAIRS
            + """)
        SELECT count(*) FILTER (WHERE baseline_status<>'RUNNING' AND candidate_status<>'RUNNING') AS complete,
               count(*) FILTER (WHERE baseline_status='SUCCESS') AS baseline_success,
               count(*) FILTER (WHERE candidate_status='SUCCESS') AS candidate_success,
               count(*) FILTER (WHERE baseline_status='SUCCESS' AND candidate_status='SUCCESS') AS successful_pairs,
               percentile_cont(.95) WITHIN GROUP (ORDER BY baseline_ms) FILTER (WHERE baseline_status='SUCCESS' AND candidate_status='SUCCESS') AS baseline_p95_ms,
               percentile_cont(.95) WITHIN GROUP (ORDER BY candidate_ms) FILTER (WHERE baseline_status='SUCCESS' AND candidate_status='SUCCESS') AS candidate_p95_ms,
               percentile_cont(.95) WITHIN GROUP (ORDER BY baseline_queue_ms) FILTER (WHERE baseline_status='SUCCESS' AND candidate_status='SUCCESS') AS baseline_queue_p95_ms,
               percentile_cont(.95) WITHIN GROUP (ORDER BY candidate_queue_ms) FILTER (WHERE baseline_status='SUCCESS' AND candidate_status='SUCCESS') AS candidate_queue_p95_ms
        FROM pairs""",
            batch=batch_id,
        )
        complete = metrics["complete"] == len(pairs)
        enough = metrics["successful_pairs"] >= 20
        flag = None
        if complete and enough:
            previous = metrics["baseline_p95_ms"]
            flag = metrics["candidate_p95_ms"] - previous >= max(30, previous * 0.15)
        nodes = (
            rows(conn, diagnosis_sql(), batch=batch_id, nodes=aligned)
            if complete
            else []
        )
        nodes.sort(
            key=lambda n: (
                -n["observed_wait_pairs"],
                -(n["candidate_p95_ms"] - n["baseline_p95_ms"]),
                n["node_key"],
            )
        )
        return {
            "batch": batch,
            "pairs": pairs,
            "metrics": metrics,
            "regressed": flag,
            "nodes": nodes,
            "unaligned_nodes": excluded,
            "aligned_nodes": aligned,
        }


def evidence(batch_id, node):
    with read_snapshot() as conn:
        batch = one(conn, BATCHES + " WHERE b.batch_id=:batch", batch=batch_id)
        aligned, _ = _aligned(conn, batch)
        if node not in aligned:
            raise AppError(422, "VALIDATION_ERROR", "该节点无法跨版本对齐。")
        return rows(conn, diagnosis_sql(evidence=True), batch=batch_id, node=node)


def rebuild(run_id):
    with get_engine().begin() as conn:
        run = v2_runs.lock_execution(conn, run_id)
        found = one(
            conn,
            """SELECT EXISTS(SELECT 1 FROM regression_pairs WHERE baseline_run_id=:id
            OR candidate_run_id=:id) AS paired""",
            id=run_id,
        )
        if not found["paired"] or run["execution_state"] != "FINISHED":
            raise AppError(409, "CONFLICT", "仅可重建已结束的对照运行。")
        seq = run["last_seq"]
        events = journal(conn, run_id)
        replay = v2_engine.reduce_journal(jsonable_encoder(events))
        if replay["closed_result"] is None or events[-1]["seq"] != seq:
            raise AppError(409, "CONFLICT", "该运行缺少可完整重放的终态。")
        expected = regression_facts.from_journal(
            conn, run_id, seq, replay["closed_result"]
        )
        existing = rows(
            conn,
            f"SELECT {regression_facts.FACT_COLUMNS} FROM regression_node_facts WHERE run_id=:id ORDER BY node_key",
            id=run_id,
        )
        if expected != existing:
            conn.execute(
                text("DELETE FROM regression_node_facts WHERE run_id=:id"),
                {"id": run_id},
            )
            if expected:
                columns = regression_facts.FACT_COLUMNS
                values = ",".join(":" + c for c in columns.split(","))
                conn.execute(
                    text(
                        f"INSERT INTO regression_node_facts({columns}) VALUES({values})"
                    ),
                    expected,
                )
        audit(
            conn,
            "regression.rebuilt",
            "run",
            run_id,
            {"journal_seq": seq, "matched": expected == existing},
        )
        return {
            "run_id": run_id,
            "journal_seq": seq,
            "node_count": len(expected),
            "matched": expected == existing,
        }
