"""Launch the local demonstration with Python 3.12."""

import argparse
import getpass
import json
import os

import uvicorn


def read_key(prompt, parser):
    key = getpass.getpass(prompt)
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        parser.error("请输入非空且不含空格的可见 ASCII 凭据")
    return key


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="启动电池安全预警演示。车主网页入口 /owner，员工后台入口 /console，综合演示入口 /。"
    )
    parser.add_argument("--port", type=int, default=8787, help="本地 HTTP 端口")
    parser.add_argument("--analyst", action="store_true", help="在本次启动时设置分析岗访问凭据")
    parser.add_argument("--tickets", action="store_true", help="使用一份员工凭据和独立的车主凭据联调网页工单")
    parser.add_argument("--staff-roles", action="store_true", help="按员工岗位、网点和绑定电池设置独立凭据，验收车主网页与员工后台")
    parser.add_argument("--owner-batteries", nargs="+", metavar="ID",
                        help="首次交互设置的车主绑定电池，默认 A01")
    config = parser.parse_args()
    use_roles = config.staff_roles or "BATTERY_STAFF_ACCOUNTS" in os.environ
    if use_roles and "BATTERY_STAFF_TOKEN" in os.environ:
        parser.error("岗位模式使用 BATTERY_STAFF_ACCOUNTS，请先清除通用员工凭据 BATTERY_STAFF_TOKEN")
    if use_roles:
        os.environ.setdefault("BATTERY_DB", "var/battery-role-demo.sqlite3")
    if config.analyst and not use_roles and not os.environ.get("BATTERY_ANALYST_TOKEN"):
        os.environ["BATTERY_ANALYST_TOKEN"] = read_key("设置分析岗凭据（输入隐藏）: ", parser)
    if config.tickets or config.staff_roles:
        if use_roles and "BATTERY_STAFF_ACCOUNTS" not in os.environ:
            accounts = []
            for label, role, site in [
                ("分析岗", "analysis", None), ("售后调度", "service", None),
                ("城北服务站", "service", "north"), ("城东服务站", "service", "east"),
                ("质量岗", "quality", None), ("研发岗", "engineering", None),
            ]:
                account = {"role": role, "token": read_key(f"设置{label}的独立凭据（输入隐藏）: ", parser)}
                if site:
                    account["site"] = site
                accounts.append(account)
            os.environ["BATTERY_STAFF_ACCOUNTS"] = json.dumps(accounts)
        elif not use_roles and not os.environ.get("BATTERY_STAFF_TOKEN"):
            os.environ["BATTERY_STAFF_TOKEN"] = read_key("设置员工后台凭据（输入隐藏）: ", parser)
        if not os.environ.get("BATTERY_OWNER_BINDINGS"):
            bindings = []
            groups = [config.owner_batteries or ["A01"]]
            if use_roles and not config.owner_batteries:
                groups.append(["B01"])
            for batteries in groups:
                token = read_key(f"为车主电池 {', '.join(batteries)} 设置独立凭据（输入隐藏）: ", parser)
                bindings.append({"token": token, "batteries": batteries})
            os.environ["BATTERY_OWNER_BINDINGS"] = json.dumps(bindings)
    uvicorn.run("battery_demo.app:app", host="127.0.0.1", port=config.port, workers=1)
