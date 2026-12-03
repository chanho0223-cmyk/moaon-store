"""운영자 웹 — 매장 승인·정지·해지, 요금제, 감사 로그."""
import re

from conftest import admin_login, all_rows, csrf, login, one


def test_admin_pages_load(app):
    admin = app.test_client()
    admin_login(admin)
    for path in ("/admin", "/admin/stores", "/admin/stores/1", "/admin/plans",
                 "/admin/subscriptions", "/admin/audit"):
        response = admin.get(path)
        assert response.status_code == 200, path


def test_store_suspend_blocks_customer_and_owner(app):
    admin = app.test_client()
    admin_login(admin)
    token = csrf(admin, "/admin/stores/1")
    admin.post("/admin/stores/1/suspend", data={"_csrf": token, "reason": "테스트 정지"})
    assert one(app, "SELECT status FROM stores WHERE id=1")["status"] == "suspended"

    public = app.test_client()
    response = public.get("/s/jeongdam-hanwoo")
    assert "이용할 수 없습니다" in response.get_data(as_text=True)

    owner = app.test_client()
    login(owner, "010-1111-2222")
    response = owner.get("/app", follow_redirects=False)
    assert "/app/suspended" in response.headers.get("Location", "")
    assert "이용이 정지" in owner.get("/app/suspended").get_data(as_text=True)

    token = csrf(admin, "/admin/stores/1")
    admin.post("/admin/stores/1/reactivate", data={"_csrf": token})
    assert one(app, "SELECT status FROM stores WHERE id=1")["status"] == "active"
    assert public.get("/s/jeongdam-hanwoo").status_code == 200


def test_terminate_blocks_login(app):
    admin = app.test_client()
    admin_login(admin)
    token = csrf(admin, "/admin/stores/2")
    admin.post("/admin/stores/2/terminate", data={"_csrf": token, "reason": "해지", "confirm": "1"})
    assert one(app, "SELECT status FROM stores WHERE id=2")["status"] == "terminated"
    owner = app.test_client()
    response = login(owner, "010-7777-8888")
    assert response.status_code == 200
    assert "이용이 종료된 매장" in response.get_data(as_text=True)


def test_plan_change_and_invoice_and_audit(app):
    admin = app.test_client()
    admin_login(admin)
    token = csrf(admin, "/admin/stores/1")
    admin.post("/admin/stores/1/plan", data={"_csrf": token, "plan_code": "basic"})
    assert one(app, "SELECT plan_code FROM stores WHERE id=1")["plan_code"] == "basic"
    token = csrf(admin, "/admin/stores/1")
    admin.post("/admin/stores/1/invoice", data={
        "_csrf": token, "period_start": "2026-12-01", "period_end": "2026-12-31",
        "amount": "29000", "status": "test_paid"})
    invoice = one(app, "SELECT * FROM subscription_invoices WHERE store_id=1 ORDER BY id DESC")
    assert invoice["amount"] == 29000 and invoice["status"] == "test_paid"
    assert all_rows(app, "SELECT * FROM audit_logs WHERE action IN ('store.plan_change','subscription.invoice')")


def test_admin_can_create_and_update_plan(app):
    admin = app.test_client()
    admin_login(admin)
    token = csrf(admin, "/admin")
    admin.post("/admin/plans", data={
        "_csrf": token, "action": "create", "code": "premium", "name": "프리미엄",
        "monthly_fee": "99000", "max_customers": "5000", "max_staff": "20",
        "ai_limit": "300", "features": '["전체"]'})
    assert one(app, "SELECT * FROM plans WHERE code='premium'")["monthly_fee"] == 99000
    token = csrf(admin, "/admin/plans")
    admin.post("/admin/plans", data={
        "_csrf": token, "action": "update", "code": "premium", "name": "프리미엄2",
        "monthly_fee": "89000", "max_customers": "5000", "max_staff": "20",
        "ai_limit": "300", "features": '["전체"]', "is_active": "1", "sort_order": "3"})
    assert one(app, "SELECT name, monthly_fee FROM plans WHERE code='premium'")["monthly_fee"] == 89000


def test_non_admin_cannot_open_admin(app):
    owner = app.test_client()
    login(owner)
    response = owner.get("/admin", follow_redirects=False)
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]
