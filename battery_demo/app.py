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
from .store import Store, StoreError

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
    request_id: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._:-]+$")]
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

    application.mount("/static", StaticFiles(directory=ASSETS, check_dir=False), name="static")
    return application


app = create_app()
