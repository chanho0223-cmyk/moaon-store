"""사장님 앱 공통(대시보드·상태 안내·계정·감사 로그)."""
import json
from datetime import timedelta

from flask import (Blueprint, flash, g, redirect, render_template, request, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from .. import audit, comms, coupons, points, promo, services, subscription
from ..auth import has_perm, store_login_required
from ..db import execute, query
from ..utils import (fmt_date, now_kst, parse_db_dt, parse_hours, page_args,
                     store_open_state, utc_iso)

bp = Blueprint("app_store", __name__)


# ───────────────────────── 공통 헬퍼 ─────────────────────────
def customer_or_404(customer_id: int):
    from flask import abort
    customer = services.find_customer(g.store["id"], customer_id)
    if not customer:
        abort(404)
    return customer


def products(active_only=False):
    sql = "SELECT * FROM products WHERE store_id=?"
    if active_only:
        sql += " AND is_active=1"
    sql += " ORDER BY sort_order, id"
    return [dict(r) for r in query(sql, (g.store["id"],))]


def pending_orders_count() -> int:
    return query("""SELECT COUNT(*) AS n FROM orders WHERE store_id=?
                    AND status IN ('received','accepted','ready')""",
                 (g.store["id"],), one=True)["n"]


@bp.app_context_processor
def _app_globals():
    if not g.get("store"):
        return {"pending_orders_count": 0}
    return {"pending_orders_count": pending_orders_count()}


@bp.before_request
def _housekeeping():
    """요청 시 가끔 만료 포인트·쿠폰·예약 문자 처리(별도 워커 없이도 데모가 돌아가게)."""
    import secrets
    if request.endpoint and request.endpoint.startswith("app_store") and secrets.randbelow(8) == 0:
        try:
            points.expire_due(g.store["id"])
            coupons.expire_due(g.store["id"])
            comms.process_due(5)
        except Exception:
            pass


# ───────────────────────── 대시보드 ─────────────────────────
@bp.route("/app")
@store_login_required
def dashboard():
    store = g.store
    services.ensure_qr_token(store)
    stats = services.store_stats(store["id"])
    plan = services.plan_of(store)
    usage = subscription.usage(store)
    trial_left = None
    if store["trial_ends_at"]:
        end = parse_db_dt(store["trial_ends_at"])
        if end:
            trial_left = max(0, (end - now_kst()).days)
    open_state = store_open_state(parse_hours(store["business_hours"]))
    snippets = {
        "sms_pending": query(
            """SELECT COUNT(*) AS n FROM sms_messages WHERE store_id=? AND mode='phone_plan'
               AND status='prepared'""", (store["id"],), one=True)["n"],
        "ai_used": promo.used_this_month(store["id"]),
        "ai_limit": promo.limit_for(store),
        "calls_today": query(
            """SELECT COUNT(*) AS n FROM call_events WHERE store_id=?
               AND date(created_at,'+9 hours')=date('now','+9 hours')""", (store["id"],), one=True)["n"],
    }
    return render_template("app/dashboard.html", stats=stats, plan=plan, usage=usage,
                           trial_left=trial_left, open_state=open_state, snippets=snippets,
                           qr_url=services.store_join_url(store))


# ───────────────────────── 상태 안내 ─────────────────────────
@bp.route("/app/pending")
@store_login_required
def pending():
    return render_template("app/pending.html", store=g.store)


@bp.route("/app/suspended")
@store_login_required
def suspended():
    return render_template("app/suspended.html", store=g.store)


@bp.route("/app/terminated")
@store_login_required
def terminated():
    return render_template("app/terminated.html", store=g.store)


# ───────────────────────── 전체 메뉴 ─────────────────────────
@bp.route("/app/more")
@store_login_required
def more():
    return render_template("app/more.html")


# ───────────────────────── 계정 ─────────────────────────
@bp.route("/app/account", methods=["GET", "POST"])
@store_login_required
def account():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("new_password2", "")
        if not check_password_hash(g.user["password_hash"], current):
            flash("현재 비밀번호가 맞지 않습니다.", "error")
        elif len(new) < 8 or not any(c.isalpha() for c in new) or not any(c.isdigit() for c in new):
            flash("새 비밀번호는 영문과 숫자를 포함해 8자 이상이어야 합니다.", "error")
        elif new != confirm:
            flash("새 비밀번호 확인이 일치하지 않습니다.", "error")
        else:
            execute("UPDATE store_users SET password_hash=? WHERE id=?",
                    (generate_password_hash(new), g.user["id"]))
            audit.log("auth.password_change")
            flash("비밀번호를 바꿨습니다.", "success")
            return redirect(url_for("app_store.account"))
    return render_template("app/account.html")


# ───────────────────────── 감사 로그 ─────────────────────────
@bp.route("/app/audit")
@store_login_required
def audit_log():
    if not (g.user["role"] == "owner" or has_perm(g.user, "audit.view")):
        from flask import abort
        abort(403)
    page, per = page_args(request)
    action = request.args.get("action", "")
    actor = request.args.get("actor", "")
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    where, params = ["store_id=?"], [g.store["id"]]
    if action:
        where.append("action LIKE ?")
        params.append(f"{action}%")
    if actor:
        where.append("actor_name LIKE ?")
        params.append(f"%{actor}%")
    if date_from:
        where.append("date(created_at,'+9 hours') >= ?")
        params.append(date_from)
    if date_to:
        where.append("date(created_at,'+9 hours') <= ?")
        params.append(date_to)
    clause = " AND ".join(where)
    total = query(f"SELECT COUNT(*) AS n FROM audit_logs WHERE {clause}", params, one=True)["n"]
    rows = query(f"SELECT * FROM audit_logs WHERE {clause} ORDER BY id DESC LIMIT ? OFFSET ?",
                 (*params, per, (page - 1) * per))
    logs = []
    for r in rows:
        d = dict(r)
        try:
            d["detail_dict"] = json.loads(d["detail"] or "{}")
        except ValueError:
            d["detail_dict"] = {}
        d["action_label"] = audit.label(d["action"])
        logs.append(d)
    actions = sorted({r["action"] for r in query("SELECT DISTINCT action FROM audit_logs WHERE store_id=?",
                                                (g.store["id"],))})
    return render_template("app/audit.html", logs=logs, total=total, page=page, per=per,
                           pages=max(1, (total + per - 1) // per), action=action, actor=actor,
                           date_from=date_from, date_to=date_to,
                           action_options=[(a, audit.label(a)) for a in actions])
