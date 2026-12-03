"""모아온 단골매장 — Flask 앱 팩토리."""
import os
from pathlib import Path

from flask import Flask, g, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from . import auth
from .db import close_db, init_db, query
from .utils import (DAY_KEYS, WEEKDAYS, fmt_date, fmt_dt, fmt_won, format_business_no,
                    format_phone, hours_summary, load_json, mask_phone, parse_hours,
                    relative_days)
from .sms import sms_byte_length


def create_app(test_config: dict | None = None) -> Flask:
    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(__name__, template_folder=str(base_dir / "templates"),
                static_folder=str(base_dir / "static"))
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    if app.config.get("TRUST_PROXY"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    app.teardown_appcontext(close_db)
    auth.csrf_protect(app)

    @app.before_request
    def _load_context():
        if request.endpoint == "static":
            return None
        auth.load_store_context()
        return None

    # ── 템플릿 필터/전역 ──
    app.jinja_env.filters.update({
        "won": fmt_won,
        "phone": format_phone,
        "mask_phone": mask_phone,
        "dt": fmt_dt,
        "date": fmt_date,
        "relative": relative_days,
        "bizno": format_business_no,
        "json_load": load_json,
        "sms_bytes": sms_byte_length,
    })

    @app.context_processor
    def inject_globals():
        user = g.get("user")
        store = g.get("store")

        def page_url(n):
            args = request.args.to_dict()
            args["page"] = n
            return url_for(request.endpoint or "public.home", **args)

        return {
            "csrf_token": auth.csrf_token,
            "current_user": user,
            "current_store": store,
            "can": lambda perm: auth.has_perm(user, perm),
            "permission_labels": auth.PERMISSIONS,
            "role_labels": auth.ROLE_LABELS,
            "role_defaults": auth.ROLE_DEFAULTS,
            "day_keys": DAY_KEYS,
            "weekdays": WEEKDAYS,
            "hours_summary": hours_summary,
            "parse_hours": parse_hours,
            "current_year": 2026,
            "page_url": page_url,
        }

    # ── 보안 헤더 ──
    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; "
            "base-uri 'self'; form-action 'self'")
        if request.path.startswith(("/app", "/admin", "/s/", "/signup")):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    # 라우트 모듈을 먼저 불러 블루프린트에 등록한 뒤 블루프린트를 등록한다.
    from .routes import public_base, public, public_order  # noqa: F401
    from .routes import app_base, app_customers, app_sms, app_commerce, app_store  # noqa: F401
    from .routes import auth_routes, admin, api  # noqa: F401
    from .routes.public_base import bp as public_bp
    from .routes.auth_routes import bp as auth_bp
    from .routes.app_base import bp as app_bp
    from .routes.admin import bp as admin_bp
    from .routes.api import bp as api_bp
    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(app_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)

    # ── 오류 화면 ──
    def _error(status, title, message):
        return render_template("error.html", status=status, title=title, message=message), status

    @app.errorhandler(400)
    def bad_request(exc):
        return _error(400, "요청을 처리할 수 없습니다", getattr(exc, "description", "입력 내용을 확인해 주세요."))

    @app.errorhandler(403)
    def forbidden(exc):
        return _error(403, "접근 권한이 없습니다", getattr(exc, "description", "이 화면을 볼 권한이 없습니다."))

    @app.errorhandler(404)
    def not_found(exc):
        return _error(404, "페이지를 찾을 수 없습니다", "주소가 바뀌었거나 삭제된 페이지입니다.")

    @app.errorhandler(413)
    def too_large(exc):
        return _error(413, "파일이 너무 큽니다", "8MB 이하 파일만 올릴 수 있습니다.")

    @app.errorhandler(500)
    def server_error(exc):  # pragma: no cover
        app.logger.exception("internal error")
        return _error(500, "잠시 문제가 생겼습니다", "잠시 후 다시 시도해 주세요.")

    # ── CLI ──
    @app.cli.command("init-db")
    def init_db_command():
        init_db()
        print("DB 준비 완료:", app.config["DATABASE"])

    @app.cli.command("seed-demo")
    def seed_demo_command():
        from .seed import seed_demo
        init_db()
        info = seed_demo()
        print("데모 데이터:", info)

    with app.app_context():
        init_db()
        if app.config.get("AUTO_SEED") and not app.config.get("TESTING"):
            from .seed import seed_demo_if_empty
            seed_demo_if_empty()

    return app
