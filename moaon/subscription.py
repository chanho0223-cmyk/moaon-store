"""요금제·구독(테스트 청구)·사용량."""
import csv
import io
import json

from . import audit
from .db import execute, query
from .utils import fmt_won, now_kst, utc_iso


class PlanError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def plans(active_only=False):
    sql = "SELECT * FROM plans"
    if active_only:
        sql += " WHERE is_active=1"
    sql += " ORDER BY sort_order, monthly_fee"
    return [dict(r) for r in query(sql)]


def plan(code):
    return query("SELECT * FROM plans WHERE code=?", (code,), one=True)


def update_plan(code, data, admin) -> None:
    p = plan(code)
    if not p:
        raise PlanError("요금제를 찾을 수 없습니다.")
    try:
        fee = max(0, int(data.get("monthly_fee", p["monthly_fee"])))
        max_customers = data.get("max_customers")
        max_customers = None if max_customers in ("", None) else max(0, int(max_customers))
        max_staff = data.get("max_staff")
        max_staff = None if max_staff in ("", None) else max(0, int(max_staff))
        ai_limit = max(0, int(data.get("ai_limit", p["ai_limit"])))
        sms_included = max(0, int(data.get("sms_included", p["sms_included"])))
    except (TypeError, ValueError):
        raise PlanError("숫자 항목을 확인해 주세요.")
    execute(
        """UPDATE plans SET name=?, monthly_fee=?, billing_months=?, max_customers=?, max_staff=?,
           ai_limit=?, sms_included=?, features=?, is_active=?, sort_order=?, updated_at=datetime('now')
           WHERE code=?""",
        (data.get("name", p["name"])[:40], fee, max(1, int(data.get("billing_months", p["billing_months"]) or 1)),
         max_customers, max_staff, ai_limit, sms_included,
         data.get("features", p["features"]), 1 if data.get("is_active", p["is_active"]) else 0,
         int(data.get("sort_order", p["sort_order"]) or 0), code))
    audit.log("plan.update", actor_type="platform", actor_id=admin["id"], actor_name=admin["name"],
              target_type="plan", target_id=code,
              detail={"name": data.get("name", p["name"]), "fee": fee, "ai_limit": ai_limit})


def create_plan(code, data, admin) -> None:
    code = (code or "").strip().lower()
    if not code or len(code) > 20 or not code.replace("-", "").isalnum():
        raise PlanError("요금제 코드는 영문·숫자 20자 이내로 입력해 주세요.")
    if plan(code):
        raise PlanError("이미 있는 요금제 코드입니다.")
    execute(
        """INSERT INTO plans (code, name, monthly_fee, billing_months, max_customers, max_staff, ai_limit,
           sms_included, features, is_active, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (code, data.get("name") or code, int(data.get("monthly_fee") or 0),
         max(1, int(data.get("billing_months") or 1)),
         data.get("max_customers") or None, data.get("max_staff") or None,
         int(data.get("ai_limit") or 30), int(data.get("sms_included") or 0),
         data.get("features") or "[]", 1, int(data.get("sort_order") or 0)))
    audit.log("plan.create", actor_type="platform", actor_id=admin["id"], actor_name=admin["name"],
              target_type="plan", target_id=code, detail={"name": data.get("name")})


def usage(store) -> dict:
    customers = query("SELECT COUNT(*) AS n FROM customers WHERE store_id=? AND deleted_at IS NULL",
                      (store["id"],), one=True)["n"]
    staff = query("SELECT COUNT(*) AS n FROM store_users WHERE store_id=? AND status='active'",
                  (store["id"],), one=True)["n"]
    p = plan(store["plan_code"])
    return {"customers": customers, "staff": staff,
            "max_customers": p["max_customers"] if p else None,
            "max_staff": p["max_staff"] if p else None,
            "ai_limit": p["ai_limit"] if p else 30}


def mrr() -> int:
    row = query(
        """SELECT COALESCE(SUM(p.monthly_fee * 1.0 / COALESCE(p.billing_months,1)),0) AS mrr FROM stores s
           JOIN plans p ON p.code=s.plan_code
           WHERE s.status='active' AND s.subscription_status IN ('active','trial')""", one=True)
    return row["mrr"]


def invoice_create(store, period_start, period_end, amount, status="test_paid", memo="", admin=None):
    p = plan(store["plan_code"])
    amount = int(amount if amount not in (None, "") else (p["monthly_fee"] if p else 0))
    invoice_id = execute(
        """INSERT INTO subscription_invoices (store_id, period_start, period_end, amount, status, paid_at, memo)
           VALUES (?,?,?,?,?,?,?)""",
        (store["id"], period_start, period_end, amount, status,
         utc_iso() if status == "test_paid" else None, memo or "테스트 청구"))
    audit.log("subscription.invoice", store_id=store["id"], actor_type="platform" if admin else "store",
              actor_id=admin["id"] if admin else None, actor_name=admin["name"] if admin else None,
              target_type="invoice", target_id=invoice_id,
              detail={"amount": amount, "status": status, "test_mode": True})
    return invoice_id


def store_invoices(store_id):
    return [dict(r) for r in query(
        "SELECT * FROM subscription_invoices WHERE store_id=? ORDER BY id DESC", (store_id,))]


def subscription_summary() -> dict:
    row = query(
        """SELECT
             SUM(CASE WHEN s.status='active' THEN 1 ELSE 0 END) AS active_stores,
             SUM(CASE WHEN s.subscription_status='trial' THEN 1 ELSE 0 END) AS trials,
             SUM(CASE WHEN s.subscription_status='past_due' THEN 1 ELSE 0 END) AS past_due,
             SUM(CASE WHEN s.subscription_status='canceled' THEN 1 ELSE 0 END) AS canceled
           FROM stores s""", one=True)
    d = dict(row)
    d["mrr"] = mrr()
    d["invoices_test"] = query("SELECT COUNT(*) AS n, COALESCE(SUM(amount),0) AS amount "
                               "FROM subscription_invoices WHERE status='test_paid'", one=True).__getitem__("amount")
    return d


def export_rows():
    return [dict(r) for r in query(
        """SELECT s.id, s.name, s.slug, s.status, s.plan_code, p.name AS plan_name, p.monthly_fee,
                  p.billing_months, s.subscription_status, s.trial_ends_at, s.next_billing_at, s.created_at
           FROM stores s JOIN plans p ON p.code=s.plan_code ORDER BY s.id""")]


def export_csv() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["매장ID", "상호", "전용주소", "상태", "요금제코드", "요금제", "월요금", "결제주기(개월)",
                "구독상태", "체험종료", "다음청구", "가입일"])
    names = {"pending": "승인대기", "active": "이용중", "suspended": "정지", "terminated": "해지",
             "trial": "체험", "canceled": "해지", "past_due": "미납"}
    for r in export_rows():
        w.writerow([r["id"], r["name"], r["slug"], names.get(r["status"], r["status"]),
                    r["plan_code"], r["plan_name"], r["monthly_fee"], r.get("billing_months", 1),
                    names.get(r["subscription_status"], r["subscription_status"]),
                    (r["trial_ends_at"] or "")[:10], (r["next_billing_at"] or "")[:10],
                    (r["created_at"] or "")[:10]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
