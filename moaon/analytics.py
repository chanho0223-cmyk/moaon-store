"""성과 지표 — 확인 가능한 값(방문·주문·쿠폰·링크 클릭)만 계산하고 '전체 매출'로 단정하지 않는다."""
import secrets

from . import audit
from .db import execute, get_db, query


def store_metrics(store_id: int, days: int = 30) -> dict:
    d = f"-{int(days)} days"
    customers = query(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN marketing_consent=1 THEN 1 ELSE 0 END) AS consented,
                  SUM(CASE WHEN created_at >= datetime('now', ?) THEN 1 ELSE 0 END) AS new,
                  SUM(CASE WHEN last_visit_at >= datetime('now', ?) THEN 1 ELSE 0 END) AS visited,
                  SUM(CASE WHEN last_visit_at IS NOT NULL AND last_visit_at < datetime('now', ?) THEN 1 ELSE 0 END) AS inactive
           FROM customers WHERE store_id=? AND deleted_at IS NULL""",
        (d, d, f"-{max(60, days * 2)} days", store_id), one=True)
    purchases = query(
        """SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS amount FROM purchases
           WHERE store_id=? AND status='completed' AND visited_at >= datetime('now', ?)""",
        (store_id, d), one=True)
    orders = query(
        """SELECT COUNT(*) AS n,
                  COALESCE(SUM(CASE WHEN status='done' THEN total_amount ELSE 0 END),0) AS done_amount,
                  SUM(CASE WHEN status='canceled' THEN 1 ELSE 0 END) AS canceled
           FROM orders WHERE store_id=? AND created_at >= datetime('now', ?)""", (store_id, d), one=True)
    coupons = query(
        """SELECT SUM(CASE WHEN i.status='issued' THEN 1 ELSE 0 END) AS issued,
                  SUM(CASE WHEN i.status='used' THEN 1 ELSE 0 END) AS used
           FROM coupon_issues i WHERE i.store_id=? AND i.issued_at >= datetime('now', ?)""",
        (store_id, d), one=True)
    sms = query(
        """SELECT COUNT(*) AS n FROM sms_messages WHERE store_id=? AND status IN ('sent','simulated')
           AND created_at >= datetime('now', ?)""", (store_id, d), one=True)
    clicks = query(
        """SELECT COUNT(*) AS n FROM link_clicks WHERE store_id=? AND created_at >= datetime('now', ?)""",
        (store_id, d), one=True)
    calls = query(
        """SELECT COUNT(*) AS n, SUM(CASE WHEN status IN ('sent','prepared') THEN 1 ELSE 0 END) AS guided
           FROM call_events WHERE store_id=? AND created_at >= datetime('now', ?)""", (store_id, d), one=True)
    reviews = query(
        """SELECT COUNT(*) AS n FROM customers WHERE store_id=? AND created_at >= datetime('now', ?)""",
        (store_id, d), one=True)
    return {
        "days": days,
        "customers": dict(customers),
        "purchases": dict(purchases),
        "orders": dict(orders),
        "coupons": dict(coupons),
        "sms": sms["n"],
        "clicks": clicks["n"],
        "calls": dict(calls),
        "new_customers": reviews["n"],
        "note": "매출은 매장에 기록된 구매·주문 금액 기준이며, 실제 전체 매출과 다를 수 있습니다.",
    }


def admin_metrics() -> dict:
    stores = query(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending,
                  SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active,
                  SUM(CASE WHEN status='suspended' THEN 1 ELSE 0 END) AS suspended,
                  SUM(CASE WHEN status='terminated' THEN 1 ELSE 0 END) AS terminated
           FROM stores""", one=True)
    customers = query("SELECT COUNT(*) AS n FROM customers WHERE deleted_at IS NULL", one=True)
    orders = query("SELECT COUNT(*) AS n FROM orders", one=True)
    usage = query("SELECT COUNT(*) AS n FROM ai_usage WHERE strftime('%Y-%m',created_at,'+9 hours')"
                  "=strftime('%Y-%m','now','+9 hours')", one=True)
    return {"stores": dict(stores), "customers": customers["n"], "orders": orders["n"],
            "ai_this_month": usage["n"]}


def track_create(store, *, label, target_path, user_id=None) -> dict:
    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8]
    link_id = execute(
        """INSERT INTO tracked_links (store_id, code, label, target_path, created_by)
           VALUES (?,?,?,?,?)""", (store["id"], code, (label or "")[:60], target_path or "/", user_id))
    audit.log("link.create", store_id=store["id"], target_type="link", target_id=link_id,
              detail={"label": label, "target": target_path})
    return {"id": link_id, "code": code}


def track_hit(code: str, ip: str = "", ua: str = ""):
    link = query("SELECT * FROM tracked_links WHERE code=?", (code,), one=True)
    if not link:
        return None
    db = get_db()
    with db:
        db.execute("UPDATE tracked_links SET clicks = clicks + 1 WHERE id=?", (link["id"],))
        db.execute("INSERT INTO link_clicks (store_id, link_id, ip, ua) VALUES (?,?,?,?)",
                   (link["store_id"], link["id"], ip, (ua or "")[:300]))
    return link["target_path"]


def links(store_id: int):
    return [dict(r) for r in query(
        "SELECT * FROM tracked_links WHERE store_id=? ORDER BY id DESC", (store_id,))]
