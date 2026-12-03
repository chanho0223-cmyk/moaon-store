"""업무 규칙(매장·고객·구매·가져오기·통계). 모든 함수는 store_id 로 격리를 강제한다."""
import json
import secrets

from flask import current_app, url_for

from . import audit, coupons, points
from .db import execute, get_db, query
from .segments import segment_clause
from .utils import (format_phone, is_mobile, kst_date_to_utc_iso, normalize_phone,
                    now_kst, utc_iso, won_to_int)


class ServiceError(Exception):
    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.field = field


# ───────────────────────── 매장/요금제 ─────────────────────────
def get_store(store_id: int):
    return query("SELECT * FROM stores WHERE id = ?", (store_id,), one=True)


def get_store_by_slug(slug: str):
    return query("SELECT * FROM stores WHERE slug = ?", (slug,), one=True)


def plan_of(store):
    return query("SELECT * FROM plans WHERE code = ?", (store["plan_code"],), one=True)


def check_customer_limit(store) -> None:
    plan = plan_of(store)
    if plan and plan["max_customers"]:
        n = query("SELECT COUNT(*) AS n FROM customers WHERE store_id=? AND deleted_at IS NULL",
                  (store["id"],), one=True)["n"]
        if n >= plan["max_customers"]:
            raise ServiceError(f"현재 요금제의 고객 수 한도({plan['max_customers']}명)에 도달했습니다. "
                               "요금제를 올려 주세요.")


def check_staff_limit(store) -> None:
    plan = plan_of(store)
    if plan and plan["max_staff"]:
        n = query("SELECT COUNT(*) AS n FROM store_users WHERE store_id=? AND status='active'",
                  (store["id"],), one=True)["n"]
        if n >= plan["max_staff"]:
            raise ServiceError(f"현재 요금제의 직원 수 한도({plan['max_staff']}명)에 도달했습니다.")


def external_base() -> str:
    return current_app.config.get("BASE_URL") or ""


def store_join_url(store) -> str:
    if not store["qr_token"]:
        token = secrets.token_urlsafe(12)
        execute("UPDATE stores SET qr_token=? WHERE id=?", (token, store["id"]))
        store = get_store(store["id"])
    path = url_for("public.store_join", slug=store["slug"], t=store["qr_token"])
    return (external_base() + path) if external_base() else url_for(
        "public.store_join", slug=store["slug"], t=store["qr_token"], _external=True)


def store_public_url(store) -> str:
    path = url_for("public.store_home", slug=store["slug"])
    return (external_base() + path) if external_base() else url_for(
        "public.store_home", slug=store["slug"], _external=True)


def ensure_qr_token(store) -> str:
    if store["qr_token"]:
        return store["qr_token"]
    return rotate_qr_token(store)


def rotate_qr_token(store) -> str:
    token = secrets.token_urlsafe(12)
    execute("UPDATE stores SET qr_token = ? WHERE id = ?", (token, store["id"]))
    return token


# ───────────────────────── 고객 ─────────────────────────
def _tags(value) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = str(value or "").replace("#", ",").split(",")
    seen, out = set(), []
    for item in items:
        t = str(item).strip()[:20]
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:10]


def find_customer(store_id: int, customer_id: int, include_deleted: bool = False):
    sql = "SELECT * FROM customers WHERE store_id = ? AND id = ?"
    if not include_deleted:
        sql += " AND deleted_at IS NULL"
    return query(sql, (store_id, customer_id), one=True)


def customer_by_phone(store_id: int, phone: str):
    return query(
        "SELECT * FROM customers WHERE store_id = ? AND phone = ? AND deleted_at IS NULL",
        (store_id, normalize_phone(phone)), one=True)


def create_customer(store, *, name, phone, memo="", tags=None, marketing_consent=False,
                    interest_product_id=None, first_visit_at=None, birth_md=None, created_by=None,
                    source="direct", consent_path="direct", privacy_agreed=False,
                    ip="", log_audit=True) -> int:
    store_id = store["id"]
    name = (name or "").strip()[:40]
    phone_n = normalize_phone(phone)
    if not name:
        raise ServiceError("고객 이름을 입력해 주세요.", "name")
    if not is_mobile(phone_n):
        raise ServiceError("휴대전화 번호를 정확히 입력해 주세요. (예: 010-1234-5678)", "phone")

    existing = query("SELECT * FROM customers WHERE store_id = ? AND phone = ?", (store_id, phone_n), one=True)
    if existing and existing["deleted_at"] is None:
        raise ServiceError("이미 등록된 번호입니다. 고객 목록에서 찾아 주세요.", "phone")
    if not existing:
        check_customer_limit(store)
    first_visit = first_visit_at or None
    if existing and existing["deleted_at"] is not None:
        customer_id = existing["id"]
        execute(
            """UPDATE customers SET name=?, memo=?, tags=?, marketing_consent=?,
               consent_at=CASE WHEN ?=1 THEN datetime('now') ELSE consent_at END,
               consent_path=CASE WHEN ?=1 THEN ? ELSE consent_path END,
               interest_product_id=?, birth_md=?, deleted_at=NULL, source=?, updated_at=datetime('now')
               WHERE id=? AND store_id=?""",
            (name, memo, json.dumps(_tags(tags), ensure_ascii=False), 1 if marketing_consent else 0,
             1 if marketing_consent else 0, consent_path, interest_product_id, birth_md,
             source, customer_id, store_id))
    else:
        customer_id = execute(
            """INSERT INTO customers
               (store_id, name, phone, memo, tags, marketing_consent, consent_at, consent_path,
                interest_product_id, first_visit_at, last_visit_at, visit_count, birth_md, source, created_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (store_id, name, phone_n, memo or "", json.dumps(_tags(tags), ensure_ascii=False),
             1 if marketing_consent else 0,
             utc_iso() if marketing_consent else None, consent_path if marketing_consent else None,
             interest_product_id or None, first_visit, first_visit, 1 if first_visit else 0,
             birth_md or None, source, created_by))
        if first_visit:
            execute("UPDATE customers SET last_visit_at=? WHERE id=?", (first_visit, customer_id))

    if marketing_consent:
        _insert_consent(store_id, customer_id, True, consent_path, created_by, ip)
    if privacy_agreed:
        _insert_consent(store_id, customer_id, True, consent_path, created_by, ip, kind="privacy")
    customer = find_customer(store_id, customer_id)
    try:
        coupons.auto_issue(store, customer, "signup")
    except Exception:  # 쿠폰 자동발급 실패가 고객 등록을 막지 않는다
        pass
    if log_audit:
        audit.log("customer.create", store_id=store_id, target_type="customer", target_id=customer_id,
                  detail={"name": name, "phone": format_phone(phone_n), "source": source,
                          "marketing_consent": bool(marketing_consent)})
    return customer_id


def update_customer(store, customer, *, name, phone, memo, tags, interest_product_id,
                    birth_md=None, created_by=None) -> None:
    store_id = store["id"]
    name = (name or "").strip()[:40]
    phone_n = normalize_phone(phone)
    if not name:
        raise ServiceError("고객 이름을 입력해 주세요.", "name")
    if not is_mobile(phone_n):
        raise ServiceError("휴대전화 번호를 정확히 입력해 주세요.", "phone")
    dup = query(
        "SELECT id FROM customers WHERE store_id = ? AND phone = ? AND id <> ? AND deleted_at IS NULL",
        (store_id, phone_n, customer["id"]), one=True)
    if dup:
        raise ServiceError("다른 고객이 같은 번호로 등록되어 있습니다.", "phone")
    before = {"name": customer["name"], "phone": format_phone(customer["phone"]),
              "memo": customer["memo"], "tags": customer["tags"]}
    execute(
        """UPDATE customers SET name=?, phone=?, memo=?, tags=?, interest_product_id=?, birth_md=?,
           updated_at=datetime('now') WHERE id=? AND store_id=?""",
        (name, phone_n, (memo or "")[:1000], json.dumps(_tags(tags), ensure_ascii=False),
         interest_product_id or None, birth_md or None, customer["id"], store_id))
    after = {"name": name, "phone": format_phone(phone_n), "memo": (memo or "")[:1000],
             "tags": _tags(tags)}
    audit.log("customer.update", store_id=store_id, target_type="customer", target_id=customer["id"],
              detail={"before": before, "after": after})


def soft_delete_customer(store, customer) -> None:
    execute("UPDATE customers SET deleted_at = datetime('now') WHERE id = ? AND store_id = ?",
            (customer["id"], store["id"]))
    audit.log("customer.delete", store_id=store["id"], target_type="customer", target_id=customer["id"],
              detail={"name": customer["name"], "phone": format_phone(customer["phone"])})


def _insert_consent(store_id, customer_id, agreed, path, user_id, ip, kind="marketing"):
    execute(
        """INSERT INTO customer_consents (store_id, customer_id, kind, agreed, path, ip, created_by)
           VALUES (?,?,?,?,?,?,?)""",
        (store_id, customer_id, kind, 1 if agreed else 0, path or "unknown", ip or "", user_id))


def set_consent(store, customer, agreed: bool, path: str, user_id=None, ip="") -> None:
    store_id = store["id"]
    execute(
        """UPDATE customers SET marketing_consent=?, consent_at=CASE WHEN ?=1 THEN datetime('now') ELSE consent_at END,
           consent_path=CASE WHEN ?=1 THEN ? ELSE consent_path END, updated_at=datetime('now')
           WHERE id=? AND store_id=?""",
        (1 if agreed else 0, 1 if agreed else 0, 1 if agreed else 0, path, customer["id"], store_id))
    _insert_consent(store_id, customer["id"], agreed, path, user_id, ip)
    audit.log("customer.consent", store_id=store_id, target_type="customer", target_id=customer["id"],
              detail={"agreed": bool(agreed), "path": path})


def list_customers(store_id: int, q="", segment="all", tag="", product_id=None, page=1, per=20):
    seg_where, seg_params = segment_clause(segment)
    where, params = [seg_where, "c.store_id = ?"], [*seg_params, store_id]
    if q:
        like = f"%{q.strip()}%"
        where.append("(c.name LIKE ? OR REPLACE(c.phone,'-','') LIKE ? OR c.memo LIKE ?)")
        params += [like, f"%{normalize_phone(q)}%", like]
    if tag:
        where.append("c.tags LIKE ?")
        params.append(f'%"{tag}"%')
    if product_id:
        where.append("c.interest_product_id = ?")
        params.append(product_id)
    clause = " AND ".join(f"({w})" for w in where)
    total = query(f"SELECT COUNT(*) AS n FROM customers c WHERE {clause}", params, one=True)["n"]
    rows = query(
        f"""SELECT c.*, p.name AS interest_product_name
            FROM customers c LEFT JOIN products p ON p.id = c.interest_product_id
            WHERE {clause}
            ORDER BY (c.last_visit_at IS NULL), c.last_visit_at DESC, c.created_at DESC
            LIMIT ? OFFSET ?""",
        (*params, per, (page - 1) * per))
    return total, [dict(r) for r in rows]


def segment_counts(store_id: int) -> dict:
    out = {}
    for seg in ("all", "new", "loyal", "inactive", "consent"):
        clause, params = segment_clause(seg)
        out[seg] = query(f"SELECT COUNT(*) AS n FROM customers c WHERE {clause} AND c.store_id=?",
                         (*params, store_id), one=True)["n"]
    return out


def tags_all(store_id: int) -> list[str]:
    counter: dict[str, int] = {}
    for row in query("SELECT tags FROM customers WHERE store_id=? AND deleted_at IS NULL", (store_id,)):
        try:
            for tag in json.loads(row["tags"] or "[]"):
                counter[tag] = counter.get(tag, 0) + 1
        except ValueError:
            continue
    return [t for t, _ in sorted(counter.items(), key=lambda kv: -kv[1])[:20]]


def customer_summary(store_id: int) -> dict:
    row = query(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN marketing_consent = 1 THEN 1 ELSE 0 END) AS consented,
                  SUM(CASE WHEN created_at >= datetime('now','-30 days') THEN 1 ELSE 0 END) AS new30,
                  SUM(CASE WHEN last_visit_at IS NOT NULL AND last_visit_at < datetime('now','-60 days') THEN 1 ELSE 0 END) AS inactive,
                  SUM(point_balance) AS points
           FROM customers WHERE store_id = ? AND deleted_at IS NULL""", (store_id,), one=True)
    return dict(row)


# ───────────────────────── 구매/방문 ─────────────────────────
def record_purchase(store, customer, *, product_id=None, amount=0, quantity=1,
                    visited_on=None, note="", user_id=None) -> int:
    store_id = store["id"]
    amount = max(0, int(amount))
    quantity = max(1, int(quantity))
    if amount > 100_000_000:
        raise ServiceError("금액을 확인해 주세요.", "amount")
    product = None
    if product_id:
        product = query("SELECT * FROM products WHERE id=? AND store_id=?", (product_id, store_id), one=True)
        if not product:
            raise ServiceError("상품을 찾을 수 없습니다.", "product_id")
    product_name = product["name"] if product else "매장 이용"
    visited_at = kst_date_to_utc_iso(visited_on) if visited_on else utc_iso()
    earned = int(amount * float(store["point_rate"] or 0)) if store["points_enabled"] and amount >= store["point_min_amount"] else 0
    db = get_db()
    with db:
        cur = db.execute(
            """INSERT INTO purchases (store_id, customer_id, product_id, product_name, amount, quantity,
               points_earned, visited_at, note, created_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (store_id, customer["id"], product_id or None, product_name, amount, quantity,
             0, visited_at, note or "", user_id))
        purchase_id = cur.lastrowid
        db.execute(
            """UPDATE customers SET visit_count = visit_count + 1,
               total_spend = total_spend + ?,
               last_visit_at = CASE WHEN last_visit_at IS NULL OR last_visit_at < ? THEN ? ELSE last_visit_at END,
               first_visit_at = COALESCE(first_visit_at, ?), updated_at = datetime('now')
               WHERE id=? AND store_id=?""",
            (amount, visited_at, visited_at, visited_at, customer["id"], store_id))
        if earned:
            points.earn(store, customer, earned, "구매 적립", kind="purchase", ref_type="purchase",
                        ref_id=purchase_id, user_id=user_id, conn=db)
    audit.log("purchase.create", store_id=store_id, target_type="purchase", target_id=purchase_id,
              detail={"customer_id": customer["id"], "amount": amount, "product": product_name,
                      "points": earned})
    return purchase_id


def refund_purchase(store, purchase_id: int, reason: str, user_id=None) -> None:
    store_id = store["id"]
    purchase = query("SELECT * FROM purchases WHERE id=? AND store_id=?", (purchase_id, store_id), one=True)
    if not purchase:
        raise ServiceError("구매 기록을 찾을 수 없습니다.")
    if purchase["status"] == "refunded":
        raise ServiceError("이미 환불된 구매입니다.")
    customer = find_customer(store_id, purchase["customer_id"])
    if not customer:
        raise ServiceError("고객 정보를 찾을 수 없습니다.")
    db = get_db()
    with db:
        db.execute("UPDATE purchases SET status='refunded', refunded_at=datetime('now'), refunded_by=? "
                   "WHERE id=? AND store_id=?", (user_id, purchase_id, store_id))
        db.execute(
            """UPDATE customers SET visit_count = MAX(visit_count - 1, 0),
               total_spend = MAX(total_spend - ?, 0), updated_at = datetime('now')
               WHERE id=? AND store_id=?""", (purchase["amount"], customer["id"], store_id))
        fresh = db.execute("SELECT point_balance FROM customers WHERE id=? AND store_id=?",
                           (customer["id"], store_id)).fetchone()
        take = min(purchase["points_earned"], fresh["point_balance"] if fresh else 0)
        if take:
            points.spend(store, customer, take, f"환불: {reason or '고객 요청'}", kind="refund",
                         ref_type="purchase", ref_id=purchase_id, user_id=user_id, conn=db)
    audit.log("purchase.refund", store_id=store_id, target_type="purchase", target_id=purchase_id,
              detail={"customer_id": customer["id"], "amount": purchase["amount"],
                      "points_reversed": take, "reason": reason})


def purchase_history(store_id: int, customer_id: int, limit=100):
    return [dict(r) for r in query(
        """SELECT * FROM purchases WHERE store_id=? AND customer_id=? ORDER BY visited_at DESC LIMIT ?""",
        (store_id, customer_id, limit))]


# ───────────────────────── 일괄 등록 ─────────────────────────
def import_rows(store, rows: list[dict], *, source="csv", user_id=None, filename="") -> dict:
    store_id = store["id"]
    created = skipped = failed = 0
    errors, seen = [], set()
    for idx, row in enumerate(rows, start=1):
        phone = normalize_phone(row.get("phone"))
        name = (row.get("name") or "").strip()[:40]
        if not name or not is_mobile(phone):
            failed += 1
            if len(errors) < 50:
                errors.append({"row": idx, "name": name, "phone": row.get("phone", ""),
                               "reason": "이름 또는 휴대전화 번호가 올바르지 않습니다."})
            continue
        if phone in seen or customer_by_phone(store_id, phone):
            skipped += 1
            if len(errors) < 50:
                errors.append({"row": idx, "name": name, "phone": format_phone(phone),
                               "reason": "파일 안에서 중복되었거나 이미 등록된 번호입니다."})
            continue
        seen.add(phone)
        interest = _resolve_interest(store_id, row.get("interest"))
        try:
            create_customer(
                store, name=name, phone=phone, memo=(row.get("memo") or "")[:1000],
                tags=row.get("tags") or [], marketing_consent=bool(row.get("consent")),
                interest_product_id=interest, created_by=user_id, source=source,
                consent_path=source, ip="", log_audit=False)
            created += 1
        except ServiceError as exc:
            failed += 1
            if len(errors) < 50:
                errors.append({"row": idx, "name": name, "phone": format_phone(phone),
                               "reason": exc.message})
    job_id = execute(
        """INSERT INTO import_jobs (store_id, user_id, filename, source, total, created, skipped, failed, errors)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (store_id, user_id, filename or "", source, len(rows), created, skipped, failed,
         json.dumps(errors, ensure_ascii=False)))
    audit.log("customer.import", store_id=store_id, target_type="import", target_id=job_id,
              detail={"source": source, "total": len(rows), "created": created,
                      "skipped": skipped, "failed": failed})
    return {"job_id": job_id, "total": len(rows), "created": created, "skipped": skipped,
            "failed": failed, "errors": errors}


def _resolve_interest(store_id, value):
    if not value:
        return None
    product = query("SELECT id FROM products WHERE store_id=? AND name=?", (store_id, str(value).strip()),
                    one=True)
    return product["id"] if product else None


def get_import_job(store_id: int, job_id: int):
    row = query("SELECT * FROM import_jobs WHERE store_id=? AND id=?", (store_id, job_id), one=True)
    if not row:
        return None
    d = dict(row)
    try:
        d["errors_list"] = json.loads(d["errors"] or "[]")
    except ValueError:
        d["errors_list"] = []
    return d


# ───────────────────────── 통계 ─────────────────────────
def store_stats(store_id: int) -> dict:
    customers = customer_summary(store_id)
    today = query(
        """SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS amount FROM purchases
           WHERE store_id=? AND status='completed' AND date(visited_at,'+9 hours')=date('now','+9 hours')""",
        (store_id,), one=True)
    month = query(
        """SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS amount FROM purchases
           WHERE store_id=? AND status='completed'
             AND strftime('%Y-%m', visited_at, '+9 hours')=strftime('%Y-%m','now','+9 hours')""",
        (store_id,), one=True)
    recent = [dict(r) for r in query(
        """SELECT * FROM customers WHERE store_id=? AND deleted_at IS NULL
           ORDER BY created_at DESC LIMIT 5""", (store_id,))]
    sms = query("SELECT COUNT(*) AS n FROM sms_messages WHERE store_id=? AND status IN ('sent','simulated')",
                (store_id,), one=True)
    orders = query("SELECT COUNT(*) AS n FROM orders WHERE store_id=? AND status NOT IN ('canceled','done')",
                   (store_id,), one=True)
    coupons_used = query("SELECT COUNT(*) AS n FROM coupon_issues WHERE store_id=? AND status='used'",
                         (store_id,), one=True)
    return {"customers": customers, "today": dict(today), "month": dict(month), "recent": recent,
            "sms_sent": sms["n"], "orders_open": orders["n"], "coupons_used": coupons_used["n"]}


def parse_amount(raw) -> int:
    return max(0, won_to_int(raw))


def kst_today() -> str:
    return now_kst().strftime("%Y-%m-%d")
