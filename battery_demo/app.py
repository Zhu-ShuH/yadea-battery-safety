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
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .accounts import Accounts, ROSTER
from . import engine, insights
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


class LoginInput(BaseModel):
    username: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class FeedbackInput(Input):
    category: Literal["电池异常", "充电异常", "数据不上报", "对提醒有疑问", "售后与网点", "其他建议"]
    urgency: Literal["一般咨询", "希望尽快回复", "涉及安全，请尽快处理"]
    description: Annotated[str, Field(min_length=5, max_length=1500)]
    contact: Annotated[str, Field(max_length=100)] = ""
    request_id: Annotated[str, Field(min_length=1, max_length=80)]


class FeedbackAnswer(Input):
    reply: Annotated[str, Field(min_length=1, max_length=1500)]


class RideAction(Input):
    action: Literal["start", "advance", "finish"]
    load: Literal["easy", "city", "climb"] = "city"
    expected_id: ShortText | None = None
    version: Annotated[int, Field(ge=0)] = 0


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
    use_accounts = os.environ.get("BATTERY_PASSWORD_LOGIN") == "1" or (
        database is None and not any(os.environ.get(k) for k in ("BATTERY_STAFF_TOKEN", "BATTERY_STAFF_ACCOUNTS", "BATTERY_OWNER_BINDINGS", "BATTERY_ANALYST_TOKEN")))
    database = database or os.environ.get("BATTERY_DB", "var/battery-demo.sqlite3")
    analyst_key = os.environ.get("BATTERY_ANALYST_TOKEN", "").encode("utf-8")
    bearer = HTTPBearer(scheme_name="AnalystAccess", auto_error=False)
    accounts = Accounts(os.environ.get("BATTERY_ACCOUNT_DIR") or Path(database).parent / "login") if use_accounts else None
    ticket_access = TicketAccess(ignore_environment=use_accounts)
    if accounts:
        ticket_access.by_role = True
        ticket_access.employees = {name: item for name, item in ROSTER.items() if isinstance(item, Employee)}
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
        if accounts:
            return accounts.identity(request, "staff")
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
        return accounts.identity(request, "owner") if accounts else ticket_access.authorize(credentials, "owner")

    def require_analyst(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if accounts:
            accounts.identity(request, "staff").require("analysis")
            return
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

    if accounts:
        @application.middleware("http")
        async def session_boundary(request: Request, call_next):
            if request.url.path.startswith("/api/"):
                if "authorization" in request.headers:
                    return JSONResponse({"detail": "此平台仅接受账号密码登录。"}, status_code=401, headers=PRIVATE)
                origin = request.headers.get("origin")
                if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin != str(request.base_url).rstrip("/"):
                    return JSONResponse({"detail": "请求来源无效。"}, status_code=403, headers=PRIVATE)
            return await call_next(request)

        @application.post("/api/login/{area}")
        def login(area: Literal["staff", "owner"], request: Request, body: LoginInput):
            return accounts.login(request, area, body.username, body.password)

        @application.post("/api/logout/{area}")
        def logout(area: Literal["staff", "owner"], request: Request):
            return accounts.logout(request, area)

    def workspace(request, area, filename):
        if not accounts:
            return FileResponse(ASSETS / filename)
        template = filename if accounts.username(request, area) else "login.html"
        html = (ASSETS / template).read_text(encoding="utf-8").replace(
            '<html lang="zh-CN"', f'<html lang="zh-CN" data-account-area="{area}"')
        return HTMLResponse(html, headers=PRIVATE)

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

    @owner.post("/batteries/{battery_id}/feedback", status_code=201)
    def submit_feedback(battery_id: str, body: FeedbackInput, request: Request,
                        batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        return get_store(request).submit_feedback(battery_id, body.model_dump())

    @staff.get("/feedback", dependencies=[Depends(control_access)])
    def feedback_inbox(request: Request):
        return get_store(request).feedback_inbox()

    @staff.post("/feedback/{fid}/reply", dependencies=[Depends(control_access)])
    def reply_feedback(fid: str, body: FeedbackAnswer, request: Request):
        return get_store(request).answer_feedback(fid, body.reply)

    @owner.post("/batteries/{battery_id}/ride")
    def owner_ride(battery_id: str, body: RideAction, request: Request,
                   batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        return get_store(request).ride_action(battery_id, body.action, body.load, body.expected_id, body.version)

    @owner.post("/events/{event_id}/request")
    def owner_request(event_id: str, request: Request,
                      batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return get_store(request).owner_request(batteries, event_id)

    @owner.get("/tickets/{ticket_id}")
    def owner_ticket(ticket_id: str, request: Request,
                     batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return get_store(request).owner_ticket(batteries, ticket_id)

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
        """分析岗用三个连续充电窗查看未来 120 秒首次严重事件的模型概率与线性分数。"""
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

    @application.get("/platform", include_in_schema=False)
    def platform_homepage():
        return FileResponse(ASSETS / "platform.html")

    @application.get("/owner", include_in_schema=False)
    def owner_homepage(request: Request):
        return workspace(request, "owner", "owner.html")

    @application.get("/console", include_in_schema=False)
    @application.get("/", include_in_schema=False)
    def homepage(request: Request):
        if accounts and request.url.path == "/":
            return FileResponse(ASSETS / "platform.html")
        return workspace(request, "staff", "index.html")

    application.mount("/static", StaticFiles(directory=ASSETS, check_dir=False), name="static")
    return application


app = create_app()
