"""Local configuration for the contest's user-supplied model endpoint."""

import os
from threading import RLock
from urllib.parse import urlsplit

from .insights import build_transport
from .store import StoreError

DEFAULT = {"endpoint": None, "protocol": "webhook", "model": ""}


def validate_endpoint(endpoint):
    try:
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or any(c.isspace() for c in endpoint)):
            raise ValueError
        if parsed.port is not None and parsed.port == 0:
            raise ValueError
    except ValueError as error:
        raise StoreError(422, "请填写完整的 HTTPS 接口地址，地址内请勿包含令牌或查询参数") from error


class ModelConnection:
    def __init__(self, store, injected=None):
        self.store = store
        self.injected = injected
        self.lock = RLock()
        saved = store.model_settings()
        self.source = "none"
        self.fields = DEFAULT.copy()
        self.token = None
        if saved is not None:
            self.fields = saved
            self.source = "local" if self.fields["endpoint"] else "none"
        elif endpoint := os.environ.get("BATTERY_MODEL_URL", "").strip():
            protocol = os.environ.get("BATTERY_MODEL_PROTOCOL", "webhook")
            model = os.environ.get("BATTERY_MODEL_NAME", "").strip()
            try:
                validate_endpoint(endpoint)
            except StoreError:
                return
            if protocol in {"webhook", "chat_completions"} and (protocol != "chat_completions" or model):
                self.source = "environment"
                self.fields = {"endpoint": endpoint, "protocol": protocol, "model": model}
                self.token = os.environ.get("BATTERY_MODEL_TOKEN") or None

    def public(self):
        with self.lock:
            return {"configured": bool(self.fields["endpoint"] or self.injected),
                    "source": self.source, **self.fields, "has_token": bool(self.token)}

    def save(self, endpoint, protocol, model, token):
        validate_endpoint(endpoint)
        if protocol == "chat_completions" and not model:
            raise StoreError(422, "兼容 Chat Completions 模式需要填写模型代码")
        if token and any(character.isspace() for character in token):
            raise StoreError(422, "令牌内请勿包含空格或换行")
        with self.lock:
            new = {"endpoint": endpoint, "protocol": protocol, "model": model}
            keep_token = endpoint == self.fields["endpoint"] and token is None
            self.store.save_model_settings(new)
            self.token = self.token if keep_token else (token or None)
            self.fields = new
            self.source = "local"
            return self.public()

    def clear(self):
        with self.lock:
            self.store.save_model_settings(DEFAULT)
            self.fields = DEFAULT.copy()
            self.source = "none"
            self.token = None
            return self.public()

    def transport(self):
        with self.lock:
            if self.injected:
                return self.injected
            if self.fields["endpoint"]:
                return build_transport(
                    self.fields["endpoint"], self.fields["protocol"], self.fields["model"], self.token
                )
            return None
