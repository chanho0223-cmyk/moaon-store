"""AI 홍보자료(사실 창작 금지·한도)와 안드로이드 기기 API(통화 후 안내)."""
import json
import re
import sqlite3

from conftest import csrf, login, one


def _set(app, store_id, **fields):
    conn = sqlite3.connect(app.config["DATABASE"])
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE stores SET {sets} WHERE id=?", (*fields.values(), store_id))
    conn.commit()
    conn.close()


def test_promo_generation_does_not_invent_missing_facts(app):
    client = app.test_client()
    login(client)
    token = csrf(client, "/app/promo")
    response = client.post("/app/promo", data={
        "_csrf": token, "product_name": "한우 등심 1kg", "price": "", "event_period": "",
        "quantity": "", "tone": "friendly"}, follow_redirects=False)
    assert response.status_code == 302
    draft = one(app, "SELECT * FROM promo_drafts ORDER BY id DESC")
    outputs = json.loads(draft["outputs"])
    assert "가격" in outputs["missing_fields"]
    assert "원" not in outputs["short_sms"] or "45,000" not in outputs["short_sms"]
    assert "할인 금액" in outputs["coupon_text"]
    assert outputs["notice"]


def test_promo_requires_approval_then_can_send(app):
    client = app.test_client()
    login(client)
    draft = one(app, "SELECT * FROM promo_drafts WHERE store_id=1 AND status='approved'")
    assert draft is not None
    html = client.get("/app/sms?draft=1").get_data(as_text=True)
    assert draft["outputs"] and "문자 발송 화면" not in html  # 초안 본문이 채워짐
    assert "한우 등심" in html or "홍보" in html


def test_promo_monthly_limit(app):
    _set(app, 1, ai_monthly_limit=1)
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.execute("DELETE FROM ai_usage")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client)
    token = csrf(client, "/app/promo")
    first = client.post("/app/promo", data={
        "_csrf": token, "product_name": "첫 상품", "price": "1000", "tone": "friendly"},
        follow_redirects=False)
    assert first.status_code == 302
    token = csrf(client, "/app/promo")
    second = client.post("/app/promo", data={
        "_csrf": token, "product_name": "둘째 상품", "price": "2000", "tone": "friendly"},
        follow_redirects=True)
    assert "한도" in second.get_data(as_text=True)
    assert one(app, "SELECT COUNT(*) AS n FROM promo_drafts WHERE title LIKE '둘째%'")["n"] == 0


def test_device_pairing_and_call_event(app):
    _set(app, 1, call_after_enabled=1,
         call_after_settings=json.dumps({"directions": ["incoming", "outgoing"], "min_duration": 0,
                                         "delay_seconds": 0, "same_number_hours": 1,
                                         "daily_limit": 10, "business_hours_only": False,
                                         "exclude_phones": [], "include_order_link": True}))
    client = app.test_client()
    login(client)
    token = csrf(client, "/app/devices")
    response = client.post("/app/devices", data={"_csrf": token, "name": "갤럭시 테스트"})
    html = response.get_data(as_text=True)
    device_token = re.search(r'<input value="([A-Za-z0-9_\-]{30,})"', html).group(1)

    api = app.test_client()
    headers = {"Authorization": f"Bearer {device_token}"}
    assert api.get("/api/v1/me", headers=headers).status_code == 200
    payload = {"phone": "010-9000-0005", "direction": "outgoing", "duration": 40,
               "occurred_at": "2026-12-04 10:00:00", "dedupe_suffix": "test-1"}
    response = api.post("/api/v1/call-events", json=payload, headers=headers)
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "prepared"  # 휴대전화 요금제: 작성창만 준비
    assert body["composer_uri"].startswith("sms:")
    event = one(app, "SELECT * FROM call_events ORDER BY id DESC")
    assert event["status"] == "prepared"
    message = one(app, "SELECT * FROM sms_messages WHERE id=?", (event["sms_message_id"],))
    assert message["status"] == "prepared"

    # 같은 이벤트 중복 처리 방지
    again = api.post("/api/v1/call-events", json=payload, headers=headers).get_json()
    assert again["duplicate"] is True
    assert one(app, "SELECT COUNT(*) AS n FROM call_events")["n"] == 1

    # 작성창 열림은 발송 성공이 아니다
    opened = api.post(f"/api/v1/messages/{message['id']}/composer-opened", headers=headers)
    assert opened.status_code == 200
    assert one(app, "SELECT status FROM sms_messages WHERE id=?", (message["id"],))["status"] == "composer_opened"


def test_call_event_respects_optout_and_exclusion(app):
    _set(app, 1, call_after_enabled=1,
         call_after_settings=json.dumps({"directions": ["outgoing"], "min_duration": 0,
                                         "same_number_hours": 0, "daily_limit": 10,
                                         "business_hours_only": False,
                                         "exclude_phones": ["01090000003"], "include_order_link": False}))
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.execute("INSERT OR IGNORE INTO sms_optouts (store_id, phone, reason) VALUES (1,'01090000002','test')")
    conn.commit()
    conn.close()
    from moaon import comms
    store = one(app, "SELECT * FROM stores WHERE id=1")
    with app.app_context():
        blocked = comms.handle_call_event(store, phone="010-9000-0002", direction="outgoing",
                                          duration_sec=30, source="test", dedupe_suffix="opt")
        excluded = comms.handle_call_event(store, phone="010-9000-0003", direction="outgoing",
                                           duration_sec=30, source="test", dedupe_suffix="ex")
    assert blocked["status"] == "blocked" and blocked["reason"] == "optout"
    assert excluded["status"] == "skipped" and excluded["reason"] == "excluded_phone"
