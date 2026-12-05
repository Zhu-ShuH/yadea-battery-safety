"""Launch the local demonstration with Python 3.12."""

import argparse

import uvicorn


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动电池安全预警演示")
    parser.add_argument("--port", type=int, default=8787, help="本地 HTTP 端口")
    parser.add_argument("--host", type=str, default="127.0.0.1",
                        help="监听地址；真机联调时用 --host 0.0.0.0 供局域网手机访问")
    config = parser.parse_args()
    uvicorn.run("battery_demo.app:app", host=config.host, port=config.port, workers=1)
