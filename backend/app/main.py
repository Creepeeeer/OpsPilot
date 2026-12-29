from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.diagnosis.workflow import DiagnosisData, Model, Retriever, diagnose, diagnosis_data
from app.tools.replay import ReplaySource

router = APIRouter()


class StatusData(BaseModel):
    service: Literal["opspilot"] = "opspilot"
    status: Literal["UP"] = "UP"


class StatusResponse(BaseModel):
    code: Literal["OK"] = "OK"
    message: Literal["ok"] = "ok"
    request_id: UUID = Field(default_factory=uuid4, serialization_alias="requestId")
    data: StatusData = Field(default_factory=StatusData)


@router.get("/api/status")
def status() -> StatusResponse:
    return StatusResponse()


class DiagnosisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    target: Literal["creepoj"]
    question: str = Field(min_length=1, max_length=1000)
    window_minutes: int = Field(default=5, alias="windowMinutes", ge=1, le=15)
    mode: Literal["REPLAY", "LIVE"]
    case_id: str | None = Field(default=None, alias="caseId", pattern=r"^R[0-9]{2}$")

    @model_validator(mode="after")
    def check_mode(self) -> Self:
        if self.mode == "REPLAY" and self.case_id is None:
            raise ValueError("回放需要案例编号")
        if self.mode == "LIVE" and "case_id" in self.model_fields_set:
            raise ValueError("实际观测不接受案例编号")
        return self


class DiagnosisResponse(BaseModel):
    code: Literal["OK"] = "OK"
    message: Literal["ok"] = "ok"
    request_id: UUID = Field(default_factory=uuid4, serialization_alias="requestId")
    data: DiagnosisData


def get_model() -> Model | None:
    return None


def get_retriever() -> Retriever | None:
    return None


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "requestId": str(uuid4()), "data": None},
        status_code=status_code,
    )


async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _error(400, "INVALID_REQUEST", "请求参数不合法")


@router.post("/api/diagnoses", response_model=DiagnosisResponse)
async def diagnoses(
    body: DiagnosisRequest,
    request: Request,
    model: Annotated[Model | None, Depends(get_model)],
    search: Annotated[Retriever | None, Depends(get_retriever)],
) -> DiagnosisResponse | JSONResponse:
    if body.mode == "LIVE":
        return _error(503, "DEPENDENCY_UNAVAILABLE", "实际观测未启用")
    assert body.case_id is not None
    try:
        source = ReplaySource(body.case_id)
    except ValueError:
        return _error(404, "NOT_FOUND", "回放编号不存在")
    if model is None or search is None:
        return _error(503, "DEPENDENCY_UNAVAILABLE", "诊断模型或检索器未配置")
    state = await diagnose(
        body.question, model=model, search=search, read=source.read, clock=source.clock,
        window_minutes=body.window_minutes, disconnected=request.is_disconnected,
    )
    return DiagnosisResponse(data=diagnosis_data(body.case_id, state))


def create_app() -> FastAPI:
    instance = FastAPI(title="OpsPilot")
    instance.add_exception_handler(RequestValidationError, invalid_request)
    instance.include_router(router)
    return instance


app = create_app()
