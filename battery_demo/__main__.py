"""Launch the local demonstration with Python 3.12."""

import argparse

import uvicorn


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动电池安全预警演示")
    parser.add_argument("--port", type=int, default=8787, help="本地 HTTP 端口")
    config = parser.parse_args()
    uvicorn.run("battery_demo.app:app", host="127.0.0.1", port=config.port, workers=1)
