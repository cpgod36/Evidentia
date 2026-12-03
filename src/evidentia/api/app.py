"""Part 12 section 5: the JSON API of the reviewer screens, over one trial world per viewer (12.O1).

    create_app(make_trial, policy, rebuild, now)  ->  a FastAPI app; `make_trial()` builds a fresh trial world for
        a new session, `rebuild(scenario, model, data, seed)` a new one from the panel (None: no panel at all),
        `now()` reads the server's own clock for idle sessions only, never for anything that goes in a ledger

The trial session and its role go in a cookie `HttpOnly`, `Secure`, `SameSite=Strict`. Every answer that is not
data is `{code, message_key}`; a malformed request gets the same, never an echo of what was sent (12.A5). The core
does not import the generator (10.N6): whoever starts the server hands in `make_trial`.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import Cookie, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from . import city as ct
from . import reviewer as rv
from .demo import Clock, DemoPolicy, WorldRefused, catch_up
from .models import ModelDesk, utc_day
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


class UnmaskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str = Field(min_length=1, max_length=64)
    reason_code: str = Field(pattern=r"^[A-Za-z0-9_.:\-]{1,64}$")
    version: int | None = None


class QuestionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)


class RebuildBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=64)
    data: Literal["clean", "faulty"]
    seed: int = Field(ge=0, lt=2**63)


class ClockBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)               # "yes" is not a boolean
    running: bool
    speed: int = Field(ge=1, le=1440)


class IncidentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: str = Field(min_length=1, max_length=16)
    target: str | None = Field(default=None, min_length=1, max_length=128)


class RoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str


class Sessions:
    """The live trial sessions: id -> [world, current role]. At most `demo_sessions_max` at once; one with no call
    for `demo_idle_minutes` is dropped with its world (12.O2). Each has its own world, so what one viewer signs
    never shows in another's (12.O1, 12.Q5)."""

    def __init__(self, make_trial: Callable[[], Trial], policy: DemoPolicy, now: Callable[[], float]):
        self.make_trial, self.policy, self.now = make_trial, policy, now
        self.by_id: dict[str, list] = {}
        self.seen: dict[str, float] = {}
        self.lock = threading.Lock()

    def _sweep(self) -> None:
        now, idle = self.now(), self.policy.demo_idle_minutes * 60
        for sid in [s for s, at in self.seen.items() if now - at > idle]:
            del self.by_id[sid], self.seen[sid]

    def create(self) -> str:
        with self.lock:
            self._sweep()
            if len(self.by_id) >= self.policy.demo_sessions_max:
                raise ApiError(503, "sessions_full")                     # the others' sessions stay as they are
            sid = secrets.token_urlsafe(24)
            self.by_id[sid], self.seen[sid] = [self.make_trial(), ROLES[0]], self.now()
            return sid

    def get(self, sid: str | None) -> tuple[Trial, str]:
        with self.lock:
            self._sweep()
            got = self.by_id.get(sid or "")
            if got is None:
                raise ApiError(401, "no_session")
            self.seen[sid] = self.now()
            trial, role = got
        with trial.lock:                                                  # a running world moves on (10.S7)
            catch_up(trial, self.now(), self.policy)
        return trial, role

    def replace(self, sid: str, trial: Trial) -> None:
        """A rebuilt world for the same viewer; the role stays when the new world has it."""
        with self.lock:
            role = self.by_id[sid][1]
            self.by_id[sid] = [trial, role if role in trial.people else ROLES[0]]

    def person(self, sid: str | None) -> tuple[Trial, str]:
        trial, role = self.get(sid)
        return trial, trial.people[role]


def error(e: ApiError) -> JSONResponse:
    return JSONResponse(e.body(), status_code=e.status)


def sse(kind: str, data: dict) -> str:
    """One Server-Sent Event: its name and one line of JSON."""
    return f"event: {kind}\ndata: {json.dumps(data, sort_keys=True)}\n\n"


def panel(trial: Trial) -> None:
    """12.C6, 12.A3: the panel exists only on a synthetic world with a generator behind it."""
    if trial.world is None or trial.led.ledger_kind != "synthetic":
        raise ApiError(404, "not_found")


def world_view(trial: Trial, models: ModelDesk | None = None, live_left: int | None = None,
               choices: dict | None = None) -> dict:
    out = {"world": trial.world.describe(), "model": trial.model,
           "clock": {"running": trial.clock.running, "speed": trial.clock.speed}}
    if choices is not None:                                              # what the generator can build (4.1)
        out["choices"] = choices
    if models is not None:                                               # 12.C4, 12.O4, 12.O6
        out |= {"model_label": trial.model_label, "models": models.choices(), "live_runs_left": live_left}
    return out


def create_app(make_trial: Callable[[], Trial], policy: DemoPolicy | None = None,
               rebuild: Callable[[str, str, str, int], Trial] | None = None,
               now: Callable[[], float] = time.monotonic, poll_seconds: float = 2.0,
               event_looks: int | None = None, models: ModelDesk | None = None,
               today: Callable[[], str] | None = None, choices: dict | None = None) -> FastAPI:
    """`poll_seconds`: how often /api/events looks at the trial; `event_looks`: stop after that many looks (tests),
    None for as long as the viewer stays. `models`: the panel's models (section 4.1); with it, `rebuild` gets the
    resolved `models.Model` in place of the model id. `today()`: the server's UTC day, for the live-run count.
    `choices`: the scenarios, data modes and incident codes the generator accepts, as the panel lists them."""
    app = FastAPI(title="Evidentia", docs_url=None, redoc_url=None, openapi_url=None)
    sessions = app.state.sessions = Sessions(make_trial, policy or DemoPolicy(), now)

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

    @app.post("/api/cases/{case_id}/unmask")
    def unmask(case_id: str, body: UnmaskBody, response: Response, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            got = rv.unmask(trial, person, case_id, body.alias, body.reason_code, body.version)
        if got.get("pending"):
            response.status_code = 202                                    # waits for a second person (7 section 6)
        return got

    @app.post("/api/cases/{case_id}/reveal-requests/{request_id}/approve")
    def approve_reveal(case_id: str, request_id: str, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.approve_reveal(trial, person, case_id, request_id)

    @app.post("/api/cases/{case_id}/questions")
    def questions(case_id: str, body: QuestionBody, sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return rv.ask(trial, person, case_id, body.question)

    @app.get("/api/city")
    def city(sid: str | None = Cookie(default=None)):
        trial, person = sessions.person(sid)
        with trial.lock:
            return ct.city(trial, person)

    @app.get("/api/events")
    async def events(request: Request, sid: str | None = Cookie(default=None)):
        """5.2: Server-Sent Events. Each look catches a running world up (as every call does), then tells what
        changed since the last look: `dashboard`, `evi` with Evi's state, `dossier` with a case and its version."""
        sessions.person(sid)

        def look() -> dict:
            trial, person = sessions.person(sid)
            with trial.lock:
                return ct.snapshot(trial, person)

        async def stream():
            before, n = None, 0
            yield ": ok\n\n"
            while event_looks is None or n < event_looks:
                if await request.is_disconnected():
                    return
                try:
                    now_ = await asyncio.to_thread(look)
                except ApiError as e:                                    # the session went: say so and stop
                    yield sse("error", e.body())
                    return
                for kind, data in ct.changes(before, now_):
                    yield sse(kind, data)
                before, n = now_, n + 1
                if event_looks is None or n < event_looks:
                    await asyncio.sleep(poll_seconds)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    if rebuild is not None:                                              # 12.C6: no panel code on a real server
        _panel_routes(app, sessions, rebuild, models, today or utc_day(time.time), choices)
    return app


def _panel_routes(app: FastAPI, sessions: Sessions, rebuild: Callable[[str, object, str, int], Trial],
                  models: ModelDesk | None, today: Callable[[], str], choices: dict | None = None) -> None:
    def view(trial: Trial, sid: str | None) -> dict:
        left = models.live.left(sid or "", today()) if models is not None else None
        return world_view(trial, models, left, choices)

    @app.get("/api/world")
    def world(sid: str | None = Cookie(default=None)):
        trial, _ = sessions.get(sid)
        with trial.lock:
            panel(trial)
            return view(trial, sid)

    @app.post("/api/world/rebuild")
    def rebuild_world(body: RebuildBody, sid: str | None = Cookie(default=None)):
        """12.C2: a new ledger from the seed; only while the clock is paused (section 4.1)."""
        trial, _ = sessions.get(sid)
        with trial.lock:
            panel(trial)
            if trial.clock.running:
                raise ApiError(409, "clock_running")
            model = body.model
            if models is not None:                                       # 12.C4, 12.C5, 12.O6: before any send
                model = models.resolve(body.model, body.scenario, body.seed, sid, today())
            try:
                new = rebuild(body.scenario, model, body.data, body.seed)
            except WorldRefused:
                raise ApiError(422, "bad_world") from None
            if new.world is None or new.led.ledger_kind != "synthetic":
                raise ApiError(500, "internal")                         # the panel builds synthetic worlds only
            new.clock = Clock(running=False, speed=trial.clock.speed)
            if models is not None:
                models.taken(model, sid, today())
                new.model, new.model_label = model.id, models.label(model.id)
        sessions.replace(sid, new)
        with new.lock:
            return view(new, sid)

    @app.post("/api/world/clock")
    def clock(body: ClockBody, sid: str | None = Cookie(default=None)):
        trial, _ = sessions.get(sid)
        with trial.lock:
            panel(trial)                                                 # `get` already caught up at the old speed
            c = trial.clock
            c.since = sessions.now() if body.running and not c.running else c.since
            c.running, c.speed = body.running, body.speed
            if not c.running:
                c.since, c.carry = None, 0                               # a pause forgets the part of a day
            return view(trial, sid)

    @app.post("/api/world/incidents")
    def incident(body: IncidentBody, sid: str | None = Cookie(default=None)):
        """12.C1: the generator writes the incident's world events; the panel writes nothing itself."""
        trial, _ = sessions.get(sid)
        with trial.lock:
            panel(trial)
            try:
                trial.world.inject(body.case, body.target)
            except WorldRefused:
                raise ApiError(422, "bad_incident") from None
            return view(trial, sid)


__all__ = ["create_app"]
