"""실제 브라우저(Playwright) 통합 테스트 — 브라우저가 없는 환경에서는 skip.

로컬에서 chromium 의존성이 있으면 실행된다:
    python -m playwright install chromium
    python -m pytest tests/test_browser_ui.py -q
"""
import threading

import pytest
from werkzeug.serving import make_server

from moaon import create_app
from moaon.seed import seed_demo


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    pytest.importorskip("playwright.sync_api")
    db_path = tmp_path_factory.mktemp("browser") / "browser.sqlite3"
    app = create_app({
        "TESTING": False,
        "DATABASE": str(db_path),
        "AUTO_SEED": False,
        "SECRET_KEY": "browser-test",
        "DEV_SHOW_OTP": True,
        "BASE_URL": "",
    })
    with app.app_context():
        seed_demo()
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser(live_server):
    playwright = pytest.importorskip("playwright.sync_api")
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            yield browser
            browser.close()
    except Exception as exc:  # 브라우저 바이너리/시스템 라이브러리 없음
        pytest.skip(f"브라우저를 실행할 수 없습니다: {exc}")


def test_owner_login_and_dashboard_in_browser(live_server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 420, "height": 900})
    page.goto(f"{live_server}/app/login")
    page.fill("input[name=phone]", "010-1111-2222")
    page.fill("input[name=password]", "moaon1234")
    page.click("button[type=submit]")
    page.wait_for_url(f"{live_server}/app")
    assert "정담한우" in page.content()
    page.screenshot(path=str(tmp_path / "owner-dashboard.png"), full_page=True)
    page.close()


def test_admin_login_in_browser(live_server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(f"{live_server}/admin/login")
    page.fill("input[name=email]", "admin@moaon.kr")
    page.fill("input[name=password]", "Moaon!2026")
    page.click("button[type=submit]")
    page.wait_for_url(f"{live_server}/admin")
    assert "서비스 현황" in page.content()
    page.screenshot(path=str(tmp_path / "admin-dashboard.png"), full_page=True)
    page.close()


def test_customer_storefront_in_browser(live_server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.goto(f"{live_server}/s/jeongdam-hanwoo")
    assert "정담한우" in page.content()
    assert page.get_by_text("주문하기").count() >= 1
    page.screenshot(path=str(tmp_path / "customer-storefront.png"), full_page=True)
    page.close()
