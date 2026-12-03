"""회원가입·휴대전화 인증·사업자번호 검증·매장 승인 대기."""
import re

from conftest import admin_login, clear_otp, csrf, db, login, one


def test_business_number_checksum():
    from moaon.utils import valid_business_no
    assert valid_business_no("123-45-67891") is True
    assert valid_business_no("123-45-67890") is False
    assert valid_business_no("1234") is False
    assert valid_business_no("1234567891") is True


def test_signup_flow_creates_pending_store(app, client):
    clear_otp(app)
    token = csrf(client, "/app/signup")
    response = client.post("/app/signup", data={"_csrf": token, "phone": "010-4444-7777"})
    html = response.get_data(as_text=True)
    code = re.search(r'인증번호는 <strong class="mono">(\d{6})</strong>', html).group(1)
    token = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
    response = client.post("/app/signup/verify", data={"_csrf": token, "code": code})
    assert response.status_code == 302
    assert "/app/signup/store" in response.headers["Location"]

    token = csrf(client, "/app/signup/store")
    response = client.post("/app/signup/store", data={
        "_csrf": token, "store_name": "테스트 정육점", "slug": "test-meat",
        "owner_name": "테스트사장", "business_no": "123-45-67891",
        "business_name": "테스트정육", "store_phone": "043-111-2222",
        "address": "청주시 테스트로 1", "plan_code": "basic",
        "password": "test1234", "password2": "test1234", "agree": "1",
    })
    assert response.status_code == 302
    assert "/app/pending" in response.headers["Location"]

    row = one(app, "SELECT * FROM stores WHERE slug='test-meat'")
    assert row["status"] == "pending"
    assert row["business_no"] == "123-45-67891"
    user = one(app, "SELECT * FROM store_users WHERE store_id=? AND role='owner'", (row["id"],))
    assert user["phone"] == "01044447777"

    # 운영자 승인
    admin = app.test_client()
    admin_login(admin)
    response = admin.post(f"/admin/stores/{row['id']}/approve", data={"_csrf": csrf(admin, "/admin")})
    assert response.status_code == 302
    assert one(app, "SELECT status FROM stores WHERE id=?", (row["id"],))["status"] == "active"


def test_signup_rejects_bad_business_number_and_duplicate_slug(app, client):
    clear_otp(app)
    token = csrf(client, "/app/signup")
    response = client.post("/app/signup", data={"_csrf": token, "phone": "010-4444-8888"})
    html = response.get_data(as_text=True)
    code = re.search(r'인증번호는 <strong class="mono">(\d{6})</strong>', html).group(1)
    token = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
    client.post("/app/signup/verify", data={"_csrf": token, "code": code})
    token = csrf(client, "/app/signup/store")
    response = client.post("/app/signup/store", data={
        "_csrf": token, "store_name": "나쁜번호", "slug": "jeongdam-hanwoo",
        "owner_name": "사장", "business_no": "123-45-67890",
        "password": "test1234", "password2": "test1234", "agree": "1",
    })
    html = response.get_data(as_text=True)
    assert "사업자등록번호 10자리를" in html
    assert "이미 사용 중인 전용 주소" in html
    assert one(app, "SELECT COUNT(*) AS n FROM stores WHERE slug='jeongdam-hanwoo'")["n"] == 1


def test_pending_store_is_blocked_from_app(app, client):
    from werkzeug.security import generate_password_hash
    conn = db(app)
    conn.execute("""INSERT INTO stores (slug,name,status,plan_code,business_no,owner_name,qr_token)
                    VALUES ('pending-shop','대기매장','pending','basic','123-45-67891','대기사장','tok-pending')""")
    store_id = conn.execute("SELECT id FROM stores WHERE slug='pending-shop'").fetchone()[0]
    conn.execute("""INSERT INTO store_users (store_id,name,phone,password_hash,role,permissions)
                    VALUES (?,?,?,?, 'owner','[]')""",
                 (store_id, "대기사장", "01055550000", generate_password_hash("moaon1234")))
    conn.commit()
    conn.close()
    login(client, "010-5555-0000")
    response = client.get("/app", follow_redirects=False)
    assert response.status_code == 302
    assert "/app/pending" in response.headers["Location"]
    page = client.get("/app/pending")
    assert "매장 승인을 기다리고" in page.get_data(as_text=True)
