"""주문·픽업예약·재고·결제상태. 취소/환불은 재고·쿠폰·포인트를 한 트랜잭션으로 복원한다."""
import json
import secrets
from datetime import datetime

from . import audit, coupons, points
from .db import execute, get_db, query
from .utils import (KST, format_phone, is_mobile, normalize_phone, now_kst, parse_db_dt,
                    utc_iso, won_to_int)


class OrderError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def _order_no() -> str:
    return "M" + now_kst().strftime("%y%m%d") + "".join(secrets.choice("0123456789") for _ in range(4))


def _product_options(product) -> list:
    try:
        return json.loads(product["options"] or "[]")
    except ValueError:
        return []


def _option_price(product, selected) -> tuple[int, list]:
    """선택 옵션을 상품 정의와 대조해 추가금을 계산한다(클라이언트 금액 신뢰 금지)."""
    definitions = {d.get("name"): d for d in _product_options(product) if isinstance(d, dict)}
    extra, normalized = 0, []
    for sel in selected or []:
        if not isinstance(sel, dict):
            continue
        name, choice = sel.get("name"), sel.get("choice")
        d = definitions.get(name)
        if not d:
            raise OrderError("상품 옵션을 확인해 주세요.")
        match = next((c for c in d.get("choices", []) if c.get("label") == choice), None)
        if not match:
            raise OrderError("상품 옵션을 다시 선택해 주세요.")
        extra += int(match.get("price") or 0)
        normalized.append({"name": name, "choice": choice, "price": int(match.get("price") or 0)})
    return extra, normalized


def _slot_full(store, pickup_date, pickup_slot) -> bool:
    try:
        slots = json.loads(store["pickup_slots"] or "[]")
    except ValueError:
        slots = []
    slot = next((s for s in slots if s.get("label") == pickup_slot), None)
    if not slot or not slot.get("capacity"):
        return False
    used = query(
        """SELECT COUNT(*) AS n FROM orders WHERE store_id=? AND pickup_date=? AND pickup_slot=?
           AND status <> 'canceled'""", (store["id"], pickup_date, pickup_slot), one=True)["n"]
    return used >= int(slot["capacity"])


def create_order(store, customer, *, items, pickup_date="", pickup_slot="", note="",
                 points_used=0, coupon_code="", payment_method="on_site", name="", phone="",
                 user_id=None) -> dict:
    if not store["order_enabled"]:
        raise OrderError("이 매장은 지금 주문을 받지 않습니다.")
    if not customer:
        raise OrderError("본인 확인 후 주문할 수 있습니다.")
    if not items:
        raise OrderError("주문할 상품을 선택해 주세요.")
    if purpose_date_ok(pickup_date) is False:
        raise OrderError("픽업 날짜를 확인해 주세요.")
    if pickup_date and pickup_slot and _slot_full(store, pickup_date, pickup_slot):
        raise OrderError("선택한 시간대는 예약이 마감되었습니다. 다른 시간을 선택해 주세요.")

    store_id = store["id"]
    points_used = max(0, int(points_used or 0))
    if points_used and points_used > customer["point_balance"]:
        raise OrderError(f"보유 포인트({customer['point_balance']:,}P)보다 많이 사용할 수 없습니다.", "points")
    if points_used and not store["points_enabled"]:
        raise OrderError("이 매장은 포인트 사용을 운영하지 않습니다.")

    priced, subtotal, prepared = [], 0, []
    for item in items:
        try:
            qty = max(1, min(99, int(item.get("qty") or 1)))
            product_id = int(item.get("product_id"))
        except (TypeError, ValueError):
            raise OrderError("상품을 다시 선택해 주세요.")
        product = query("SELECT * FROM products WHERE id=? AND store_id=? AND is_active=1",
                        (product_id, store_id), one=True)
        if not product or product["sold_out"]:
            raise OrderError("판매 중이 아닌 상품이 포함되어 있습니다.")
        today = now_kst().strftime("%Y-%m-%d")
        if product["sale_from"] and today < product["sale_from"]:
            raise OrderError(f"{product['name']}은(는) 판매 기간 전입니다.")
        if product["sale_to"] and today > product["sale_to"]:
            raise OrderError(f"{product['name']}은(는) 판매 기간이 지났습니다.")
        if product["stock"] < qty:
            raise OrderError(f"{product['name']} 재고가 부족합니다. (남은 수량 {max(0, product['stock'])})")
        extra, normalized = _option_price(product, item.get("options"))
        unit = int(product["price"]) + extra
        subtotal += unit * qty
        prepared.append((product, qty, unit, extra, normalized))

    discount = 0
    issue = None
    if coupon_code:
        issue = coupons.find_issue(store_id, coupon_code)
        if not issue or issue["customer_id"] != customer["id"]:
            raise OrderError("사용할 수 없는 쿠폰입니다.", "coupon")
        try:
            discount = coupons.discount_for(issue, subtotal)
        except coupons.CouponError as exc:
            raise OrderError(exc.message, "coupon")

    total = max(0, subtotal - discount - points_used)
    order_no = _order_no()
    db = get_db()
    with db:
        # 재고는 조건부 UPDATE 로 동시 주문을 막는다.
        for product, qty, _unit, _extra, _opts in prepared:
            cur = db.execute(
                "UPDATE products SET stock = stock - ? WHERE id=? AND store_id=? AND stock >= ? AND sold_out=0",
                (qty, product["id"], store_id, qty))
            if cur.rowcount != 1:
                raise OrderError(f"{product['name']} 재고가 부족합니다. 다시 확인해 주세요.")
        cur = db.execute(
            """INSERT INTO orders (store_id, customer_id, order_no, status, payment_status, payment_method,
               total_amount, points_used, coupon_issue_id, pickup_date, pickup_slot, customer_name,
               customer_phone, note)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (store_id, customer["id"], order_no, "received", "unpaid", payment_method,
             total, points_used, issue["id"] if issue else None, pickup_date or None,
             pickup_slot or None, name or customer["name"], normalize_phone(phone or customer["phone"]),
             (note or "")[:300]))
        order_id = cur.lastrowid
        for product, qty, unit, extra, opts in prepared:
            db.execute(
                """INSERT INTO order_items (order_id, store_id, product_id, product_name, unit_price,
                   qty, options, options_price) VALUES (?,?,?,?,?,?,?,?)""",
                (order_id, store_id, product["id"], product["name"], int(product["price"]), qty,
                 json.dumps(opts, ensure_ascii=False), extra))
        if issue:
            coupons.use(store, issue, order_id, subtotal, user_id=user_id, conn=db)
        if points_used:
            points.spend(store, customer, points_used, f"주문 사용({order_no})", kind="use",
                         ref_type="order", ref_id=order_id, user_id=user_id, conn=db)
    audit.log("order.create", store_id=store_id, target_type="order", target_id=order_id,
              detail={"order_no": order_no, "total": total, "subtotal": subtotal,
                      "discount": discount, "points_used": points_used})
    return {"order_id": order_id, "order_no": order_no, "total": total, "subtotal": subtotal,
            "discount": discount, "points_used": points_used}


def purpose_date_ok(value: str) -> bool:
    if not value:
        return True
    try:
        d = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return False
    return d >= now_kst().date()


def get_order(store_id: int, order_id: int):
    return query("SELECT * FROM orders WHERE store_id=? AND id=?", (store_id, order_id), one=True)


def order_by_no(store_id: int, order_no: str):
    return query("SELECT * FROM orders WHERE store_id=? AND upper(order_no)=upper(?)",
                 (store_id, (order_no or "").strip()), one=True)


def order_items(store_id: int, order_id: int):
    return [dict(r) for r in query("SELECT * FROM order_items WHERE store_id=? AND order_id=? ORDER BY id",
                                   (store_id, order_id))]


def list_orders(store_id: int, status="", q="", page=1, per=20):
    where, params = ["store_id=?"], [store_id]
    if status and status != "all":
        where.append("status=?")
        params.append(status)
    if q:
        like = f"%{q.strip()}%"
        where.append("(order_no LIKE ? OR customer_name LIKE ? OR customer_phone LIKE ?)")
        params += [like, like, f"%{normalize_phone(q)}%"]
    clause = " AND ".join(where)
    total = query(f"SELECT COUNT(*) AS n FROM orders WHERE {clause}", params, one=True)["n"]
    rows = [dict(r) for r in query(
        f"SELECT * FROM orders WHERE {clause} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, per, (page - 1) * per))]
    return total, rows


def update_status(store, order, new_status: str, user_id=None) -> None:
    allowed = {"received": {"accepted", "canceled", "ready"},
               "accepted": {"ready", "canceled"},
               "ready": {"done", "canceled"},
               "done": set(), "canceled": set()}
    if new_status not in allowed.get(order["status"], set()):
        raise OrderError("현재 상태에서 바꿀 수 없는 단계입니다.")
    if new_status == "canceled":
        cancel_order(store, order, "매장 취소", user_id=user_id)
        return
    db = get_db()
    with db:
        db.execute("UPDATE orders SET status=?, updated_at=datetime('now') WHERE id=? AND store_id=?",
                   (new_status, order["id"], store["id"]))
        if new_status == "done" and not order["points_earned"]:
            _complete_order(db, store, order, user_id)
    audit.log("order.status", store_id=store["id"], target_type="order", target_id=order["id"],
              detail={"from": order["status"], "to": new_status, "order_no": order["order_no"]})


def _complete_order(db, store, order, user_id=None) -> None:
    customer = query("SELECT * FROM customers WHERE store_id=? AND id=? AND deleted_at IS NULL",
                     (store["id"], order["customer_id"]), one=True)
    earned = int(order["total_amount"] * float(store["point_rate"] or 0)) if store["points_enabled"] else 0
    if customer:
        visited_at = utc_iso()
        db.execute(
            """UPDATE customers SET visit_count = visit_count + 1, total_spend = total_spend + ?,
               last_visit_at = ?, first_visit_at = COALESCE(first_visit_at, ?), updated_at = datetime('now')
               WHERE id=? AND store_id=?""",
            (order["total_amount"], visited_at, visited_at, customer["id"], store["id"]))
        db.execute("UPDATE orders SET points_earned=? WHERE id=?", (earned, order["id"]))
        if earned:
            points.earn(store, customer, earned, "주문 적립", kind="purchase", ref_type="order",
                        ref_id=order["id"], user_id=user_id, conn=db)


def set_payment(store, order, status: str, user_id=None) -> None:
    """미결제→결제완료(테스트), 결제완료→환불. 실제 PG 연동 없음."""
    if status == "paid":
        if order["payment_status"] != "unpaid":
            raise OrderError("이미 처리된 결제입니다. (중복 결제 방지)")
        execute("UPDATE orders SET payment_status='paid', updated_at=datetime('now') WHERE id=? AND store_id=?",
                (order["id"], store["id"]))
    elif status == "refunded":
        if order["payment_status"] != "paid":
            raise OrderError("결제완료 상태에서만 환불할 수 있습니다.")
        execute("UPDATE orders SET payment_status='refunded', updated_at=datetime('now') WHERE id=? AND store_id=?",
                (order["id"], store["id"]))
    else:
        raise OrderError("지원하지 않는 결제 상태입니다.")
    audit.log("order.payment", store_id=store["id"], target_type="order", target_id=order["id"],
              detail={"status": status, "order_no": order["order_no"], "test_mode": True})


def cancel_order(store, order, reason="", user_id=None, refund_payment=True) -> None:
    if order["status"] == "canceled":
        raise OrderError("이미 취소된 주문입니다.")
    store_id = store["id"]
    customer = query("SELECT * FROM customers WHERE store_id=? AND id=?",
                     (store_id, order["customer_id"]), one=True) if order["customer_id"] else None
    db = get_db()
    with db:
        if not order["stock_restored"]:
            for item in db.execute("SELECT * FROM order_items WHERE order_id=? AND store_id=?",
                                   (order["id"], store_id)).fetchall():
                if item["product_id"]:
                    db.execute("UPDATE products SET stock = stock + ? WHERE id=? AND store_id=?",
                               (item["qty"], item["product_id"], store_id))
            db.execute("UPDATE orders SET stock_restored=1 WHERE id=?", (order["id"],))
        if order["coupon_issue_id"]:
            coupons.restore(store, order["coupon_issue_id"], user_id=user_id, conn=db)
        if customer and order["points_used"]:
            points.refund(store, customer, order["points_used"], f"주문 취소 복원({order['order_no']})",
                          ref_type="order", ref_id=order["id"], user_id=user_id, conn=db)
        if customer and order["status"] == "done":
            db.execute(
                """UPDATE customers SET visit_count = MAX(visit_count - 1, 0),
                   total_spend = MAX(total_spend - ?, 0), updated_at = datetime('now')
                   WHERE id=? AND store_id=?""", (order["total_amount"], customer["id"], store_id))
            if order["points_earned"]:
                fresh = db.execute("SELECT point_balance FROM customers WHERE id=? AND store_id=?",
                                   (customer["id"], store_id)).fetchone()
                take = min(order["points_earned"], fresh["point_balance"] if fresh else 0)
                if take:
                    points.spend(store, customer, take, "주문 취소 적립 회수", kind="cancel",
                                 ref_type="order", ref_id=order["id"], user_id=user_id, conn=db)
        payment = order["payment_status"]
        if refund_payment and payment == "paid":
            payment = "refunded"
        db.execute(
            """UPDATE orders SET status='canceled', payment_status=?, canceled_reason=?,
               updated_at=datetime('now') WHERE id=? AND store_id=?""",
            (payment, (reason or "")[:200] or "취소", order["id"], store_id))
    audit.log("order.cancel", store_id=store_id, target_type="order", target_id=order["id"],
              detail={"order_no": order["order_no"], "reason": reason,
                      "stock_restored": True, "payment_status": payment})


def refund_order(store, order, reason="", user_id=None) -> None:
    if order["status"] != "done":
        raise OrderError("수령 완료된 주문만 환불할 수 있습니다.")
    if order["payment_status"] == "refunded":
        raise OrderError("이미 환불된 주문입니다.")
    cancel_order(store, order, reason or "환불", user_id=user_id, refund_payment=True)
    audit.log("order.refund", store_id=store["id"], target_type="order", target_id=order["id"],
              detail={"order_no": order["order_no"], "amount": order["total_amount"], "reason": reason})


# ───────────────────────── 예약 ─────────────────────────
def create_reservation(store, customer, *, reserved_date, reserved_time, party_size=1,
                       name="", phone="", note="", user_id=None) -> int:
    if not store["reservation_enabled"]:
        raise OrderError("이 매장은 지금 예약을 받지 않습니다.")
    if not customer:
        raise OrderError("본인 확인 후 예약할 수 있습니다.")
    try:
        dt = datetime.strptime(f"{reserved_date} {reserved_time}", "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        raise OrderError("예약 날짜와 시간을 확인해 주세요.")
    dt = dt.replace(tzinfo=KST)
    if dt < now_kst():
        raise OrderError("지난 시간으로 예약할 수 없습니다.")
    if not (1 <= int(party_size) <= 50):
        raise OrderError("인원 수를 확인해 주세요.")
    res_no = "R" + now_kst().strftime("%m%d") + "".join(secrets.choice("0123456789") for _ in range(3))
    res_id = execute(
        """INSERT INTO reservations (store_id, customer_id, res_no, reserved_at, party_size, name,
           phone, note) VALUES (?,?,?,?,?,?,?,?)""",
        (store["id"], customer["id"], res_no, utc_iso(dt), int(party_size), name or customer["name"],
         normalize_phone(phone or customer["phone"]), (note or "")[:300]))
    audit.log("reservation.create", store_id=store["id"], target_type="reservation", target_id=res_id,
              detail={"res_no": res_no, "reserved_at": reserved_date + " " + reserved_time,
                      "party_size": int(party_size)})
    return res_id


def list_reservations(store_id: int, status="", limit=100):
    where, params = ["store_id=?"], [store_id]
    if status and status != "all":
        where.append("status=?")
        params.append(status)
    return [dict(r) for r in query(
        f"SELECT * FROM reservations WHERE {' AND '.join(where)} ORDER BY reserved_at LIMIT ?",
        (*params, limit))]


def update_reservation(store, reservation, status: str, user_id=None) -> None:
    if status not in ("confirmed", "done", "canceled"):
        raise OrderError("예약 상태를 확인해 주세요.")
    execute("UPDATE reservations SET status=? WHERE id=? AND store_id=?",
            (status, reservation["id"], store["id"]))
    audit.log("reservation.status", store_id=store["id"], target_type="reservation",
              target_id=reservation["id"], detail={"status": status})


def order_stats(store_id: int) -> dict:
    row = query(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status='received' THEN 1 ELSE 0 END) AS received,
                  SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done,
                  COALESCE(SUM(CASE WHEN status='done' AND payment_status IN ('paid','unpaid') THEN total_amount ELSE 0 END),0) AS amount
           FROM orders WHERE store_id=?""", (store_id,), one=True)
    return dict(row)
