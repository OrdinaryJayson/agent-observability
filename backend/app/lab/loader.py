"""Load frozen BENCH bundles into an isolated schema; verify from PostgreSQL."""

from itertools import islice
from uuid import UUID

from psycopg import Error as PsycopgError
from psycopg.types.json import Jsonb
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.contracts.lab_dataset import (
    GENERATOR_VERSION,
    SIZES,
    dataset_digest,
    stable_id,
    update_digest,
)
from app.core.database import get_engine
from app.core.errors import AppError
from app.lab.database import LAB_LOCK, configure, create_layout, engine, schema_name
from app.repositories.v2 import audit, one

COLUMNS = {
    "agents": "agent_id name role provider model_name status created_at".split(),
    "tasks": "task_id title description scenario_type created_at".split(),
    "runs": "run_id task_id trace_id source_type status started_at ended_at error_summary created_at".split(),
    "spans": "run_id span_id parent_span_id agent_id operation_type span_name status start_time end_time provider model_name tool_name input_tokens output_tokens error_type error_message attributes".split(),
    "span_events": "run_id event_id span_id event_name severity message occurred_at attributes".split(),
    "span_links": "run_id source_span_id target_span_id link_type".split(),
}
RUN_SCOPED = {"spans", "span_events", "span_links"}
LINKS = """CREATE TABLE span_links (
    run_id uuid NOT NULL REFERENCES runs,
    source_span_id varchar(16) NOT NULL,
    target_span_id varchar(16) NOT NULL,
    link_type varchar(16) NOT NULL CHECK (link_type IN ('DEPENDS_ON','RETRY_OF','HANDOFF')),
    PRIMARY KEY (run_id, source_span_id, target_span_id, link_type),
    FOREIGN KEY (run_id, source_span_id) REFERENCES spans(run_id, span_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (run_id, target_span_id) REFERENCES spans(run_id, span_id) DEFERRABLE INITIALLY DEFERRED,
    CHECK (source_span_id <> target_span_id)
)"""


def invalid(message):
    return AppError(422, "VALIDATION_ERROR", message)


def profile(manifest):
    config = manifest["config"]
    if (
        manifest["purpose"] != "BENCHMARK"
        or manifest["generator_version"] != GENERATOR_VERSION
        or set(config)
        != {"profile", "distribution", "failure_rate", "selectivity", "payload_bytes"}
        or config["profile"] not in tuple(SIZES)
        or config["distribution"] not in ("uniform", "hotspot")
        or config["failure_rate"] not in (0.01, 0.1, 0.5)
        or config["selectivity"] not in (0.001, 0.01, 0.1, 0.5)
        or config["payload_bytes"] not in (128, 1024, 4096)
    ):
        raise invalid(
            "Only the registered standard BENCH_100K/BENCH_1M generator is supported"
        )
    return SIZES[config["profile"]]


def prepare(conn, dataset_id):
    configure(conn, dataset_id)
    if not conn.scalar(
        text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LAB_LOCK}
    ):
        raise AppError(
            409, "CONFLICT", "Experiment database is busy; retry the dataset operation"
        )


def loaded(conn, dataset_id):
    return bool(
        conn.scalar(
            text("SELECT to_regclass(:table) IS NOT NULL"),
            {"table": f"{schema_name(dataset_id)}.span_links"},
        )
    )


def expected_counts(size):
    return {
        "agents": 100,
        "tasks": size // 10,
        "runs": size,
        "spans": size * 500,
        "span_events": size * 500,
        "span_links": size * 490,
    }


def check_bundle(bundle, seed, ordinal):
    if set(bundle) != {*COLUMNS, "ordinal"} or bundle["ordinal"] != ordinal:
        raise invalid("Dataset bundle order or keys are invalid")
    if [len(bundle[key]) for key in COLUMNS] != [
        100 if ordinal == 0 else 0,
        int(ordinal % 10 == 0),
        1,
        500,
        500,
        490,
    ]:
        raise invalid("Dataset bundle counts differ from the generator contract")
    run = bundle["runs"][0]
    if (
        run["run_id"] != stable_id(seed, "run", ordinal)
        or run["source_type"] != "SIMULATED"
        or run["status"] not in ("SUCCESS", "FAILED")
    ):
        raise invalid("Invalid benchmark Run identity or status")
    spans = bundle["spans"]
    seen = set()
    for index, span in enumerate(spans, 1):
        parent = span["parent_span_id"]
        if (
            span["span_id"] != f"{index:016x}"
            or (index == 1 and parent is not None)
            or (index > 1 and parent not in seen)
            or (
                span["operation_type"] != "LLM"
                and (
                    span["input_tokens"] is not None
                    or span["output_tokens"] is not None
                )
            )
        ):
            raise invalid("Invalid span order, containment, or Token fields")
        seen.add(span["span_id"])
    if [event["span_id"] for event in bundle["span_events"]] != [
        span["span_id"] for span in spans
    ]:
        raise invalid("Expected one event per Span in the canonical order")
    for link in bundle["span_links"]:
        source, target = link["source_span_id"], link["target_span_id"]
        if (
            source not in seen
            or target not in seen
            or source >= target
            or link["link_type"] != "DEPENDS_ON"
        ):
            raise invalid("Invalid benchmark dependency edge")


def copy_chunk(conn, bundles):
    with conn.connection.driver_connection.cursor() as cursor:
        for table, columns in COLUMNS.items():
            with cursor.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
                for bundle in bundles:
                    for row in bundle[table]:
                        if table in RUN_SCOPED:
                            if "run_id" in row:
                                raise invalid(
                                    "A child record cannot override its enclosing Run"
                                )
                            row = row | {"run_id": bundle["runs"][0]["run_id"]}
                        if row.keys() != set(columns):
                            raise invalid(f"Invalid fields for {table}")
                        copy.write_row(
                            [
                                Jsonb(row[key]) if key == "attributes" else row[key]
                                for key in columns
                            ]
                        )


def verify(conn, manifest):
    """Reconstruct canonical per-Run bundles from a bounded server cursor."""
    size = profile(manifest)
    seed, config = manifest["seed"], manifest["config"]
    counts = dict(
        conn.execute(
            text(
                "SELECT "
                + ", ".join(
                    f"(SELECT count(*) FROM {table}) AS {table}" for table in COLUMNS
                )
                + ", (SELECT count(*) FROM spans WHERE status='ERROR') AS errors"
            )
        )
        .mappings()
        .one()
    )
    if any(counts[name] != total for name, total in expected_counts(size).items()):
        raise invalid("Persisted PostgreSQL counts differ from the BENCH profile")
    agent_keys = {stable_id(seed, "agent", index): index for index in range(100)}
    if (
        set(conn.scalars(text("SELECT agent_id::text FROM agents")))
        != agent_keys.keys()
    ):
        raise invalid("Persisted Agent identities differ from the BENCH profile")
    ids = [stable_id(seed, "run", index) for index in range(size)]
    digest = dataset_digest(seed, config)
    with conn.execute(
        text("""
        SELECT wanted.ord - 1 AS ordinal,
           (SELECT jsonb_agg(to_jsonb(s)-'run_id'-'span_pk' ORDER BY s.span_id) FROM spans s WHERE s.run_id=r.run_id) AS spans,
           (SELECT jsonb_agg(to_jsonb(e)-'run_id' ORDER BY e.span_id,e.event_id) FROM span_events e WHERE e.run_id=r.run_id) AS span_events,
           (SELECT jsonb_agg(to_jsonb(l)-'run_id' ORDER BY l.source_span_id,l.target_span_id,l.link_type) FROM span_links l WHERE l.run_id=r.run_id) AS span_links
        FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS wanted(id,ord)
        JOIN runs r ON r.run_id=wanted.id ORDER BY wanted.ord
    """).execution_options(yield_per=8),
        {"ids": ids},
    ) as result:
        length = 0
        for bundle in result.mappings():
            if (
                bundle["ordinal"] != length
                or len(bundle["spans"] or ()) != 500
                or len(bundle["span_events"] or ()) != 500
                or len(bundle["span_links"] or ()) != 490
            ):
                raise invalid("Persisted Run structure differs from the BENCH profile")
            update_digest(digest, bundle, agent_keys)
            length += 1
        if length != size:
            raise invalid("Persisted Run identities differ from the BENCH profile")
    return {"actual_counts": counts, "content_hash": digest.hexdigest()}


def compare(actual, claimed):
    if any(
        actual[key] != claimed.get(key) for key in ("actual_counts", "content_hash")
    ):
        raise invalid(
            "PostgreSQL dataset counts or canonical content hash do not match"
        )


def mark_failed(conn, dataset_id, reason):
    changed = conn.execute(
        text("""UPDATE dataset_manifests SET state='FAILED',completed_at=now()
            WHERE dataset_id=:id AND state='BUILDING' RETURNING dataset_id"""),
        {"id": dataset_id},
    ).scalar()
    if changed:
        audit(conn, "dataset.load_failed", "dataset", dataset_id, {"reason": reason})
    conn.commit()


def load_dataset(dataset_id, records, expected_manifest):
    dataset_id = UUID(str(dataset_id))
    # Serialize retries for the same manifest. The separate lab transaction owns all COPY/DDL.
    with get_engine().connect() as business:
        manifest = one(
            business,
            "SELECT * FROM dataset_manifests WHERE dataset_id=:id FOR UPDATE",
            id=dataset_id,
        )
        return _load(business, dataset_id, manifest, records, expected_manifest)


def _load(business, dataset_id, manifest, records, expected_manifest):
    size = profile(manifest)
    if manifest["state"] == "FAILED":
        raise AppError(
            409, "CONFLICT", "Dataset loading failed; register a new dataset"
        )
    if any(
        expected_manifest.get(key) != manifest[key]
        for key in ("seed", "config", "generator_version")
    ):
        raise invalid(
            "Loader manifest differs from the registered generator configuration"
        )
    inserted = False
    try:
        with engine().begin() as conn:
            prepare(conn, dataset_id)
            if manifest["state"] == "READY" or loaded(conn, dataset_id):
                if not loaded(conn, dataset_id):
                    raise AppError(
                        409,
                        "CONFLICT",
                        "Registered dataset is missing its experiment schema",
                    )
                actual = verify(conn, manifest)
                compare(actual, expected_manifest)
                return actual
            inserted = True
            create_layout(conn, dataset_id)
            conn.execute(text(LINKS))
            iterator = iter(records)
            for start in range(0, size, 8):
                chunk = list(islice(iterator, min(8, size - start)))
                if len(chunk) != min(8, size - start):
                    raise invalid("Dataset stream ended before the declared BENCH size")
                for index, bundle in enumerate(chunk, start):
                    check_bundle(bundle, manifest["seed"], index)
                copy_chunk(conn, chunk)
            if next(iterator, None) is not None:
                raise invalid("Dataset stream exceeds the declared BENCH size")
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            actual = verify(conn, manifest)
            compare(actual, expected_manifest)
            conn.execute(text("ANALYZE spans"))
            return actual
    except (DBAPIError, PsycopgError) as exc:
        driver_error = exc.orig if isinstance(exc, DBAPIError) else exc
        sqlstate = getattr(driver_error, "sqlstate", None)
        if (
            getattr(exc, "connection_invalidated", False)
            or (sqlstate or "").startswith("08")
            or sqlstate
            in {
                "55P03",
                "57014",
                "40001",
                "40P01",
            }
        ):
            raise AppError(
                409,
                "CONFLICT",
                "Dataset load interrupted or busy; retry with the same registration",
            ) from None
        if inserted:
            mark_failed(business, dataset_id, "PostgreSQL rejected the dataset records")
        raise invalid("PostgreSQL rejected the dataset records") from None
    except (AppError, ValueError, TypeError, KeyError, AttributeError) as exc:
        if inserted:
            mark_failed(
                business,
                dataset_id,
                exc.message
                if isinstance(exc, AppError)
                else "Invalid BENCH record stream",
            )
        if isinstance(exc, AppError):
            raise
        raise invalid("Invalid BENCH record stream") from None
