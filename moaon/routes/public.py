"""고객용 모바일 웹 — 매장 홈·QR 가입·포인트/쿠폰 조회."""
import io
import json

from flask import (Response, abort, flash, g, jsonify, redirect, render_template, request,
                   send_file, session, url_for)

from .. import coupons, points, services
from ..db import query
from ..otp import request_otp, verify_otp
from ..qr import qr_png_bytes, qr_svg_data_uri
from ..utils import format_phone, is_mobile, normalize_phone, now_kst, parse_hours
from .public_base import (bp, customer_session, products_of, require_customer,
                          set_customer_session, store_or_404, store_view, unavailable)


@bp.get("/healthz")
def healthz():
    return jsonify({"ok": True, "service": "moaon", "time": now_kst().isoformat()})


@bp.get("/")
def home():
    stores = [dict(r) for r in query(
        """SELECT * FROM stores WHERE status='active' ORDER BY id LIMIT 6""")]
    plans = [dict(r) for r in query("SELECT * FROM plans WHERE is_active=1 ORDER BY sort_order")]
    return render_template("landing.html", stores=stores, plans=plans)


@bp.get("/privacy")
@bp.get("/terms")
def policy():
    return render_template("policy.html")


@bp.get("/s/<slug>")
def store_home(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return unavailable(store)
    data = store_view(store)
    join_url = services.store_join_url(store)
    customer = customer_session(store)
    if customer:
        coupons.auto_issue_due(store, customer)
    coupon_count = len([c for c in coupons.customer_issues(store["id"], customer["id"])
                        if c["status"] == "issued"]) if customer else 0
    return render_template("store/home.html", **data, join_url=join_url, customer=customer,
                           coupon_count=coupon_count, qr_svg=qr_svg_data_uri(join_url, scale=4))


@bp.get("/s/<slug>/join")
def store_join(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return unavailable(store)
    token = request.args.get("t", "")
    if store["qr_token"] and token != store["qr_token"]:
        flash("매장 QR로 다시 접속해 주세요.", "warning")
        return redirect(url_for("public.store_home", slug=slug))
    data = store_view(store)
    return render_template("store/join.html", **data, token=token)


@bp.post("/s/<slug>/join")
def store_join_submit(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return unavailable(store)
    token = request.form.get("t", "")
    if store["qr_token"] and token != store["qr_token"]:
        flash("QR 주소가 만료되었습니다. 매장에 다시 요청해 주세요.", "error")
        return redirect(url_for("public.store_home", slug=slug))
    name = request.form.get("name", "").strip()
    phone = normalize_phone(request.form.get("phone"))
    if not name or not is_mobile(phone):
        flash("이름과 휴대전화 번호를 정확히 입력해 주세요.", "error")
        return redirect(url_for("public.store_join", slug=slug, t=token))
    if request.form.get("privacy") != "1":
        flash("개인정보 수집·이용에 동의해 주세요.", "error")
        return redirect(url_for("public.store_join", slug=slug, t=token))
    existing = services.customer_by_phone(store["id"], phone)
    if existing:
        set_customer_session(store, phone)
        flash("이미 가입된 번호입니다. 포인트를 바로 확인할 수 있습니다.", "success")
        return redirect(url_for("public.points", slug=slug))
    try:
        customer_id = services.create_customer(
            store, name=name, phone=phone,
            marketing_consent=request.form.get("consent") == "1",
            interest_product_id=request.form.get("interest_product_id") or None,
            birth_md=request.form.get("birth_md") or None,
            source="qr", consent_path="QR 가입", privacy_agreed=True)
    except services.ServiceError as exc:
        flash(exc.message, "error")
        return redirect(url_for("public.store_join", slug=slug, t=token))
    set_customer_session(store, phone)
    customer = services.find_customer(store["id"], customer_id)
    return render_template("store/join_done.html", store=store, customer=customer,
                           coupons=coupons.customer_issues(store["id"], customer_id),
                           join_url=services.store_join_url(store))


@bp.get("/s/<slug>/points", endpoint="points")
def points_page(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return unavailable(store)
    customer = customer_session(store)
    if customer:
        coupons.auto_issue_due(store, customer)
        return render_template("store/points.html", store=store, customer=customer,
                               point_history=points.history(store["id"], customer["id"], 20),
                               expiring=points.expiring_soon(store["id"], customer["id"]),
                               coupons=coupons.customer_issues(store["id"], customer["id"]),
                               join_url=services.store_join_url(store))
    return render_template("store/lookup.html", store=store, step="phone")


@bp.post("/s/<slug>/points")
def points_request(slug):
    store = store_or_404(slug)
    phone = normalize_phone(request.form.get("phone"))
    if not is_mobile(phone):
        flash("휴대전화 번호를 정확히 입력해 주세요.", "error")
        return render_template("store/lookup.html", store=store, step="phone")
    customer = services.customer_by_phone(store["id"], phone)
    if not customer:
        flash("등록된 번호가 없습니다. 매장 QR로 가입해 주세요.", "warning")
        return render_template("store/lookup.html", store=store, step="phone")
    ok, message, code = request_otp(phone, "points", store_id=store["id"])
    flash(message, "success" if ok else "error")
    session[f"otp_phone_{store['id']}"] = phone
    return render_template("store/lookup.html", store=store, step="code", phone=phone, dev_code=code)


@bp.post("/s/<slug>/points/verify")
def points_verify(slug):
    store = store_or_404(slug)
    phone = session.get(f"otp_phone_{store['id']}") or request.form.get("phone")
    code = request.form.get("code", "")
    ok, message, _ = verify_otp(normalize_phone(phone or ""), "points", code)
    if not ok:
        flash(message, "error")
        return render_template("store/lookup.html", store=store, step="code",
                               phone=phone, dev_code=None)
    set_customer_session(store, normalize_phone(phone))
    return redirect(url_for("public.points", slug=slug))


@bp.post("/s/<slug>/points/logout")
def points_logout(slug):
    store = store_or_404(slug)
    session.pop(f"cust_{store['id']}", None)
    return redirect(url_for("public.store_home", slug=slug))


@bp.get("/s/<slug>/coupons")
def coupons_page(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return unavailable(store)
    customer = customer_session(store)
    if not customer:
        return redirect(url_for("public.points", slug=slug))
    return render_template("store/coupons.html", store=store, customer=customer,
                           coupons=coupons.customer_issues(store["id"], customer["id"]))


@bp.get("/s/<slug>/manifest.webmanifest")
def manifest(slug):
    store = store_or_404(slug)
    data = {
        "name": f"{store['name']} · 모아온",
        "short_name": store["name"][:12],
        "start_url": f"/s/{store['slug']}",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": store["brand_color"],
        "icons": [
            {"src": f"/s/{store['slug']}/icon-192.png", "sizes": "192x192", "type": "image/png",
             "purpose": "any maskable"},
            {"src": f"/s/{store['slug']}/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    }
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")


@bp.get("/s/<slug>/icon-<int:size>.png")
def store_icon(slug, size):
    store = store_or_404(slug)
    size = 192 if size < 400 else 512
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (size, size), store["brand_color"] or "#2563eb")
    draw = ImageDraw.Draw(img)
    initial = (store["name"] or "M")[0]
    if ord(initial) > 127:
        initial = "M"
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                                  int(size * 0.5))
    except OSError:
        font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), initial, font=font)
    draw.text(((size - (bbox[2] - bbox[0])) / 2 - bbox[0], (size - (bbox[3] - bbox[1])) / 2 - bbox[1]),
              initial, fill="white", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(buf.getvalue(), mimetype="image/png", headers={"Cache-Control": "public, max-age=3600"})


@bp.get("/s/<slug>/qr.png")
def store_qr_png(slug):
    store = store_or_404(slug)
    url = services.store_join_url(store)
    return Response(qr_png_bytes(url), mimetype="image/png")


@bp.get("/t/<code>")
def tracked(code):
    from ..analytics import track_hit
    target = track_hit(code, request.remote_addr or "", request.headers.get("User-Agent", ""))
    if not target:
        abort(404)
    return redirect(target)
