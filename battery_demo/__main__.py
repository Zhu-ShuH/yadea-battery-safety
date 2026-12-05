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
    os.environ["BATTERY_PASSWORD_LOGIN"] = "1"
    os.environ.setdefault("BATTERY_DB", "var/battery-role-demo.sqlite3")
    uvicorn.run("battery_demo.app:app", host="127.0.0.1", port=config.port, workers=1)
