from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse

from legion.services.post._error import PostCode, PostError

POST_STATUSES: dict[PostCode, int] = {
    "invalid": 400,
    "missing": 404,
    "conflict": 409,
    "full": 507,
    "unavailable": 503,
    "unauthorized": 401,
    "forbidden": 403,
    "rate": 429,
    "backlog": 429,
}
POST_REFUSAL_HEADER = "Legion-Post"
POST_REFUSAL_MARKER = "refusal"
POST_REFUSAL_LIMIT = 4096
VERIFIED_GUARDIAN_REQUIRED = "Post needs a verified Guardian session"


class RefusalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: PostCode
    detail: str = Field(min_length=1)


class PostRefusalError(PostError):
    pass


def post_refusal(error: PostError) -> JSONResponse:
    return JSONResponse(
        {"code": error.code, "detail": str(error)},
        status_code=POST_STATUSES[error.code],
        headers={POST_REFUSAL_HEADER: POST_REFUSAL_MARKER},
    )
