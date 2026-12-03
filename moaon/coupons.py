"""쿠폰 발급·사용·복원·만료. 1인 1쿠폰 발급으로 중복 사용을 막는다."""
import secrets
import string

from . import audit
from .db import execute, get_db, query
from .utils import now_kst

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class CouponError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def _code() -> str:
    return "M" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def create_coupon(store, *, name, discount_type="amount", discount_value=0, min_amount=0,
                  valid_from="", valid_until="", issue_limit=0, auto_issue="none",
                  inactive_days=60, description="", user_id=None) -> int:
    name = (name or "").strip()[:60]
    if not name:
        raise CouponError("쿠폰 이름을 입력해 주세요.", "name")
    if discount_type not in ("amount", "percent"):
        raise CouponError("할인 유형이 올바르지 않습니다.", "discount_type")
    try:
        discount_value = int(discount_value)
    except (TypeError, ValueError):
        raise CouponError("할인 값을 확인해 주세요.", "discount_value")
    if discount_type == "amount" and discount_value <= 0:
        raise CouponError("할인 금액을 입력해 주세요.", "discount_value")
    if discount_type == "percent" and not (1 <= discount_value <= 100):
        raise CouponError("할인율은 1~100% 사이로 입력해 주세요.", "discount_value")
    if auto_issue not in ("none", "signup", "birthday", "inactive"):
        raise CouponError("자동 발급 조건이 올바르지 않습니다.", "auto_issue")
    if valid_from and valid_until and valid_from > valid_until:
        raise CouponError("사용 기간을 확인해 주세요.", "valid_until")
    coupon_id = execute(
        """INSERT INTO coupons (store_id, name, description, discount_type, discount_value, min_amount,
           valid_from, valid_until, issue_limit, auto_issue, inactive_days)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (store["id"], name, (description or "")[:300], discount_type, discount_value,
         max(0, int(min_amount or 0)), valid_from or None, valid_until or None,
         max(0, int(issue_limit or 0)), auto_issue, max(1, int(inactive_days or 60))))
    audit.log("coupon.create", store_id=store["id"], target_type="coupon", target_id=coupon_id,
              detail={"name": name, "type": discount_type, "value": discount_value,
                      "auto_issue": auto_issue})
    return coupon_id


def update_coupon(store, coupon_id, **fields) -> None:
    coupon = query("SELECT * FROM coupons WHERE store_id=? AND id=?", (store["id"], coupon_id), one=True)
    if not coupon:
        raise CouponError("쿠폰을 찾을 수 없습니다.")
    execute(
        """UPDATE coupons SET name=?, description=?, discount_type=?, discount_value=?, min_amount=?,
           valid_from=?, valid_until=?, issue_limit=?, auto_issue=?, inactive_days=?, is_active=?
           WHERE store_id=? AND id=?""",
        (fields.get("name", coupon["name"])[:60], fields.get("description", coupon["description"] or ""),
         fields.get("discount_type", coupon["discount_type"]),
         int(fields.get("discount_value", coupon["discount_value"])),
         int(fields.get("min_amount", coupon["min_amount"])),
         fields.get("valid_from", coupon["valid_from"]), fields.get("valid_until", coupon["valid_until"]),
         int(fields.get("issue_limit", coupon["issue_limit"])),
         fields.get("auto_issue", coupon["auto_issue"]),
         int(fields.get("inactive_days", coupon["inactive_days"])),
         int(fields.get("is_active", coupon["is_active"])), store["id"], coupon_id))
    audit.log("coupon.update", store_id=store["id"], target_type="coupon", target_id=coupon_id,
              detail={"fields": {k: v for k, v in fields.items() if k != "description"}})


def set_active(store, coupon_id, active: bool) -> None:
    execute("UPDATE coupons SET is_active=? WHERE store_id=? AND id=?", (1 if active else 0,
            store["id"], coupon_id))
    audit.log("coupon.update", store_id=store["id"], target_type="coupon", target_id=coupon_id,
              detail={"is_active": bool(active)})


def list_coupons(store_id: int):
    return [dict(r) for r in query(
        """SELECT c.*,
                  (SELECT COUNT(*) FROM coupon_issues i WHERE i.store_id=c.store_id AND i.coupon_id=c.id
                    AND i.status IN ('issued','used')) AS issued,
                  (SELECT COUNT(*) FROM coupon_issues i WHERE i.store_id=c.store_id AND i.coupon_id=c.id
                    AND i.status='used') AS used
           FROM coupons c WHERE c.store_id=? ORDER BY c.is_active DESC, c.id DESC""", (store_id,))]


def get_coupon(store_id, coupon_id):
    return query("SELECT * FROM coupons WHERE store_id=? AND id=?", (store_id, coupon_id), one=True)


def issue(store, coupon, customer, *, user_id=None, path="manual") -> int:
    store_id = store["id"]
    if not coupon["is_active"]:
        raise CouponError("종료된 쿠폰입니다.")
    today = now_kst().strftime("%Y-%m-%d")
    if coupon["valid_from"] and today < coupon["valid_from"]:
        raise CouponError("아직 사용 기간이 시작되지 않았습니다.")
    if coupon["valid_until"] and today > coupon["valid_until"]:
        raise CouponError("사용 기간이 지난 쿠폰입니다.")
    existing = query(
        """SELECT * FROM coupon_issues WHERE store_id=? AND coupon_id=? AND customer_id=?
           AND status IN ('issued','used')""", (store_id, coupon["id"], customer["id"]), one=True)
    if existing:
        raise CouponError("이 고객에게 이미 발급된 쿠폰입니다.")
    if coupon["issue_limit"]:
        issued = query(
            """SELECT COUNT(*) AS n FROM coupon_issues WHERE store_id=? AND coupon_id=?
               AND status IN ('issued','used')""", (store_id, coupon["id"]), one=True)["n"]
        if issued >= coupon["issue_limit"]:
            raise CouponError("쿠폰 발급 한도에 도달했습니다.")
    issue_id = execute(
        """INSERT INTO coupon_issues (store_id, coupon_id, customer_id, code, expires_at)
           VALUES (?,?,?,?,?)""",
        (store_id, coupon["id"], customer["id"], _code(),
         (coupon["valid_until"] + " 23:59:59") if coupon["valid_until"] else None))
    audit.log("coupon.issue", store_id=store_id, target_type="coupon_issue", target_id=issue_id,
              detail={"coupon": coupon["name"], "customer_id": customer["id"], "path": path})
    return issue_id


def issue_by_code(store, code, customer, *, user_id=None, path="customer") -> int:
    coupon = query(
        """SELECT * FROM coupons WHERE store_id=? AND is_active=1 AND upper(name) = upper(?)""",
        (store["id"], code or ""), one=True)
    if not coupon:
        raise CouponError("쿠폰을 찾을 수 없습니다.")
    return issue(store, coupon, customer, user_id=user_id, path=path)


def find_issue(store_id: int, code: str):
    return query(
        """SELECT i.*, c.name AS coupon_name, c.discount_type, c.discount_value, c.min_amount,
                  c.valid_until, cu.name AS customer_name
           FROM coupon_issues i JOIN coupons c ON c.id=i.coupon_id
           LEFT JOIN customers cu ON cu.id=i.customer_id
           WHERE i.store_id=? AND upper(i.code)=upper(?)""", (store_id, (code or "").strip()), one=True)


def customer_issues(store_id: int, customer_id: int):
    _expire_due(store_id)
    return [dict(r) for r in query(
        """SELECT i.*, c.name AS coupon_name, c.discount_type, c.discount_value, c.min_amount
           FROM coupon_issues i JOIN coupons c ON c.id=i.coupon_id
           WHERE i.store_id=? AND i.customer_id=? ORDER BY i.status='issued' DESC, i.id DESC""",
        (store_id, customer_id))]


def discount_for(issue, amount: int) -> int:
    if not issue:
        return 0
    if issue["status"] != "issued":
        raise CouponError("사용할 수 없는 쿠폰입니다.")
    if issue["expires_at"]:
        from .utils import parse_db_dt
        expires = parse_db_dt(issue["expires_at"])
        if expires and expires < now_kst():
            raise CouponError("사용 기간이 지난 쿠폰입니다.")
    if amount < issue["min_amount"]:
        raise CouponError(f"{issue['min_amount']:,}원 이상 주문 시 사용할 수 있습니다.")
    if issue["discount_type"] == "percent":
        return min(amount, amount * int(issue["discount_value"]) // 100)
    return min(amount, int(issue["discount_value"]))


def use(store, issue, order_id, amount, user_id=None, conn=None) -> int:
    discount = discount_for(issue, amount)
    db = conn or get_db()

    def apply(conn_db):
        conn_db.execute(
            """UPDATE coupon_issues SET status='used', used_at=datetime('now'), used_order_id=?
               WHERE id=? AND store_id=? AND status='issued'""", (order_id, issue["id"], store["id"]))
        if order_id:
            conn_db.execute("UPDATE orders SET coupon_discount=? WHERE id=? AND store_id=?",
                            (discount, order_id, store["id"]))

    if conn:
        apply(db)
    else:
        with db:
            apply(db)
    audit.log("coupon.use", store_id=store["id"], target_type="coupon_issue", target_id=issue["id"],
              detail={"order_id": order_id, "discount": discount, "code": issue["code"]}, conn=conn)
    return discount


def restore(store, issue_id, user_id=None, conn=None) -> None:
    db = conn or get_db()
    sql = ("UPDATE coupon_issues SET status='issued', used_at=NULL, used_order_id=NULL "
           "WHERE id=? AND store_id=? AND status='used'")
    if conn:
        db.execute(sql, (issue_id, store["id"]))
    else:
        with db:
            db.execute(sql, (issue_id, store["id"]))
    audit.log("coupon.restore", store_id=store["id"], target_type="coupon_issue", target_id=issue_id,
              detail={"reason": "주문 취소"}, conn=conn)


def cancel(store, issue_id) -> None:
    execute("UPDATE coupon_issues SET status='canceled', canceled_at=datetime('now') "
            "WHERE id=? AND store_id=? AND status='issued'", (issue_id, store["id"]))
    audit.log("coupon.cancel", store_id=store["id"], target_type="coupon_issue", target_id=issue_id)


def auto_issue(store, customer, trigger: str) -> list[int]:
    if trigger not in ("signup", "birthday", "inactive"):
        return []
    created = []
    coupons = query(
        """SELECT * FROM coupons WHERE store_id=? AND is_active=1 AND auto_issue=?""",
        (store["id"], trigger))
    if trigger == "inactive":
        from .utils import parse_db_dt
        last = parse_db_dt(customer["last_visit_at"])
        if not last:
            return []
        days = (now_kst() - last).days
        coupons = [c for c in coupons if days >= (c["inactive_days"] or 60)]
    for coupon in coupons:
        try:
            created.append(issue(store, coupon, customer, path=f"auto:{trigger}"))
        except CouponError:
            continue
    return created


def auto_issue_due(store, customer) -> list[int]:
    """조회 시점에 생일·미방문 쿠폰을 자동 발급한다(중복 발급 방지)."""
    if not customer:
        return []
    created = []
    today = now_kst().strftime("%m-%d")
    if customer["birth_md"] == today:
        created += auto_issue(store, customer, "birthday")
    created += auto_issue(store, customer, "inactive")
    return created


def expire_due(store_id: int) -> int:
    n = execute(
        """UPDATE coupon_issues SET status='expired'
           WHERE store_id=? AND status='issued' AND expires_at IS NOT NULL
             AND expires_at <= datetime('now')""", (store_id,))
    return n


def _expire_due(store_id: int) -> None:
    expire_due(store_id)


def stats(store_id: int) -> dict:
    row = query(
        """SELECT
             (SELECT COUNT(*) FROM coupon_issues WHERE store_id=? AND status='issued') AS issued,
             (SELECT COUNT(*) FROM coupon_issues WHERE store_id=? AND status='used') AS used
        """, (store_id, store_id), one=True)
    return dict(row)
