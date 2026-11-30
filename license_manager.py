import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

DURATION_DAYS = (7, 14, 28, 56, 112, 168, 224, 280, 336, 365)
DEMO_SECONDS = 60 * 60
LICENSE_SALT = b"FishBot-Local-License-v1"


def signature(days, nonce):
    payload = f"FB1|{days}|{nonce}".encode("ascii")
    digest = hmac.new(LICENSE_SALT, payload, hashlib.sha256).digest()[:10]
    return base64.b32encode(digest).decode("ascii").rstrip("=")


def generate_key(days):
    days = int(days)
    if days not in DURATION_DAYS:
        raise ValueError("Недопустимый срок лицензии")
    nonce = secrets.token_hex(4).upper()
    code = signature(days, nonce)
    groups = [nonce[:4], nonce[4:], code[:4], code[4:8], code[8:12], code[12:16]]
    return f"FB{days}-" + "-".join(groups)


def key_days(key):
    try:
        parts = key.strip().upper().split("-")
        if len(parts) != 7 or not parts[0].startswith("FB"):
            return None
        days = int(parts[0][2:])
        if days not in DURATION_DAYS:
            return None
        nonce = "".join(parts[1:3])
        if len(nonce) != 8 or "".join(parts[3:]) != signature(days, nonce):
            return None
        return days
    except (ValueError, TypeError, AttributeError):
        return None


class LicenseManager:
    def __init__(self):
        base = os.environ.get("FISHBOT_CONFIG_DIR")
        directory = Path(base) if base else Path(os.environ.get("APPDATA", str(Path.home()))) / "FishBot"
        self.path = directory / "license.json"
        self.activated_until = 0.0
        self.key = ""
        self.demo_used = 0.0
        self.session_started = None
        self.load()

    def load(self):
        try:
            with self.path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            self.activated_until = float(data.get("activated_until", 0))
            self.key = str(data.get("key", ""))
            self.demo_used = max(0.0, float(data.get("demo_used", 0)))
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump({
                "activated_until": self.activated_until,
                "key": self.key,
                "demo_used": self.demo_used,
            }, file, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)

    def activate(self, key):
        days = key_days(key)
        if days is None:
            return None
        now = time.time()
        self.activated_until = max(now, self.activated_until) + days * 86400
        self.key = key.strip().upper()
        self.save()
        return self.activated_until

    def start_session(self):
        if self.session_started is None:
            self.session_started = time.time()

    def checkpoint(self):
        if self.session_started is None:
            return
        now = time.time()
        if self.activated_until <= now:
            self.demo_used += max(0.0, now - self.session_started)
        self.session_started = now
        self.save()

    def end_session(self):
        self.checkpoint()
        self.session_started = None
        self.save()

    def remaining_seconds(self):
        now = time.time()
        if self.activated_until > now:
            return self.activated_until - now
        elapsed = max(0.0, now - self.session_started) if self.session_started else 0.0
        return max(0.0, DEMO_SECONDS - self.demo_used - elapsed)

    def can_start(self):
        return self.remaining_seconds() > 0
