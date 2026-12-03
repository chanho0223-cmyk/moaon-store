"""안드로이드 앱(기기) 연동 API — 기기 토큰(Bearer) 인증."""
import hashlib
import json
from datetime import datetime

from flask import Blueprint, g, jsonify, request

from .. import comms, services
from ..db import execute, query
from ..utils import KST, now_kst, utc_iso

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _device():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = query(
        """SELECT d.*, s.status AS store_status, s.name AS store_name
           FROM devices d JOIN stores s ON s.id=d.store_id
           WHERE d.token_hash=? AND d.revoked_at IS NULL""", (digest,), one=True)
    if not row or row["store_status"] != "active":
        return None
    execute("UPDATE devices SET last_seen_at=datetime('now') WHERE id=?", (row["id"],))
    return dict(row)


def _auth_error():
    return jsonify({"ok": False, "error": "unauthorized", "message": "기기 연결을 확인해 주세요."}), 401


@bp.get("/ping")
def ping():
    return jsonify({"ok": True, "time": now_kst().isoformat(), "service": "moaon-device-api"})


@bp.get("/me")
def me():
    device = _device()
    if not device:
        return _auth_error()
    store = query("SELECT id, name, slug, status, sms_mode, call_after_enabled FROM stores WHERE id=?",
                  (device["store_id"],), one=True)
    return jsonify({"ok": True, "device": {"id": device["id"], "name": device["name"]},
                    "store": dict(store)})


@bp.post("/device/heartbeat")
def heartbeat():
    device = _device()
    if not device:
        return _auth_error()
    execute("UPDATE devices SET last_seen_at=datetime('now') WHERE id=?", (device["id"],))
    return jsonify({"ok": True, "server_time": now_kst().isoformat()})


@bp.get("/summary")
def summary():
    device = _device()
    if not device:
        return _auth_error()
    store = query("SELECT * FROM stores WHERE id=?", (device["store_id"],), one=True)
    stats = services.store_stats(store["id"])
    return jsonify({"ok": True, "customers": stats["customers"], "today": stats["today"],
                    "orders_open": stats["orders_open"], "sms_mode": store["sms_mode"]})


@bp.post("/call-events")
def call_events():
    """통화 종료 이벤트. 앱이 통화 감지 후 호출한다.

    body: {phone, direction, duration, occurred_at, source, dedupe_suffix}
    """
    device = _device()
    if not device:
        return _auth_error()
    data = request.get_json(silent=True) or {}
    phone = data.get("phone") or ""
    direction = data.get("direction") or "outgoing"
    if direction not in ("incoming", "outgoing", "missed"):
        return jsonify({"ok": False, "error": "bad_direction"}), 400
    try:
        duration = int(data.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    occurred = data.get("occurred_at") or utc_iso()
    store = query("SELECT * FROM stores WHERE id=?", (device["store_id"],), one=True)
    result = comms.handle_call_event(
        store, phone=phone, direction=direction, duration_sec=duration, occurred_at=occurred,
        source="device", dedupe_suffix=str(data.get("dedupe_suffix") or device["id"]))
    result["store"] = store["name"]
    return jsonify(result)


@bp.post("/messages/<int:message_id>/composer-opened")
def composer_opened(message_id):
    """문자 앱 작성창을 '열었음'만 기록한다. 발송 성공(sent)으로 바꾸지 않는다."""
    device = _device()
    if not device:
        return _auth_error()
    row = query("SELECT * FROM sms_messages WHERE id=? AND store_id=?",
                (message_id, device["store_id"]), one=True)
    if not row or row["status"] != "prepared":
        return jsonify({"ok": False, "error": "not_found"}), 404
    execute("UPDATE sms_messages SET status='composer_opened' WHERE id=?", (message_id,))
    return jsonify({"ok": True, "status": "composer_opened",
                    "note": "발송 성공이 아닙니다. 실제 발송은 문자 앱에서 확인해야 합니다."})
