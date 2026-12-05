"""Same-origin FastAPI application for the battery safety demo."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import engine, insights
from .evaluation import compare
from .model_connection import ModelConnection
from .store import OWNER_ROLE, STAFF_ROLE, Store, StoreError

ASSETS = Path(__file__).with_name("static")
LOG = logging.getLogger(__name__)
Speed = Literal[1, 5, 10, 20, 30]
ShortText = Annotated[str, Field(max_length=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReplayRequest(Input):
    scenario: str
    seed: Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)] = engine.DEFAULT_SEED


class ReplayControl(Input):
    action: Literal["start", "pause", "resume", "speed", "step"]
    speed: Speed | None = None


class ModelSettings(Input):
    endpoint: Annotated[str, Field(min_length=1, max_length=600)]
    protocol: Literal["webhook", "chat_completions"] = "webhook"
    model: ShortText = ""
    token: Annotated[str, Field(max_length=2000)] | None = None


class TicketAction(Input):
    action: Literal["assign", "review", "close"]
    request_id: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$")]
    site: str | None = None
    outcome: Literal["confirmed", "not_found", "data_issue"] | None = None
    evidence: Annotated[str, Field(max_length=2000)] | None = None
    measure: Annotated[str, Field(max_length=2000)] | None = None


class ImprovementFields(Input):
    hypothesis: Annotated[str, Field(min_length=1, max_length=1500)]
    owner: Annotated[str, Field(min_length=1, max_length=100)]
    action: Annotated[str, Field(min_length=1, max_length=1500)]
    result: Annotated[str, Field(max_length=2000)] = ""


class ImprovementCreate(ImprovementFields):
    signal_id: ShortText


class ImprovementUpdate(Input):
    hypothesis: Annotated[str, Field(min_length=1, max_length=1500)] | None = None
    owner: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    action: Annotated[str, Field(min_length=1, max_length=1500)] | None = None
    result: Annotated[str, Field(max_length=2000)] | None = None


class LoginRequest(Input):
    username: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(min_length=1, max_length=200)]


class BindRequest(Input):
    battery_id: Annotated[str, Field(min_length=1, max_length=100)]
    replay_id: Annotated[str, Field(min_length=1, max_length=100)] | None = None


async def run_clock(store, stopped):
    while not stopped.is_set():
        try:
            await asyncio.to_thread(store.tick)
        except Exception:
            LOG.exception("Replay window was rolled back")
            await asyncio.sleep(1)
        try:
            await asyncio.wait_for(stopped.wait(), timeout=0.2)
        except TimeoutError:
            continue


def create_app(database=None, *, transport=None, auto_tick=True):
    database = database or os.environ.get("BATTERY_DB", "var/battery-demo.sqlite3")

    @asynccontextmanager
    async def lifespan(application):
        store = await asyncio.to_thread(Store, database)
        application.state.store = store
        application.state.model = ModelConnection(store, transport)
        stopped = asyncio.Event()
        clock = asyncio.create_task(run_clock(store, stopped)) if auto_tick else None
        try:
            yield
        finally:
            stopped.set()
            if clock:
                await clock
            await asyncio.to_thread(store.close)

    application = FastAPI(title="电池安全预警平台", version="1.0.0", lifespan=lifespan,
                          docs_url="/api/docs", openapi_url="/api/openapi.json")

    @application.exception_handler(StoreError)
    async def application_error(_request, error):
        return JSONResponse(status_code=error.code, content={"detail": str(error)})

    @application.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        if request.url.path == "/api/battery/model":
            return JSONResponse(status_code=422, content={"detail": "请检查模型地址、协议、模型代码和令牌长度"})
        details = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    def get_store(request):
        return request.app.state.store

    def require_session(request: Request, *, role: str | None = None) -> dict:
        """校验会话，可选限制角色。无会话/过期返回 401，角色不符返回 403。"""
        token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if not token:
            raise StoreError(401, "缺少登录会话")
        user = get_store(request)._session_user(token)
        if role is not None and user["role"] != role:
            raise StoreError(403, "当前账号无权访问该接口")
        return user

    def require_owner(request: Request) -> dict:
        return require_session(request, role=OWNER_ROLE)

    def require_staff(request: Request) -> dict:
        return require_session(request, role=STAFF_ROLE)

    api = "/api/battery"

    @application.get(api + "/state")
    def state(request: Request, battery_id: str | None = None, replay_id: str | None = None):
        view = get_store(request).state(battery_id, replay_id)
        view["model_available"] = request.app.state.model.public()["configured"]
        return view

    @application.get(api + "/model")
    def model(request: Request):
        return request.app.state.model.public()

    @application.put(api + "/model")
    def save_model(request: Request, body: ModelSettings):
        return request.app.state.model.save(body.endpoint, body.protocol, body.model, body.token)

    @application.delete(api + "/model")
    def clear_model(request: Request):
        return request.app.state.model.clear()

    @application.post(api + "/model/test")
    def test_model(request: Request):
        sample = {
            "severity": "red", "mode": "charge", "cause": "charge_dual_signal",
            "trigger": {"slope": 3.1, "spread": 62, "slope_limit": 1.3, "spread_limit": 24,
                        "valid_count": 30, "temp_max": 34, "rule_version": engine.DEFAULT_RULE},
        }
        reply = insights.explain(sample, request.app.state.model.transport(), use_environment=False)
        return {"ok": reply["mode"] == "cloud", **{key: reply[key] for key in ("mode", "reason", "message")}}

    @application.post(api + "/replays", status_code=201)
    def create_replay(request: Request, body: ReplayRequest):
        return get_store(request).create_replay(body.scenario, body.seed)

    @application.post(api + "/replays/{replay_id}/control")
    def control(request: Request, replay_id: str, body: ReplayControl):
        if body.action == "speed" and body.speed is None:
            raise StoreError(422, "请提供回放倍速")
        return get_store(request).control(replay_id, body.action, body.speed)

    @application.get(api + "/events/{event_id}")
    def event(request: Request, event_id: str):
        return get_store(request).event(event_id)

    @application.get(api + "/events/{event_id}/explain")
    def explain(request: Request, event_id: str):
        return insights.explain(
            get_store(request).event(event_id), request.app.state.model.transport(), use_environment=False
        )

    @application.post(api + "/events/{event_id}/request")
    def request_review(request: Request, event_id: str):
        return get_store(request).request_ticket(event_id)

    @application.get(api + "/tickets")
    def tickets(request: Request, replay_id: str | None = None):
        return get_store(request).tickets(replay_id)

    @application.post(api + "/tickets/{ticket_id}/action")
    def ticket_action(request: Request, ticket_id: str, body: TicketAction):
        if body.request_id == "created" or body.request_id.startswith("upgrade-"):
            raise StoreError(422, "请求 ID 使用了保留前缀")
        return get_store(request).ticket_action(ticket_id, body.model_dump(exclude_none=True))

    @application.get(api + "/quality")
    def quality(request: Request, replay_id: str | None = None):
        return get_store(request).quality(replay_id)

    @application.get(api + "/improvements")
    def improvements(request: Request, replay_id: str | None = None):
        return get_store(request).improvements(replay_id)

    @application.post(api + "/improvements", status_code=201)
    def create_improvement(request: Request, body: ImprovementCreate):
        return get_store(request).create_improvement(body.model_dump())

    @application.patch(api + "/improvements/{improvement_id}")
    def update_improvement(request: Request, improvement_id: str, body: ImprovementUpdate):
        return get_store(request).update_improvement(improvement_id, body.model_dump(exclude_none=True))

    @application.post(api + "/improvements/{improvement_id}/compare")
    def compare_rules(request: Request, improvement_id: str):
        store = get_store(request)
        source = store.comparison_input(improvement_id)
        results = compare(source["scenario"], source["seed"])
        return store.save_comparison(improvement_id, results)

    @application.get("/", include_in_schema=False)
    def homepage():
        return FileResponse(ASSETS / "index.html")

    # ---- 双入口：车主端 /api/app 与员工后台 /api/console ----

    @application.post("/api/auth/login")
    def login(request: Request, body: LoginRequest):
        return get_store(request).login(body.username, body.password)

    @application.post("/api/auth/logout")
    def logout(request: Request):
        token = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
        if token:
            get_store(request).logout(token)
        return {"ok": True}

    @application.get("/api/app/summary")
    def owner_summary(request: Request):
        user = require_owner(request)
        store = get_store(request)
        replay_id = request.query_params.get("replay_id")
        batteries = []
        for battery_id in store.list_bindings(user["id"]):
            try:
                view = store.state(battery_id, replay_id)
            except StoreError:
                continue
            batteries.append({
                "battery_id": battery_id,
                "severity": view["selected"]["severity"],
                "data_status": view["selected"]["data_status"],
                "latest": view["selected"]["latest"],
            })
        return {"user": {"display_name": user["display_name"]}, "batteries": batteries}

    @application.get("/api/app/battery/{battery_id}")
    def owner_battery(request: Request, battery_id: str):
        user = require_owner(request)
        store = get_store(request)
        store.ensure_binding(user["id"], battery_id)
        replay_id = request.query_params.get("replay_id")
        return store.state(battery_id, replay_id)["selected"]

    @application.post("/api/app/bind")
    def owner_bind(request: Request, body: BindRequest):
        user = require_owner(request)
        get_store(request).bind_device(user["id"], body.battery_id, body.replay_id)
        return {"ok": True, "bindings": get_store(request).list_bindings(user["id"])}

    @application.post("/api/app/request-review/{event_id}")
    def owner_request_review(request: Request, event_id: str):
        user = require_owner(request)
        store = get_store(request)
        event = store._one("SELECT battery_id FROM events WHERE id=?", (event_id,), "风险事件不存在")
        store.ensure_binding(user["id"], event["battery_id"])
        return store.request_ticket(event_id)

    @application.get("/api/console/tickets")
    def staff_tickets(request: Request):
        require_staff(request)
        return get_store(request).tickets(request.query_params.get("replay_id"))

    @application.post("/api/console/tickets/{ticket_id}/action")
    def staff_ticket_action(request: Request, ticket_id: str, body: TicketAction):
        require_staff(request)
        if body.request_id == "created" or body.request_id.startswith("upgrade-"):
            raise StoreError(422, "请求 ID 使用了保留前缀")
        return get_store(request).ticket_action(ticket_id, body.model_dump(exclude_none=True))

    application.mount("/static", StaticFiles(directory=ASSETS, check_dir=False), name="static")
    return application


app = create_app()
