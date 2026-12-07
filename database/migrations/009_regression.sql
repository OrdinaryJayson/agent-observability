CREATE TABLE regression_batches (
    batch_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    baseline_version_id uuid NOT NULL REFERENCES workflow_versions,
    candidate_version_id uuid NOT NULL REFERENCES workflow_versions,
    is_demo boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (baseline_version_id <> candidate_version_id)
);
CREATE TABLE regression_pairs (
    batch_id uuid NOT NULL REFERENCES regression_batches,
    input_key text NOT NULL CHECK (char_length(input_key) BETWEEN 1 AND 80),
    seed integer NOT NULL,
    baseline_run_id uuid NOT NULL UNIQUE REFERENCES run_executions,
    candidate_run_id uuid NOT NULL UNIQUE REFERENCES run_executions,
    PRIMARY KEY (batch_id, input_key),
    CHECK (baseline_run_id <> candidate_run_id)
);
CREATE TABLE regression_node_facts (
    run_id uuid NOT NULL REFERENCES run_summaries,
    node_key text NOT NULL,
    journal_seq bigint NOT NULL,
    duration_us bigint NOT NULL CHECK (duration_us >= 0),
    attempts integer NOT NULL CHECK (attempts > 0),
    errors integer NOT NULL CHECK (errors BETWEEN 0 AND attempts),
    backoff_ms integer NOT NULL CHECK (backoff_ms >= 0),
    sample_span_id varchar(16) NOT NULL,
    join_target text,
    join_margin_us bigint CHECK (join_margin_us > 0),
    PRIMARY KEY (run_id, node_key),
    FOREIGN KEY (run_id, sample_span_id) REFERENCES spans(run_id, span_id),
    FOREIGN KEY (run_id, journal_seq) REFERENCES run_journal(run_id, seq),
    CHECK ((join_target IS NULL) = (join_margin_us IS NULL))
);

CREATE TRIGGER regression_batches_immutable BEFORE UPDATE OR DELETE ON regression_batches
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
CREATE TRIGGER regression_pairs_immutable BEFORE UPDATE OR DELETE ON regression_pairs
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
