from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header
from pydantic import Field, model_validator

from app.api.v2 import envelope
from app.contracts.base import StrictModel
from app.services import v3_impact

router = APIRouter(prefix="/api/v3/impact", tags=["Version impact"])


class RerunRequest(StrictModel):
    case_ids: list[Annotated[str, Field(pattern=r"^S[0-9]{2}$")]] = Field(
        min_length=1, max_length=12
    )

    @model_validator(mode="after")
    def unique_cases(self):
        if len(set(self.case_ids)) != len(self.case_ids):
            raise ValueError("Case IDs must be distinct")
        return self


@router.get("")
def workbench():
    return envelope(v3_impact.workbench())


@router.post("/setup", status_code=202)
def setup():
    return envelope(v3_impact.setup())


@router.get("/batches/{batch_id}/affected")
def affected(batch_id: UUID):
    return envelope(v3_impact.affected(batch_id))


@router.post("/batches/{batch_id}/rerun", status_code=202)
def rerun(
    batch_id: UUID,
    body: RerunRequest,
    idempotency_key: Annotated[str | None, Header()] = None,
):
    return envelope(v3_impact.rerun(batch_id, body.case_ids, idempotency_key))
