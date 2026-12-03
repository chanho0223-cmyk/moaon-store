"""매장 설정·상품·직원·기기·통화 후 안내."""
import hashlib
import json
import re
import secrets
from pathlib import Path

from flask import (current_app, flash, g, redirect, render_template, request, url_for)
from werkzeug.security import generate_password_hash

from .. import audit, comms, services, subscription
from ..auth import PERMISSIONS, ROLE_DEFAULTS, has_perm, owner_required, permission_required
from ..db import execute, query
from ..utils import (DAY_KEYS, WEEKDAYS, format_phone, is_mobile, normalize_phone, parse_hours,
                     valid_slug, won_to_int)
from .app_base import bp, products


def _save_upload(file_storage, prefix, allowed, max_mb=3) -> str:
    if not file_storage or not file_storage.filename:
        return ""
    ext = Path(file_storage.filename).suffix.lower()
    if ext not in allowed:
        raise ValueError("JPG·PNG·WEBP 파일만 올릴 수 있습니다.")
    data = file_storage.read()
    if len(data) > max_mb * 1024 * 1024:
        raise ValueError(f"{max_mb}MB 이하 파일만 올릴 수 있습니다.")
    name = f"{prefix}_{secrets.token_hex(6)}{ext}"
    folder = Path(current_app.static_folder) / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return f"uploads/{name}"


@bp.route("/app/settings", methods=["GET", "POST"])
@permission_required("settings.manage")
def settings():
    if request.method == "POST":
        section = request.form.get("section", "info")
        try:
            if section == "info":
                _update_info()
            elif section == "hours":
                _update_hours()
            elif section == "points":
                _update_points()
            elif section == "commerce":
                _update_commerce()
            elif section == "sms":
                _update_sms()
            flash("설정을 저장했습니다.", "success")
        except (ValueError, services.ServiceError) as exc:
            flash(getattr(exc, "message", str(exc)), "error")
        return redirect(url_for("app_store.settings") + f"#{section}")
    hours = parse_hours(g.store["business_hours"])
    try:
        slots = json.loads(g.store["pickup_slots"] or "[]")
    except ValueError:
        slots = []
    slots_text = "\n".join(f"{s.get('label','')}, {s.get('capacity',0)}" for s in slots)
    return render_template("app/settings.html", hours=hours, weekdays=WEEKDAYS, day_keys=DAY_KEYS,
                           plan=services.plan_of(g.store), usage=subscription.usage(g.store),
                           call=comms.call_settings(g.store), slots_text=slots_text)


def _update_info():
    name = request.form.get("name", "").strip()
    if not name:
        raise ValueError("매장 이름을 입력해 주세요.")
    color = request.form.get("brand_color", "#2563eb")
    if not re.match(r"^#[0-9a-fA-F]{6}$", color):
        color = "#2563eb"
    logo_path = g.store["logo_path"]
    try:
        new_logo = _save_upload(request.files.get("logo"), f"logo{g.store['id']}",
                                (".jpg", ".jpeg", ".png", ".webp"), 2)
        if new_logo:
            logo_path = new_logo
    except ValueError as exc:
        raise ValueError(str(exc))
    before = {"name": g.store["name"], "phone": g.store["phone"], "address": g.store["address"]}
    execute(
        """UPDATE stores SET name=?, category=?, tagline=?, phone=?, address=?, description=?,
           brand_color=?, logo_path=? WHERE id=?""",
        (name[:60], request.form.get("category", "")[:30], request.form.get("tagline", "")[:80],
         normalize_phone(request.form.get("phone")) or None, request.form.get("address", "")[:200],
         request.form.get("description", "")[:500], color, logo_path, g.store["id"]))
    audit.log("store.settings_update", detail={"section": "info", "before": before,
                                              "after": {"name": name, "phone": request.form.get("phone"),
                                                        "address": request.form.get("address")}})


def _update_hours():
    hours = {}
    for key in DAY_KEYS:
        hours[key] = {
            "open": request.form.get(f"{key}_open", "09:00") or "09:00",
            "close": request.form.get(f"{key}_close", "19:00") or "19:00",
            "closed": request.form.get(f"{key}_closed") == "1",
        }
    execute("UPDATE stores SET business_hours=? WHERE id=?",
            (json.dumps(hours, ensure_ascii=False), g.store["id"]))
    audit.log("store.settings_update", detail={"section": "hours"})


def _update_points():
    try:
        rate = float(request.form.get("point_rate", "1")) / 100.0
        if not (0 <= rate <= 0.2):
            raise ValueError
        expiry = int(request.form.get("point_expiry_days", 365))
        minimum = max(0, won_to_int(request.form.get("point_min_amount", 0)))
    except ValueError:
        raise ValueError("포인트 설정 값을 확인해 주세요.")
    execute("""UPDATE stores SET points_enabled=?, point_rate=?, point_expiry_days=?, point_min_amount=?
               WHERE id=?""", (1 if request.form.get("points_enabled") == "1" else 0, rate,
                               max(30, min(3650, expiry)), minimum, g.store["id"]))
    audit.log("store.settings_update", detail={"section": "points", "rate": rate,
                                              "expiry_days": expiry, "min_amount": minimum})


def _update_commerce():
    slots = []
    for line in (request.form.get("pickup_slots") or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace("|", ",").split(",")]
        if not parts[0]:
            continue
        try:
            cap = int(parts[1]) if len(parts) > 1 else 0
        except ValueError:
            cap = 0
        slots.append({"label": parts[0][:30], "capacity": max(0, cap)})
    execute("""UPDATE stores SET order_enabled=?, reservation_enabled=?, pickup_slots=? WHERE id=?""",
            (1 if request.form.get("order_enabled") == "1" else 0,
             1 if request.form.get("reservation_enabled") == "1" else 0,
             json.dumps(slots, ensure_ascii=False), g.store["id"]))
    audit.log("store.settings_update", detail={"section": "commerce", "slots": slots})


def _update_sms():
    mode = request.form.get("sms_mode", "phone_plan")
    if mode not in ("phone_plan", "api"):
        raise ValueError("문자 발송 방식을 확인해 주세요.")
    provider = request.form.get("api_provider", "none")
    if provider not in ("none", "aligo", "solapi"):
        provider = "none"
    sender_status = request.form.get("api_sender_status", "none")
    if sender_status not in ("none", "pending", "registered", "rejected"):
        sender_status = "none"
    try:
        daily = max(1, min(1000, int(request.form.get("sms_daily_limit", 50))))
        same_days = max(0, min(365, int(request.form.get("sms_same_number_days", 7))))
        sim_slot = int(request.form.get("sms_sim_slot", 0))
    except ValueError:
        raise ValueError("문자 설정 숫자를 확인해 주세요.")
    execute(
        """UPDATE stores SET sms_mode=?, sms_sender=?, sms_daily_limit=?, sms_same_number_days=?,
           sms_carrier=?, sms_plan_name=?, sms_sim_slot=?, sms_plan_checked_at=?,
           api_provider=?, api_sender_status=?, api_test_mode=? WHERE id=?""",
        (mode, normalize_phone(request.form.get("sms_sender")) or None, daily, same_days,
         request.form.get("sms_carrier", "")[:30], request.form.get("sms_plan_name", "")[:50],
         sim_slot if sim_slot in (0, 1, 2) else 0, request.form.get("sms_plan_checked_at") or None,
         provider, sender_status, 1 if request.form.get("api_test_mode") == "1" else 0, g.store["id"]))
    audit.log("store.settings_update", detail={"section": "sms", "mode": mode,
                                              "daily_limit": daily, "provider": provider})


@bp.post("/app/settings/slug")
@permission_required("settings.manage")
def settings_slug():
    slug = (request.form.get("slug") or "").strip().lower()
    if not valid_slug(slug):
        flash("전용 주소는 영문 소문자·숫자·하이픈 3~30자로 입력해 주세요.", "error")
    elif query("SELECT id FROM stores WHERE slug=? AND id<>?", (slug, g.store["id"]), one=True):
        flash("이미 사용 중인 전용 주소입니다.", "error")
    else:
        old = g.store["slug"]
        execute("UPDATE stores SET slug=? WHERE id=?", (slug, g.store["id"]))
        audit.log("store.slug_change", detail={"before": old, "after": slug})
        flash("전용 주소를 바꿨습니다. 이전 주소의 QR은 새 주소로 연결되지 않습니다. QR을 다시 받아 주세요.", "success")
    return redirect(url_for("app_store.settings"))


# ───────────────────────── 상품 ─────────────────────────
def _parse_options(text: str) -> list:
    options = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, rest = line.split(":", 1)
        choices = []
        for chunk in rest.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            m = re.match(r"(.+?)\s*\(([+-]?\d+)\)$", chunk)
            if m:
                choices.append({"label": m.group(1).strip()[:30], "price": int(m.group(2))})
            else:
                choices.append({"label": chunk[:30], "price": 0})
        if name.strip() and choices:
            options.append({"name": name.strip()[:30], "choices": choices[:20]})
    return options[:5]


@bp.route("/app/products", methods=["GET", "POST"])
@permission_required("settings.manage")
def product_page():
    if request.method == "POST":
        try:
            image_path = ""
            try:
                image_path = _save_upload(request.files.get("image"), f"prod{g.store['id']}",
                                          (".jpg", ".jpeg", ".png", ".webp"), 3)
            except ValueError as exc:
                raise ValueError(str(exc))
            name = request.form.get("name", "").strip()
            if not name:
                raise ValueError("상품명을 입력해 주세요.")
            execute(
                """INSERT INTO products (store_id, name, price, description, image_path, options,
                   stock, sold_out, sale_from, sale_to, sort_order)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (g.store["id"], name[:60], won_to_int(request.form.get("price")),
                 request.form.get("description", "")[:300], image_path or None,
                 json.dumps(_parse_options(request.form.get("options", "")), ensure_ascii=False),
                 max(0, int(request.form.get("stock") or 0)),
                 1 if request.form.get("sold_out") == "1" else 0,
                 request.form.get("sale_from") or None, request.form.get("sale_to") or None,
                 int(request.form.get("sort_order") or 0)))
            audit.log("product.create", detail={"name": name})
            flash("상품을 등록했습니다.", "success")
            return redirect(url_for("app_store.product_page"))
        except (ValueError, TypeError) as exc:
            flash(str(exc), "error")
    return render_template("app/products.html", products=products())


@bp.post("/app/products/<int:product_id>/update")
@permission_required("settings.manage")
def product_update(product_id):
    product = query("SELECT * FROM products WHERE id=? AND store_id=?",
                    (product_id, g.store["id"]), one=True)
    if not product:
        from flask import abort
        abort(404)
    try:
        execute(
            """UPDATE products SET name=?, price=?, description=?, stock=?, sold_out=?,
               sale_from=?, sale_to=?, is_active=?, updated_at=datetime('now')
               WHERE id=? AND store_id=?""",
            (request.form.get("name", product["name"])[:60], won_to_int(request.form.get("price")),
             request.form.get("description", "")[:300], max(0, int(request.form.get("stock") or 0)),
             1 if request.form.get("sold_out") == "1" else 0, request.form.get("sale_from") or None,
             request.form.get("sale_to") or None, 0 if request.form.get("is_active") == "0" else 1,
             product_id, g.store["id"]))
        audit.log("product.update", target_type="product", target_id=product_id,
                  detail={"name": request.form.get("name"), "stock": request.form.get("stock")})
        flash("상품을 수정했습니다.", "success")
    except (ValueError, TypeError):
        flash("상품 값을 확인해 주세요.", "error")
    return redirect(url_for("app_store.product_page"))


# ───────────────────────── 직원 ─────────────────────────
@bp.route("/app/staff")
@owner_required
def staff_page():
    rows = [dict(r) for r in query(
        "SELECT * FROM store_users WHERE store_id=? ORDER BY role='owner' DESC, id", (g.store["id"],))]
    for r in rows:
        try:
            r["permission_list"] = json.loads(r["permissions"] or "[]")
        except ValueError:
            r["permission_list"] = []
    return render_template("app/staff.html", staff=rows, permissions=PERMISSIONS,
                           usage=subscription.usage(g.store))


@bp.route("/app/staff/new", methods=["GET", "POST"])
@owner_required
def staff_new():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = normalize_phone(request.form.get("phone"))
        password = request.form.get("password", "")
        role = request.form.get("role", "staff")
        perms = [p for p in request.form.getlist("permissions") if p in PERMISSIONS]
        try:
            if not name:
                raise ValueError("이름을 입력해 주세요.")
            if not is_mobile(phone):
                raise ValueError("휴대전화 번호를 정확히 입력해 주세요.")
            if query("SELECT 1 FROM store_users WHERE store_id=? AND phone=?",
                     (g.store["id"], phone), one=True):
                raise ValueError("이미 등록된 번호입니다.")
            if len(password) < 8 or not any(c.isdigit() for c in password):
                raise ValueError("비밀번호는 숫자를 포함해 8자 이상으로 정해 주세요.")
            services.check_staff_limit(g.store)
            if role not in ("manager", "staff"):
                role = "staff"
            uid = execute(
                """INSERT INTO store_users (store_id, name, phone, password_hash, role, permissions, created_by)
                   VALUES (?,?,?,?,?,?,?)""",
                (g.store["id"], name[:40], phone, generate_password_hash(password), role,
                 json.dumps(perms or ROLE_DEFAULTS[role]), g.user["id"]))
            audit.log("staff.create", target_type="store_user", target_id=uid,
                      detail={"name": name, "role": role, "permissions": perms})
            flash("직원을 추가했습니다.", "success")
            return redirect(url_for("app_store.staff_page"))
        except (ValueError, services.ServiceError) as exc:
            flash(getattr(exc, "message", str(exc)), "error")
    return render_template("app/staff_form.html", member=None, permissions=PERMISSIONS,
                           defaults=ROLE_DEFAULTS)


@bp.route("/app/staff/<int:user_id>", methods=["GET", "POST"])
@owner_required
def staff_edit(user_id):
    member = query("SELECT * FROM store_users WHERE id=? AND store_id=?", (user_id, g.store["id"]), one=True)
    if not member:
        from flask import abort
        abort(404)
    if request.method == "POST":
        role = request.form.get("role", member["role"])
        perms = [p for p in request.form.getlist("permissions") if p in PERMISSIONS]
        status = "active" if request.form.get("status") == "active" else "disabled"
        if member["role"] == "owner" and role != "owner":
            flash("대표관리자 역할은 바꿀 수 없습니다.", "error")
        elif member["id"] == g.user["id"] and status != "active":
            flash("본인 계정은 사용 중지할 수 없습니다.", "error")
        else:
            password = request.form.get("password", "")
            if password:
                if len(password) < 8 or not any(c.isdigit() for c in password):
                    flash("새 비밀번호는 숫자를 포함해 8자 이상이어야 합니다.", "error")
                    return redirect(url_for("app_store.staff_edit", user_id=user_id))
                execute("UPDATE store_users SET password_hash=? WHERE id=?",
                        (generate_password_hash(password), user_id))
                audit.log("staff.password_reset", target_type="store_user", target_id=user_id)
            execute("UPDATE store_users SET role=?, permissions=?, status=? WHERE id=? AND store_id=?",
                    (role, json.dumps(perms), status, user_id, g.store["id"]))
            audit.log("staff.update", target_type="store_user", target_id=user_id,
                      detail={"role": role, "permissions": perms, "status": status})
            flash("직원 정보를 수정했습니다.", "success")
            return redirect(url_for("app_store.staff_page"))
    try:
        perms = json.loads(member["permissions"] or "[]")
    except ValueError:
        perms = []
    return render_template("app/staff_form.html", member=member, permissions=PERMISSIONS,
                           defaults=ROLE_DEFAULTS, member_perms=perms)


@bp.post("/app/staff/<int:user_id>/toggle")
@owner_required
def staff_toggle(user_id):
    member = query("SELECT * FROM store_users WHERE id=? AND store_id=?", (user_id, g.store["id"]), one=True)
    if not member:
        from flask import abort
        abort(404)
    if member["id"] == g.user["id"]:
        flash("본인 계정은 중지할 수 없습니다.", "error")
    else:
        new = "disabled" if member["status"] == "active" else "active"
        execute("UPDATE store_users SET status=? WHERE id=?", (new, user_id))
        audit.log("staff.disable" if new == "disabled" else "staff.enable",
                  target_type="store_user", target_id=user_id)
        flash("사용 상태를 바꿨습니다.", "success")
    return redirect(url_for("app_store.staff_page"))


# ───────────────────────── 기기(안드로이드 앱) ─────────────────────────
@bp.route("/app/devices", methods=["GET", "POST"])
@owner_required
def devices():
    new_token = None
    if request.method == "POST":
        name = request.form.get("name", "").strip() or "사장님 휴대전화"
        token = secrets.token_urlsafe(32)
        execute("""INSERT INTO devices (store_id, name, model, token_hash, created_by)
                   VALUES (?,?,?,?,?)""",
                (g.store["id"], name[:40], request.form.get("model", "")[:60],
                 hashlib.sha256(token.encode()).hexdigest(), g.user["id"]))
        audit.log("device.create", detail={"name": name})
        new_token = token
    rows = [dict(r) for r in query(
        "SELECT * FROM devices WHERE store_id=? ORDER BY id DESC", (g.store["id"],))]
    return render_template("app/devices.html", devices=rows, new_token=new_token)


@bp.post("/app/devices/<int:device_id>/revoke")
@owner_required
def device_revoke(device_id):
    execute("UPDATE devices SET revoked_at=datetime('now') WHERE id=? AND store_id=?",
            (device_id, g.store["id"]))
    audit.log("device.revoke", target_type="device", target_id=device_id)
    flash("기기 연결을 해제했습니다.", "success")
    return redirect(url_for("app_store.devices"))


# ───────────────────────── 통화 후 안내 ─────────────────────────
@bp.route("/app/calls", methods=["GET", "POST"])
@permission_required("call.manage")
def calls():
    if request.method == "POST":
        data = {
            "enabled": request.form.get("enabled") == "1",
            "directions": request.form.getlist("directions"),
            "min_duration": request.form.get("min_duration", 10),
            "delay_seconds": request.form.get("delay_seconds", 30),
            "same_number_hours": request.form.get("same_number_hours", 24),
            "daily_limit": request.form.get("daily_limit", 20),
            "business_hours_only": request.form.get("business_hours_only") == "1",
            "include_order_link": request.form.get("include_order_link") == "1",
            "message": request.form.get("message", ""),
            "exclude_phones_list": re.split(r"[,;\n]", request.form.get("exclude_phones", "")),
        }
        comms.save_call_settings(g.store, data, g.user)
        flash("통화 후 안내 설정을 저장했습니다.", "success")
        return redirect(url_for("app_store.calls"))
    return render_template("app/calls.html", settings=comms.call_settings(g.store),
                           events=comms.call_events(g.store["id"]),
                           open_state=__import__("moaon.utils", fromlist=["store_open_state"]).store_open_state(
                               parse_hours(g.store["business_hours"])))


@bp.post("/app/calls/test")
@permission_required("call.manage")
def calls_test():
    phone = request.form.get("phone", "")
    direction = request.form.get("direction", "outgoing")
    try:
        duration = int(request.form.get("duration", 30))
    except ValueError:
        duration = 30
    result = comms.handle_call_event(g.store, phone=phone, direction=direction,
                                     duration_sec=duration, source="test",
                                     dedupe_suffix=secrets.token_hex(4))
    if result.get("status") == "prepared" and result.get("composer_uri"):
        flash("통화 후 안내 문자 작성창을 열 수 있습니다. (발송 여부는 문자 앱에서 확인)", "success")
    elif result.get("status") in ("sent",):
        flash("통화 후 안내를 테스트 모드로 처리했습니다. 실제 문자는 발송되지 않았습니다.", "success")
    else:
        flash(f"처리 결과: {result.get('status')} / {result.get('reason') or ''}", "warning")
    return redirect(url_for("app_store.calls"))
