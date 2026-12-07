import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.contracts.v2 import digest
from app.execution_v2.templates import workflow_templates
from app.main import app
from app.services.v2_runs import claim
from app.worker.__main__ import execute


def test_real_worker_publishes_replayable_terminal_runs(db):
    with TestClient(app) as client:

        def request(method, path, **kwargs):
            response = client.request(method, path, **kwargs)
            assert response.is_success, response.text
            return response.json()["data"]

        agent = request(
            "POST", "/api/v1/agents", json={"name": "Demo", "role": "research"}
        )
        task = request("POST", "/api/v1/tasks", json={"title": "Integrated run"})
        definition = workflow_templates()["research"]
        flow = request(
            "POST", "/api/v2/workflows", json={"name": "Research", "draft": definition}
        )
        version = request(
            "POST",
            f"/api/v2/workflows/{flow['workflow_id']}/versions",
            headers={"If-Match": '"1"'},
            json={"expected_definition_hash": digest(definition)},
        )
        run_ids = []
        for seed in (37, 38):
            started = request(
                "POST",
                f"/api/v2/tasks/{task['task_id']}/runs",
                headers={"Idempotency-Key": str(uuid4())},
                json={
                    "version_id": version["version_id"],
                    "agent_bindings": {
                        r["role_key"]: agent["agent_id"] for r in definition["roles"]
                    },
                    "seed": seed,
                    "mode": "REALTIME",
                    "max_parallelism": 4,
                    "priority": 0,
                },
            )
            run_id = started["run_id"]
            run_ids.append(run_id)
            owned = claim("integration-test")
            assert str(owned["run_id"]) == run_id
            asyncio.run(execute(owned, "integration-test"))
            path = f"/api/v2/runs/{run_id}"
            run = request("GET", path)
            assert run["status"] == "SUCCESS"
            snapshot = request("GET", path + "/snapshot")
            assert snapshot["projection_complete"] and snapshot["links"]
            assert all(span["state"] != "RUNNING" for span in snapshot["spans"])
            events = request("GET", path + "/journal", params={"limit": 100})
            assert events[-1]["kind"] == "run.finished"
            assert events[-1]["seq"] == run["last_seq"] == snapshot["seq"]
            assert request("GET", path + "/analysis")["journal_seq"] == run["last_seq"]

        comparison = request("POST", "/api/v2/comparisons", json={"run_ids": run_ids})
        assert comparison["run_ids"] == run_ids and comparison["node_rows"]
        end = datetime.now(timezone.utc) + timedelta(minutes=1)
        window = {
            "from": (end - timedelta(days=1)).isoformat(),
            "to": end.isoformat(),
            "mode": "REALTIME",
        }
        series = request("GET", "/api/v2/analytics/series", params=window)
        assert sum(day["success_runs"] for day in series) == 2
        tokens = request(
            "GET", "/api/v2/analytics/series", params={**window, "metric": "TOKENS"}
        )
        assert sum(day["input_tokens"] for day in tokens) > 0
