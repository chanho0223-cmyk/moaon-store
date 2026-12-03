"""사장님 앱 로그인·휴대전화 인증·매장 등록."""
import json
from datetime import timedelta

from flask import (Blueprint, current_app, flash, g, redirect, render_template, request,
                   session, url_for)

from .. import audit, services
from ..auth import (PERMISSIONS, login_blocked, login_failed, login_store_user,
                    login_succeeded, logout_store_user)
from ..db import execute, query
from ..otp import request_otp, verify_otp
from ..utils import (format_phone, mask_phone, normalize_phone, now_kst, parse_hours,
                     valid_business_no, valid_slug, WEEKDAYS, DAY_KEYS, utc_iso)

bp = Blueprint("auth", __name__)

SIGNUP_TTL = 30  # 분


def _password_ok(pw: str) -> bool:
    return len(pw or "") >= 8 and any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)


def _signup_phone() -> str | None:
    verified = session.get("signup_verified_at")
    if not verified:
        return None
    try:
        if now_kst().timestamp() - float(verified) > SIGNUP_TTL * 60:
            return None
    except (TypeError, ValueError):
        return None
    return session.get("signup_phone")


# ───────────────────────── 로그인 ─────────────────────────
@bp.route("/app/login", methods=["GET", "POST"])
def login():
    if g.get("user"):
        return redirect(url_for("app_store.dashboard"))
    next_target = request.values.get("next", "")
    if request.method == "POST":
        phone = normalize_phone(request.form.get("phone"))
        password = request.form.get("password", "")
        cfg = current_app.config
        if login_blocked("store", phone, cfg["LOGIN_MAX_FAILURES"], cfg["LOGIN_WINDOW_MINUTES"]):
            flash("로그인 시도가 너무 많습니다. 10분 후 다시 시도해 주세요.", "error")
            return render_template("app/login.html", next_target=next_target)
        users = query(
            """SELECT u.*, s.status AS store_status, s.name AS store_name, s.slug AS store_slug
               FROM store_users u JOIN stores s ON s.id = u.store_id
               WHERE u.phone = ? AND u.status='active' ORDER BY u.id""", (phone,))
        matches = []
        for row in users:
            from werkzeug.security import check_password_hash
            if check_password_hash(row["password_hash"], password or ""):
                matches.append(row)
        if not matches:
            login_failed("store", phone)
            audit.log("auth.login_failed", actor_type="unknown", actor_name=mask_phone(phone),
                      detail={"phone": mask_phone(phone)})
            flash("휴대전화 번호 또는 비밀번호가 맞지 않습니다.", "error")
            return render_template("app/login.html", next_target=next_target)
        login_succeeded("store", phone)
        # 이용 종료된 매장은 로그인 자체를 막는다.
        matches = [m for m in matches if m["store_status"] != "terminated"]
        if not matches:
            flash("이용이 종료된 매장입니다. 모아온 고객센터로 문의해 주세요.", "error")
            return render_template("app/login.html", next_target=next_target)
        if len(matches) == 1:
            login_store_user(matches[0]["id"])
            execute("UPDATE store_users SET last_login_at = datetime('now') WHERE id = ?", (matches[0]["id"],))
            audit.log("auth.login", store_id=matches[0]["store_id"], actor_type="store",
                      actor_id=matches[0]["id"], actor_name=matches[0]["name"], detail={"role": matches[0]["role"]})
            if matches[0]["store_status"] != "active":
                return redirect(url_for(f"app_store.{matches[0]['store_status']}"))
            target = next_target if next_target.startswith("/") else url_for("app_store.dashboard")
            return redirect(target)
        # 같은 번호로 여러 매장: 매장 선택
        session["multi_choices"] = [m["id"] for m in matches]
        session["multi_next"] = next_target if next_target.startswith("/") else ""
        return redirect(url_for("auth.login_select"))

    return render_template("app/login.html", next_target=next_target)


@bp.route("/app/login/select", methods=["GET", "POST"])
def login_select():
    ids = session.get("multi_choices") or []
    rows = []
    if ids:
        placeholders = ",".join("?" * len(ids))
        rows = query(
            f"""SELECT u.*, s.name AS store_name, s.slug AS store_slug, s.status AS store_status
                FROM store_users u JOIN stores s ON s.id=u.store_id
                WHERE u.id IN ({placeholders}) AND u.status='active'""", ids)
    if not rows:
        flash("다시 로그인해 주세요.", "warning")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        uid = request.form.get("uid", type=int)
        chosen = next((r for r in rows if r["id"] == uid), None)
        if not chosen:
            flash("매장을 선택해 주세요.", "error")
            return render_template("app/login_select.html", rows=rows)
        target = session.get("multi_next", "") or ""
        login_store_user(chosen["id"])
        execute("UPDATE store_users SET last_login_at = datetime('now') WHERE id=?", (chosen["id"],))
        audit.log("auth.login", store_id=chosen["store_id"], actor_type="store", actor_id=chosen["id"],
                  actor_name=chosen["name"], detail={"role": chosen["role"], "multi": True})
        if chosen["store_status"] != "active":
            return redirect(url_for(f"app_store.{chosen['store_status']}"))
        return redirect(target if target.startswith("/") else url_for("app_store.dashboard"))
    return render_template("app/login_select.html", rows=rows)


@bp.post("/app/logout")
def logout():
    if g.get("user"):
        audit.log("auth.logout")
    logout_store_user()
    flash("로그아웃되었습니다.", "success")
    return redirect(url_for("auth.login"))


# ───────────────────────── 매장 가입 ─────────────────────────
@bp.route("/app/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        phone = normalize_phone(request.form.get("phone"))
        if not services_phone_ok(phone):
            flash("휴대전화 번호를 정확히 입력해 주세요.", "error")
            return render_template("app/signup_phone.html", phone=request.form.get("phone", ""))
        ok, message, code = request_otp(phone, "signup")
        session["signup_phone"] = phone
        flash(message, "success" if ok else "error")
        return render_template("app/signup_verify.html", phone=phone, dev_code=code)
    return render_template("app/signup_phone.html", phone="")


def services_phone_ok(phone: str) -> bool:
    from ..utils import is_mobile
    return is_mobile(phone)


@bp.route("/app/signup/verify", methods=["GET", "POST"])
def signup_verify():
    phone = session.get("signup_phone")
    if not phone:
        return redirect(url_for("auth.signup"))
    if request.method == "POST":
        if request.form.get("action") == "resend":
            ok, message, code = request_otp(phone, "signup")
            flash(message, "success" if ok else "error")
            return render_template("app/signup_verify.html", phone=phone, dev_code=code)
        code = request.form.get("code", "").strip()
        ok, message, _ = verify_otp(phone, "signup", code)
        if not ok:
            flash(message, "error")
            return render_template("app/signup_verify.html", phone=phone, dev_code=None)
        session["signup_verified_at"] = now_kst().timestamp()
        return redirect(url_for("auth.signup_store"))
    return render_template("app/signup_verify.html", phone=phone, dev_code=None)


@bp.route("/app/signup/store", methods=["GET", "POST"])
def signup_store():
    phone = _signup_phone()
    if not phone:
        flash("휴대전화 인증을 먼저 해 주세요.", "warning")
        return redirect(url_for("auth.signup"))
    plans = [dict(r) for r in query("SELECT * FROM plans ORDER BY monthly_fee")]
    form = {
        "store_name": "", "slug": "", "owner_name": "", "business_no": "", "business_name": "",
        "store_phone": "", "address": "", "plan_code": "basic",
    }
    if request.method == "POST":
        form.update({k: request.form.get(k, "").strip() for k in form})
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        errors = []
        if not form["store_name"] or len(form["store_name"]) > 60:
            errors.append("매장 이름을 입력해 주세요.")
        slug = (form["slug"] or "").lower()
        if not valid_slug(slug):
            errors.append("전용 주소는 영문 소문자·숫자·하이픈 3~30자로 입력해 주세요. (예: gaon-bunsik)")
        elif query("SELECT id FROM stores WHERE slug=?", (slug,), one=True):
            errors.append("이미 사용 중인 전용 주소입니다. 다른 주소를 입력해 주세요.")
        if not form["owner_name"]:
            errors.append("대표자 이름을 입력해 주세요.")
        if not valid_business_no(form["business_no"]):
            errors.append("사업자등록번호 10자리를 정확히 입력해 주세요. (예: 123-45-67890)")
        if not _password_ok(password):
            errors.append("비밀번호는 영문과 숫자를 포함해 8자 이상으로 정해 주세요.")
        if password != password2:
            errors.append("비밀번호 확인이 일치하지 않습니다.")
        if request.form.get("agree") != "1":
            errors.append("이용약관과 개인정보 처리방침에 동의해 주세요.")
        if not query("SELECT 1 FROM plans WHERE code=? AND is_active=1", (form["plan_code"],), one=True):
            form["plan_code"] = "basic"
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("app/signup_store.html", phone=phone, plans=plans, form=form)

        from werkzeug.security import generate_password_hash
        trial_end = utc_iso(now_kst() + timedelta(days=14))
        hours = json.dumps(parse_hours({}), ensure_ascii=False)
        store_id = execute(
            """INSERT INTO stores (slug, name, brand_color, phone, address, business_hours, status,
               business_no, business_name, owner_name, business_verified_at, qr_token, plan_code,
               subscription_status, trial_ends_at, next_billing_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (slug, form["store_name"], "#2563eb", form["store_phone"], form["address"], hours,
             "pending", form["business_no"], form["business_name"], form["owner_name"],
             utc_iso(), __import__("secrets").token_urlsafe(12), form["plan_code"] or "basic",
             "trial", trial_end, trial_end))
        user_id = execute(
            """INSERT INTO store_users (store_id, name, phone, password_hash, role, permissions)
               VALUES (?,?,?,?,?,?)""",
            (store_id, form["owner_name"], phone, generate_password_hash(password), "owner",
             json.dumps(list(PERMISSIONS.keys()))))
        audit.log("auth.signup", store_id=store_id, actor_type="store", actor_id=user_id,
                  actor_name=form["owner_name"],
                  detail={"store_name": form["store_name"], "slug": slug, "phone": mask_phone(phone),
                          "business_no": form["business_no"]})
        session.pop("signup_phone", None)
        session.pop("signup_verified_at", None)
        login_store_user(user_id)
        flash("매장 등록을 신청했습니다. 운영자 확인 후 이용할 수 있습니다.", "success")
        return redirect(url_for("app_store.pending"))
    # 추천 전용 주소
    if not form["slug"]:
        import secrets
        form["slug"] = "store-" + secrets.token_hex(3)
    return render_template("app/signup_store.html", phone=phone, plans=plans, form=form)
