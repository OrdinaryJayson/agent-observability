import asyncio
from copy import deepcopy
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.contracts.v2 import digest
from app.main import app
from app.services import regression, regression_facts, v2_journal, v2_runs, v2_workflows
from app.services.v2_runs import claim
from app.worker.__main__ import execute


def publish_variant(workflow):
    draft = deepcopy(workflow["draft"])
    changed = next(n for n in draft["nodes"] if n["type"] not in {"START", "END"})
    changed["name"] += " candidate"
    updated = v2_workflows.update(workflow["workflow_id"], {"draft": draft}, 2)
    version = v2_workflows.publish(
        workflow["workflow_id"], updated["revision"], digest(draft)
    )
    return version, changed["node_key"]


def test_custom_pairing_rejects_invalid_versions_and_seeds(prepared, db):
    baseline = prepared["version"]
    candidate, renamed = publish_variant(prepared["workflow"])
    other = v2_workflows.create({"name": "Other", "draft": baseline["definition"]})
    unrelated = v2_workflows.publish(
        other["workflow_id"], 1, baseline["definition_hash"]
    )
    root = "/api/v4/regression/batches"
    body = {
        "title": "Own comparison",
        "baseline_version_id": str(baseline["version_id"]),
        "candidate_version_id": str(candidate["version_id"]),
        "seeds": [9, 41],
    }
    headers = {"Idempotency-Key": "regression-custom-0001"}
    with TestClient(app) as client:
        assert (
            client.post(
                root, json={**body, "seeds": [9, 9]}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                root,
                json={**body, "candidate_version_id": str(unrelated["version_id"])},
                headers=headers,
            ).status_code
            == 422
        )
        started = client.post(root, json=body, headers=headers)
        assert started.status_code == 202, started.text
        assert (
            client.post(
                root, json={**body, "seeds": [9, 42]}, headers=headers
            ).status_code
            == 409
        )
        result = client.get(root + "/" + started.json()["data"]["batch_id"]).json()[
            "data"
        ]
        assert [pair["seed"] for pair in result["pairs"]] == [9, 41]
        assert (
            renamed in result["unaligned_nodes"]
            and renamed not in result["aligned_nodes"]
        )
        assert not result["batch"]["is_demo"]
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM runs")) == 4
        for pair in result["pairs"]:
            assert set(
                conn.execute(
                    text(
                        "SELECT version_id,(config->>'seed')::integer FROM run_executions WHERE run_id IN (:a,:b)"
                    ),
                    {
                        "a": UUID(pair["baseline_run_id"]),
                        "b": UUID(pair["candidate_run_id"]),
                    },
                )
            ) == {
                (baseline["version_id"], pair["seed"]),
                (candidate["version_id"], pair["seed"]),
            }


def test_fact_write_failure_rolls_back_terminal_transaction(
    running, prepared, db, monkeypatch
):
    _, batches, _ = running
    variant, _ = publish_variant(prepared["workflow"])
    active_run = UUID(str(batches[0]["run_id"]))
    baseline = prepared["version"]["version_id"]
    with db.begin() as conn:
        seed = conn.scalar(
            text(
                "SELECT (config->>'seed')::integer FROM run_executions WHERE run_id=:id"
            ),
            {"id": active_run},
        )
        unclaimed = v2_runs.start_in_transaction(
            conn,
            prepared["task"]["task_id"],
            prepared["request"].model_copy(
                update={"version_id": variant["version_id"], "seed": seed}
            ),
            "regression-rollback-peer",
        )["data"]["run_id"]
        batch = conn.scalar(
            text("""INSERT INTO regression_batches(title,baseline_version_id,candidate_version_id)
                     VALUES('rollback',:a,:b) RETURNING batch_id"""),
            {"a": baseline, "b": variant["version_id"]},
        )
        conn.execute(
            text("""INSERT INTO regression_pairs(batch_id,input_key,seed,baseline_run_id,candidate_run_id)
                     VALUES(:batch,'Q01',:seed,:a,:b)"""),
            {"batch": batch, "seed": seed, "a": active_run, "b": unclaimed},
        )
    v2_journal.commit("worker-a", batches[0])
    persist = regression_facts.persist

    def fail_after_insert(conn, run_id, seq):
        persist(conn, run_id, seq)
        assert conn.scalar(text("SELECT count(*) FROM regression_node_facts")) > 0
        raise RuntimeError("simulated failure after fact insert")

    with monkeypatch.context() as fault:
        fault.setattr(regression_facts, "persist", fail_after_insert)
        with pytest.raises(RuntimeError, match="simulated failure after fact insert"):
            v2_journal.commit("worker-a", batches[1])
    with db.connect() as conn:
        for table in (
            "spans",
            "span_events",
            "span_links",
            "run_summaries",
            "regression_node_facts",
        ):
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        assert conn.execute(
            text(
                "SELECT last_seq,status FROM run_executions JOIN runs USING(run_id) WHERE run_id=:id"
            ),
            {"id": active_run},
        ).one() == (8, "RUNNING")
        assert (
            conn.scalar(
                text("SELECT max(seq) FROM run_journal WHERE run_id=:id"),
                {"id": active_run},
            )
            == 8
        )
    receipt = v2_journal.commit("worker-a", batches[1])
    assert receipt["terminal_committed"] and receipt["last_seq"] == 25
    with db.connect() as conn:
        count = conn.scalar(text("SELECT count(*) FROM regression_node_facts"))
    assert count > 0
    assert v2_journal.commit("worker-a", batches[1]) == {**receipt, "duplicate": True}
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM regression_node_facts")) == count


def test_regression_from_queue_to_journal_and_sql(db):
    root = "/api/v4/regression"
    key = {"Idempotency-Key": "regression-demo-0001"}
    with TestClient(app) as client:
        started = client.post(root + "/demo", headers=key)
        assert started.status_code == 202, started.text
        assert client.post(root + "/demo", headers=key).json() == started.json()
        batch_id = started.json()["data"]["batch_id"]
        batch_url = root + "/batches/" + batch_id
        before = client.get(batch_url).json()["data"]
        assert len(before["pairs"]) == 24
        assert before["metrics"]["complete"] == 0 and before["regressed"] is None

        async def drain():
            while owned := await asyncio.to_thread(claim, "regression-test"):
                await execute(owned, "regression-test")

        asyncio.run(drain())
        result = client.get(batch_url).json()["data"]
        assert result["metrics"]["successful_pairs"] == 24, result["pairs"]
        assert result["regressed"] is True
        by_node = {n["node_key"]: n for n in result["nodes"]}
        assert by_node["search_b"]["candidate_retries"] == 6
        assert by_node["search_b"]["observed_wait_pairs"] >= 6
        assert (
            by_node["search_a"]["candidate_p95_ms"]
            > by_node["search_a"]["baseline_p95_ms"]
        )
        assert by_node["search_a"]["observed_wait_pairs"] == 0
        evidence = client.get(
            batch_url + "/evidence", params={"node": "search_b"}
        ).json()["data"]
        sample = evidence[0]
        assert sample["attempts"] == 2 and sample["join_target"] == "merge"
        run_id = sample["candidate_run_id"]
        with db.connect() as conn:
            assert conn.execute(
                text(
                    "SELECT event_name,span_id FROM span_events WHERE event_id=:id AND run_id=:run"
                ),
                {"id": UUID(sample["candidate_event_id"]), "run": UUID(run_id)},
            ).one() == ("node.failed", sample["candidate_span_id"])
        assert client.get(f"/api/v2/runs/{run_id}/journal").status_code == 200
        rebuilt = client.post(f"{root}/runs/{run_id}/rebuild")
        assert rebuilt.status_code == 200, rebuilt.text
        assert rebuilt.json()["data"]["matched"]
        with db.begin() as conn:
            params = {"batch": UUID(batch_id), "nodes": result["aligned_nodes"]}
            assert (
                conn.execute(text(regression.diagnosis_sql(raw=True)), params).all()
                == conn.execute(text(regression.diagnosis_sql()), params).all()
            )
            conn.execute(
                text("DELETE FROM regression_node_facts WHERE run_id=:id"),
                {"id": UUID(run_id)},
            )
        repaired = client.post(f"{root}/runs/{run_id}/rebuild").json()["data"]
        assert repaired["matched"] is False and repaired["node_count"] == 5
        assert client.get(batch_url).json()["data"]["nodes"] == result["nodes"]
