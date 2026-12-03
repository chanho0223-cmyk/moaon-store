"""고객 분류(세그먼트) 정의.

'신규·단골·최근 미방문·관심상품별' — 조건은 한 곳에서 관리해 목록·문자 발송이 같은 기준을 쓴다.
"""

SEGMENTS = {
    "all": "전체 고객",
    "new": "신규 고객",
    "loyal": "단골 고객",
    "inactive": "최근 미방문",
    "consent": "수신동의 고객",
    "today": "오늘 방문",
}

NEW_DAYS = 14
INACTIVE_DAYS = 60
LOYAL_VISITS = 5


def segment_clause(segment: str) -> tuple[str, list]:
    base = "c.deleted_at IS NULL"
    if segment == "new":
        return f"{base} AND c.created_at >= datetime('now', ?)", [f"-{NEW_DAYS} days"]
    if segment == "loyal":
        return f"{base} AND c.visit_count >= ?", [LOYAL_VISITS]
    if segment == "inactive":
        return (f"{base} AND c.last_visit_at IS NOT NULL AND c.last_visit_at < datetime('now', ?)",
                [f"-{INACTIVE_DAYS} days"])
    if segment == "consent":
        return f"{base} AND c.marketing_consent = 1", []
    if segment == "today":
        return f"{base} AND date(c.last_visit_at, '+9 hours') = date('now', '+9 hours')", []
    return base, []


def segment_label(segment: str) -> str:
    return SEGMENTS.get(segment, "전체 고객")


def customer_state(customer) -> list[dict]:
    """고객 상세에 보여줄 분류 배지."""
    from .utils import parse_db_dt, now_kst
    badges = []
    created = parse_db_dt(customer["created_at"])
    if created and (now_kst() - created).days <= NEW_DAYS:
        badges.append({"key": "new", "label": "신규"})
    if customer["visit_count"] >= LOYAL_VISITS:
        badges.append({"key": "loyal", "label": "단골"})
    last = parse_db_dt(customer["last_visit_at"])
    if last and (now_kst() - last).days >= INACTIVE_DAYS:
        badges.append({"key": "inactive", "label": "미방문"})
    if customer["marketing_consent"]:
        badges.append({"key": "consent", "label": "수신동의"})
    return badges
