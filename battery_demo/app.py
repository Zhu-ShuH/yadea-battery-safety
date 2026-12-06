"""Same-origin FastAPI application for the battery safety demo."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .accounts import Accounts, ROSTER
from . import attachment_routes, attachments, owner_chat, qwen_vision
from . import engine, ingest, insights, quality_cases, sandbox
from .evaluation import compare
from .model_connection import ModelConnection
from .store import Store, StoreError
from .ticket_access import DEMO, PRIVATE, Employee, TicketAccess

ASSETS = Path(__file__).with_name("static")
LOG = logging.getLogger(__name__)
Speed = Literal[1, 5, 10, 20, 30]
ShortText = Annotated[str, Field(max_length=100)]
MAX_IMPORT_BYTES = 10 * 1024 * 1024
ALLOWED_IMPORT_EXT = {".csv", ".xlsx", ".txt"}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OwnerChatTurn(Input):
    role: Literal["user", "assistant"]
    content: Annotated[str, Field(min_length=1, max_length=1600)]


class OwnerQuestion(Input):
    question: Annotated[str, Field(min_length=1, max_length=600)]
    history: list[OwnerChatTurn] = Field(default_factory=list, max_length=8)
    attachment_id: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    attachment_ids: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=4)
    persist: bool = False


class OwnerNicknameInput(Input):
    nickname: Annotated[str, Field(max_length=20)] = ""


class OwnerChatEntryInput(Input):
    role: Literal["user", "assistant"]
    content: Annotated[str, Field(min_length=1, max_length=1600)]
    meta: dict = Field(default_factory=dict)


class OwnerChatAppendInput(Input):
    entries: list[OwnerChatEntryInput] = Field(min_length=1, max_length=6)


class LoginInput(BaseModel):
    username: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class PasswordChangeInput(BaseModel):
    current_password: Annotated[str, Field(min_length=1, max_length=256)]
    new_password: Annotated[str, Field(min_length=8, max_length=256)]


class AttachmentRef(Input):
    id: Annotated[str, Field(min_length=1, max_length=100)]
    version: Annotated[int, Field(ge=1)]


class FeedbackInput(Input):
    category: Literal["电池异常", "充电异常", "数据不上报", "对提醒有疑问", "售后与网点", "其他建议"]
    urgency: Literal["一般咨询", "希望尽快回复", "涉及安全，请尽快处理"]
    description: Annotated[str, Field(max_length=1500)] = ""
    contact: Annotated[str, Field(max_length=100)] = ""
    request_id: Annotated[str, Field(min_length=1, max_length=80)]
    related_ticket_id: ShortText | None = None
    attachments: list[AttachmentRef] = Field(default_factory=list, max_length=8)


class FeedbackAnswer(Input):
    reply: Annotated[str, Field(min_length=1, max_length=1500)]


class OwnerFeedbackAction(Input):
    action: Literal["mark_read", "resolve", "followup"]
    body: Annotated[str, Field(max_length=1500)] = ""
    request_id: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    attachments: list[AttachmentRef] = Field(default_factory=list, max_length=8)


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


class EventReviewRequest(Input):
    note: Annotated[str, Field(max_length=500)] = ""


class LeadCreate(Input):
    replay_id: ShortText
    battery_id: ShortText
    window_index: Annotated[int, Field(ge=0)]
    note: Annotated[str, Field(min_length=2, max_length=1000)]


class LeadUpdate(Input):
    status: Literal["acknowledged", "dismissed"]
    ack_note: Annotated[str, Field(max_length=1000)] = ""
    ticket_id: ShortText | None = None
    disposition: Literal["received", "deferred", "not_reproduced", "insufficient_data", "confirmed"] | None = None


class FeedbackEscalation(Input):
    ticket_id: ShortText | None = None


class TicketAction(Input):
    action: Literal["assign", "reassign", "review", "close"]
    request_id: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._:-]+$")]
    site: str | None = None
    outcome: Literal["confirmed", "not_found", "data_issue"] | None = None
    evidence: Annotated[str, Field(max_length=2000)] | None = None
    measure: Annotated[str, Field(max_length=2000)] | None = None
    public_summary: Annotated[str, Field(max_length=500)] | None = None
    checklist: list[Annotated[str, Field(max_length=200)]] | None = None
    expected_revision: Annotated[int, Field(ge=1)] | None = None


class ImprovementFields(Input):
    hypothesis: Annotated[str, Field(min_length=1, max_length=1500)]
    owner: Annotated[str, Field(min_length=1, max_length=100)]
    action: Annotated[str, Field(min_length=1, max_length=1500)]
    result: Annotated[str, Field(max_length=2000)] = ""


class ImprovementCreate(ImprovementFields):
    signal_id: ShortText | None = None
    investigation_id: ShortText | None = None


RequiredId = Annotated[str, Field(min_length=1, max_length=100)]


class QualityField(Input):
    value: RequiredId
    source: Annotated[str, Field(min_length=1, max_length=400)]
    verified: bool


class QualityMetadata(Input):
    replay_id: RequiredId
    battery_id: RequiredId
    fields: dict[Literal["model", "batch", "firmware"], QualityField]


class InvestigationInput(Input):
    request_id: RequiredId
    replay_id: RequiredId
    model: RequiredId
    firmware: RequiredId
    batch: RequiredId
    baseline_batch: RequiredId
    start_window: Annotated[int, Field(ge=0)]
    end_window: Annotated[int, Field(ge=1)]


class ExperimentInput(Input):
    request_id: RequiredId
    candidate: RequiredId
    min_paired: Annotated[int, Field(ge=1, le=10000)] = 20
    min_lead_gain_seconds: Annotated[int, Field(ge=30, le=120)] = 30
    material_process_version: ShortText = ""
    authorized_source: Annotated[str, Field(max_length=400)] = ""


class ExperimentDecision(Input):
    request_id: RequiredId
    choice: Literal["collect_more", "abandon", "internal_review"]
    reason: Annotated[str, Field(min_length=2, max_length=1500)]


class ImprovementUpdate(Input):
    hypothesis: Annotated[str, Field(min_length=1, max_length=1500)] | None = None
    owner: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    action: Annotated[str, Field(min_length=1, max_length=1500)] | None = None
    result: Annotated[str, Field(max_length=2000)] | None = None
    status: Literal["open", "verified", "reviewed", "archived"] | None = None


class SandboxRequest(Input):
    temperature_margin: Annotated[float, Field(ge=0.0, le=5.0)] | None = None
    spread_margin: Annotated[float, Field(ge=0.0, le=100.0)] | None = None
    yellow_windows: Annotated[int, Field(ge=1, le=6)] = engine._YELLOW_WINDOWS
    red_windows: Annotated[int, Field(ge=1, le=6)] = engine._RED_WINDOWS
    scenarios: list[ShortText] | None = None
    extended_families: list[ShortText] | None = None


class ImportSource(Input):
    origin: Annotated[str, Field(max_length=200)] = ""
    version: Annotated[str, Field(max_length=100)] = ""
    obtained_on: Annotated[str, Field(max_length=50)] = ""
    usage_scope: Annotated[str, Field(max_length=200)] = ""
    verified: bool = False


class ImportPreviewInput(Input):
    filename: Annotated[str, Field(min_length=1, max_length=200)]
    content_base64: Annotated[str, Field(min_length=1)]
    mapping: dict[str, str] | None = None
    units: dict[str, str] | None = None
    sheet: ShortText | None = None
    source: ImportSource = Field(default_factory=ImportSource)


class ImportCommitInput(Input):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-fA-F]{64}$")]
    mapping: dict[str, str] | None = None
    units: dict[str, str] | None = None
    sheet: ShortText | None = None
    source: ImportSource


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


def _safe_filename(name: str) -> tuple[str, str]:
    base = Path(name).name
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_IMPORT_EXT:
        if ext in {".xls", ".xlsm"}:
            raise StoreError(422, "暂不支持旧版 Excel（.xls/.xlsm），请另存为 .xlsx 或 CSV")
        raise StoreError(422, "仅支持上传 .csv 或 .xlsx 文件")
    clean = re.sub(r"[^a-zA-Z0-9._\-\u4e00-\u9fff]", "_", base)
    return clean, ext


def create_app(database=None, *, transport=None, auto_tick=True, owner_chat_transport=None):
    use_accounts = os.environ.get("BATTERY_PASSWORD_LOGIN") == "1" or (
        database is None and not any(os.environ.get(k) for k in (
            "BATTERY_STAFF_TOKEN", "BATTERY_STAFF_ACCOUNTS", "BATTERY_OWNER_BINDINGS", "BATTERY_ANALYST_TOKEN"
        ))
    )
    demo_guide = os.environ.get("BATTERY_DEMO_GUIDE") == "1"
    database = database or os.environ.get("BATTERY_DB", "var/battery-demo.sqlite3")
    staging_dir = Path(database).parent / "import-staging"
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
        application.state.attachments = attachments.AttachmentService(store)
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
            await asyncio.to_thread(application.state.attachments.close)
            await asyncio.to_thread(store.close)

    application = FastAPI(title="电池安全预警平台", version="2.0.0", lifespan=lifespan,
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

        @application.post("/api/account/password/{area}")
        def change_password(area: Literal["staff", "owner"], request: Request, body: PasswordChangeInput):
            return accounts.change_password(request, area, body.current_password, body.new_password)

    def inject_flags(html: str, area: str | None = None) -> str:
        attrs = []
        if area:
            attrs.append(f'data-account-area="{area}"')
        if demo_guide:
            attrs.append('data-demo-guide="1"')
        if not attrs:
            return html
        return html.replace('<html lang="zh-CN"', '<html lang="zh-CN" ' + " ".join(attrs), 1)

    def workspace(request, area, filename):
        if not accounts:
            html = (ASSETS / filename).read_text(encoding="utf-8")
            return HTMLResponse(inject_flags(html)) if demo_guide else FileResponse(ASSETS / filename)
        template = filename if accounts.username(request, area) else "login.html"
        html = inject_flags((ASSETS / template).read_text(encoding="utf-8"), area)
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

    def auth_mode_label():
        if accounts:
            return "password"
        return "token" if ticket_access.employees else "demo"

    @application.get("/api/health")
    def health(request: Request):
        summary = get_store(request).ops_summary()
        return {
            "ok": True,
            "auth_mode": auth_mode_label(),
            "demo_guide": demo_guide,
            "replays": summary["replays"],
            "imported_replays": summary["imported_replays"],
        }

    api = "/api/battery"
    staff = APIRouter(prefix=api, dependencies=[Depends(require_staff)])
    owner = APIRouter(prefix="/api/owner")
    application.state.qwen = None
    vision_budget = qwen_vision.CallBudget(
        limit=int(os.environ.get("BATTERY_VISION_CALL_LIMIT", "8")),
        window=float(os.environ.get("BATTERY_VISION_WINDOW_SECONDS", "300")),
    )

    @staff.get("/qwen", dependencies=allow("admin"))
    def qwen_status():
        cfg = application.state.qwen
        return {"configured": bool(cfg), "model": cfg.model if cfg else "", "region": cfg.region if cfg else "beijing"}

    @staff.put("/qwen", dependencies=allow("admin"))
    def configure_qwen(body: qwen_vision.Settings):
        qwen_vision.test_key(body)
        application.state.qwen = body
        return qwen_status()

    @staff.delete("/qwen", dependencies=allow("admin"))
    def disconnect_qwen():
        application.state.qwen = None
        return qwen_status()

    @owner.get("/vision-status", dependencies=[Depends(owner_batteries)])
    def owner_vision_status():
        return {"configured": application.state.qwen is not None}

    @owner.post("/attachments/{aid}/vision")
    def read_with_qwen(aid: str, request: Request, batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        service = request.app.state.attachments
        owner_key = attachment_routes.owner_identity(request, accounts)
        with service.store.lock:
            row = service.owned(aid, batteries, owner_key, "battery_id,image")
        cfg = application.state.qwen
        if not cfg:
            raise HTTPException(503, "管理员尚未连接通义千问视觉模型。")
        retry_after = vision_budget.acquire(owner_key)
        if retry_after is not None:
            raise HTTPException(429, "识图请求过于频繁，请稍后再试。",
                                headers={**PRIVATE, "Retry-After": str(retry_after)})
        try:
            readings = qwen_vision.read(cfg, row["image"])
        finally:
            vision_budget.release(owner_key)
        with service.store.lock, service.store.db as db:
            db.execute("INSERT OR REPLACE INTO attachment_vision VALUES(?,?,?)",
                       (aid, cfg.model, json.dumps(readings, ensure_ascii=False)))
            merged = service.metadata(service.owned(aid, batteries, owner_key))
        return {"model": cfg.model, "readings": readings, "attachment": merged}

    @owner.get("/overview")
    def owner_overview(request: Request, batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        owner_key = attachment_routes.owner_identity(request, accounts)
        return get_store(request).owner_overview(batteries, owner_key=owner_key)

    @owner.get("/sites", dependencies=[Depends(owner_batteries)])
    def owner_sites(request: Request):
        return {"sites": get_store(request).owner_sites()}

    @owner.put("/batteries/{battery_id}/nickname")
    def set_owner_nickname(battery_id: str, body: OwnerNicknameInput, request: Request,
                           batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        owner_key = attachment_routes.owner_identity(request, accounts)
        return get_store(request).set_owner_nickname(owner_key, battery_id, body.nickname)

    @owner.get("/batteries/{battery_id}/chat-history")
    def get_owner_chat_history(battery_id: str, request: Request,
                               batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        owner_key = attachment_routes.owner_identity(request, accounts)
        return get_store(request).owner_chat_history(owner_key, battery_id)

    @owner.post("/batteries/{battery_id}/chat-history")
    def append_owner_chat_history(battery_id: str, body: OwnerChatAppendInput, request: Request,
                                  batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        owner_key = attachment_routes.owner_identity(request, accounts)
        return get_store(request).append_owner_chat(owner_key, battery_id, [e.model_dump() for e in body.entries])

    @owner.delete("/batteries/{battery_id}/chat-history")
    def clear_owner_chat_history(battery_id: str, request: Request,
                                 batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        owner_key = attachment_routes.owner_identity(request, accounts)
        return get_store(request).clear_owner_chat(owner_key, battery_id)

    def _run_owner_consult(battery_id: str, body: OwnerQuestion, request: Request, batteries: tuple[str, ...]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        store = get_store(request)
        owner_key = attachment_routes.owner_identity(request, accounts)
        overview = store.owner_overview([battery_id], owner_key=owner_key)
        if not overview["batteries"]:
            raise HTTPException(404, "暂无这辆车的回放。", headers=PRIVATE)
        aids = []
        for aid in (*body.attachment_ids, *([body.attachment_id] if body.attachment_id else [])):
            if aid and aid not in aids:
                aids.append(aid)
        photos = []
        for aid in aids:
            ctx = owner_chat.photo_context(request.app.state.attachments, aid, battery_id, owner_key)
            with store.lock:
                record = store.db.execute("SELECT readings FROM attachment_vision WHERE attachment_id=?",
                                          (aid,)).fetchone()
            if record is not None and ctx["核对状态"] == "待车主核对":
                ctx["千问读数"] = json.loads(record["readings"])
            photos.append(ctx)
        photo = photos[-1] if photos else None
        sites = store.owner_sites()
        result = owner_chat.consult(
            overview,
            body.question,
            [turn.model_dump() for turn in body.history],
            photo,
            transport=owner_chat_transport,
            qwen=application.state.qwen,
            cloud_only=False,
            sites=sites,
            photos=photos,
        )
        if body.persist:
            meta = {
                key: result[key]
                for key in ("source", "as_of", "warning", "action", "ticket_id", "event_id", "mode", "reason",
                            "cards", "actions", "followups", "emergency_steps", "basis", "feedback_draft")
                if key in result
            }
            user_meta = {"attachment_ids": aids} if aids else {}
            store.append_owner_chat(owner_key, battery_id, [
                {"role": "user", "content": body.question, "meta": user_meta},
                {"role": "assistant", "content": result["answer"], "meta": meta},
            ])
        return result

    @owner.post("/batteries/{battery_id}/assistant")
    def consult_owner(battery_id: str, body: OwnerQuestion, request: Request,
                      batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        return _run_owner_consult(battery_id, body, request, batteries)

    @owner.post("/batteries/{battery_id}/assistant/stream")
    async def consult_owner_stream(battery_id: str, body: OwnerQuestion, request: Request,
                                   batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        # Validate access and attachments before opening the SSE stream so 404/422 return proper HTTP status.
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        store = get_store(request)
        owner_key = attachment_routes.owner_identity(request, accounts)
        for aid in (*body.attachment_ids, *([body.attachment_id] if body.attachment_id else [])):
            if aid:
                with store.lock:
                    request.app.state.attachments.owned(aid, (battery_id,), owner_key, "battery_id")

        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async def event_generator():
            yield sse("status", {"phase": "正在核对本车状态与安全依据…"})
            try:
                result = await asyncio.to_thread(_run_owner_consult, battery_id, body, request, batteries)
            except HTTPException as exc:
                yield sse("error", {"status": exc.status_code, "detail": exc.detail})
                return
            except StoreError as exc:
                yield sse("error", {"status": exc.code, "detail": str(exc)})
                return
            except Exception:
                yield sse("error", {"status": 500, "detail": "服务处理中断，请重试。"})
                return
            if result.get("warning"):
                yield sse("warning", {"warning": result["warning"], "emergency_steps": result.get("emergency_steps", [])})
            text = result.get("answer") or ""
            chunk_size = 8
            for idx in range(0, len(text), chunk_size):
                if await request.is_disconnected():
                    return
                yield sse("delta", {"text": text[idx:idx + chunk_size]})
                if idx + chunk_size < len(text):
                    await asyncio.sleep(0.015)
            yield sse("done", result)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={**PRIVATE, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @owner.post("/batteries/{battery_id}/feedback", status_code=201)
    def submit_feedback(battery_id: str, body: FeedbackInput, request: Request,
                        batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if battery_id not in batteries:
            raise HTTPException(404, "找不到绑定电池。", headers=PRIVATE)
        if body.attachments:
            attachment_routes.check_owner_refs(request, accounts, batteries, body.attachments)
        return get_store(request).submit_feedback(battery_id, body.model_dump())

    @owner.post("/feedback/{fid}/action")
    def owner_feedback_action(fid: str, body: OwnerFeedbackAction, request: Request,
                              batteries: Annotated[tuple[str, ...], Depends(owner_batteries)]):
        if body.attachments:
            attachment_routes.check_owner_refs(request, accounts, batteries, body.attachments)
        return get_store(request).owner_feedback_action(batteries, fid, **body.model_dump())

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
    def session(request: Request, employee: StaffIdentity):
        info = employee.public()
        info["account_mode"] = bool(accounts)
        info["demo_guide"] = demo_guide
        if accounts:
            info["username"] = accounts.username(request, "staff")
        return info

    @staff.get("/ops/status", dependencies=allow("admin"))
    def ops_status(request: Request):
        model_info = request.app.state.model.public()
        return {
            "auth_mode": auth_mode_label(),
            "demo_guide": demo_guide,
            "account_count": len(ROSTER) if accounts else len(ticket_access.employees) + len(ticket_access.owners),
            "model": model_info,
            "counts": get_store(request).ops_summary(),
        }

    @staff.get("/replays", dependencies=allow("analysis", "service", "quality", "engineering", "admin"))
    def replays(request: Request):
        return {"replays": get_store(request).list_replays()}

    @staff.get("/state")
    def state(request: Request, employee: StaffIdentity, battery_id: str | None = None, replay_id: str | None = None):
        if employee.role == "admin":
            view = get_store(request).workbench_state(None, replay_id, site=None, controls=False)
            view["model_available"] = request.app.state.model.public()["configured"]
            return view
        if employee.role not in ("analysis", "demo"):
            return get_store(request).workbench_state(battery_id, replay_id, site=employee.site,
                                                      controls=employee.can_control_replay)
        view = get_store(request).state(battery_id, replay_id)
        view["handoffs"] = get_store(request).analysis_handoffs()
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

    @staff.get("/model", dependencies=allow("admin"))
    def model(request: Request):
        return request.app.state.model.public()

    @staff.put("/model", dependencies=allow("admin"))
    def save_model(request: Request, body: ModelSettings):
        return request.app.state.model.save(body.endpoint, body.protocol, body.model, body.token)

    @staff.delete("/model", dependencies=allow("admin"))
    def clear_model(request: Request):
        return request.app.state.model.clear()

    @staff.post("/model/test", dependencies=allow("admin"))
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

    @staff.post("/events/{event_id}/request", dependencies=allow("analysis"))
    def request_review(request: Request, event_id: str, employee: StaffIdentity,
                       body: EventReviewRequest | None = None):
        source = "analyst" if employee.role == "analysis" else "rule"
        note = body.note if body else ""
        return get_store(request).request_ticket(event_id, source=source, note=note, analyst_view=employee.role == "analysis")

    @staff.get("/leads", dependencies=allow("analysis", "service"))
    def leads(request: Request, employee: StaffIdentity, replay_id: str | None = None):
        if employee.site is not None:
            raise HTTPException(403, "仅分析岗与售后调度可查看预测复核线索。", headers=PRIVATE)
        return {"leads": get_store(request).list_leads(replay_id)}

    @staff.post("/leads", status_code=201, dependencies=allow("analysis"))
    def create_lead(request: Request, body: LeadCreate):
        return get_store(request).create_lead(body.replay_id, body.battery_id, body.window_index, body.note)

    @staff.patch("/leads/{lead_id}", dependencies=[Depends(control_access)])
    def update_lead(request: Request, lead_id: str, body: LeadUpdate, employee: StaffIdentity):
        operator = accounts.username(request, "staff") if accounts else ("模拟调度" if employee.role == "demo" else "售后调度")
        return get_store(request).update_lead(lead_id, operator=operator, **body.model_dump())

    @staff.get("/feedback/pending-count", dependencies=[Depends(control_access)])
    def pending_feedback_count(request: Request, response: Response):
        response.headers.update(PRIVATE)
        return {"pending": get_store(request).pending_feedback_count()}

    @staff.get("/feedback", dependencies=[Depends(control_access)])
    def feedback_inbox(request: Request):
        return get_store(request).feedback_inbox()

    @staff.post("/feedback/{fid}/reply", dependencies=[Depends(control_access)])
    def reply_feedback(fid: str, body: FeedbackAnswer, request: Request):
        return get_store(request).answer_feedback(fid, body.reply)

    @staff.post("/feedback/{fid}/escalate", status_code=201, dependencies=[Depends(control_access)])
    def escalate_feedback(fid: str, request: Request, body: FeedbackEscalation | None = None):
        return get_store(request).escalate_feedback_to_ticket(fid, body.ticket_id if body else None)

    @staff.get("/tickets", dependencies=allow("service"))
    def tickets(request: Request, employee: StaffIdentity, replay_id: str | None = None, scope: Literal["replay", "all"] = "replay"):
        if replay_id is not None and scope == "all":
            raise StoreError(422, "请按单次回放或全部回放查询工单")
        return get_store(request).tickets(replay_id, all_replays=scope == "all", site=employee.site,
                                          service_sites=ticket_access.service_sites)

    @staff.post("/tickets/{ticket_id}/action", dependencies=allow("service"))
    def ticket_action(request: Request, ticket_id: str, body: TicketAction, employee: StaffIdentity):
        if body.request_id == "created" or body.request_id.startswith(("upgrade-", "feedback-FB-")):
            raise StoreError(422, "请求 ID 使用了保留前缀")
        return get_store(request).ticket_action(ticket_id, body.model_dump(exclude_none=True), site=employee.site,
                                                service_sites=ticket_access.service_sites)

    @staff.get("/quality", dependencies=allow("quality", "engineering"))
    def quality(request: Request, employee: StaffIdentity, replay_id: str | None = None):
        return get_store(request).quality(replay_id, summary_only=employee.role == "engineering")

    def reviewer(request, employee):
        return (accounts.username(request, "staff") if accounts else employee.role) or employee.role

    @staff.patch("/quality/metadata", dependencies=allow("quality"))
    def quality_metadata(request: Request, body: QualityMetadata, employee: StaffIdentity):
        return quality_cases.verify_metadata(get_store(request), body.replay_id, body.battery_id,
                                             body.model_dump()["fields"], reviewer(request, employee))

    @staff.post("/quality/investigations", status_code=201, dependencies=allow("quality"))
    def investigate(request: Request, body: InvestigationInput, employee: StaffIdentity):
        return quality_cases.create_investigation(get_store(request), body.model_dump(), reviewer(request, employee))

    @staff.get("/quality/investigations/{id_}", dependencies=allow("quality", "engineering"))
    def investigation(request: Request, id_: str):
        store = get_store(request)
        with store.lock:
            return quality_cases.read_investigation(store, id_)

    @staff.post("/improvements/{id_}/experiments", status_code=201, dependencies=allow("engineering"))
    def create_experiment(request: Request, id_: str, body: ExperimentInput, employee: StaffIdentity):
        return quality_cases.run_experiment(get_store(request), id_, body.model_dump(), reviewer(request, employee))

    @staff.post("/engineering/experiments/{id_}/decision", dependencies=allow("engineering"))
    def decide_experiment(request: Request, id_: str, body: ExperimentDecision, employee: StaffIdentity):
        return quality_cases.decide(get_store(request), id_, body.model_dump(), reviewer(request, employee))

    @staff.get("/engineering/experiments/{id_}/report", dependencies=allow("engineering", "quality"))
    def experiment_archive(request: Request, id_: str, fmt: Literal["json","markdown"] = Query("json", alias="format")):
        record = quality_cases.experiment(get_store(request), id_)
        if fmt == "json":
            return JSONResponse(record, headers=PRIVATE)
        return PlainTextResponse(quality_cases.markdown(record), media_type="text/markdown", headers=PRIVATE)

    @staff.get("/improvements", dependencies=allow("quality", "engineering"))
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
        if source["scenario"] not in engine.SCENARIOS:
            raise StoreError(409, "导入回放缺少独立真值，请使用冻结调查的独立仿真实验。")
        results = compare(source["scenario"], source["seed"])
        return store.save_comparison(improvement_id, results)

    @staff.post("/improvements/{improvement_id}/sandbox", dependencies=allow("engineering"))
    def compare_sandbox(request: Request, improvement_id: str, body: SandboxRequest):
        store = get_store(request)
        source = store.comparison_input(improvement_id)
        run_result = sandbox.run_sandbox(
            source["scenario"], source["seed"],
            temperature_margin=body.temperature_margin,
            spread_margin=body.spread_margin,
            yellow_windows=body.yellow_windows,
            red_windows=body.red_windows,
            scenarios=body.scenarios,
            extended_families=body.extended_families,
        )
        return store.save_sandbox_run(improvement_id, run_result)

    @staff.get("/improvements/{improvement_id}/report", dependencies=allow("quality", "engineering"))
    def improvement_report(request: Request, improvement_id: str,
                           fmt: Literal["markdown", "json"] = Query("markdown", alias="format")):
        store = get_store(request)
        record = store.improvement(improvement_id)
        source = store.comparison_input(improvement_id)
        quality_view = store.quality(source["replay_id"], summary_only=True)
        dashboard = sandbox.blind_test_dashboard()
        if fmt == "json":
            return {
                "improvement": record,
                "rules": sandbox.rule_profile_details(),
                "quality": quality_view,
                "blind_test": dashboard,
            }
        md = sandbox.export_improvement_markdown(record, quality_view, dashboard)
        return PlainTextResponse(md, media_type="text/markdown; charset=utf-8", headers={
            **PRIVATE,
            "Content-Disposition": f'attachment; filename="{improvement_id}-report.md"',
        })

    @staff.get("/engineering/rules", dependencies=allow("engineering", "quality"))
    def engineering_rules():
        return sandbox.rule_profile_details()

    @staff.get("/engineering/blind-test", dependencies=allow("engineering", "quality", "analysis"))
    def engineering_blind_test():
        return sandbox.blind_test_dashboard()

    def _stage_path(sha256: str) -> Path | None:
        if not staging_dir.is_dir():
            return None
        for ext in ALLOWED_IMPORT_EXT:
            candidate = staging_dir / f"{sha256.lower()}{ext}"
            if candidate.is_file():
                return candidate
        return None

    @staff.post("/import/preview", dependencies=allow("analysis", "admin"))
    def import_preview(body: ImportPreviewInput):
        clean_name, ext = _safe_filename(body.filename)
        try:
            raw = base64.b64decode(body.content_base64, validate=True)
        except Exception:
            raise StoreError(422, "文件内容编码无效，请重新选择文件。") from None
        if not raw or len(raw) > MAX_IMPORT_BYTES:
            raise StoreError(422, "文件不能为空且大小不得超过 10 MB。")
        digest = hashlib.sha256(raw).hexdigest()
        staging_dir.mkdir(parents=True, exist_ok=True)
        staged = staging_dir / f"{digest}{ext}"
        staged.write_bytes(raw)
        meta_path = staging_dir / f"{digest}.name"
        meta_path.write_text(clean_name, encoding="utf-8")
        try:
            report = ingest.preview(staged, mapping=body.mapping, source=body.source.model_dump(),
                                    units=body.units, sheet=body.sheet)
            report["file"]["name"] = clean_name
            spots = ingest.spot_check(staged, mapping=body.mapping, units=body.units, sheet=body.sheet) if report["report"]["accepted"] else []
        except ingest.IngestError as error:
            raise StoreError(422, str(error)) from None
        return {**report, "spot_check": spots}

    @staff.post("/import/commit", status_code=201, dependencies=allow("analysis", "admin"))
    def import_commit(request: Request, body: ImportCommitInput, employee: StaffIdentity):
        sha = body.sha256.lower()
        staged = _stage_path(sha)
        if staged is None:
            raise StoreError(404, "未找到对应的导入预览文件，请先重新预览。")
        actual_sha = hashlib.sha256(staged.read_bytes()).hexdigest()
        if actual_sha != sha:
            raise StoreError(409, "导入文件哈希校验不一致，已拒绝提交。")
        meta_path = staging_dir / f"{sha}.name"
        orig_name = meta_path.read_text(encoding="utf-8").strip() if meta_path.is_file() else staged.name
        source_dict = body.source.model_dump()
        try:
            report = ingest.preview(staged, mapping=body.mapping, source=source_dict,
                                    units=body.units, sheet=body.sheet)
            report["file"]["name"] = orig_name
        except ingest.IngestError as error:
            raise StoreError(422, str(error)) from None
        if report["status"] != "ready":
            raise StoreError(
                422,
                f"当前导入状态为 {report['status']}（原因：{'、'.join(report['status_reasons']) or '未知'}），"
                "仅 ready 状态可提交入库。",
            )
        frames = ingest.load_frames(staged, mapping=body.mapping, units=body.units, sheet=body.sheet)
        spots = ingest.spot_check(staged, mapping=body.mapping, units=body.units, sheet=body.sheet)
        actor = accounts.username(request, "staff") if accounts else employee.role
        return get_store(request).commit_import(frames, report, spots, source_dict, actor or employee.role)

    @staff.get("/imports", dependencies=allow("analysis", "admin"))
    def list_imports(request: Request):
        return {"imports": get_store(request).list_imports()}

    attachment_routes.register(owner, staff, owner_batteries, require_staff, accounts)
    application.include_router(staff)
    application.include_router(owner)

    @application.get("/platform", include_in_schema=False)
    def platform_homepage():
        html = (ASSETS / "platform.html").read_text(encoding="utf-8")
        return HTMLResponse(inject_flags(html)) if demo_guide else FileResponse(ASSETS / "platform.html")

    @application.get("/owner", include_in_schema=False)
    def owner_homepage(request: Request):
        return workspace(request, "owner", "owner.html")

    @application.get("/console", include_in_schema=False)
    @application.get("/", include_in_schema=False)
    def homepage(request: Request):
        if accounts and request.url.path == "/":
            html = (ASSETS / "platform.html").read_text(encoding="utf-8")
            return HTMLResponse(inject_flags(html)) if demo_guide else FileResponse(ASSETS / "platform.html")
        return workspace(request, "staff", "index.html")

    @application.get("/qwen", include_in_schema=False)
    def qwen_settings_page(request: Request):
        return workspace(request, "staff", "qwen.html")

    application.mount("/static", StaticFiles(directory=ASSETS, check_dir=False), name="static")
    return application


app = create_app()
