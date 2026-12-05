"""Same-origin FastAPI application for the battery safety demo."""

import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import engine, insights, owner_assistant
from .evaluation import compare
from .model_connection import ModelConnection
from .store import Store, StoreError
from .ticket_access import DEMO, PRIVATE, Employee, TicketAccess

ASSETS = Path(__file__).with_name("static")
LOG = logging.getLogger(__name__)
Speed = Literal[1, 5, 10, 20, 30]
ShortText = Annotated[str, Field(max_length=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReplayRequest(Input):
    scenario: str
    seed: Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)] = engine.DEFAULT_SEED
    expected_current_id: ShortText | None = None


class ReplayControl(Input):
    action: Literal["start", "pause", "resume", "speed", "step"]
    speed: Speed | None = None
    current_only: bool = False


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


class OwnerQuestion(Input):
    battery_id: ShortText
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    previous_topic: ShortText | None = None


class OwnerPhoto(Input):
    battery_id: ShortText
    image_base64: Annotated[str, Field(min_length=1, max_length=5_592_408)]
    consent: Literal[True]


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
    analyst_key = os.environ.get("BATTERY_ANALYST_TOKEN", "").encode("utf-8")
    bearer = HTTPBearer(scheme_name="AnalystAccess", auto_error=False)
    ticket_access = TicketAccess()
    staff_bearer = HTTPBearer(scheme_name="EmployeeAccess", auto_error=False)
    owner_bearer = HTTPBearer(scheme_name="OwnerAccess", auto_error=False)

    def access_mode(request):
        # A second local process can upgrade the database while this one is open.
        mode = request.app.state.store.ticket_access_mode()
        if mode == "roles" and not ticket_access.by_role:
            raise HTTPException(503, "请使用本数据库的员工岗位配置启动服务。", headers=PRIVATE)
        return mode

    def require_staff(request: Request, response: Response,
                      credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(staff_bearer)]):
        response.headers.update(PRIVATE)
        if access_mode(request):
            return ticket_access.authorize(credentials, "staff")
        return DEMO

    StaffIdentity = Annotated[Employee, Depends(require_staff)]

    def allow(*roles):
        def check(employee: StaffIdentity):
            employee.require(*roles)
        return [Depends(check)]

    def control_access(employee: StaffIdentity):
        employee.require_control()

    def owner_batteries(request: Request, response: Response,
                       credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(owner_bearer)]):
        access_mode(request)
        response.headers.update(PRIVATE)
        return ticket_access.authorize(credentials, "owner")

    def require_analyst(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if access_mode(request) == "roles":
            employee = ticket_access.authorize(credentials, "staff")
            employee.require("analysis")
            return
        if credentials is not None and not analyst_key:
            raise HTTPException(503, "分析岗凭据尚未配置，请由服务负责人启用分析岗访问。", headers=PRIVATE)
        if credentials is None or not secrets.compare_digest(credentials.credentials.encode("utf-8"), analyst_key):
            raise HTTPException(401, "请提供有效的分析岗访问凭据。",
                                headers={**PRIVATE, "WWW-Authenticate": 'Bearer realm="battery-analyst"'})

    @asynccontextmanager
    async def lifespan(application):
        store = await asyncio.to_thread(Store, database)
        application.state.store = store
        if ticket_access.employees:
            store.ticket_access_mode("roles" if ticket_access.by_role else "1")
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
        return JSONResponse(status_code=error.code, content={"detail": str(error)}, headers=PRIVATE)

    @application.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        if request.url.path == "/api/battery/model":
            return JSONResponse(status_code=422, content={"detail": "请检查模型地址、协议、模型代码和令牌长度"})
        details = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    def get_store(request):
        return request.app.state.store

    api = "/api/battery"
    staff = APIRouter(prefix=api, dependencies=[Depends(require_staff)])
    owner = APIRouter(prefix="/api/owner")

    @owner.get("/overview")
    def owner_overview(request: Request, batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return get_store(request).owner_overview(batteries)

    @owner.post("/events/{event_id}/request")
    def owner_request(event_id: str, request: Request,
                      batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return get_store(request).owner_request(batteries, event_id)

    @owner.get("/tickets/{ticket_id}")
    def owner_ticket(ticket_id: str, request: Request,
                     batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return get_store(request).owner_ticket(batteries, ticket_id)

    @owner.post("/assistant")
    def consult(body: OwnerQuestion, request: Request,
                batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        context = get_store(request).owner_context(batteries, body.battery_id)
        return owner_assistant.answer(context, body.question, body.previous_topic)

    @owner.get("/assistant/capabilities")
    def assistant_capabilities(batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return {"chat_mode": "local_guidance", "photo_available": owner_assistant.photo_configuration() is not None,
                "photo_max_bytes": owner_assistant.PHOTO_LIMIT,
                "photo_notice": "照片经服务端去除元数据后发往运营方配置的视觉模型；本平台不保存照片。请仅上传仪表区域。"}

    @owner.post("/assistant/photo")
    async def dashboard_photo(request: Request,
                              batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 5_600_000:
                raise StoreError(413, "图片请求过大，请缩小照片后重试。")
        try:
            body = OwnerPhoto.model_validate_json(raw)
        except ValidationError as error:
            raise StoreError(422, "请确认照片上传授权、电池编号及图片格式。") from error
        get_store(request).owner_context(batteries, body.battery_id)
        return await asyncio.to_thread(owner_assistant.read_dashboard, body.image_base64)

    @staff.get("/session")
    def session(employee: StaffIdentity):
        return employee.public()

    @staff.get("/state")
    def state(request: Request, employee: StaffIdentity, battery_id: str | None = None, replay_id: str | None = None):
        if employee.role not in ("analysis", "demo"):
            return get_store(request).workbench_state(battery_id, replay_id, site=employee.site,
                                                      controls=employee.can_control_replay)
        view = get_store(request).state(battery_id, replay_id)
        view["model_available"] = request.app.state.model.public()["configured"]
        return view

    @application.get(api + "/prediction", dependencies=[Depends(require_analyst)])
    def prediction(
        request: Request, replay_id: str, battery_id: str,
        window_index: Annotated[int | None, Query(ge=0, description="零基已提交窗口号，默认取最新窗口")] = None,
    ):
        """从同一模拟回放的三个连续充电窗估计未来 120 秒的严重事件概率。"""
        result = get_store(request).prediction(replay_id, battery_id, as_of_window=window_index)
        return JSONResponse(result, headers=PRIVATE)

    @staff.get("/model", dependencies=allow())
    def model(request: Request):
        return request.app.state.model.public()

    @staff.put("/model", dependencies=allow())
    def save_model(request: Request, body: ModelSettings):
        return request.app.state.model.save(body.endpoint, body.protocol, body.model, body.token)

    @staff.delete("/model", dependencies=allow())
    def clear_model(request: Request):
        return request.app.state.model.clear()

    @staff.post("/model/test", dependencies=allow())
    def test_model(request: Request):
        sample = {
            "severity": "red", "mode": "charge", "cause": "charge_dual_signal",
            "trigger": {"slope": 3.1, "spread": 62, "slope_limit": 1.3, "spread_limit": 24,
                        "valid_count": 30, "temp_max": 34, "rule_version": engine.DEFAULT_RULE},
        }
        reply = insights.explain(sample, request.app.state.model.transport(), use_environment=False)
        return {"ok": reply["mode"] == "cloud", **{key: reply[key] for key in ("mode", "reason", "message")}}

    @staff.post("/replays", status_code=201, dependencies=[Depends(control_access)])
    def create_replay(request: Request, body: ReplayRequest):
        return get_store(request).create_replay(body.scenario, body.seed, expected_current_id=body.expected_current_id)

    @staff.post("/replays/{replay_id}/control", dependencies=[Depends(control_access)])
    def control(request: Request, replay_id: str, body: ReplayControl):
        if body.action == "speed" and body.speed is None:
            raise StoreError(422, "请提供回放倍速")
        return get_store(request).control(replay_id, body.action, body.speed, current_only=body.current_only)

    @staff.get("/events/{event_id}", dependencies=allow("analysis", "service"))
    def event(request: Request, event_id: str, employee: StaffIdentity):
        return get_store(request).event(event_id, site=employee.site)

    @staff.get("/events/{event_id}/explain", dependencies=allow("analysis", "service"))
    def explain(request: Request, event_id: str, employee: StaffIdentity):
        return insights.explain(
            get_store(request).event(event_id, site=employee.site), request.app.state.model.transport(), use_environment=False
        )

    @staff.post("/events/{event_id}/request", dependencies=allow())
    def request_review(request: Request, event_id: str):
        return get_store(request).request_ticket(event_id)

    @staff.get("/tickets", dependencies=allow("service"))
    def tickets(request: Request, employee: StaffIdentity, replay_id: str | None = None, scope: Literal["replay", "all"] = "replay"):
        if replay_id is not None and scope == "all":
            raise StoreError(422, "请按单次回放或全部回放查询工单")
        return get_store(request).tickets(replay_id, all_replays=scope == "all", site=employee.site,
                                          service_sites=ticket_access.service_sites)

    @staff.post("/tickets/{ticket_id}/action", dependencies=allow("service"))
    def ticket_action(request: Request, ticket_id: str, body: TicketAction, employee: StaffIdentity):
        if body.request_id == "created" or body.request_id.startswith("upgrade-"):
            raise StoreError(422, "请求 ID 使用了保留前缀")
        return get_store(request).ticket_action(ticket_id, body.model_dump(exclude_none=True), site=employee.site,
                                                service_sites=ticket_access.service_sites)

    @staff.get("/quality", dependencies=allow("quality", "engineering"))
    def quality(request: Request, employee: StaffIdentity, replay_id: str | None = None):
        return get_store(request).quality(replay_id, summary_only=employee.role == "engineering")

    @staff.get("/improvements", dependencies=allow("engineering"))
    def improvements(request: Request, replay_id: str | None = None):
        return get_store(request).improvements(replay_id)

    @staff.post("/improvements", status_code=201, dependencies=allow("quality"))
    def create_improvement(request: Request, body: ImprovementCreate, employee: StaffIdentity):
        if employee.role == "quality" and "result" in body.model_fields_set:
            raise HTTPException(403, "复验结论由研发岗在接单后填写。", headers=PRIVATE)
        return get_store(request).create_improvement(body.model_dump())

    @staff.patch("/improvements/{improvement_id}", dependencies=allow("engineering"))
    def update_improvement(request: Request, improvement_id: str, body: ImprovementUpdate):
        return get_store(request).update_improvement(improvement_id, body.model_dump(exclude_none=True))

    @staff.post("/improvements/{improvement_id}/compare", dependencies=allow("engineering"))
    def compare_rules(request: Request, improvement_id: str):
        store = get_store(request)
        source = store.comparison_input(improvement_id)
        results = compare(source["scenario"], source["seed"])
        return store.save_comparison(improvement_id, results)

    application.include_router(staff)
    application.include_router(owner)

    @application.get("/owner", include_in_schema=False)
    def owner_homepage():
        return FileResponse(ASSETS / "owner.html")

    @application.get("/console", include_in_schema=False)
    @application.get("/", include_in_schema=False)
    def homepage():
        return FileResponse(ASSETS / "index.html")

    application.mount("/static", StaticFiles(directory=ASSETS, check_dir=False), name="static")
    return application


app = create_app()
