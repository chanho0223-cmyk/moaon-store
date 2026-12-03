"""pytest 공통 픽스처 — 임시 SQLite + 데모 데이터."""
import re
import sqlite3

import pytest

from moaon import create_app
from moaon.seed import seed_demo


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "test.sqlite3"
    app = create_app({
        "TESTING": True,
        "DATABASE": str(db_path),
        "AUTO_SEED": False,
        "SECRET_KEY": "test-secret-key",
        "DEV_SHOW_OTP": True,
        "SMS_PROVIDER": "console",
        "BASE_URL": "http://localhost",
        "SERVER_NAME": "localhost",
    })
    with app.app_context():
        seed_demo()
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def csrf(client, path="/app/login"):
    html = client.get(path).get_data(as_text=True)
    match = re.search(r'name="_csrf" value="([^"]+)"', html)
    assert match, f"csrf token not found on {path}"
    return match.group(1)


def login(client, phone="010-1111-2222", password="moaon1234"):
    token = csrf(client, "/app/login")
    response = client.post("/app/login", data={"_csrf": token, "phone": phone, "password": password})
    return response


def admin_login(client, email="admin@moaon.kr", password="Moaon!2026"):
    token = csrf(client, "/admin/login")
    return client.post("/admin/login", data={"_csrf": token, "email": email, "password": password})


def db(app):
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.row_factory = sqlite3.Row
    return conn


def one(app, sql, params=()):
    conn = db(app)
    row = conn.execute(sql, params).fetchone()
    conn.close()
    return dict(row) if row else None


def all_rows(app, sql, params=()):
    conn = db(app)
    rows = [dict(r) for r in conn.execute(sql, params)]
    conn.close()
    return rows


def clear_otp(app):
    conn = db(app)
    conn.execute("DELETE FROM otp_codes")
    conn.commit()
    conn.close()


def request_customer_otp(client, app, phone, slug="jeongdam-hanwoo"):
    clear_otp(app)
    token = csrf(client, f"/s/{slug}/points")
    response = client.post(f"/s/{slug}/points", data={"_csrf": token, "phone": phone})
    html = response.get_data(as_text=True)
    match = re.search(r'인증번호: <strong class="mono">(\d{6})</strong>', html)
    assert match, html[:800]
    code = match.group(1)
    token2 = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
    response = client.post(f"/s/{slug}/points/verify", data={"_csrf": token2, "code": code},
                           follow_redirects=True)
    assert response.status_code == 200
    return code
