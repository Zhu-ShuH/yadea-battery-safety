import os
from unittest.mock import Mock

import pytest

from battery_demo import chat_runtime


@pytest.mark.parametrize("original_port", [None, ""])
def test_installed_model_lives_with_the_demo(tmp_path, monkeypatch, original_port):
    monkeypatch.setattr(chat_runtime, "BUNDLE", tmp_path)
    monkeypatch.delenv("BATTERY_OWNER_CHAT_PORT", raising=False)
    if original_port is not None:
        monkeypatch.setenv("BATTERY_OWNER_CHAT_PORT", original_port)
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime" / ("llama-server.exe" if os.name == "nt" else "llama-server")).touch()
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf").touch()
    worker = Mock()
    worker.poll.return_value = None
    start = Mock(return_value=worker)
    monkeypatch.setattr(chat_runtime.subprocess, "Popen", start)
    with pytest.raises(RuntimeError):
        with chat_runtime.installed_owner_chat():
            args = start.call_args.args[0]
            assert args[args.index("--port") + 1] == os.environ["BATTERY_OWNER_CHAT_PORT"]
            assert args[args.index("--host") + 1] == "127.0.0.1"
            raise RuntimeError("application exited")
    assert os.environ.get("BATTERY_OWNER_CHAT_PORT") == original_port
    worker.terminate.assert_called_once()
    worker.wait.assert_called_once()


def test_missing_or_independently_managed_model(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_runtime, "BUNDLE", tmp_path)
    monkeypatch.delenv("BATTERY_OWNER_CHAT_PORT", raising=False)
    start = Mock()
    monkeypatch.setattr(chat_runtime.subprocess, "Popen", start)
    with chat_runtime.installed_owner_chat():
        assert "BATTERY_OWNER_CHAT_PORT" not in os.environ
    monkeypatch.setenv("BATTERY_OWNER_CHAT_PORT", "8098")
    with chat_runtime.installed_owner_chat():
        assert os.environ["BATTERY_OWNER_CHAT_PORT"] == "8098"
    start.assert_not_called()
