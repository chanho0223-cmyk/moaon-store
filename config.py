"""모아온 단골매장 — 설정."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INSTANCE_DIR = Path(os.environ.get("MOAON_INSTANCE", BASE_DIR / "instance"))


def _secret_key() -> str:
    env = os.environ.get("MOAON_SECRET_KEY")
    if env:
        return env
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    key_file = INSTANCE_DIR / "secret_key"
    if key_file.exists():
        return key_file.read_text().strip()
    key = secrets.token_hex(32)
    key_file.write_text(key)
    return key


class Config:
    SECRET_KEY = _secret_key()
    DATABASE = os.environ.get("MOAON_DATABASE", str(INSTANCE_DIR / "moaon.sqlite3"))
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024  # 8MB
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("MOAON_COOKIE_SECURE", "0") == "1"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14

    # 개발 편의: 인증번호를 화면/로그에 표시. 운영에서는 반드시 0.
    DEV_SHOW_OTP = os.environ.get("MOAON_DEV_OTP", "1") == "1"
    BASE_URL = os.environ.get("MOAON_BASE_URL", "").rstrip("/")

    SMS_PROVIDER = os.environ.get("MOAON_SMS_PROVIDER", "console")
    SMS_SENDER = os.environ.get("MOAON_SMS_SENDER", "모아온")

    # 로그인·OTP 제한
    LOGIN_MAX_FAILURES = 5
    LOGIN_WINDOW_MINUTES = 10
    OTP_TTL_SECONDS = 180
    OTP_RESEND_SECONDS = 30
    OTP_MAX_ATTEMPTS = 5

    AUTO_SEED = os.environ.get("MOAON_AUTO_SEED", "1") == "1"
    ENV_NAME = os.environ.get("MOAON_ENV", "development")
    PREFERRED_URL_SCHEME = "https" if ENV_NAME == "production" else "http"
    TRUST_PROXY = os.environ.get("MOAON_TRUST_PROXY", "0") == "1"
