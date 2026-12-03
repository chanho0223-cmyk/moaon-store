"""전화번호·사업자번호·시간·표시 형식 공통 유틸."""
import json
import re
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_MOBILE_RE = re.compile(r"^01[016789]\d{7,8}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,28}[a-z0-9]$")
RESERVED_SLUGS = {"admin", "app", "api", "s", "static", "www", "mail", "login", "signup", "help", "moaon"}


def normalize_phone(raw: str | None) -> str:
    """010-1234-5678 / +82 10 1234 5678 → 01012345678"""
    if not raw:
        return ""
    digits = re.sub(r"\D", "", str(raw))
    if digits.startswith("0082"):
        digits = "0" + digits[4:]
    elif digits.startswith("82"):
        digits = "0" + digits[2:]
    if digits.startswith("10") and len(digits) in (10, 11):
        digits = "0" + digits
    return digits


def is_mobile(phone: str) -> bool:
    return bool(_MOBILE_RE.match(phone or ""))


def format_phone(phone: str | None) -> str:
    p = normalize_phone(phone)
    if len(p) == 11:
        return f"{p[:3]}-{p[3:7]}-{p[7:]}"
    if len(p) == 10:
        return f"{p[:3]}-{p[3:6]}-{p[6:]}"
    return phone or ""


def mask_phone(phone: str | None) -> str:
    p = normalize_phone(phone)
    if len(p) == 11:
        return f"{p[:3]}-****-{p[-4:]}"
    if len(p) == 10:
        return f"{p[:3]}-***-{p[-4:]}"
    return "****"


def valid_business_no(raw: str | None) -> bool:
    """국세청 사업자등록번호 검증식(체크섬) — 형식 검증용."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) != 10:
        return False
    nums = [int(c) for c in digits]
    weights = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    total = sum(n * w for n, w in zip(nums[:9], weights))
    total += (nums[8] * 5) // 10  # 9번째 자리 특례
    return (10 - total % 10) % 10 == nums[9]


def format_business_no(raw: str | None) -> str:
    d = re.sub(r"\D", "", raw or "")
    if len(d) == 10:
        return f"{d[:3]}-{d[3:5]}-{d[5:]}"
    return raw or ""


def valid_slug(slug: str, reserved=RESERVED_SLUGS) -> bool:
    return bool(_SLUG_RE.match(slug or "")) and slug not in reserved


def now_kst() -> datetime:
    return datetime.now(KST)


def utc_iso(dt: datetime | None = None) -> str:
    dt = dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_db_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def to_kst(value) -> datetime | None:
    dt = parse_db_dt(value)
    return dt.astimezone(KST) if dt else None


def fmt_dt(value, fmt: str = "%Y-%m-%d %H:%M") -> str:
    dt = to_kst(value)
    return dt.strftime(fmt) if dt else "-"


def fmt_date(value) -> str:
    return fmt_dt(value, "%Y-%m-%d")


def fmt_won(value) -> str:
    try:
        return f"{int(value or 0):,}원"
    except (TypeError, ValueError):
        return "0원"


def relative_days(value) -> str:
    dt = to_kst(value)
    if not dt:
        return "-"
    days = (now_kst().date() - dt.date()).days
    if days <= 0:
        return "오늘"
    if days == 1:
        return "어제"
    if days < 30:
        return f"{days}일 전"
    if days < 365:
        return f"{days // 30}개월 전"
    return f"{days // 365}년 전"


def load_json(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def default_hours() -> dict:
    return {k: {"open": "09:00", "close": "19:00", "closed": k in ("sun",)} for k in DAY_KEYS}


def parse_hours(raw) -> dict:
    hours = load_json(raw, {})
    result = {}
    for k in DAY_KEYS:
        day = hours.get(k) or {}
        result[k] = {
            "open": day.get("open") or "09:00",
            "close": day.get("close") or "19:00",
            "closed": bool(day.get("closed")),
        }
    return result


def store_open_state(hours: dict, at: datetime | None = None) -> dict:
    at = at or now_kst()
    key = DAY_KEYS[at.weekday()]
    day = hours.get(key) or {}
    if day.get("closed"):
        return {"open": False, "label": "오늘 휴무", "today": "휴무"}
    try:
        oh, om = [int(x) for x in day.get("open", "09:00").split(":")]
        ch, cm = [int(x) for x in day.get("close", "19:00").split(":")]
        start = at.replace(hour=oh, minute=om, second=0, microsecond=0)
        end = at.replace(hour=ch, minute=cm, second=0, microsecond=0)
        if end <= start:  # 자정 넘김
            end += timedelta(days=1)
        is_open = start <= at <= end
        return {
            "open": is_open,
            "label": "영업중" if is_open else ("영업 전" if at < start else "영업 종료"),
            "today": f"{day.get('open')}~{day.get('close')}",
        }
    except (ValueError, AttributeError):
        return {"open": False, "label": "영업시간 미설정", "today": "-"}


def hours_summary(hours: dict) -> list[dict]:
    rows = []
    for i, key in enumerate(DAY_KEYS):
        day = hours.get(key) or {}
        rows.append({
            "label": WEEKDAYS[i],
            "text": "휴무" if day.get("closed") else f"{day.get('open','09:00')}~{day.get('close','19:00')}",
            "closed": bool(day.get("closed")),
            "today": now_kst().weekday() == i,
        })
    return rows


def page_args(request, default_per=20):
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        per = min(100, max(5, int(request.args.get("per", default_per))))
    except (TypeError, ValueError):
        per = default_per
    return page, per


def slugify_text(text: str) -> str:
    text = (text or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


def won_to_int(raw) -> int:
    if raw is None:
        return 0
    digits = re.sub(r"[^\d-]", "", str(raw))
    try:
        return int(digits or 0)
    except ValueError:
        return 0


def kst_date_to_utc_iso(value: str | None, hour: int = 12) -> str:
    """'2026-12-04' (KST 날짜) → UTC 저장 문자열. 날짜가 없으면 지금."""
    if value:
        try:
            d = datetime.strptime(value, "%Y-%m-%d")
            dt = d.replace(hour=hour, minute=0, second=0, tzinfo=KST)
            return utc_iso(dt)
        except ValueError:
            pass
    return utc_iso()
