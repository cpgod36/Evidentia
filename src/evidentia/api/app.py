"""Part 12 section 5: the JSON API of the reviewer screens, over one trial world per viewer (12.O1).

    create_app(make_trial)  ->  a FastAPI app; `make_trial()` builds a fresh trial world for a new session

The trial session and its role go in a cookie `HttpOnly`, `Secure`, `SameSite=Strict`. Every answer that is not
data is `{code, message_key}`; a malformed request gets the same, never an echo of what was sent (12.A5). The core
does not import the generator (10.N6): whoever starts the server hands in `make_trial`.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import Cookie, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from . import reviewer as rv
from .reviewer import ROLES, ApiError, Trial

COOKIE = "sid"


class Reviewed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["approved", "rejected", "monitoring", "more_requested"]
    reason_codes: list[str] = []
    questions: list[str] = []


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str
    approve: bool
    reason: str = ""
    escalation: dict | None = None


class Disposition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["suspicious_report", "monitor", "not_suspicious"]
    rationale: str
    monitor_days: int | None = Field(default=None, ge=1, le=90)


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    case_head: int
    review_seconds: int = Field(ge=0)
    reviewed: Reviewed | None = None
    votes: list[Vote] = []
    disposition: Disposition | None = None


class WhatIfBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(min_length=1, max_length=128)


class RoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str


class Sessions:
    """The live trial sessions: id -> (world, current role). Limits and idle expiry come with 12c."""

    def __init__(self, make_trial: Callable[[], Trial]):
        self.make_trial = make_trial
        self.by_id: dict[str, list] = {}

    def create(self) -> str:
        sid = secrets.token_urlsafe(24)
        self.by_id[sid] = [self.make_trial(), ROLES[0]]
        return sid

    def get(self, sid: str | None) -> tuple[Trial, str]:
        got = self.by_id.get(sid or "")
        if got is None:
            raise ApiError(401, "no_session")
        return got[0], got[1]

    def person(self, sid: str | None) -> tuple[Trial, str]:
        trial, role = self.get(sid)
        return trial, trial.people[role]


def error(e: ApiError) -> JSONResponse:
    return JSONResponse(e.body(), status_code=e.status)


def create_app(make_trial: Callable[[], Trial]) -> FastAPI:
    app = FastAPI(title="Evidentia", docs_url=None, redoc_url=None, openapi_url=None)
    sessions = app.state.sessions = Sessions(make_trial)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        return error(e)

    @app.exception_handler(RequestValidationError)
    async def _bad_request(request: Request, e: RequestValidationError):
        return error(ApiError(422, "bad_request"))                     # no echo of the input (12.A5)

    @app.exception_handler(Exception)
    async def _internal(request: Request, e: Exception):
        return error(ApiError(500, "internal"))                        # never a trace with data in it

    @app.exception_handler(HTTPException)
    async def _http(request: Request, e: HTTPException):
        return error(ApiError(e.status_code, "not_found" if e.status_code == 404 else "http_error"))

    @app.post("/api/sessions")
    def new_session(response: Response):
        sid = sessions.create()
        response.set_cookie(COOKIE, sid, httponly=True, secure=True, samesite="strict")
        return {"roles": list(ROLES), "role": ROLES[0]}

    @app.put("/api/sessions/role")
    def set_role(body: RoleBody, sid: str | None = Cookie(default=None)):
        trial, _ = sessions.get(sid)
        if body.role not in ROLES or body.role not in trial.people:
            raise ApiError(422, "unknown_role")
        sessions.by_id[sid][1] = body.role
        return {"role": body.role}

    @app.get("/api/dashboard")
    def dashboard(sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.dashboard(trial, person)

    @app.get("/api/cases/{case_id}/dossier")
    def dossier(case_id: str, version: int | None = None, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.open_case(trial, person, case_id, version)

    @app.post("/api/cases/{case_id}/review")
    def review(case_id: str, body: ReviewBody, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.review(trial, person, case_id, body.model_dump())

    @app.get("/api/cases/{case_id}/flows")
    def flows(case_id: str, week: int | None = None, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.flows(trial, person, case_id, week)

    @app.get("/api/cases/{case_id}/transactions")
    def transactions(case_id: str, refs: Annotated[list[str] | None, Query()] = None,
                     sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.transactions(trial, person, case_id, refs or [])

    @app.post("/api/cases/{case_id}/what-if")
    def what_if(case_id: str, body: WhatIfBody, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.what_if(trial, person, case_id, body.account)

    return app


__all__ = ["create_app"]
