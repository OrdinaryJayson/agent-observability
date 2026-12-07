"""Compare PostgreSQL plans for the same paired node metrics in a regression lab."""

import argparse
import json
import os
from pathlib import Path
from random import Random
from time import perf_counter
from uuid import UUID

from sqlalchemy import create_engine, make_url, text

# Reuse the existing regression benchmark's schema, deterministic spans and rollup.
from benchmark import FACT_COLUMNS, MATERIALIZED_FACTS_SQL, SCHEMA, SEED, rollup

from app.lab.measure import result_hash
from app.lab.statistics import quantile
from app.services.regression import (
    FACT_NODE_SOURCE,
    NODE_QUERY,
    PAIR_SCOPE,
    diagnosis_sql,
)


LARGE_BATCH = UUID("a83204c1-bbde-419f-a6bf-862f64b2ca38")
SMALL_BATCH = UUID("aeddc48b-ea63-42ee-b99e-8242b6a48829")
SMALL_PAIRS = 24
NODES = ["search_a", "search_b", "merge"]
WARMUPS = 3
QUERIES = {
    "materialized": MATERIALIZED_FACTS_SQL,
    "inline_only": f"WITH {PAIR_SCOPE}, "
    + FACT_NODE_SOURCE.replace(
        "node_source AS (", "node_source AS NOT MATERIALIZED (", 1
    )
    + NODE_QUERY,
    "direct": diagnosis_sql(),
}


def load_fixture(conn, large_pairs):
    driver = conn.connection.driver_connection
    driver.execute(SCHEMA, prepare=False)
    seed = SEED.replace("%(pairs)s", str(large_pairs + SMALL_PAIRS)).replace("%%", "%")
    driver.execute(seed, prepare=False)
    conn.execute(
        text(
            "UPDATE regression_pairs SET batch_id=:small WHERE input_key::int > :large"
        ),
        {"small": SMALL_BATCH, "large": large_pairs},
    )
    driver.execute(
        "ANALYZE run_summaries; ANALYZE spans; ANALYZE span_links;", prepare=False
    )
    conn.execute(
        text(f"""WITH fact_runs AS (SELECT run_id,journal_seq FROM run_summaries), {rollup()}
        INSERT INTO regression_node_facts ({FACT_COLUMNS})
        SELECT {FACT_COLUMNS} FROM node_source""")
    )
    driver.execute(
        "ANALYZE regression_pairs; ANALYZE regression_node_facts;", prepare=False
    )


def verify_filters(conn):
    with conn.begin_nested() as savepoint:
        runs = conn.execute(
            text("""SELECT baseline_run_id, candidate_run_id FROM regression_pairs
            WHERE batch_id=:batch ORDER BY input_key LIMIT 4"""),
            {"batch": SMALL_BATCH},
        ).all()
        conn.execute(
            text("UPDATE run_summaries SET final_status='ERROR' WHERE run_id=:id"),
            {"id": runs[0].candidate_run_id},
        )
        conn.execute(
            text(
                "UPDATE run_summaries SET journal_seq=journal_seq+1 WHERE run_id IN (:b,:c)"
            ),
            {"b": runs[1].baseline_run_id, "c": runs[2].candidate_run_id},
        )
        conn.execute(
            text(
                "DELETE FROM regression_node_facts WHERE run_id=:id AND node_key='search_a'"
            ),
            {"id": runs[3].candidate_run_id},
        )
        params = {"batch": SMALL_BATCH, "nodes": [*NODES, "absent"]}
        reference = conn.execute(text(QUERIES["materialized"]), params).all()
        counts = {row.node_key: row.samples for row in reference}
        expected = dict.fromkeys(NODES, SMALL_PAIRS - 3)
        expected["search_a"] -= 1
        if counts != expected:
            raise RuntimeError(f"Unexpected scope in edge-case fixture: {counts}")
        for name, sql in QUERIES.items():
            if conn.execute(text(sql), params).all() != reference:
                raise RuntimeError(f"{name} produced different rows on mixed facts")
            if conn.execute(text(sql), {**params, "nodes": []}).all():
                raise RuntimeError(f"{name} returned rows with no aligned nodes")
        savepoint.rollback()
    return {"matched": True, "sample_counts": counts, "empty_node_filter": True}


def measure(conn, batch, pairs, work_mem, repetitions):
    conn.execute(
        text("SELECT set_config('work_mem', :value, true)"), {"value": work_mem}
    )
    params = {"batch": batch, "nodes": NODES}
    reference = conn.execute(text(QUERIES["materialized"]), params).all()
    if {row.node_key: row.samples for row in reference} != dict.fromkeys(NODES, pairs):
        raise RuntimeError(f"Unexpected scope for {pairs} pairs")
    rng = Random(42)
    samples = []
    for repetition in range(WARMUPS + repetitions):
        variants = list(QUERIES)
        rng.shuffle(variants)
        entries = []
        for name in variants:
            started = perf_counter()
            observed = conn.execute(text(QUERIES[name]), params).all()
            elapsed = (perf_counter() - started) * 1000
            if observed != reference:
                raise RuntimeError(f"{name} returned different rows for {pairs} pairs")
            entries.append({"variant": name, "client_ms": elapsed})
        samples.append({"warmup": repetition < WARMUPS, "queries": entries})

    variants = {}
    for name, sql in QUERIES.items():
        measured = [
            entry["client_ms"]
            for sample in samples
            if not sample["warmup"]
            for entry in sample["queries"]
            if entry["variant"] == name
        ]
        plan = conn.scalar(
            text(
                "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, TIMING OFF, FORMAT JSON) " + sql
            ),
            params,
        )[0]
        variants[name] = {
            "p50_ms": quantile(measured, 0.5),
            "p95_ms": quantile(measured, 0.95),
            "temp_read_blocks": plan["Plan"].get("Temp Read Blocks", 0),
            "temp_written_blocks": plan["Plan"].get("Temp Written Blocks", 0),
            "plan": plan,
        }
    return {
        "pairs": pairs,
        "work_mem": work_mem,
        "result_hash": result_hash([dict(row._mapping) for row in reference]),
        "rows": [dict(row._mapping) for row in reference],
        "variants": variants,
        "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=10000)
    parser.add_argument("--repetitions", type=int, default=15)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not (100 <= args.pairs <= 20000) or args.repetitions < 3:
        parser.error("Use 100 to 20000 pairs and at least 3 repetitions")
    connection = os.environ.get("REGRESSION_LAB_DATABASE_URL")
    if not connection:
        parser.error("Set REGRESSION_LAB_DATABASE_URL")
    url = make_url(connection)
    if url.get_backend_name() != "postgresql" or not (url.database or "").endswith(
        "_regression_lab"
    ):
        parser.error("Use a dedicated PostgreSQL database ending in _regression_lab")
    engine = create_engine(url, connect_args={"connect_timeout": 5})
    with engine.connect() as conn:
        conn.execute(text("SET LOCAL statement_timeout='120s'"))
        conn.execute(text("SET LOCAL jit=off"))
        conn.execute(text("SET LOCAL plan_cache_mode=force_custom_plan"))
        conn.execute(text("SET LOCAL work_mem='4MB'"))
        print(
            f"Loading {args.pairs + SMALL_PAIRS} paired runs into temporary tables",
            flush=True,
        )
        load_fixture(conn, args.pairs)
        settings = conn.execute(
            text("""SELECT name, setting, unit FROM pg_settings WHERE name IN
            ('block_size','shared_buffers','temp_buffers','hash_mem_multiplier','jit','plan_cache_mode')
            ORDER BY name""")
        ).all()
        result = {
            "engine": conn.scalar(text("SELECT version()")),
            "settings": {
                row.name: {"setting": row.setting, "unit": row.unit} for row in settings
            },
            "fixture": {
                "pairs": args.pairs + SMALL_PAIRS,
                "spans": conn.scalar(text("SELECT count(*) FROM spans")),
                "fact_rows": conn.scalar(
                    text("SELECT count(*) FROM regression_node_facts")
                ),
            },
            "warmups": WARMUPS,
            "repetitions": args.repetitions,
            "protocol": "Warm synthetic temporary tables. Client execution and row fetch timed separately from EXPLAIN. Every variant must return identical ordered rows.",
            "queries": QUERIES,
            "scenarios": [],
        }
        for batch, pairs, work_mem in (
            (SMALL_BATCH, SMALL_PAIRS, "4MB"),
            (LARGE_BATCH, args.pairs, "4MB"),
            (LARGE_BATCH, args.pairs, "16MB"),
        ):
            scenario = measure(conn, batch, pairs, work_mem, args.repetitions)
            result["scenarios"].append(scenario)
            print(
                f"{pairs} pairs, work_mem={work_mem}: "
                + ", ".join(
                    f"{name}={v['p50_ms']:.2f} ms"
                    for name, v in scenario["variants"].items()
                ),
                flush=True,
            )
        result["edge_cases"] = verify_filters(conn)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
