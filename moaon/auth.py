"""로그인 세션·역할/권한(RBAC)·CSRF·로그인 제한."""
import functools
import hmac
import secrets
import threading
import time
from collections import defaultdict
from datetime import timedelta

from flask import (Flask, abort, flash, g, redirect, request, session, url_for)

from .db import query, query_dict
from .utils import now_kst, utc_iso

PERMISSIONS = {
    "customers.view": "고객 조회",
    "customers.edit": "고객 등록·수정",
    "customers.delete": "고객 삭제",
    "sms.send": "문자 발송",
    "points.adjust": "포인트 수정",
    "refunds.issue": "환불 처리",
    "coupons.manage": "쿠폰 관리",
    "orders.manage": "주문·예약 관리",
    "promo.use": "AI 홍보자료",
    "call.manage": "통화 후 안내 설정",
    "analytics.view": "성과 분석",
    "settings.manage": "매장 설정",
    "staff.manage": "직원 관리",
    "audit.view": "감사 로그 조회",
}

ROLE_LABELS = {"owner": "대표관리자", "manager": "매장관리자", "staff": "직원"}

ROLE_DEFAULTS = {
    "owner": list(PERMISSIONS.keys()),
    "manager": ["customers.view", "customers.edit", "sms.send", "points.adjust",
                "refunds.issue", "coupons.manage", "orders.manage", "promo.use",
                "call.manage", "analytics.view", "settings.manage", "audit.view"],
    "staff": ["customers.view"],
}


def has_perm(user, perm: str) -> bool:
    if not user:
        return False
    if user["role"] == "owner":
        return True
    perms = user.get("permission_list") if isinstance(user, dict) else None
    if perms is None:
        import json
        try:
            perms = json.loads(user["permissions"] or "[]")
        except (ValueError, TypeError):
            perms = []
    return perm in perms


def permissions_of(user) -> list[str]:
    if not user:
        return []
    if user["role"] == "owner":
        return list(PERMISSIONS.keys())
    import json
    try:
        return json.loads(user["permissions"] or "[]")
    except (ValueError, TypeError):
        return []


# ───────────────────────── 로그인 실패 제한(단일 프로세스용) ─────────────────────────
_failures: dict[str, list[float]] = defaultdict(list)
_fail_lock = threading.Lock()


def _key(scope: str, ident: str) -> str:
    return f"{scope}:{ident}"


def login_blocked(scope: str, ident: str, max_failures: int, window_min: int) -> bool:
    now = time.time()
    with _fail_lock:
        items = [t for t in _failures.get(_key(scope, ident), []) if now - t < window_min * 60]
        _failures[_key(scope, ident)] = items
        return len(items) >= max_failures


def login_failed(scope: str, ident: str) -> None:
    with _fail_lock:
        _failures[_key(scope, ident)].append(time.time())


def login_succeeded(scope: str, ident: str) -> None:
    with _fail_lock:
        _failures.pop(_key(scope, ident), None)


# ───────────────────────── 세션 ─────────────────────────
def load_store_context() -> None:
    """요청마다 session.uid → g.user / g.store."""
    g.user = None
    g.store = None
    uid = session.get("uid")
    if not uid:
        return
    row = query(
        """SELECT u.*, s.name AS store_name, s.slug AS store_slug, s.status AS store_status,
                  s.brand_color, s.logo_path, s.plan_code, s.subscription_status, s.trial_ends_at
           FROM store_users u JOIN stores s ON s.id = u.store_id
           WHERE u.id = ?""", (uid,), one=True)
    if not row:
        session.pop("uid", None)
        return
    g.user = dict(row)
    g.store = query("SELECT * FROM stores WHERE id = ?", (row["store_id"],), one=True)
    g.store = dict(g.store)


def login_store_user(user_id: int) -> None:
    session.clear()
    session["uid"] = user_id
    session.permanent = True
    session["csrf"] = secrets.token_urlsafe(32)


def logout_store_user() -> None:
    session.clear()


def login_platform(admin_id: int) -> None:
    session.clear()
    session["admin_id"] = admin_id
    session.permanent = True
    session["csrf"] = secrets.token_urlsafe(32)


def logout_platform() -> None:
    session.clear()


def current_redirect_target() -> str:
    return request.full_path.rstrip("?") if request.query_string else request.path


def store_login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("user"):
            flash("로그인이 필요합니다.", "warning")
            return redirect(url_for("auth.login", next=current_redirect_target()))
        if g.user["status"] != "active":
            logout_store_user()
            flash("사용이 중지된 계정입니다. 대표관리자에게 문의하세요.", "error")
            return redirect(url_for("auth.login"))
        store = g.store
        if store["status"] in ("pending", "suspended", "terminated"):
            allowed = {
                "app_store.pending": "pending",
                "app_store.suspended": "suspended",
                "app_store.terminated": "terminated",
                "auth.logout": store["status"],
            }
            endpoint = request.endpoint or ""
            if endpoint not in allowed:
                return redirect(url_for(f"app_store.{store['status']}"))
        return view(*args, **kwargs)
    return wrapped


def permission_required(perm: str):
    def deco(view):
        @functools.wraps(view)
        @store_login_required
        def wrapped(*args, **kwargs):
            if not has_perm(g.user, perm):
                abort(403, description="이 작업을 할 권한이 없습니다. 대표관리자에게 권한을 요청하세요.")
            return view(*args, **kwargs)
        return wrapped
    return deco


def owner_required(view):
    @functools.wraps(view)
    @store_login_required
    def wrapped(*args, **kwargs):
        if g.user["role"] != "owner":
            abort(403, description="대표관리자만 사용할 수 있습니다.")
        return view(*args, **kwargs)
    return wrapped


def platform_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        g.admin = None
        admin_id = session.get("admin_id")
        if admin_id:
            row = query("SELECT * FROM platform_admins WHERE id = ? AND is_active = 1", (admin_id,), one=True)
            g.admin = dict(row) if row else None
        if not g.admin:
            session.pop("admin_id", None)
            if request.endpoint != "admin.login":
                return redirect(url_for("admin.login", next=request.path))
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)
    return wrapped


# ───────────────────────── CSRF ─────────────────────────
def csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def csrf_protect(app: Flask) -> None:
    @app.before_request
    def _csrf_check():  # pragma: no cover - 요청마다 실행
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        if request.path.startswith("/api/"):  # 기기 API 는 Bearer 토큰으로 인증
            return None
        sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
        expected = session.get("csrf")
        if not expected or not sent or not hmac.compare_digest(str(sent), str(expected)):
            abort(400, description="보안 토큰이 만료되었습니다. 화면을 새로고침한 뒤 다시 시도해 주세요.")
        return None


def next_url(default: str, fallback_endpoint: str = "app_store.dashboard") -> str:
    target = request.args.get("next") or request.form.get("next") or ""
    if target.startswith("/") and not target.startswith("//"):
        return target
    return url_for(default) if default.startswith("/") else url_for(fallback_endpoint)


def cleanup_expired_sessions() -> None:
    """만료된 OTP·가입 세션 정리(스케줄러 없이 요청 시 가끔 호출)."""
    if secrets.randbelow(50) != 0:
        return
    from .db import execute
    execute("DELETE FROM otp_codes WHERE created_at < datetime('now','-1 day')")
