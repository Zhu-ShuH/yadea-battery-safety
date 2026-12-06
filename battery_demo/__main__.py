"""Launch the local demonstration with Python 3.12."""

import argparse
import getpass
import json
import os
from pathlib import Path

import uvicorn



def read_key(prompt, parser):
    key = getpass.getpass(prompt)
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        parser.error("请输入非空且不含空格的可见 ASCII 凭据")
    return key


def build_parser():
    parser = argparse.ArgumentParser(
        description="启动电池安全预警演示。默认使用账号密码登录（/platform、/owner、/console）；传 --staff-roles / --tickets / --analyst 可切回令牌兼容模式。"
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（真机联调可传 0.0.0.0）")
    parser.add_argument("--port", type=int, default=8787, help="本地 HTTP 端口")
    parser.add_argument("--analyst", action="store_true", help="令牌兼容模式：在本次启动时设置分析岗访问凭据")
    parser.add_argument("--tickets", action="store_true", help="令牌兼容模式：使用一份员工凭据和独立的车主凭据联调网页/APK 工单")
    parser.add_argument("--staff-roles", action="store_true", help="令牌兼容模式：按员工岗位、网点和绑定电池设置独立凭据")
    parser.add_argument("--owner-batteries", nargs="+", metavar="ID",
                        help="令牌兼容模式下首次交互设置的车主绑定电池，默认 A01")
    parser.add_argument("--demo-guide", action="store_true",
                        help="显式开启答辩三分钟脚本提示条（默认关闭，不绕过任何鉴权）")
    return parser


def configure_environment(config, parser, env=None):
    target = os.environ if env is None else env
    if config.demo_guide:
        target["BATTERY_DEMO_GUIDE"] = "1"
    token_env = any(target.get(k) for k in (
        "BATTERY_STAFF_TOKEN", "BATTERY_STAFF_ACCOUNTS", "BATTERY_OWNER_BINDINGS", "BATTERY_ANALYST_TOKEN"
    ))
    token_cli = bool(config.analyst or config.tickets or config.staff_roles)
    if token_cli or (token_env and target.get("BATTERY_PASSWORD_LOGIN") != "1"):
        target.pop("BATTERY_PASSWORD_LOGIN", None)
        use_roles = config.staff_roles or "BATTERY_STAFF_ACCOUNTS" in target
        if use_roles and "BATTERY_STAFF_TOKEN" in target:
            parser.error("岗位模式使用 BATTERY_STAFF_ACCOUNTS，请先清除通用员工凭据 BATTERY_STAFF_TOKEN")
        if use_roles:
            target.setdefault("BATTERY_DB", "var/battery-role-demo.sqlite3")
        else:
            target.setdefault("BATTERY_DB", "var/battery-demo.sqlite3")
        if config.analyst and not use_roles and not target.get("BATTERY_ANALYST_TOKEN"):
            target["BATTERY_ANALYST_TOKEN"] = read_key("设置分析岗凭据（输入隐藏）: ", parser)
        if config.tickets or config.staff_roles:
            if use_roles and "BATTERY_STAFF_ACCOUNTS" not in target:
                accounts = []
                for label, role, site in [
                    ("平台配置(admin)", "admin", None),
                    ("分析岗", "analysis", None), ("售后调度", "service", None),
                    ("城北服务站", "service", "north"), ("城东服务站", "service", "east"),
                    ("质量岗", "quality", None), ("研发岗", "engineering", None),
                ]:
                    account = {"role": role, "token": read_key(f"设置{label}的独立凭据（输入隐藏）: ", parser)}
                    if site:
                        account["site"] = site
                    accounts.append(account)
                target["BATTERY_STAFF_ACCOUNTS"] = json.dumps(accounts)
            elif not use_roles and not target.get("BATTERY_STAFF_TOKEN"):
                target["BATTERY_STAFF_TOKEN"] = read_key("设置员工后台凭据（输入隐藏）: ", parser)
            if not target.get("BATTERY_OWNER_BINDINGS"):
                bindings = []
                groups = [config.owner_batteries or ["A01"]]
                if use_roles and not config.owner_batteries:
                    groups.append(["B01"])
                for batteries in groups:
                    token = read_key(f"为车主电池 {', '.join(batteries)} 设置独立凭据（输入隐藏）: ", parser)
                    bindings.append({"token": token, "batteries": batteries})
                target["BATTERY_OWNER_BINDINGS"] = json.dumps(bindings)
        return "token"

    target["BATTERY_PASSWORD_LOGIN"] = "1"
    target.setdefault("BATTERY_DB", "var/battery-role-demo.sqlite3")
    return "password"


def print_startup_banner(host, port, mode, env=None):
    target = os.environ if env is None else env
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    base = f"http://{display_host}:{port}"
    db_path = Path(target.get("BATTERY_DB", "var/battery-demo.sqlite3"))
    lines = [
        "=" * 64,
        "电安卫士 · 电池安全 AI 风险预警平台（本地仿真环境）",
        f"访问入口: 门户 {base}/platform | 员工后台 {base}/console | 车主服务 {base}/owner",
        f"接口文档: {base}/api/docs | 健康检查: {base}/api/health",
        f"运行模式: {'账号密码会话（Cookie）' if mode == 'password' else 'Bearer 令牌兼容模式（支持交接脚本 / Android APK）'}",
        f"数据库路径: {db_path}",
    ]
    if mode == "password":
        account_dir = Path(target.get("BATTERY_ACCOUNT_DIR") or db_path.parent / "login")
        lines.append(f"首次登录密码文件: {account_dir / '首次登录.txt'}（默认初始密码 12345678，含 admin / 6业务岗 / 2车主账号）")
    if target.get("BATTERY_DEMO_GUIDE") == "1":
        lines.append("答辩提示条: 已开启（--demo-guide，仅提示脚本，不绕过任何鉴权）")
    lines.append("=" * 64)
    print("\n".join(lines), flush=True)


if __name__ == "__main__":
    parser = build_parser()
    config = parser.parse_args()
    mode = configure_environment(config, parser)
    print_startup_banner(config.host, config.port, mode)
    uvicorn.run("battery_demo.app:app", host=config.host, port=config.port, workers=1)
