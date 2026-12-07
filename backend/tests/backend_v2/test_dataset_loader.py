from pathlib import Path

import pytest
from sqlalchemy import make_url, text

from app.core.config import database_url
from app.core.errors import AppError
from app.lab import database as lab, loader

CONFIG = {
    "profile": "BENCH_100K",
    "distribution": "uniform",
    "failure_rate": 0.1,
    "selectivity": 0.01,
    "payload_bytes": 128,
}


@pytest.fixture
def generator(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts" / "v2")
    )
    from _datasets import DatasetChecker, iter_dataset

    lab_name = "agent_observability_v2_lab"
    monkeypatch.setenv("EXPERIMENT_ENABLED", "true")
    monkeypatch.setenv(
        "EXPERIMENT_DATABASE_URL",
        make_url(database_url())
        .set(database=lab_name)
        .render_as_string(hide_password=False),
    )
    return DatasetChecker, iter_dataset


def manifest(client):
    response = client.post(
        "/api/v2/datasets",
        json={
            "name": "Loader test",
            "purpose": "BENCHMARK",
            "seed": 42,
            "config": CONFIG,
            "generator_version": "2.0-engine-1",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_load_finalize_from_persisted_data(client, db, generator):
    checker_class, generate = generator
    item = manifest(client)
    identifier = item["dataset_id"]
    url = f"/api/v2/datasets/{identifier}/finalize"
    checker = checker_class(seed=42, config=CONFIG)
    for bundle in generate(seed=42, **CONFIG):
        checker.consume(bundle)
    expected = {
        key: checker.summary()[key] for key in ("actual_counts", "content_hash")
    }
    assert client.post(url, json=expected).status_code == 409
    try:
        loaded = loader.load_dataset(
            identifier, generate(seed=42, **CONFIG), item | expected
        )
        assert loaded == expected
        assert loader.load_dataset(identifier, (), item | expected) == expected
        assert (
            client.post(url, json=expected | {"content_hash": "0" * 64}).status_code
            == 422
        )
        assert (
            client.get(f"/api/v2/datasets/{identifier}").json()["data"]["state"]
            == "BUILDING"
        )
        with db.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM spans")) == 0
        with lab.engine().begin() as conn:
            lab.configure(conn, identifier)
            conn.execute(text("UPDATE spans SET span_name='tampered' WHERE span_pk=1"))
        assert client.post(url, json=expected).status_code == 422
        with lab.engine().begin() as conn:
            lab.configure(conn, identifier)
            conn.execute(
                text("UPDATE spans SET span_name='WORKFLOW 0' WHERE span_pk=1")
            )
        response = client.post(url, json=expected)
        assert response.status_code == 200, response.text
        assert response.json()["data"]["state"] == "READY"
        assert response.json()["data"]["actual_counts"]["spans"] == 100_000
        assert client.post(url, json=expected).json() == response.json()
    finally:
        lab.cleanup(identifier, confirm=True)


def test_failed_copy_rolls_back_isolated_schema_and_records_failure(client, generator):
    _checker_class, generate = generator
    item = manifest(client)
    identifier = item["dataset_id"]

    def records():
        for i, bundle in enumerate(generate(seed=42, **CONFIG)):
            if i == 8:
                bundle["span_events"][0]["event_name"] = (
                    "x" * 101
                )  # Reject in COPY after the first chunk wrote.
            yield bundle

    with pytest.raises(AppError, match="PostgreSQL rejected"):
        loader.load_dataset(identifier, records(), item)
    assert (
        client.get(f"/api/v2/datasets/{identifier}").json()["data"]["state"] == "FAILED"
    )
    assert not lab.cleanup(identifier)["exists"]
