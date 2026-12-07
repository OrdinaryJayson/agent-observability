CREATE TABLE impact_rule_versions (
    rule_version_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rule_key text NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    title text NOT NULL,
    income_limit integer NOT NULL CHECK (income_limit >= 0),
    award integer NOT NULL CHECK (award > 0),
    UNIQUE (rule_key, revision),
    UNIQUE (rule_key, rule_version_id)
);

CREATE TABLE impact_cases (
    case_id text PRIMARY KEY,
    rule_key text NOT NULL,
    income integer NOT NULL CHECK (income >= 0),
    expected_award integer NOT NULL CHECK (expected_award >= 0),
    UNIQUE (case_id, rule_key)
);

CREATE TABLE impact_batches (
    batch_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    phase text NOT NULL UNIQUE CHECK (phase IN ('BASELINE', 'INCORRECT', 'CORRECTED')),
    source_batch_id uuid REFERENCES impact_batches,
    focus_rule_id uuid NOT NULL REFERENCES impact_rule_versions,
    task_id uuid NOT NULL REFERENCES tasks,
    workflow_version_id uuid NOT NULL REFERENCES workflow_versions,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((phase = 'CORRECTED') = (source_batch_id IS NOT NULL)),
    CHECK (source_batch_id IS DISTINCT FROM batch_id)
);

CREATE TABLE impact_batch_items (
    batch_id uuid NOT NULL REFERENCES impact_batches,
    case_id text NOT NULL,
    run_id uuid NOT NULL UNIQUE REFERENCES run_executions,
    rule_key text NOT NULL,
    planned_rule_version_id uuid NOT NULL,
    PRIMARY KEY (batch_id, case_id),
    UNIQUE (run_id, planned_rule_version_id),
    FOREIGN KEY (case_id, rule_key) REFERENCES impact_cases(case_id, rule_key),
    FOREIGN KEY (rule_key, planned_rule_version_id)
        REFERENCES impact_rule_versions(rule_key, rule_version_id)
);

CREATE TABLE impact_results (
    run_id uuid PRIMARY KEY,
    rule_version_id uuid NOT NULL,
    span_id varchar(16) NOT NULL,
    actual_award integer NOT NULL CHECK (actual_award >= 0),
    FOREIGN KEY (run_id, rule_version_id)
        REFERENCES impact_batch_items(run_id, planned_rule_version_id),
    FOREIGN KEY (run_id, span_id) REFERENCES spans(run_id, span_id)
);

CREATE INDEX impact_results_rule_run ON impact_results(rule_version_id, run_id);

CREATE TRIGGER impact_rules_immutable BEFORE UPDATE OR DELETE ON impact_rule_versions
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
CREATE TRIGGER impact_cases_immutable BEFORE UPDATE OR DELETE ON impact_cases
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
CREATE TRIGGER impact_batches_immutable BEFORE UPDATE OR DELETE ON impact_batches
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
CREATE TRIGGER impact_items_immutable BEFORE UPDATE OR DELETE ON impact_batch_items
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
CREATE TRIGGER impact_results_immutable BEFORE UPDATE OR DELETE ON impact_results
FOR EACH ROW EXECUTE FUNCTION v2_immutable();
