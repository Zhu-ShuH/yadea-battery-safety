"""Run the installed local chat model alongside a desktop demo process."""

import os
import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[1] / "var" / "owner-llm"


@contextmanager
def installed_owner_chat():
    """An explicitly configured inference server is managed by its operator."""
    previous_port = os.environ.get("BATTERY_OWNER_CHAT_PORT")
    if previous_port and previous_port.strip():
        yield
        return
    server = BUNDLE / "runtime" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    model = BUNDLE / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not (server.is_file() and model.is_file()):
        yield
        return

    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        worker = subprocess.Popen(
            [str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
             "-a", os.environ.get("BATTERY_OWNER_CHAT_MODEL") or "battery-owner-qwen",
             "-c", "8192", "-np", "1", "-t", "6",
             "--device", "none", "-ngl", "0",
             "--offline", "--no-ui", "--no-slots", "--no-agent",
             "--cors-origins", "localhost", "--no-cors-credentials", "--log-disable"],
            cwd=server.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        print("本地对话模型启动失败，车主服务将使用本车资料作答。", flush=True)
        yield
        return

    os.environ["BATTERY_OWNER_CHAT_PORT"] = str(port)
    try:
        yield
    finally:
        if previous_port is None:
            os.environ.pop("BATTERY_OWNER_CHAT_PORT", None)
        else:
            os.environ["BATTERY_OWNER_CHAT_PORT"] = previous_port
        if worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=5)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
