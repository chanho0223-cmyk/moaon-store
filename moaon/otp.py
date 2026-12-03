"""인증번호(OTP) 발급·검증. 실제 문자는 SMS 공급자(개발: 콘솔)로 보낸다."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from flask import current_app

from .db import execute, query
from .sms import get_provider
from .utils import now_kst, utc_iso


def _hash(phone: str, code: str) -> str:
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def request_otp(phone: str, purpose: str, store_id: int | None = None) -> tuple[bool, str, str | None]:
    """(성공여부, 메시지, 개발모드 표시용 코드)"""
    cfg = current_app.config
    last = query(
        """SELECT created_at FROM otp_codes WHERE phone = ? AND purpose = ?
           ORDER BY id DESC LIMIT 1""", (phone, purpose), one=True)
    if last:
        from .utils import parse_db_dt
        dt = parse_db_dt(last["created_at"])
        if dt and (now_kst() - dt.astimezone(now_kst().tzinfo)).total_seconds() < cfg["OTP_RESEND_SECONDS"]:
            remain = int(cfg["OTP_RESEND_SECONDS"] - (now_kst() - dt.astimezone(now_kst().tzinfo)).total_seconds())
            return False, f"인증번호를 방금 보냈습니다. {max(1, remain)}초 후 다시 요청해 주세요.", None

    code = f"{secrets.randbelow(1_000_000):06d}"
    expires = now_kst() + timedelta(seconds=cfg["OTP_TTL_SECONDS"])
    execute(
        """INSERT INTO otp_codes (phone, purpose, store_id, code_hash, expires_at, ip)
           VALUES (?,?,?,?,?,?)""",
        (phone, purpose, store_id, _hash(phone, code), utc_iso(expires), ""))
    body = f"[모아온] 인증번호는 {code} 입니다. {cfg['OTP_TTL_SECONDS'] // 60}분 안에 입력해 주세요."
    ok, _msg_id, _err = get_provider().send(phone, body, kind="auth")
    shown = code if cfg["DEV_SHOW_OTP"] else None
    if not ok:
        return True, "인증번호를 보냈습니다. 문자 수신이 안 되면 잠시 후 다시 시도해 주세요.", shown
    return True, "인증번호를 보냈습니다.", shown


def verify_otp(phone: str, purpose: str, code: str) -> tuple[bool, str, int | None]:
    """(성공여부, 메시지, otp_id)"""
    row = query(
        """SELECT * FROM otp_codes WHERE phone = ? AND purpose = ? AND consumed_at IS NULL
           ORDER BY id DESC LIMIT 1""", (phone, purpose), one=True)
    if not row:
        return False, "인증번호를 먼저 요청해 주세요.", None
    if row["attempts"] >= current_app.config["OTP_MAX_ATTEMPTS"]:
        return False, "인증 시도 횟수를 초과했습니다. 인증번호를 다시 받아 주세요.", None
    from .utils import parse_db_dt
    if not parse_db_dt(row["expires_at"]) or parse_db_dt(row["expires_at"]) < now_kst():
        return False, "인증번호가 만료되었습니다. 다시 받아 주세요.", None
    if not hmac.compare_digest(row["code_hash"], _hash(phone, (code or "").strip())):
        execute("UPDATE otp_codes SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
        return False, "인증번호가 맞지 않습니다.", None
    execute("UPDATE otp_codes SET consumed_at = datetime('now') WHERE id = ?", (row["id"],))
    return True, "인증되었습니다.", row["id"]
