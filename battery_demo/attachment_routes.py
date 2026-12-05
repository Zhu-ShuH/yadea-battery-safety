"""Authenticated owner uploads and current-assignee evidence access."""

import asyncio
import hashlib
from typing import Annotated

from fastapi import Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .attachments import FORMATS, MAX_BYTES, problem

RequestKey = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9._:-]+$")]
Value = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
PRIVATE_IMAGE = {
    "Cache-Control": "private, no-store",
    "Vary": "Authorization, Cookie",
    "X-Content-Type-Options": "nosniff",
}


class AttachmentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: RequestKey


class Confirmation(AttachmentAction):
    fields: dict[str, Value] = Field(default_factory=dict, max_length=16)


def owner_identity(request, accounts):
    if accounts:
        return accounts.username(request, "owner")
    # Explicit bearer mode has no separate account ID. Store a digest, never the credential.
    token = request.headers.get("authorization", "").partition(" ")[2]
    return hashlib.sha256(token.encode()).hexdigest()


def check_owner_refs(request, accounts, batteries, refs):
    if refs:
        service = request.app.state.attachments
        with service.store.lock:
            for ref in refs:
                service.owned(ref.id, batteries, owner_identity(request, accounts), "battery_id")


def register(owner, staff, owner_batteries, require_staff, accounts):
    OwnerBatteries = Annotated[tuple[str, ...], Depends(owner_batteries)]
    Staff = Annotated[object, Depends(require_staff)]

    @owner.post("/batteries/{battery_id}/attachments", status_code=202)
    async def upload(
        battery_id: str,
        request_id: Annotated[RequestKey, Query()],
        request: Request,
        batteries: OwnerBatteries,
    ):
        if battery_id not in batteries:
            raise problem(404, "找不到绑定电池。")
        mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if mime not in FORMATS.values():
            raise problem(415, "仅支持 JPEG、PNG、WebP 图片。")
        length = request.headers.get("content-length", "")
        if length.isdecimal() and int(length) > MAX_BYTES:
            raise problem(413, "图片超过 10 MiB。")
        source = bytearray()
        async for chunk in request.stream():
            if len(source) + len(chunk) > MAX_BYTES:
                raise problem(413, "图片超过 10 MiB。")
            source.extend(chunk)
        if not source:
            raise problem(422, "图片为空。")
        return await asyncio.to_thread(
            request.app.state.attachments.upload,
            battery_id,
            owner_identity(request, accounts),
            request_id,
            mime,
            bytes(source),
        )

    @owner.get("/batteries/{battery_id}/attachments/by-request/{request_id}")
    def by_request(battery_id: str, request_id: str, request: Request, batteries: OwnerBatteries):
        if battery_id not in batteries:
            raise problem(404, "找不到绑定电池。")
        service = request.app.state.attachments
        with service.store.lock:
            return service.metadata(service.find(battery_id, owner_identity(request, accounts), request_id))

    @owner.get("/attachments/{aid}")
    def get(aid: str, request: Request, batteries: OwnerBatteries):
        service = request.app.state.attachments
        with service.store.lock:
            return service.metadata(service.owned(aid, batteries, owner_identity(request, accounts)))

    @owner.get("/attachments/{aid}/image")
    def owner_image(aid: str, request: Request, batteries: OwnerBatteries):
        service = request.app.state.attachments
        with service.store.lock:
            row = service.owned(aid, batteries, owner_identity(request, accounts), "battery_id,mime,image")
        return Response(content=row["image"], media_type=row["mime"], headers=PRIVATE_IMAGE)

    @owner.post("/attachments/{aid}/confirm")
    def confirm(aid: str, body: Confirmation, request: Request, batteries: OwnerBatteries):
        return request.app.state.attachments.confirm(
            aid, batteries, owner_identity(request, accounts), body.request_id, body.fields
        )

    @owner.post("/attachments/{aid}/retry", status_code=202)
    def retry(aid: str, body: AttachmentAction, request: Request, batteries: OwnerBatteries):
        return request.app.state.attachments.retry(
            aid, batteries, owner_identity(request, accounts), body.request_id
        )

    @staff.get("/tickets/{ticket_id}/attachments/{aid}/image")
    def ticket_image(ticket_id: str, aid: str, request: Request, employee: Staff):
        employee.require("service")
        store = request.app.state.store
        with store.lock:
            row = store.db.execute(
                """SELECT a.mime,a.image FROM tickets t JOIN owner_feedback f ON f.ticket_id=t.id
                   JOIN feedback_attachment_links l ON l.feedback_id=f.id
                   JOIN owner_attachments a ON a.id=l.attachment_id
                   WHERE t.id=? AND a.id=? AND (? IS NULL OR t.site=?)""",
                (ticket_id, aid, employee.site, employee.site),
            ).fetchone()
        if not row:
            raise problem(404, "找不到此工单材料。")
        return Response(content=row["image"], media_type=row["mime"], headers=PRIVATE_IMAGE)

    @staff.get("/feedback/{fid}/attachments/{aid}/image")
    def dispatch_image(fid: str, aid: str, request: Request, employee: Staff):
        employee.require_control()
        store = request.app.state.store
        with store.lock:
            row = store.db.execute(
                """SELECT a.mime,a.image FROM feedback_attachment_links l JOIN owner_attachments a ON a.id=l.attachment_id
                   WHERE l.feedback_id=? AND l.attachment_id=?""",
                (fid, aid),
            ).fetchone()
        if not row:
            raise problem(404, "找不到此反馈材料。")
        return Response(content=row["image"], media_type=row["mime"], headers=PRIVATE_IMAGE)
