import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query
from fastapi.responses import FileResponse
from pydantic import Field, model_validator

from app.api.v2 import envelope
from app.contracts.base import StrictModel
from app.core.config import ROOT
from app.core.errors import not_found
from app.services import regression


router = APIRouter(prefix="/api/v4/regression", tags=["Agent regression"])
Seed = Annotated[int, Field(ge=-2147483648, le=2147483647, strict=True)]
BENCHMARK_REPORT = ROOT / "reports/regression/benchmark.json"


class BatchRequest(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    baseline_version_id: UUID
    candidate_version_id: UUID
    seeds: list[Seed] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def distinct_seeds(self):
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("Seeds must be unique")
        if not self.title.strip():
            raise ValueError("Title must contain text")
        self.title = self.title.strip()
        return self


@router.get("")
def library():
    return envelope(regression.library())


@router.get("/experiment")
def experiment():
    if not BENCHMARK_REPORT.is_file():
        return envelope(None)
    with BENCHMARK_REPORT.open(encoding="utf-8") as file:
        result = json.load(file)
    return envelope(
        {
            "engine": result["engine"],
            "warmups": result["warmups"],
            "repetitions": result["repetitions"],
            "sizes": [
                {k: v for k, v in size.items() if k != "samples"}
                for size in result["sizes"]
            ],
        }
    )


@router.get("/experiment/download")
def download():
    if not BENCHMARK_REPORT.is_file():
        raise not_found()
    return FileResponse(
        BENCHMARK_REPORT,
        media_type="application/json",
        filename="agent-regression-benchmark.json",
    )


@router.post("/batches", status_code=202)
def start(body: BatchRequest, idempotency_key: Annotated[str | None, Header()] = None):
    return envelope(regression.start(body, idempotency_key))


@router.post("/demo", status_code=202)
def demo(idempotency_key: Annotated[str | None, Header()] = None):
    return envelope(regression.demo(idempotency_key))


@router.get("/batches/{batch_id}")
def batch(batch_id: UUID):
    return envelope(regression.inspect(batch_id))


@router.get("/batches/{batch_id}/evidence")
def evidence(batch_id: UUID, node: Annotated[str, Query(min_length=1, max_length=80)]):
    return envelope(regression.evidence(batch_id, node))


@router.post("/runs/{run_id}/rebuild")
def rebuild(run_id: UUID):
    return envelope(regression.rebuild(run_id))
