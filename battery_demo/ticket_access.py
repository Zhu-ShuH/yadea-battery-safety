"""Server-side credentials and battery bindings for the two-device demo."""

import hashlib
import json
import os
import re
from dataclasses import dataclass

from fastapi import HTTPException

from .store import SITES

PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Authorization"}
ROLES = ("analysis", "service", "quality", "engineering")
STAFF_ROLES = (*ROLES, "admin")


@dataclass(frozen=True)
class Employee:
    role: str
    site: str | None = None

    @property
    def can_control_replay(self):
        return self.role in ("demo", "service") and self.site is None

    @property
    def can_configure_model(self):
        return self.role in ("demo", "admin")

    @property
    def can_import_data(self):
        return self.role in ("demo", "analysis", "admin")

    def public(self):
        return {
            "role": self.role, "site": self.site,
            "views": ["user", *ROLES] if self.role == "demo" else [self.role],
            "can_control_replay": self.can_control_replay,
            "can_configure_model": self.can_configure_model,
            "can_import_data": self.can_import_data,
            "can_predict": self.role == "analysis",
        }

    def require(self, *roles):
        if self.role != "demo" and self.role not in roles:
            raise HTTPException(403, "本岗位无权执行此操作。", headers=PRIVATE)

    def require_control(self):
        if not self.can_control_replay:
            raise HTTPException(403, "本岗位无权控制演示回放。", headers=PRIVATE)


DEMO = Employee("demo")


def _digest(token):
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
        raise ValueError("工单凭据必须是非空且不含空格的可见 ASCII 字符")
    return hashlib.sha256(token.encode("ascii")).digest()


class TicketAccess:
    def __init__(self, *, ignore_environment=False):
        if ignore_environment:
            self.employees, self.owners, self.by_role = {}, {}, False
            return
        staff = os.environ.get("BATTERY_STAFF_TOKEN")
        accounts = os.environ.get("BATTERY_STAFF_ACCOUNTS")
        owners = os.environ.get("BATTERY_OWNER_BINDINGS")
        self.employees = {}
        self.owners = {}
        self.by_role = accounts is not None
        if staff is None and owners is None and accounts is None:
            return
        if accounts is not None and staff is not None:
            raise ValueError("BATTERY_STAFF_ACCOUNTS 与 BATTERY_STAFF_TOKEN 只能配置一个")
        if not (staff or accounts) or not owners:
            raise ValueError("工单联调需同时配置员工凭据和车主绑定")
        analyst = os.environ.get("BATTERY_ANALYST_TOKEN")
        used_keys = {_digest(analyst)} if analyst else set()

        def unique(token):
            key = _digest(token)
            if key in used_keys:
                raise ValueError("不同身份不能共用凭据")
            used_keys.add(key)
            return key

        if staff:
            self.employees[unique(staff)] = DEMO
        else:
            try:
                employees = json.loads(accounts)
            except ValueError:
                raise ValueError("BATTERY_STAFF_ACCOUNTS 需要 JSON 账户列表") from None
            if not isinstance(employees, list) or not employees:
                raise ValueError("至少需要一个员工岗位账户")
            sites = {site["id"] for site in SITES}
            for account in employees:
                if not isinstance(account, dict) or set(account) - {"token", "role", "site"}:
                    raise ValueError("员工账户字段为 token、role，可选 site")
                role, site = account.get("role"), account.get("site")
                if role not in STAFF_ROLES:
                    raise ValueError("员工岗位无效")
                if "site" in account and (role != "service" or not isinstance(site, str) or site not in sites):
                    raise ValueError("只有售后账户可绑定有效的模拟网点；调度中心省略 site")
                self.employees[unique(account.get("token"))] = Employee(role, site)
        assigned = set()
        try:
            bindings = json.loads(owners)
        except ValueError:
            raise ValueError("BATTERY_OWNER_BINDINGS 需要 JSON 账户列表") from None
        if not isinstance(bindings, list) or not bindings:
            raise ValueError("至少需要一组车主凭据及绑定电池")
        for account in bindings:
            if not isinstance(account, dict):
                raise ValueError("每个车主账户需要 token 和 batteries")
            key = unique(account.get("token"))
            packs = account.get("batteries")
            if (not isinstance(packs, list) or not packs or
                    not all(isinstance(pack, str) and pack.strip() == pack and pack for pack in packs) or
                    len(set(packs)) != len(packs) or assigned.intersection(packs)):
                raise ValueError("车主电池列表必须非空，且每块电池只能绑定一次")
            assigned.update(packs)
            self.owners[key] = tuple(packs)

    @property
    def service_sites(self):
        if not self.by_role:
            return SITES
        staffed = {employee.site for employee in self.employees.values() if employee.role == "service"}
        return [site for site in SITES if site["id"] in staffed]

    def authorize(self, credentials, role):
        if not self.employees:
            raise HTTPException(503, "请在服务器启动时启用并配置双端工单访问。", headers=PRIVATE)
        try:
            key = _digest(credentials.credentials if credentials else None)
        except ValueError:
            key = None
        if key in self.employees:
            if role == "staff":
                return self.employees[key]
        elif key in self.owners:
            if role == "owner":
                return self.owners[key]
        else:
            raise HTTPException(401, "请使用有效的访问凭据登录。",
                                headers={**PRIVATE, "WWW-Authenticate": 'Bearer realm="battery-tickets"'})
        raise HTTPException(403, "该凭据无权访问此工作区。", headers=PRIVATE)
