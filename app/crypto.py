"""凭据保险箱：设备管理密码、会话令牌、API Key 一律 AES-256-GCM 加密落盘。"""
import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config


class Vault:
    def __init__(self, path: str):
        self.path = path
        self._key = self._load()

    @property
    def raw(self) -> bytes:
        """供 HMAC 签 Cookie 复用同一份密钥材料。"""
        return self._key

    def _load(self) -> bytes:
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                data = f.read()
            if len(data) == 32:
                return data
        key = AESGCM.generate_key(bit_length=256)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
        return key

    def encrypt(self, plain: str | None) -> str:
        if not plain:
            return ""
        nonce = os.urandom(12)
        ct = AESGCM(self._key).encrypt(nonce, plain.encode("utf-8"), None)
        return base64.urlsafe_b64encode(nonce + ct).decode("ascii")

    def decrypt(self, blob: str | None) -> str:
        if not blob:
            return ""
        raw = base64.urlsafe_b64decode(blob.encode("ascii"))
        return AESGCM(self._key).decrypt(raw[:12], raw[12:], None).decode("utf-8")


vault = Vault(config.KEY_PATH)
