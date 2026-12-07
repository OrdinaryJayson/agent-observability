import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.main import app
from app.services.v2_runs import claim
from app.worker.__main__ import execute


EXPECTED = ["S01", "S04", "S07", "S10"]


def drain():
    async def worker(worker_id):
        while owned := await asyncio.to_thread(claim, worker_id):
            await execute(owned, worker_id)

    async def run():
        await asyncio.gather(worker("impact-test-a"), worker("impact-test-b"))

    asyncio.run(run())


def test_real_workbench_tracks_reads_and_reruns_exact_scope(db):
    with db.begin() as conn:
        conn.execute(text("TRUNCATE impact_cases, impact_rule_versions CASCADE"))
    with TestClient(app) as client:
        root = "/api/v3/impact"

        def post(path, **kw):
            response = client.post(root + path, **kw)
            assert response.status_code == 202, response.text
            return response.json()["data"]

        def state():
            return {
                row["phase"]: row for row in client.get(root).json()["data"]["batches"]
            }

        assert state() == {}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda _: post("/setup"), range(2))
        assert first == second
        bad_path = f"/batches/{first['INCORRECT']}"
        assert client.get(root + bad_path + "/affected").json()["data"]["items"] == []
        params = {
            "json": {"case_ids": EXPECTED},
            "headers": {"Idempotency-Key": "first-impact-0001"},
        }
        assert (
            client.post(root + bad_path + "/rerun", **params).json()["error"]["code"]
            == "BATCH_NOT_READY"
        )

        drain()
        results = state()
        base, bad = results["BASELINE"], results["INCORRECT"]
        assert base["counts"] == {
            "total": 12,
            "pending": 0,
            "passed": 12,
            "failed": 0,
            "ungraded": 0,
        }
        assert all(x["run_status"] == "SUCCESS" for x in bad["items"])
        assert [x["case_id"] for x in bad["items"] if not x["passed"]] == EXPECTED
        assert [
            x["case_id"]
            for x in client.get(root + bad_path + "/affected").json()["data"]["items"]
        ] == EXPECTED
        wrong = client.post(
            root + bad_path + "/rerun",
            json={"case_ids": ["S02"]},
            headers={"Idempotency-Key": "wrong-scope-0001"},
        )
        assert (
            wrong.status_code == 409
            and wrong.json()["error"]["code"] == "IMPACT_SCOPE_CHANGED"
        )

        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = pool.map(
                lambda key: post(
                    bad_path + "/rerun",
                    json=params["json"],
                    headers={"Idempotency-Key": key},
                ),
                ["first-impact-0001", "first-impact-0002"],
            )
        assert one == two == post(bad_path + "/rerun", **params)
        conflict = client.post(
            root + bad_path + "/rerun",
            json={"case_ids": ["S04"]},
            headers=params["headers"],
        )
        assert conflict.status_code == 409
        drain()
        updated = state()
        assert updated["INCORRECT"] == bad
        repaired = updated["CORRECTED"]
        assert repaired["counts"] == {
            "total": 4,
            "pending": 0,
            "passed": 4,
            "failed": 0,
            "ungraded": 0,
        }
        originals = {x["case_id"]: x for x in bad["items"]}
        assert [x["case_id"] for x in repaired["items"]] == EXPECTED
        for item in repaired["items"]:
            assert item["retry_of_run_id"] == originals[item["case_id"]]["run_id"]
            assert (
                item["rule_version_id"] != originals[item["case_id"]]["rule_version_id"]
            )
            journal = client.get(f"/api/v2/runs/{item['run_id']}/journal").json()[
                "data"
            ]
            receipts = [
                e["payload"]
                for e in journal
                if e["kind"] == "span.event"
                and e["payload"]["event_name"] == "scholarship.rule_evaluated"
            ]
            assert len(receipts) == 1 and receipts[0]["span_id"] == item["span_id"]
            assert receipts[0]["attributes"]["actual_award"] == item["actual_award"]
        with db.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM impact_results")) == 28
        with pytest.raises(DBAPIError), db.begin() as conn:
            conn.execute(
                text(
                    "UPDATE impact_rule_versions SET income_limit=0 WHERE rule_version_id=:id"
                ),
                {"id": UUID(bad["focus_rule_id"])},
            )
