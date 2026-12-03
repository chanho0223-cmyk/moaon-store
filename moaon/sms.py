"""문자 발송 공급자 추상화.

개발/데모에서는 콘솔 공급자가 instance/sms_outbox.log 에 기록만 한다.
실제 발송은 MOAON_SMS_PROVIDER=aligo|solapi 로 바꾸고 각 공급자 어댑터를 채운다.
"""
import secrets
from pathlib import Path

from flask import current_app


class SmsProvider:
    name = "base"

    def send(self, to: str, body: str, kind: str = "promo") -> tuple[bool, str | None, str | None]:
        raise NotImplementedError


class ConsoleSmsProvider(SmsProvider):
    name = "console"

    def send(self, to: str, body: str, kind: str = "promo"):
        try:
            path = Path(current_app.config["DATABASE"]).parent / "sms_outbox.log"
            msg_id = "dev-" + secrets.token_hex(6)
            with path.open("a", encoding="utf-8") as f:
                f.write(f"[{kind}] to={to} id={msg_id}\n{body}\n---\n")
            return True, msg_id, None
        except OSError as exc:  # pragma: no cover
            return False, None, str(exc)


class AligoSmsProvider(SmsProvider):
    """알리고(https://smartsms.aligo.in) 연동 자리.

    운영 전환 시 MOAON_SMS_KEY / MOAON_SMS_USER_ID / MOAON_SMS_SENDER 를 설정하고
    아래 요청을 구현한다. (문자 발송은 별도 발신번호 사전등록 필요)
    """
    name = "aligo"

    def send(self, to: str, body: str, kind: str = "promo"):
        raise NotImplementedError("알리고 공급자 설정이 필요합니다. README의 문자 발송 항목을 참고하세요.")


def get_provider() -> SmsProvider:
    name = current_app.config.get("SMS_PROVIDER", "console")
    if name == "aligo":
        return AligoSmsProvider()
    return ConsoleSmsProvider()


def sms_byte_length(text: str) -> int:
    """EUC-KR 기준 바이트 수(한글 2, 영문/숫자 1)."""
    total = 0
    for ch in text or "":
        try:
            total += len(ch.encode("euc-kr"))
        except UnicodeEncodeError:
            total += 2
    return total


def build_promo_body(text: str, store_name: str, store_phone: str) -> str:
    body = (text or "").strip()
    if not body.startswith("(광고)"):
        body = "(광고) " + body
    footer = f"\n무료수신거부 {store_phone or '매장 문의'}"
    if "무료수신거부" not in body:
        body += footer
    return body
