"""One PostgreSQL rollup for terminal writes, journal rebuilds and raw diagnosis."""

from sqlalchemy import text

from app.repositories.v2 import encode, rows


FACT_COLUMNS = "run_id,node_key,journal_seq,duration_us,attempts,errors,backoff_ms,sample_span_id,join_target,join_margin_us"

SPAN_SOURCE = """
    SELECT s.run_id,s.span_id,s.start_time,s.end_time,s.status,s.attributes
    FROM fact_runs f JOIN spans s USING (run_id)
    WHERE s.attributes->>'node_key' IS NOT NULL
"""
LINK_SOURCE = """
    SELECT l.run_id,l.source_span_id,l.target_span_id
    FROM fact_runs f JOIN span_links l USING (run_id) WHERE l.link_type='DEPENDS_ON'
"""

# The latest distinct predecessor at an observed fan-in is evidence of which
# branch the join was waiting for. Equal completion times produce no attribution.
ROLLUP = """
attempts AS MATERIALIZED (
    SELECT a.*,attributes->>'node_key' AS node_key,
           coalesce((attributes->>'retry_delay_ms')::integer,0) AS backoff_ms
    FROM attempt_source a
    WHERE attributes->>'node_key' IS NOT NULL
), ranked_links AS (
    SELECT s.run_id,s.node_key,t.node_key AS target,
           row_number() OVER peers AS position,
           extract(epoch FROM s.end_time-lead(s.end_time) OVER peers)*1000000 AS margin_us
    FROM link_source l
    JOIN attempts s ON (s.run_id,s.span_id)=(l.run_id,l.source_span_id)
    JOIN attempts t ON (t.run_id,t.span_id)=(l.run_id,l.target_span_id)
    WHERE s.status='SUCCESS' AND t.attributes->>'attempt_no'='1'
    WINDOW peers AS (PARTITION BY l.run_id,l.target_span_id ORDER BY s.end_time DESC,s.span_id)
), gates AS (
    SELECT DISTINCT ON (run_id,node_key) run_id,node_key,target,margin_us::bigint AS margin_us
    FROM ranked_links WHERE position=1 AND margin_us>=1
    ORDER BY run_id,node_key,margin_us DESC,target
), counts AS (
    SELECT run_id,node_key,count(*)::integer AS attempts,
           count(*) FILTER (WHERE status='ERROR')::integer AS errors,
           sum(backoff_ms)::integer AS backoff_ms,
           (extract(epoch FROM max(end_time)-min(start_time))*1000000)::bigint AS duration_us,
           (array_agg(span_id ORDER BY (status='ERROR') DESC,start_time,span_id))[1] AS sample_span_id
    FROM attempts GROUP BY run_id,node_key
), node_source AS (
    SELECT c.run_id,c.node_key,f.journal_seq,c.duration_us,c.attempts,c.errors,c.backoff_ms,
           c.sample_span_id,g.target AS join_target,g.margin_us AS join_margin_us
    FROM counts c JOIN fact_runs f USING (run_id) LEFT JOIN gates g USING (run_id,node_key)
)
"""


def rollup(attempts=SPAN_SOURCE, links=LINK_SOURCE):
    return f"attempt_source AS ({attempts}), link_source AS ({links}), {ROLLUP}"


def persist(conn, run_id, seq):
    conn.execute(
        text(f"""WITH fact_runs AS (SELECT CAST(:run AS uuid) AS run_id, CAST(:seq AS bigint) AS journal_seq),
        {rollup()}
        INSERT INTO regression_node_facts({FACT_COLUMNS}) SELECT {FACT_COLUMNS} FROM node_source"""),
        {"run": run_id, "seq": seq},
    )


def from_journal(conn, run_id, seq, projection):
    attempts = """SELECT f.run_id,a.* FROM fact_runs f CROSS JOIN
        jsonb_to_recordset(CAST(:spans AS jsonb)) AS a(span_id text,start_time timestamptz,
        end_time timestamptz,status text,attributes jsonb)"""
    links = """SELECT f.run_id,l.source_span_id,l.target_span_id FROM fact_runs f CROSS JOIN
        jsonb_to_recordset(CAST(:links AS jsonb)) AS l(source_span_id text,target_span_id text,link_type text)
        WHERE l.link_type='DEPENDS_ON'"""
    return rows(
        conn,
        f"""WITH fact_runs AS (SELECT CAST(:run AS uuid) AS run_id, CAST(:seq AS bigint) AS journal_seq),
        {rollup(attempts, links)} SELECT {FACT_COLUMNS} FROM node_source ORDER BY node_key""",
        run=run_id,
        seq=seq,
        spans=encode(projection["spans"]),
        links=encode(projection["links"]),
    )
