"""서비스 운영자 웹 관리자 — 매장 승인·정지·해지, 요금제·구독, 전체 현황·감사 로그."""
import json
from datetime import timedelta

from flask import (Blueprint, current_app, flash, g, redirect, render_template, request,
                   send_file, url_for)
from werkzeug.security import check_password_hash

from .. import analytics, audit, subscription
from ..auth import (login_blocked, login_failed, login_platform, login_succeeded,
                    logout_platform, platform_required)
from ..db import execute, query
from ..utils import fmt_won, now_kst, page_args, utc_iso

bp = Blueprint("admin", __name__)


@bp.route("/admin/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        cfg = current_app.config
        if login_blocked("platform", email, cfg["LOGIN_MAX_FAILURES"], cfg["LOGIN_WINDOW_MINUTES"]):
            flash("로그인 시도가 너무 많습니다. 10분 후 다시 시도해 주세요.", "error")
            return render_template("admin/login.html")
        admin = query("SELECT * FROM platform_admins WHERE lower(email)=? AND is_active=1", (email,), one=True)
        if not admin or not check_password_hash(admin["password_hash"], password):
            login_failed("platform", email)
            flash("이메일 또는 비밀번호가 맞지 않습니다.", "error")
            return render_template("admin/login.html")
        login_succeeded("platform", email)
        login_platform(admin["id"])
        execute("UPDATE platform_admins SET last_login_at=datetime('now') WHERE id=?", (admin["id"],))
        g.admin = dict(admin)
        audit.log("platform.login", actor_type="platform", actor_id=admin["id"], actor_name=admin["name"],
                  detail={"email": email})
        return redirect(url_for("admin.dashboard"))
    if g.get("admin"):
        return redirect(url_for("admin.dashboard"))
    return render_template("admin/login.html")


@bp.post("/admin/logout")
def logout():
    if g.get("admin"):
        audit.log("auth.logout", actor_type="platform", actor_id=g.admin["id"], actor_name=g.admin["name"])
    logout_platform()
    flash("로그아웃되었습니다.", "success")
    return redirect(url_for("admin.login"))


@bp.get("/admin")
@platform_required
def dashboard():
    metrics = analytics.admin_metrics()
    summary = subscription.subscription_summary()
    pending = [dict(r) for r in query(
        """SELECT s.*, p.name AS plan_name FROM stores s JOIN plans p ON p.code=s.plan_code
           WHERE s.status='pending' ORDER BY s.id LIMIT 8""")]
    recent = [dict(r) for r in query(
        "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 12")]
    for r in recent:
        r["action_label"] = audit.label(r["action"])
    stores = [dict(r) for r in query(
        """SELECT s.*, p.name AS plan_name,
                  (SELECT COUNT(*) FROM customers c WHERE c.store_id=s.id AND c.deleted_at IS NULL) AS customers
           FROM stores s JOIN plans p ON p.code=s.plan_code ORDER BY s.id DESC LIMIT 8""")]
    return render_template("admin/dashboard.html", metrics=metrics, summary=summary,
                           pending=pending, recent=recent, stores=stores)


@bp.get("/admin/stores")
@platform_required
def stores():
    page, per = page_args(request)
    status = request.args.get("status", "all")
    q = request.args.get("q", "").strip()
    where, params = [], []
    if status != "all":
        where.append("s.status=?")
        params.append(status)
    if q:
        where.append("(s.name LIKE ? OR s.slug LIKE ? OR s.business_no LIKE ?)")
        like = f"%{q}%"
        params += [like, like, like]
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = query(f"SELECT COUNT(*) AS n FROM stores s{clause}", params, one=True)["n"]
    rows = [dict(r) for r in query(
        f"""SELECT s.*, p.name AS plan_name, p.monthly_fee,
                   (SELECT COUNT(*) FROM customers c WHERE c.store_id=s.id AND c.deleted_at IS NULL) AS customers,
                   (SELECT COUNT(*) FROM store_users u WHERE u.store_id=s.id AND u.status='active') AS staff
            FROM stores s JOIN plans p ON p.code=s.plan_code{clause}
            ORDER BY s.id DESC LIMIT ? OFFSET ?""", (*params, per, (page - 1) * per))]
    counts = {}
    for st in ("all", "pending", "active", "suspended", "terminated"):
        counts[st] = query(f"SELECT COUNT(*) AS n FROM stores{' WHERE status=?' if st != 'all' else ''}",
                           (() if st == "all" else (st,)), one=True)["n"]
    return render_template("admin/stores.html", stores=rows, total=total, page=page, per=per,
                           pages=max(1, (total + per - 1) // per), status=status, q=q, counts=counts)


@bp.get("/admin/stores/<int:store_id>")
@platform_required
def store_detail(store_id):
    store = query("""SELECT s.*, p.name AS plan_name, p.monthly_fee, p.max_customers, p.max_staff, p.ai_limit
                     FROM stores s JOIN plans p ON p.code=s.plan_code WHERE s.id=?""", (store_id,), one=True)
    if not store:
        from flask import abort
        abort(404)
    owners = [dict(r) for r in query(
        "SELECT id, name, phone, role, status, created_at, last_login_at FROM store_users "
        "WHERE store_id=? ORDER BY role='owner' DESC, id", (store_id,))]
    usage = subscription.usage(store)
    counts = {
        "customers": query("SELECT COUNT(*) AS n FROM customers WHERE store_id=? AND deleted_at IS NULL",
                           (store_id,), one=True)["n"],
        "consented": query("SELECT COUNT(*) AS n FROM customers WHERE store_id=? AND deleted_at IS NULL "
                           "AND marketing_consent=1", (store_id,), one=True)["n"],
        "orders": query("SELECT COUNT(*) AS n FROM orders WHERE store_id=?", (store_id,), one=True)["n"],
        "sms": query("SELECT COUNT(*) AS n FROM sms_messages WHERE store_id=?", (store_id,), one=True)["n"],
        "ai": query("SELECT COUNT(*) AS n FROM ai_usage WHERE store_id=?", (store_id,), one=True)["n"],
    }
    invoices = subscription.store_invoices(store_id)
    logs = []
    for r in query("SELECT * FROM audit_logs WHERE store_id=? ORDER BY id DESC LIMIT 30", (store_id,)):
        d = dict(r)
        d["action_label"] = audit.label(d["action"])
        try:
            d["detail_dict"] = json.loads(d["detail"] or "{}")
        except ValueError:
            d["detail_dict"] = {}
        logs.append(d)
    plans = subscription.plans(active_only=True)
    return render_template("admin/store_detail.html", store=store, owners=owners, usage=usage,
                           counts=counts, invoices=invoices, logs=logs, plans=plans)


def _store_or_404(store_id):
    from flask import abort
    store = query("SELECT * FROM stores WHERE id=?", (store_id,), one=True)
    if not store:
        abort(404)
    return store


@bp.post("/admin/stores/<int:store_id>/approve")
@platform_required
def store_approve(store_id):
    store = _store_or_404(store_id)
    if store["status"] == "active":
        flash("이미 이용 중인 매장입니다.", "info")
        return redirect(url_for("admin.store_detail", store_id=store_id))
    trial_end = utc_iso(now_kst() + timedelta(days=14))
    execute("""UPDATE stores SET status='active', status_reason=NULL, approved_at=datetime('now'),
               approved_by=?, trial_ends_at=?, next_billing_at=?, subscription_status='trial'
               WHERE id=?""",
            (g.admin["id"], trial_end, trial_end, store_id))
    audit.log("store.approve", store_id=store_id, target_type="store", target_id=store_id,
              detail={"store": store["name"], "trial_ends_at": trial_end})
    flash("매장을 승인했습니다. 14일 체험이 시작됩니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/suspend")
@platform_required
def store_suspend(store_id):
    store = _store_or_404(store_id)
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("정지 사유를 입력해 주세요.", "error")
        return redirect(url_for("admin.store_detail", store_id=store_id))
    execute("""UPDATE stores SET status='suspended', status_reason=?, suspended_at=datetime('now')
               WHERE id=?""", (reason[:300], store_id))
    audit.log("store.suspend", store_id=store_id, target_type="store", target_id=store_id,
              detail={"reason": reason})
    flash("매장을 정지했습니다. 고객 화면도 함께 중지됩니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/reactivate")
@platform_required
def store_reactivate(store_id):
    store = _store_or_404(store_id)
    execute("""UPDATE stores SET status='active', status_reason=NULL, suspended_at=NULL WHERE id=?""",
            (store_id,))
    audit.log("store.reactivate", store_id=store_id, target_type="store", target_id=store_id)
    flash("매장 정지를 해제했습니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/terminate")
@platform_required
def store_terminate(store_id):
    store = _store_or_404(store_id)
    reason = request.form.get("reason", "").strip()
    if request.form.get("confirm") != "1":
        flash("해지 확인에 체크해 주세요.", "error")
        return redirect(url_for("admin.store_detail", store_id=store_id))
    execute("""UPDATE stores SET status='terminated', status_reason=?, terminated_at=datetime('now'),
               subscription_status='canceled' WHERE id=?""", (reason[:300] or "해지", store_id))
    audit.log("store.terminate", store_id=store_id, target_type="store", target_id=store_id,
              detail={"reason": reason})
    flash("매장을 해지했습니다. 데이터는 보관되며 로그인이 차단됩니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/plan")
@platform_required
def store_plan(store_id):
    store = _store_or_404(store_id)
    plan = subscription.plan(request.form.get("plan_code", ""))
    if not plan:
        flash("요금제를 선택해 주세요.", "error")
        return redirect(url_for("admin.store_detail", store_id=store_id))
    execute("UPDATE stores SET plan_code=? WHERE id=?", (plan["code"], store_id))
    audit.log("store.plan_change", store_id=store_id, target_type="store", target_id=store_id,
              detail={"plan": plan["code"], "fee": plan["monthly_fee"]})
    flash(f"요금제를 {plan['name']}({fmt_won(plan['monthly_fee'])})으로 바꿨습니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/subscription")
@platform_required
def store_subscription(store_id):
    store = _store_or_404(store_id)
    status = request.form.get("subscription_status", "")
    if status not in ("trial", "active", "past_due", "canceled"):
        flash("구독 상태를 확인해 주세요.", "error")
        return redirect(url_for("admin.store_detail", store_id=store_id))
    execute("UPDATE stores SET subscription_status=? WHERE id=?", (status, store_id))
    audit.log("store.subscription", store_id=store_id, target_type="store", target_id=store_id,
              detail={"status": status})
    flash("구독 상태를 바꿨습니다.", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.post("/admin/stores/<int:store_id>/invoice")
@platform_required
def store_invoice(store_id):
    store = _store_or_404(store_id)
    subscription.invoice_create(
        store, request.form.get("period_start", ""), request.form.get("period_end", ""),
        request.form.get("amount") or 0, status=request.form.get("status", "test_paid"),
        memo=request.form.get("memo", ""), admin=g.admin)
    flash("구독 청구를 기록했습니다. (테스트, 실제 결제 없음)", "success")
    return redirect(url_for("admin.store_detail", store_id=store_id))


@bp.route("/admin/plans", methods=["GET", "POST"])
@platform_required
def plans():
    if request.method == "POST":
        action = request.form.get("action", "update")
        try:
            if action == "create":
                subscription.create_plan(request.form.get("code", ""), {
                    "name": request.form.get("name"), "monthly_fee": request.form.get("monthly_fee"),
                    "max_customers": request.form.get("max_customers"),
                    "max_staff": request.form.get("max_staff"),
                    "ai_limit": request.form.get("ai_limit", 30),
                    "sms_included": request.form.get("sms_included", 0),
                    "features": request.form.get("features", "[]"),
                    "sort_order": request.form.get("sort_order", 0)}, g.admin)
            else:
                subscription.update_plan(request.form.get("code", ""), {
                    "name": request.form.get("name"), "monthly_fee": request.form.get("monthly_fee"),
                    "max_customers": request.form.get("max_customers"),
                    "max_staff": request.form.get("max_staff"),
                    "ai_limit": request.form.get("ai_limit", 30),
                    "sms_included": request.form.get("sms_included", 0),
                    "features": request.form.get("features", "[]"),
                    "is_active": request.form.get("is_active") == "1",
                    "sort_order": request.form.get("sort_order", 0)}, g.admin)
            flash("요금제를 저장했습니다.", "success")
        except subscription.PlanError as exc:
            flash(exc.message, "error")
        return redirect(url_for("admin.plans"))
    return render_template("admin/plans.html", plans=subscription.plans(active_only=False))


@bp.get("/admin/subscriptions")
@platform_required
def subscriptions():
    rows = subscription.export_rows()
    summary = subscription.subscription_summary()
    return render_template("admin/subscriptions.html", rows=rows, summary=summary)


@bp.get("/admin/subscriptions/export.csv")
@platform_required
def subscriptions_export():
    from io import BytesIO
    return send_file(BytesIO(subscription.export_csv()), mimetype="text/csv", as_attachment=True,
                     download_name="모아온_구독목록.csv")


@bp.get("/admin/audit")
@platform_required
def audit_log():
    page, per = page_args(request, 30)
    action = request.args.get("action", "")
    store_id = request.args.get("store", type=int)
    where, params = [], []
    if action:
        where.append("action LIKE ?")
        params.append(f"{action}%")
    if store_id:
        where.append("store_id=?")
        params.append(store_id)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = query(f"SELECT COUNT(*) AS n FROM audit_logs{clause}", params, one=True)["n"]
    logs = []
    for r in query(f"SELECT * FROM audit_logs{clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                   (*params, per, (page - 1) * per)):
        d = dict(r)
        d["action_label"] = audit.label(d["action"])
        try:
            d["detail_dict"] = json.loads(d["detail"] or "{}")
        except ValueError:
            d["detail_dict"] = {}
        store_row = query("SELECT name FROM stores WHERE id=?", (d["store_id"],), one=True) if d["store_id"] else None
        d["store_name"] = store_row["name"] if store_row else ""
        logs.append(d)
    actions = sorted({r["action"] for r in query("SELECT DISTINCT action FROM audit_logs")})
    return render_template("admin/audit.html", logs=logs, total=total, page=page, per=per,
                           pages=max(1, (total + per - 1) // per), action=action, store_id=store_id,
                           action_options=[(a, audit.label(a)) for a in actions])
