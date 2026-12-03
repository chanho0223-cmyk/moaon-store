"""문자 발송 규칙(동의·야간·중복·한도·요금)과 통화 후 안내.

핵심 원칙
- '휴대전화 요금제 이용' 모드는 서버가 문자를 보내지 않는다. 문자 앱 작성창만 연다.
  작성창이 열린 것은 발송 성공이 아니므로 절대 'sent' 로 기록하지 않는다.
- 실패/한도 초과 시 유료 API 모드로 자동 전환하지 않는다.
- 광고성 문자는 (광고) 표기·무료수신거부·수신동의·야간차단을 서버에서 강제한다.
"""
import hashlib
import json
import secrets
from datetime import datetime, timedelta
from urllib.parse import quote

from . import audit
from .db import execute, execute_rowcount, get_db, query
from .segments import segment_clause
from .sms import build_promo_body, sms_byte_length
from .utils import (KST, format_phone, is_mobile, normalize_phone, now_kst, parse_db_dt,
                    utc_iso)

# 테스트 기준 단가(원). 실제 계약 단가와 다를 수 있음 — 화면에도 '테스트 기준'으로 표시.
PRICE = {"SMS": 20, "LMS": 50, "MMS": 100}
NIGHT_START = 21
NIGHT_END = 8
PHONE_PLAN_BATCH = 30


class SmsError(Exception):
    def __init__(self, message, field=None, code=None):
        super().__init__(message)
        self.message = message
        self.field = field
        self.code = code


def message_type(body: str) -> str:
    n = sms_byte_length(body)
    if n <= 90:
        return "SMS"
    if n <= 2000:
        return "LMS"
    return "MMS"


def estimate(body: str, count: int) -> dict:
    kind = message_type(body)
    return {"type": kind, "bytes": sms_byte_length(body), "unit": PRICE[kind],
            "total": PRICE[kind] * max(0, count)}


def is_night(at: datetime | None = None) -> bool:
    at = at or now_kst()
    return at.hour >= NIGHT_START or at.hour < NIGHT_END


def today_sent_count(store_id: int) -> int:
    return query(
        """SELECT COUNT(*) AS n FROM sms_messages WHERE store_id=?
           AND status IN ('prepared','composer_opened','sent','simulated')
           AND date(created_at,'+9 hours')=date('now','+9 hours')""", (store_id,), one=True)["n"]


def _optout(store_id: int, phone: str) -> bool:
    return query("SELECT 1 FROM sms_optouts WHERE store_id=? AND phone=?", (store_id, phone), one=True) is not None


def add_optout(store, phone: str, reason="고객 요청") -> None:
    phone = normalize_phone(phone)
    if not is_mobile(phone):
        raise SmsError("휴대전화 번호를 확인해 주세요.", "phone")
    execute("INSERT OR IGNORE INTO sms_optouts (store_id, phone, reason) VALUES (?,?,?)",
            (store["id"], phone, reason))
    execute("UPDATE customers SET marketing_consent=0 WHERE store_id=? AND phone=?",
            (store["id"], phone))
    customer = query("SELECT id FROM customers WHERE store_id=? AND phone=?", (store["id"], phone), one=True)
    if customer:
        execute("""INSERT INTO customer_consents (store_id, customer_id, kind, agreed, path)
                   VALUES (?,?, 'marketing', 0, '수신거부')""", (store["id"], customer["id"]))
    audit.log("sms.optout", store_id=store["id"], target_type="optout", detail={"phone": format_phone(phone),
                                                                               "reason": reason})


def remove_optout(store, phone: str) -> None:
    execute("DELETE FROM sms_optouts WHERE store_id=? AND phone=?", (store["id"], normalize_phone(phone)))
    audit.log("sms.optin", store_id=store["id"], target_type="optout",
              detail={"phone": format_phone(phone)})


def _recent_duplicate(store_id: int, phone: str, days: int) -> bool:
    return query(
        """SELECT 1 FROM sms_messages WHERE store_id=? AND to_phone=?
           AND status IN ('prepared','composer_opened','sent','simulated')
           AND created_at > datetime('now', ?) LIMIT 1""",
        (store_id, phone, f"-{int(days)} days"), one=True) is not None


def _base_recipients(store_id: int, segment: str, customer_ids: list[int] | None = None):
    if customer_ids:
        ids = [int(i) for i in customer_ids][:1000]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        return [dict(r) for r in query(
            f"SELECT * FROM customers WHERE store_id=? AND deleted_at IS NULL AND id IN ({marks})",
            (store_id, *ids))]
    seg = segment if segment in ("all", "new", "loyal", "inactive", "consent", "today") else "consent"
    clause, params = segment_clause(seg)
    return [dict(r) for r in query(
        f"""SELECT c.* FROM customers c WHERE {clause} AND c.store_id=?
            ORDER BY c.id LIMIT 1000""", (*params, store_id))]


def preview(store, *, body: str, kind: str = "promo", segment: str = "consent",
            customer_ids=None, at: datetime | None = None) -> dict:
    store_id = store["id"]
    at = at or now_kst()
    body = (body or "").strip()
    if not body:
        raise SmsError("보낼 내용을 입력해 주세요.", "body")
    if kind == "promo":
        body = build_promo_body(body, store["name"], store["sms_sender"] or store["phone"] or "")
    if sms_byte_length(body) > 2000:
        raise SmsError("문자 내용은 2,000바이트(EUC-KR) 이내로 입력해 주세요.", "body")

    base = _base_recipients(store_id, segment, customer_ids)
    daily_used = today_sent_count(store_id)
    daily_limit = int(store["sms_daily_limit"] or 50)
    night = is_night(at)
    night_blocked = kind == "promo" and night
    eligible, excluded = [], {"optout": 0, "no_consent": 0, "duplicate": 0, "invalid": 0, "daily_limit": 0}
    for c in base:
        phone = normalize_phone(c["phone"])
        if not is_mobile(phone):
            excluded["invalid"] += 1
            continue
        if _optout(store_id, phone):
            excluded["optout"] += 1
            continue
        if kind == "promo" and not c["marketing_consent"]:
            excluded["no_consent"] += 1
            continue
        if _recent_duplicate(store_id, phone, store["sms_same_number_days"]):
            excluded["duplicate"] += 1
            continue
        eligible.append(c)

    remain = max(0, daily_limit - daily_used)
    if len(eligible) > remain:
        excluded["daily_limit"] = len(eligible) - remain
        eligible = eligible[:remain]

    if (store["sms_mode"] == "phone_plan") and len(eligible) > PHONE_PLAN_BATCH:
        batch_note = f"휴대전화 요금제 모드는 한 번에 {PHONE_PLAN_BATCH}명까지 준비합니다."
        eligible = eligible[:PHONE_PLAN_BATCH]
    else:
        batch_note = ""

    est = estimate(body, len(eligible))
    return {
        "body": body,
        "kind": kind,
        "segment": segment,
        "mode": store["sms_mode"],
        "total_candidates": len(base),
        "eligible": eligible,
        "eligible_count": len(eligible),
        "excluded": excluded,
        "excluded_count": sum(excluded.values()),
        "night": night,
        "night_blocked": night_blocked,
        "daily_used": daily_used,
        "daily_limit": daily_limit,
        "estimate": est,
        "batch_note": batch_note,
        "api_ready": store["api_provider"] != "none" and store["api_sender_status"] == "registered"
                    and not store["api_test_mode"],
        "test_mode": True,
        "paused": bool(store["sms_paused"]),
    }


def composer_uri(phone: str, body: str) -> str:
    return f"sms:{format_phone(phone).replace('-', '')}?body={quote(body)}"


def send(store, user, *, body, kind="promo", segment="consent", customer_ids=None,
         confirmed=False, title="") -> dict:
    pv = preview(store, body=body, kind=kind, segment=segment, customer_ids=customer_ids)
    if pv.get("paused"):
        raise SmsError("문자 발송이 일시중지되어 있습니다. 문자 화면에서 중지를 해제해 주세요.", code="paused")
    if pv["night_blocked"]:
        raise SmsError("광고성 문자는 밤 9시~아침 8시에 보낼 수 없습니다. 아침 8시 이후로 예약해 주세요.",
                       code="night")
    if pv["eligible_count"] == 0:
        raise SmsError("발송 가능한 수신자가 없습니다. 수신동의·수신거부·중복 발송을 확인해 주세요.",
                       code="no_recipient")
    if not confirmed:
        return {"needs_confirm": True, **pv}
    store_id = store["id"]
    mode = store["sms_mode"]
    body_final = pv["body"]
    est = pv["estimate"]

    if mode == "phone_plan":
        # 서버 발송 없음: 작성창 목록만 반환. 발송 성공으로 기록하지 않는다.
        campaign_id = execute(
            """INSERT INTO sms_campaigns (store_id, title, body, kind, mode, segment, status,
               recipient_count, excluded_count, estimated_cost, sent_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (store_id, title, body_final, kind, mode, segment, "prepared", pv["eligible_count"],
             pv["excluded_count"], 0, user["id"]))
        composers = []
        for c in pv["eligible"]:
            execute(
                """INSERT INTO sms_messages (store_id, campaign_id, customer_id, to_phone, body, kind, mode,
                   status, provider, cost, sent_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (store_id, campaign_id, c["id"], c["phone"], body_final, kind, mode,
                 "prepared", "device_composer", 0, user["id"]))
            composers.append({"customer": c["name"], "phone": format_phone(c["phone"]),
                              "uri": composer_uri(c["phone"], body_final)})
        audit.log("sms.send", store_id=store_id, target_type="campaign", target_id=campaign_id,
                  detail={"mode": mode, "kind": kind, "prepared": len(composers),
                          "note": "작성창 열기만 준비(발송 미확인)"})
        return {"needs_confirm": False, "mode": mode, "campaign_id": campaign_id,
                "prepared": len(composers), "composers": composers, "sent": 0,
                "status": "prepared", "body": body_final, "estimate": est,
                "notice": "휴대전화 문자 앱의 작성창을 연 것입니다. 실제 발송 여부는 문자 앱에서 확인해야 하며, 모아온은 발송 성공으로 기록하지 않습니다."}

    # API 모드 (실제 계약 전에는 테스트 모드로만 동작)
    if store["api_provider"] == "none" or store["api_sender_status"] != "registered":
        raise SmsError("문자 API가 아직 연동 준비 상태입니다. 발신번호 등록·공급자 계약 후 사용할 수 있습니다.",
                       code="api_not_ready")
    if est["total"] > (store["api_balance"] or 0):
        raise SmsError(f"문자 충전 잔액이 부족합니다. 필요 금액 {est['total']:,}원 / 잔액 {store['api_balance']:,}원",
                       code="balance")
    campaign_id = execute(
        """INSERT INTO sms_campaigns (store_id, title, body, kind, mode, segment, status,
           recipient_count, excluded_count, estimated_cost, sent_by)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (store_id, title, body_final, kind, mode, segment, "sending", pv["eligible_count"],
         pv["excluded_count"], est["total"], user["id"]))
    sent = failed = 0
    db = get_db()
    with db:
        for c in pv["eligible"]:
            if store["api_test_mode"]:
                status, provider, msg_id, error = "simulated", "api_test", "test-" + secrets.token_hex(4), None
            else:  # 실제 공급자 어댑터가 없으므로 임의 성공 처리하지 않는다.
                status, provider, msg_id, error = "failed", "unconfigured", None, "공급자 어댑터 미설정"
            db.execute(
                """INSERT INTO sms_messages (store_id, campaign_id, customer_id, to_phone, body, kind, mode,
                   status, provider, provider_msg_id, error, cost, sent_by, sent_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (store_id, campaign_id, c["id"], c["phone"], body_final, kind, mode, status, provider,
                 msg_id, error, est["unit"], user["id"], utc_iso() if status in ("sent", "simulated") else None))
            if status in ("sent", "simulated"):
                sent += 1
            else:
                failed += 1
        cost = est["unit"] * sent
        db.execute("UPDATE stores SET api_balance = MAX(api_balance - ?, 0) WHERE id=?", (cost, store_id))
        db.execute(
            """UPDATE sms_campaigns SET status='done', sent_count=?, failed_count=?, estimated_cost=?,
               finished_at=datetime('now') WHERE id=?""", (sent, failed, cost, campaign_id))
    audit.log("sms.send", store_id=store_id, target_type="campaign", target_id=campaign_id,
              detail={"mode": mode, "kind": kind, "sent": sent, "failed": failed,
                      "test_mode": bool(store["api_test_mode"]), "cost": cost})
    return {"needs_confirm": False, "mode": mode, "campaign_id": campaign_id, "sent": sent,
            "failed": failed, "status": "simulated" if store["api_test_mode"] else "sent",
            "test_mode": bool(store["api_test_mode"]), "cost": cost, "body": body_final,
            "notice": ("테스트 모드로 처리했습니다. 실제 문자는 발송되지 않았습니다." if store["api_test_mode"]
                       else "문자 API로 발송했습니다.")}


# ───────────────────────── 예약 발송(API 모드 전용) ─────────────────────────
def create_schedule(store, user, *, body, kind, segment, scheduled_at: str) -> int:
    if store["sms_mode"] != "api":
        raise SmsError("예약 발송은 문자 API 모드에서만 사용할 수 있습니다. 휴대전화 요금제 모드는 기기에서 직접 보내야 합니다.")
    if store["api_provider"] == "none" or store["api_sender_status"] != "registered":
        raise SmsError("문자 API 연동 준비 후 예약할 수 있습니다.")
    try:
        when = datetime.fromisoformat(scheduled_at).replace(tzinfo=KST)
    except ValueError:
        raise SmsError("예약 시간을 확인해 주세요.")
    if when < now_kst() + timedelta(minutes=1):
        raise SmsError("1분 이후 시간으로 예약해 주세요.")
    if kind == "promo" and (when.hour >= NIGHT_START or when.hour < NIGHT_END):
        raise SmsError("광고성 문자는 밤 9시~아침 8시에 예약할 수 없습니다.")
    payload = {"body": body, "kind": kind, "segment": segment}
    schedule_id = execute(
        """INSERT INTO sms_schedules (store_id, payload, scheduled_at, created_by)
           VALUES (?,?,?,?)""", (store["id"], json.dumps(payload, ensure_ascii=False), utc_iso(when), user["id"]))
    audit.log("sms.schedule", store_id=store["id"], target_type="schedule", target_id=schedule_id,
              detail={"scheduled_at": scheduled_at, "kind": kind})
    return schedule_id


def cancel_schedule(store, schedule_id: int, user) -> None:
    n = execute("UPDATE sms_schedules SET status='canceled' WHERE id=? AND store_id=? AND status='scheduled'",
                (schedule_id, store["id"]))
    audit.log("sms.schedule_cancel", store_id=store["id"], target_type="schedule", target_id=schedule_id)


def retry_schedule(store, schedule_id: int, user) -> None:
    n = execute_rowcount("""UPDATE sms_schedules SET status='scheduled', scheduled_at=datetime('now','+1 minute'),
                   processed_at=NULL WHERE id=? AND store_id=? AND status='failed'""",
                (schedule_id, store["id"]))
    if not n:
        raise SmsError("재시도할 실패 예약이 없습니다.")
    audit.log("sms.schedule_retry", store_id=store["id"], target_type="schedule", target_id=schedule_id)


def process_due(limit=20) -> dict:
    """예약 발송 처리. 요청 시 또는 CLI(cron)에서 호출."""
    rows = [dict(r) for r in query(
        """SELECT * FROM sms_schedules WHERE status='scheduled' AND scheduled_at <= datetime('now')
           ORDER BY scheduled_at LIMIT ?""", (limit,))]
    done = failed = 0
    for s in rows:
        store = query("SELECT * FROM stores WHERE id=?", (s["store_id"],), one=True)
        if not store or store["status"] != "active":
            execute("UPDATE sms_schedules SET status='failed', result=?, processed_at=datetime('now') WHERE id=?",
                    (json.dumps({"error": "매장 비활성"}, ensure_ascii=False), s["id"]))
            failed += 1
            continue
        try:
            payload = json.loads(s["payload"])
            user = query("SELECT * FROM store_users WHERE id=?", (s["created_by"],), one=True)
            if not user:
                raise SmsError("예약자 계정이 없습니다.")
            result = send(store, dict(user), body=payload["body"], kind=payload.get("kind", "promo"),
                          segment=payload.get("segment", "consent"), confirmed=True, title="예약 발송")
            execute("UPDATE sms_schedules SET status='sent', result=?, processed_at=datetime('now') WHERE id=?",
                    (json.dumps({k: result.get(k) for k in ("sent", "failed", "mode")}, ensure_ascii=False), s["id"]))
            done += 1
        except Exception as exc:  # 공급자 오류도 실패로 남기고 재시도는 수동
            execute("UPDATE sms_schedules SET status='failed', result=?, processed_at=datetime('now') WHERE id=?",
                    (json.dumps({"error": str(exc)}, ensure_ascii=False), s["id"]))
            failed += 1
    return {"processed": done + failed, "done": done, "failed": failed}


# ───────────────────────── 통화 후 안내 ─────────────────────────
DEFAULT_CALL_SETTINGS = {
    "directions": ["incoming", "outgoing"],
    "min_duration": 10,
    "delay_seconds": 30,
    "same_number_hours": 24,
    "daily_limit": 20,
    "business_hours_only": True,
    "exclude_phones": [],
    "message": "{store}입니다. 통화 감사합니다. 궁금하신 점은 {phone}로 문의해 주세요.",
    "include_order_link": True,
}


def call_settings(store) -> dict:
    try:
        saved = json.loads(store["call_after_settings"] or "{}")
    except ValueError:
        saved = {}
    merged = dict(DEFAULT_CALL_SETTINGS)
    merged.update(saved or {})
    if not isinstance(merged.get("directions"), list):
        merged["directions"] = ["incoming", "outgoing"]
    if not isinstance(merged.get("exclude_phones"), list):
        merged["exclude_phones"] = []
    return merged


def save_call_settings(store, data: dict, user) -> None:
    settings = call_settings(store)
    settings.update({
        "directions": [d for d in data.get("directions", []) if d in ("incoming", "outgoing", "missed")],
        "min_duration": max(0, min(600, int(data.get("min_duration") or 0))),
        "delay_seconds": max(0, min(600, int(data.get("delay_seconds") or 0))),
        "same_number_hours": max(1, min(720, int(data.get("same_number_hours") or 24))),
        "daily_limit": max(1, min(500, int(data.get("daily_limit") or 20))),
        "business_hours_only": bool(data.get("business_hours_only")),
        "exclude_phones": [normalize_phone(p) for p in data.get("exclude_phones_list", []) if is_mobile(normalize_phone(p))][:100],
        "message": (data.get("message") or DEFAULT_CALL_SETTINGS["message"])[:500],
        "include_order_link": bool(data.get("include_order_link")),
    })
    execute("UPDATE stores SET call_after_enabled=?, call_after_settings=? WHERE id=?",
            (1 if data.get("enabled") else 0, json.dumps(settings, ensure_ascii=False), store["id"]))
    audit.log("call.settings", store_id=store["id"], detail={"enabled": bool(data.get("enabled")),
                                                            "directions": settings["directions"]})


def _within_business_hours(store) -> bool:
    from .utils import parse_hours, store_open_state
    return store_open_state(parse_hours(store["business_hours"]))["open"]


def _call_body(store, settings) -> str:
    body = settings["message"].replace("{store}", store["name"]).replace(
        "{phone}", format_phone(store["phone"] or store["sms_sender"] or "") or store["name"])
    if settings.get("include_order_link") and store["order_enabled"]:
        from .services import store_join_url
        body += f"\n주문·예약: {store_join_url(store)}"
    return body[:1000]


def handle_call_event(store, *, phone, direction="outgoing", duration_sec=0, occurred_at="",
                      source="device", dedupe_suffix="", user_id=None) -> dict:
    """통화 1건 처리. 같은 이벤트는 dedupe_key 로 한 번만 처리한다."""
    phone = normalize_phone(phone)
    if not is_mobile(phone):
        return {"ok": False, "status": "invalid_phone"}
    settings = call_settings(store)
    occurred = occurred_at or utc_iso()
    dedupe = hashlib.sha256(f"{store['id']}|{phone}|{direction}|{occurred}|{dedupe_suffix}".encode()).hexdigest()[:40]
    existing = query("SELECT * FROM call_events WHERE store_id=? AND dedupe_key=?",
                     (store["id"], dedupe), one=True)
    if existing:
        return {"ok": True, "status": existing["status"], "duplicate": True, "event_id": existing["id"]}

    customer = query("SELECT * FROM customers WHERE store_id=? AND phone=? AND deleted_at IS NULL",
                     (store["id"], phone), one=True)
    reason = None
    status = "received"
    if not store["call_after_enabled"]:
        status, reason = "skipped", "disabled"
    elif direction not in settings["directions"]:
        status, reason = "skipped", "direction"
    elif int(duration_sec) < int(settings["min_duration"]):
        status, reason = "skipped", "too_short"
    elif _optout(store["id"], phone):
        status, reason = "blocked", "optout"
    elif phone in settings["exclude_phones"]:
        status, reason = "skipped", "excluded_phone"
    elif settings["business_hours_only"] and not _within_business_hours(store):
        status, reason = "skipped", "closed"
    elif _recent_call(store["id"], phone, settings["same_number_hours"]):
        status, reason = "skipped", "same_number_interval"
    elif _today_call_count(store["id"]) >= settings["daily_limit"]:
        status, reason = "blocked", "daily_limit"

    event_id = execute(
        """INSERT INTO call_events (store_id, customer_id, phone, direction, duration_sec, occurred_at,
           source, dedupe_key, status, blocked_reason)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (store["id"], customer["id"] if customer else None, phone, direction, int(duration_sec),
         occurred, source, dedupe, status, reason))
    if status != "received":
        audit.log("call.event", store_id=store["id"], target_type="call_event", target_id=event_id,
                  detail={"status": status, "reason": reason, "phone": format_phone(phone)})
        return {"ok": True, "status": status, "reason": reason, "event_id": event_id,
                "customer": customer["name"] if customer else None}

    body = _call_body(store, settings)
    kind = "after_call"
    if store["sms_mode"] == "phone_plan":
        # 기기(사장님 앱)가 문자 작성창을 연다. 서버는 발송 완료로 기록하지 않는다.
        msg_id = execute(
            """INSERT INTO sms_messages (store_id, customer_id, to_phone, body, kind, mode, status,
               provider, sent_by) VALUES (?,?,?,?,?,?,?,?,?)""",
            (store["id"], customer["id"] if customer else None, phone, body, kind, "phone_plan",
             "prepared", "device_composer", user_id))
        execute("UPDATE call_events SET status='prepared', sms_message_id=? WHERE id=?", (msg_id, event_id))
        audit.log("call.after", store_id=store["id"], target_type="call_event", target_id=event_id,
                  detail={"mode": "phone_plan", "message_id": msg_id})
        return {"ok": True, "status": "prepared", "event_id": event_id, "body": body,
                "composer_uri": composer_uri(phone, body), "delay_seconds": settings["delay_seconds"],
                "customer": customer["name"] if customer else None,
                "notice": "문자 작성창을 열어 주세요. 발송 여부는 앱에서 확인해야 합니다."}

    # API 모드
    if store["api_provider"] == "none" or store["api_sender_status"] != "registered":
        execute("UPDATE call_events SET status='skipped', blocked_reason='api_not_ready' WHERE id=?", (event_id,))
        return {"ok": True, "status": "skipped", "reason": "api_not_ready", "event_id": event_id}
    if store["api_test_mode"]:
        msg_id = execute(
            """INSERT INTO sms_messages (store_id, customer_id, to_phone, body, kind, mode, status,
               provider, provider_msg_id, cost, sent_by, sent_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (store["id"], customer["id"] if customer else None, phone, body, kind, "api",
             "simulated", "api_test", "test-" + secrets.token_hex(4), PRICE[message_type(body)], user_id))
        execute("UPDATE call_events SET status='sent', sms_message_id=? WHERE id=?", (msg_id, event_id))
        execute("UPDATE stores SET api_balance=MAX(api_balance-?,0) WHERE id=?",
                (PRICE[message_type(body)], store["id"]))
        audit.log("call.after", store_id=store["id"], target_type="call_event", target_id=event_id,
                  detail={"mode": "api_test", "message_id": msg_id})
        return {"ok": True, "status": "sent", "test_mode": True, "event_id": event_id,
                "notice": "테스트 모드로 처리되었습니다. 실제 문자는 발송되지 않았습니다."}
    execute("UPDATE call_events SET status='failed', blocked_reason='provider_unconfigured' WHERE id=?", (event_id,))
    return {"ok": True, "status": "failed", "reason": "provider_unconfigured", "event_id": event_id}


def _recent_call(store_id, phone, hours) -> bool:
    return query("""SELECT 1 FROM call_events WHERE store_id=? AND phone=?
                    AND created_at > datetime('now', ?) AND status IN ('sent','prepared','received')
                    LIMIT 1""", (store_id, phone, f"-{int(hours)} hours"), one=True) is not None


def _today_call_count(store_id) -> int:
    return query("""SELECT COUNT(*) AS n FROM call_events WHERE store_id=?
                    AND date(created_at,'+9 hours')=date('now','+9 hours')
                    AND status IN ('sent','prepared','received')""", (store_id,), one=True)["n"]


def call_events(store_id: int, limit=100):
    return [dict(r) for r in query(
        """SELECT e.*, c.name AS customer_name FROM call_events e
           LEFT JOIN customers c ON c.id=e.customer_id
           WHERE e.store_id=? ORDER BY e.id DESC LIMIT ?""", (store_id, limit))]
