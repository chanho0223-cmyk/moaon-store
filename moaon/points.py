"""포인트 적립·사용·취소·만료. 로트(FIFO)로 만료와 잔액을 함께 관리한다."""
from datetime import timedelta

from . import audit
from .db import get_db, query
from .utils import now_kst, utc_iso


class PointError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def _customer(store_id, customer_id):
    return query("SELECT * FROM customers WHERE store_id=? AND id=? AND deleted_at IS NULL",
                 (store_id, customer_id), one=True)


def _insert_tx(db, store_id, customer_id, delta, balance_after, reason, kind,
               ref_type=None, ref_id=None, user_id=None):
    db.execute(
        """INSERT INTO point_transactions
           (store_id, customer_id, delta, balance_after, reason, kind, ref_type, ref_id, created_by)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (store_id, customer_id, delta, balance_after, reason or "", kind, ref_type, ref_id, user_id))


def _expiry_iso(store, days=None) -> str:
    days = store["point_expiry_days"] if days is None else days
    return utc_iso(now_kst() + timedelta(days=int(days or 365)))


def _earn(db, store, customer, points: int, reason: str, *, kind="purchase", ref_type=None,
          ref_id=None, user_id=None, expires_days=None) -> int:
    points = int(points)
    if points <= 0:
        return customer["point_balance"]
    store_id, customer_id = store["id"], customer["id"]
    row = db.execute("SELECT point_balance FROM customers WHERE id=? AND store_id=?",
                     (customer_id, store_id)).fetchone()
    new_balance = (row["point_balance"] if row else customer["point_balance"]) + points
    db.execute("UPDATE customers SET point_balance=?, updated_at=datetime('now') WHERE id=? AND store_id=?",
               (new_balance, customer_id, store_id))
    db.execute(
        """INSERT INTO point_lots (store_id, customer_id, earned, remaining, expires_at, kind, ref_type, ref_id)
           VALUES (?,?,?,?,?,?,?,?)""",
        (store_id, customer_id, points, points, _expiry_iso(store, expires_days), kind, ref_type, ref_id))
    _insert_tx(db, store_id, customer_id, points, new_balance, reason, kind, ref_type, ref_id, user_id)
    if ref_type == "purchase" and ref_id:
        db.execute("UPDATE purchases SET points_earned = points_earned + ? WHERE id=? AND store_id=?",
                   (points, ref_id, store_id))
    return new_balance


def earn(store, customer, points: int, reason: str, *, kind="purchase", ref_type=None, ref_id=None,
         user_id=None, expires_days=None, conn=None) -> int:
    db = conn or get_db()
    if conn:
        return _earn(db, store, customer, points, reason, kind=kind, ref_type=ref_type,
                     ref_id=ref_id, user_id=user_id, expires_days=expires_days)
    with db:
        return _earn(db, store, customer, points, reason, kind=kind, ref_type=ref_type,
                     ref_id=ref_id, user_id=user_id, expires_days=expires_days)


def _consume_lots(db, store_id, customer_id, amount: int) -> int:
    rows = db.execute(
        """SELECT id, remaining FROM point_lots
           WHERE store_id=? AND customer_id=? AND remaining>0
             AND (expires_at IS NULL OR expires_at > datetime('now'))
           ORDER BY COALESCE(expires_at,'9999'), id""", (store_id, customer_id)).fetchall()
    left = amount
    for lot in rows:
        if left <= 0:
            break
        take = min(lot["remaining"], left)
        db.execute("UPDATE point_lots SET remaining = remaining - ? WHERE id = ?", (take, lot["id"]))
        left -= take
    return amount - left


def _spend(db, store, customer, points: int, reason: str, *, kind="use", ref_type=None,
           ref_id=None, user_id=None) -> int:
    points = int(points)
    if points <= 0:
        return customer["point_balance"]
    store_id, customer_id = store["id"], customer["id"]
    row = db.execute("SELECT point_balance FROM customers WHERE id=? AND store_id=?",
                     (customer_id, store_id)).fetchone()
    balance = row["point_balance"] if row else customer["point_balance"]
    if balance < points:
        raise PointError(f"보유 포인트({balance:,}P)보다 많이 사용할 수 없습니다.", "points")
    new_balance = balance - points
    db.execute("UPDATE customers SET point_balance=?, updated_at=datetime('now') WHERE id=? AND store_id=?",
               (new_balance, customer_id, store_id))
    _consume_lots(db, store_id, customer_id, points)
    _insert_tx(db, store_id, customer_id, -points, new_balance, reason, kind, ref_type, ref_id, user_id)
    return new_balance


def spend(store, customer, points: int, reason: str, *, kind="use", ref_type=None, ref_id=None,
          user_id=None, conn=None) -> int:
    db = conn or get_db()
    if conn:
        return _spend(db, store, customer, points, reason, kind=kind, ref_type=ref_type,
                      ref_id=ref_id, user_id=user_id)
    with db:
        return _spend(db, store, customer, points, reason, kind=kind, ref_type=ref_type,
                      ref_id=ref_id, user_id=user_id)


def adjust(store, customer, delta: int, reason: str, user_id=None) -> int:
    """관리자 수동 조정. 양수는 새 로트, 음수는 FIFO 차감. 감사 로그 기록."""
    if delta == 0:
        raise PointError("변경할 포인트를 입력해 주세요.", "delta")
    if abs(delta) > 10_000_000:
        raise PointError("포인트 범위를 확인해 주세요.", "delta")
    if len(reason or "") > 200:
        raise PointError("사유는 200자 이내로 입력해 주세요.", "reason")
    if delta > 0:
        balance = earn(store, customer, delta, reason or "관리자 지급", kind="adjust", user_id=user_id)
    else:
        balance = spend(store, customer, -delta, reason or "관리자 차감", kind="adjust", user_id=user_id)
    audit.log("points.adjust", store_id=store["id"], target_type="customer", target_id=customer["id"],
              detail={"delta": delta, "balance_after": balance, "reason": reason})
    return balance


def refund(store, customer, points: int, reason: str, *, ref_type="order", ref_id=None,
           user_id=None, conn=None) -> int:
    return earn(store, customer, points, reason, kind="refund", ref_type=ref_type,
                ref_id=ref_id, user_id=user_id, conn=conn)


def balance(store_id: int, customer_id: int) -> int:
    row = query("SELECT point_balance FROM customers WHERE store_id=? AND id=?",
                (store_id, customer_id), one=True)
    return row["point_balance"] if row else 0


def history(store_id: int, customer_id: int, limit=100):
    return [dict(r) for r in query(
        """SELECT t.*, u.name AS user_name FROM point_transactions t
           LEFT JOIN store_users u ON u.id = t.created_by
           WHERE t.store_id=? AND t.customer_id=? ORDER BY t.id DESC LIMIT ?""",
        (store_id, customer_id, limit))]


def expiring_soon(store_id: int, customer_id: int, days=30):
    return query(
        """SELECT COALESCE(SUM(remaining),0) AS points, MIN(expires_at) AS next_at FROM point_lots
           WHERE store_id=? AND customer_id=? AND remaining>0
             AND expires_at IS NOT NULL AND expires_at <= datetime('now', ?)""",
        (store_id, customer_id, f"+{days} days"), one=True)


def expire_due(store_id: int) -> int:
    """만료된 로트 차감. 반환: 만료된 포인트 합계. 대시보드/CLI에서 주기 호출."""
    db = get_db()
    rows = db.execute(
        """SELECT * FROM point_lots
           WHERE store_id=? AND remaining>0 AND expires_at IS NOT NULL
             AND expires_at <= datetime('now')""", (store_id,)).fetchall()
    total = 0
    with db:
        for lot in rows:
            customer = db.execute(
                "SELECT point_balance FROM customers WHERE id=? AND store_id=?",
                (lot["customer_id"], store_id)).fetchone()
            if not customer:
                continue
            deduct = min(lot["remaining"], customer["point_balance"])
            new_balance = customer["point_balance"] - deduct
            db.execute("UPDATE customers SET point_balance=?, updated_at=datetime('now') WHERE id=? AND store_id=?",
                       (new_balance, lot["customer_id"], store_id))
            db.execute("UPDATE point_lots SET remaining = 0 WHERE id = ?", (lot["id"],))
            if deduct:
                _insert_tx(db, store_id, lot["customer_id"], -deduct, new_balance,
                           f"포인트 만료({lot['earned']}P 적립분)", "expire", "point_lot", lot["id"])
                total += deduct
    if total:
        audit.log("points.expire", store_id=store_id, actor_type="system", actor_name="자동 만료",
                  target_type="store", target_id=store_id, detail={"expired": total})
    return total


def settings_dict(store) -> dict:
    return {
        "enabled": bool(store["points_enabled"]),
        "rate": float(store["point_rate"] or 0),
        "expiry_days": int(store["point_expiry_days"] or 365),
        "min_amount": int(store["point_min_amount"] or 0),
    }
