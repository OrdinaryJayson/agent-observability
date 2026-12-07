"""Measure the production diagnosis SQL on isolated PostgreSQL trace fixtures."""

import argparse
import json
import os
import random
import sys
from pathlib import Path
from time import perf_counter
from uuid import UUID

from sqlalchemy import create_engine, make_url, text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.lab.measure import query  # noqa: E402
from app.lab.statistics import quantile  # noqa: E402
from app.services.regression import (  # noqa: E402
    FACT_NODE_SOURCE,
    NODE_QUERY,
    PAIR_SCOPE,
    diagnosis_sql,
)
from app.services.regression_facts import FACT_COLUMNS, persist, rollup  # noqa: E402


# Keep the historical raw-vs-facts experiment reproducible as the live query evolves.
MATERIALIZED_FACTS_SQL = f"WITH {PAIR_SCOPE}, {FACT_NODE_SOURCE} {NODE_QUERY}"
QUERIES = {"raw": diagnosis_sql(raw=True), "facts": MATERIALIZED_FACTS_SQL}

SCHEMA = """
CREATE TEMP TABLE run_summaries(run_id uuid PRIMARY KEY,final_status varchar(12),journal_seq bigint);
CREATE TEMP TABLE regression_pairs(batch_id uuid,input_key text,baseline_run_id uuid UNIQUE NOT NULL,
    candidate_run_id uuid UNIQUE NOT NULL,PRIMARY KEY(batch_id,input_key));
CREATE TEMP TABLE run_journal(run_id uuid,seq bigint,PRIMARY KEY(run_id,seq));
CREATE TEMP TABLE spans(run_id uuid,span_id varchar(16),start_time timestamptz,end_time timestamptz,
    status varchar(12),attributes jsonb,PRIMARY KEY(run_id,span_id));
CREATE INDEX fixture_span_run_start ON spans(run_id,start_time);
CREATE TEMP TABLE span_links(run_id uuid,source_span_id varchar(16),target_span_id varchar(16),link_type varchar(16),
    PRIMARY KEY(run_id,source_span_id,target_span_id,link_type));
CREATE TEMP TABLE regression_node_facts(run_id uuid REFERENCES run_summaries,node_key text,journal_seq bigint NOT NULL,
    duration_us bigint NOT NULL CHECK (duration_us>=0),attempts integer NOT NULL CHECK (attempts>0),
    errors integer NOT NULL CHECK (errors BETWEEN 0 AND attempts),backoff_ms integer NOT NULL CHECK (backoff_ms>=0),
    sample_span_id varchar(16) NOT NULL,join_target text,join_margin_us bigint CHECK(join_margin_us>0),
    PRIMARY KEY(run_id,node_key),CHECK ((join_target IS NULL)=(join_margin_us IS NULL)),
    FOREIGN KEY(run_id,sample_span_id) REFERENCES spans, FOREIGN KEY(run_id,journal_seq) REFERENCES run_journal);
"""
SEED = """
INSERT INTO regression_pairs
SELECT 'a83204c1-bbde-419f-a6bf-862f64b2ca38',n::text,md5('baseline' || n)::uuid,md5('candidate' || n)::uuid
FROM generate_series(1,%(pairs)s) n;
CREATE TEMP TABLE fixture_runs AS
SELECT baseline_run_id AS run_id,false AS candidate,input_key::integer AS seed FROM regression_pairs
UNION ALL SELECT candidate_run_id,true,input_key::integer FROM regression_pairs;
INSERT INTO run_summaries SELECT run_id,'SUCCESS',20 FROM fixture_runs;
INSERT INTO run_journal SELECT run_id,20 FROM fixture_runs;
INSERT INTO spans
SELECT run_id,lpad(a.id::text,16,'0'),t+a.started*interval '1ms',t+a.finished*interval '1ms',a.status,
       jsonb_build_object('node_key',a.node,'attempt_no',a.attempt,'retry_delay_ms',a.backoff,
                          'fixture_attributes',repeat('x',96))
FROM fixture_runs f CROSS JOIN LATERAL (
    SELECT '2026-01-01T00:00Z'::timestamptz + f.seed*interval '1 second' AS t,
           f.candidate AND f.seed %% 4=0 AS retry, 260+f.seed %% 51 AS remote_ms,
           100+f.seed %% 65+CASE WHEN f.candidate THEN 50 ELSE 0 END AS local_ms
) v CROSS JOIN LATERAL (VALUES
    (1,'start',1,0,0,'SUCCESS',0),
    (2,'search_a',1,0,local_ms,'SUCCESS',0),
    (3,'search_b',1,0,remote_ms,CASE WHEN retry THEN 'ERROR' ELSE 'SUCCESS' END,0),
    (4,'search_b',2,remote_ms+100,2*remote_ms+100,'SUCCESS',100),
    (5,'merge',1,CASE WHEN retry THEN 2*remote_ms+100 ELSE remote_ms END,
                 CASE WHEN retry THEN 2*remote_ms+101 ELSE remote_ms+1 END,'SUCCESS',0),
    (6,'end',1,CASE WHEN retry THEN 2*remote_ms+101 ELSE remote_ms+1 END,
               CASE WHEN retry THEN 2*remote_ms+101 ELSE remote_ms+1 END,'SUCCESS',0)
) AS a(id,node,attempt,started,finished,status,backoff) WHERE id<>4 OR retry;
INSERT INTO span_links
SELECT run_id,lpad(a.source_id::text,16,'0'),lpad(a.target_id::text,16,'0'),a.kind FROM fixture_runs f
CROSS JOIN LATERAL (VALUES (1,2,'DEPENDS_ON'),(1,3,'DEPENDS_ON'),(2,5,'DEPENDS_ON'),
    (CASE WHEN f.candidate AND f.seed %% 4=0 THEN 4 ELSE 3 END,5,'DEPENDS_ON'),(5,6,'DEPENDS_ON'))
AS a(source_id,target_id,kind);
"""


def measure_size(db, pairs, warmups, repetitions):
    params = {
        "batch": UUID("a83204c1-bbde-419f-a6bf-862f64b2ca38"),
        "nodes": ["search_a", "search_b", "merge"],
    }
    rng = random.Random(42)
    with db.connect() as conn:
        conn.execute(text("SET LOCAL statement_timeout='120s'"))
        driver = conn.connection.driver_connection
        driver.execute(SCHEMA, prepare=False)
        # Pass the integer as a literal into the fixed, multi-statement seed script.
        driver.execute(
            SEED.replace("%(pairs)s", str(pairs)).replace("%%", "%"), prepare=False
        )
        conn.execute(
            text(f"""WITH fact_runs AS (SELECT run_id,journal_seq FROM run_summaries), {rollup()}
            INSERT INTO regression_node_facts({FACT_COLUMNS}) SELECT {FACT_COLUMNS} FROM node_source""")
        )
        driver.execute(
            "ANALYZE regression_pairs; ANALYZE run_summaries; ANALYZE spans; ANALYZE span_links; ANALYZE regression_node_facts",
            prepare=False,
        )
        spans = conn.scalar(text("SELECT count(*) FROM spans"))
        fact_rows = conn.scalar(text("SELECT count(*) FROM regression_node_facts"))
        storage = conn.scalar(
            text("SELECT pg_total_relation_size('pg_temp.regression_node_facts')")
        )
        fixture = conn.execute(
            text(
                "SELECT run_id,journal_seq FROM run_summaries ORDER BY run_id LIMIT 32"
            )
        ).all()
        samples = []
        for repetition in range(warmups + repetitions):
            variants = ["raw", "facts"]
            rng.shuffle(variants)
            pair_samples = []
            for name in variants:
                metrics, plan, correctness = query(conn, QUERIES[name], params)
                pair_samples.append(
                    {
                        "variant": name,
                        "metrics": metrics,
                        "plan": plan,
                        "correctness": correctness,
                    }
                )
            if len({s["correctness"]["result_hash"] for s in pair_samples}) != 1 or any(
                s["metrics"]["returned_rows"] != 3 for s in pair_samples
            ):
                raise RuntimeError(f"Query result mismatch at {pairs} pairs")
            with conn.begin_nested() as savepoint:
                run, seq = fixture[repetition % len(fixture)]
                conn.execute(
                    text("DELETE FROM regression_node_facts WHERE run_id=:id"),
                    {"id": run},
                )
                started = perf_counter()
                persist(conn, run, seq)
                write_ms = (perf_counter() - started) * 1000
                savepoint.rollback()
            samples.append(
                {
                    "repetition": repetition,
                    "warmup": repetition < warmups,
                    "queries": pair_samples,
                    "write_extra_ms": write_ms,
                }
            )
        measured = [s for s in samples if not s["warmup"]]
        stats = {
            name: [
                q["metrics"]["client_ms"]
                for s in measured
                for q in s["queries"]
                if q["variant"] == name
            ]
            for name in ("raw", "facts")
        }
        return {
            "pairs": pairs,
            "spans": spans,
            "fact_rows": fact_rows,
            "bytes": storage,
            "verified": True,
            **{
                f"{name}_p{p}_ms": quantile(values, p / 100)
                for name, values in stats.items()
                for p in (50, 95)
            },
            "write_p50_ms": quantile([s["write_extra_ms"] for s in measured], 0.5),
            "samples": samples,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, nargs="+", default=[100, 2000, 10000])
    parser.add_argument("--repetitions", type=int, default=15)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if any(n < 10 or n > 100000 for n in args.pairs) or args.repetitions < 3:
        parser.error("Use 10–100000 pairs and at least 3 repetitions")
    url = make_url(os.environ["REGRESSION_LAB_DATABASE_URL"])
    if (
        not (url.database or "").endswith("_regression_lab")
        or url.get_backend_name() != "postgresql"
    ):
        parser.error("Use a dedicated PostgreSQL database ending in _regression_lab")
    engine = create_engine(url)
    with engine.connect() as conn:
        version = conn.scalar(text("SHOW server_version"))
        settings = {
            key: conn.scalar(text(f"SHOW {key}"))
            for key in ("work_mem", "shared_buffers", "temp_buffers", "jit")
        }
    data = {
        "engine": "PostgreSQL " + version,
        "settings": settings,
        "warmups": 3,
        "repetitions": args.repetitions,
        "sizes": [],
        "protocol": "Warm synthetic temporary tables; actual diagnosis SQL; client includes hashing. Incremental write excludes commit and WAL, includes rollup, indexes, and FKs.",
        "queries": QUERIES,
    }
    for size in args.pairs:
        result = measure_size(engine, size, data["warmups"], args.repetitions)
        data["sizes"].append(result)
        print(
            f"{size:>6} pairs: {result['raw_p50_ms']:.2f} -> {result['facts_p50_ms']:.2f} ms; matched",
            flush=True,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
