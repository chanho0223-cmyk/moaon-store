"""문자 발송 규칙 — 수신동의·수신거부·야간·중복·한도·API 테스트·자동 전환 금지."""
from datetime import datetime

import pytest

from conftest import all_rows, one
from moaon.utils import KST


def _store(app, store_id=1):
    from moaon.db import query
    with app.app_context():
        return query("SELECT * FROM stores WHERE id=?", (store_id,), one=True)


def _user(app, store_id=1):
    from moaon.db import query
    with app.app_context():
        return dict(query("SELECT * FROM store_users WHERE store_id=? AND role='owner'", (store_id,), one=True))


def _set_store(app, store_id, **fields):
    conn = __import__("sqlite3").connect(app.config["DATABASE"])
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE stores SET {sets} WHERE id=?", (*fields.values(), store_id))
    conn.commit()
    conn.close()


def test_promo_excludes_no_consent(app):
    from moaon import comms
    store = _store(app)
    with app.app_context():
        pv = comms.preview(store, body="안내", kind="promo", segment="all")
    assert pv["eligible_count"] > 0
    assert pv["excluded"]["no_consent"] >= 2
    assert "(광고)" in pv["body"]
    assert "무료수신거부" in pv["body"]


def test_night_blocks_promo_only(app):
    from moaon import comms
    store = _store(app)
    night = datetime(2026, 12, 4, 23, 0, tzinfo=KST)
    with app.app_context():
        promo = comms.preview(store, body="야간 광고", kind="promo", segment="consent", at=night)
        notice = comms.preview(store, body="야간 안내", kind="manual", segment="consent", at=night)
    assert promo["night_blocked"] is True
    assert notice["night_blocked"] is False


def test_optout_is_excluded_and_recorded(app):
    from moaon import comms
    store = _store(app)
    user = _user(app)
    with app.app_context():
        comms.add_optout(store, "010-9000-0002", "고객 요청")
        pv = comms.preview(store, body="안내", kind="promo", segment="all")
    assert "01090000002" not in [c["phone"] for c in pv["eligible"]]
    assert pv["excluded"]["optout"] >= 1
    consent = one(app, "SELECT * FROM customer_consents WHERE path='수신거부' ORDER BY id DESC")
    assert consent and consent["agreed"] == 0


def test_requires_confirmation_and_phone_plan_is_not_sent(app):
    from moaon import comms
    store = _store(app)
    user = _user(app)
    with app.app_context():
        preview = comms.send(store, user, body="확인 전", kind="manual", segment="consent", confirmed=False)
        assert preview["needs_confirm"] is True
        assert all_rows(app, "SELECT * FROM sms_campaigns WHERE body LIKE '%확인 전%'") == []
        result = comms.send(store, user, body="요금제 문자", kind="manual", segment="consent", confirmed=True)
    assert result["mode"] == "phone_plan"
    assert result["prepared"] > 0
    assert result["sent"] == 0
    assert result["composers"][0]["uri"].startswith("sms:01")
    messages = all_rows(app, "SELECT status, mode FROM sms_messages WHERE campaign_id=?", (result["campaign_id"],))
    assert messages and all(m["status"] == "prepared" for m in messages)
    assert all(m["mode"] == "phone_plan" for m in messages)


def test_duplicate_suppression_within_days(app):
    from moaon import comms
    store = _store(app)
    user = _user(app)
    with app.app_context():
        comms.send(store, user, body="첫 발송", kind="manual", segment="consent", confirmed=True)
        second = comms.preview(store, body="두번째", kind="manual", segment="consent")
    assert second["eligible_count"] == 0
    assert second["excluded"]["duplicate"] > 0
    with app.app_context(), pytest.raises(comms.SmsError):
        comms.send(store, user, body="두번째", kind="manual", segment="consent", confirmed=True)


def test_daily_limit(app):
    from moaon import comms
    _set_store(app, 1, sms_daily_limit=2)
    store = _store(app)
    user = _user(app)
    with app.app_context():
        pv = comms.preview(store, body="한도", kind="manual", segment="consent")
        assert pv["eligible_count"] <= 2
        comms.send(store, user, body="한도", kind="manual", segment="consent", confirmed=True)
        pv2 = comms.preview(store, body="한도2", kind="manual", segment="consent")
    assert pv2["eligible_count"] == 0
    assert pv2["excluded"]["daily_limit"] > 0


def test_api_test_mode_simulates_without_real_send(app):
    from moaon import comms
    _set_store(app, 1, sms_mode="api", api_provider="aligo", api_sender_status="registered",
               api_test_mode=1, api_balance=10000, sms_same_number_days=0)
    store = _store(app)
    user = _user(app)
    with app.app_context():
        result = comms.send(store, user, body="API 테스트", kind="manual", segment="new", confirmed=True)
    assert result["test_mode"] is True
    assert result["sent"] > 0
    rows = all_rows(app, "SELECT status FROM sms_messages WHERE campaign_id=?", (result["campaign_id"],))
    assert rows and all(r["status"] == "simulated" for r in rows)
    assert one(app, "SELECT api_balance FROM stores WHERE id=1")["api_balance"] < 10000


def test_api_insufficient_balance_does_not_fallback(app):
    from moaon import comms
    _set_store(app, 1, sms_mode="api", api_provider="aligo", api_sender_status="registered",
               api_test_mode=1, api_balance=0, sms_same_number_days=0)
    store = _store(app)
    user = _user(app)
    before = one(app, "SELECT COUNT(*) AS n FROM sms_campaigns")["n"]
    with app.app_context():
        with pytest.raises(comms.SmsError) as exc:
            comms.send(store, user, body="잔액 부족", kind="manual", segment="new", confirmed=True)
    assert exc.value.code == "balance"
    assert one(app, "SELECT COUNT(*) AS n FROM sms_campaigns")["n"] == before
    assert one(app, "SELECT sms_mode FROM stores WHERE id=1")["sms_mode"] == "api"  # 자동 전환 없음


def test_api_not_ready_is_blocked(app):
    from moaon import comms
    _set_store(app, 1, sms_mode="api", api_provider="none", api_sender_status="none")
    store = _store(app)
    user = _user(app)
    with app.app_context():
        with pytest.raises(comms.SmsError) as exc:
            comms.send(store, user, body="연동 전", kind="manual", segment="new", confirmed=True)
    assert exc.value.code == "api_not_ready"


def test_schedule_requires_api_mode(app):
    from moaon import comms
    store = _store(app)
    user = _user(app)
    with app.app_context():
        with pytest.raises(comms.SmsError) as exc:
            comms.create_schedule(store, user, body="예약", kind="manual", segment="consent",
                                  scheduled_at="2026-12-05 10:00")
    assert "API 모드" in exc.value.message
