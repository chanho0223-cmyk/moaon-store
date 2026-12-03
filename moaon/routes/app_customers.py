"""고객 관리 — 목록·상세·등록·수정·수신동의·포인트·구매·쿠폰·가져오기·QR."""
import csv
import io
import json

from flask import (Response, abort, flash, g, redirect, render_template, request, send_file,
                   url_for)

from .. import coupons, points, services
from ..auth import permission_required
from ..db import execute, query
from ..importer import contact_rows, parse_upload, template_csv
from ..qr import qr_png_bytes, qr_svg_data_uri
from ..segments import SEGMENTS, customer_state
from ..utils import format_phone, is_mobile, mask_phone, normalize_phone, page_args, parse_db_dt
from .app_base import bp, customer_or_404, products


@bp.route("/app/customers")
@permission_required("customers.view")
def customers():
    page, per = page_args(request)
    q = request.args.get("q", "").strip()
    segment = request.args.get("segment", "all")
    tag = request.args.get("tag", "")
    product_id = request.args.get("product", type=int)
    total, rows = services.list_customers(g.store["id"], q=q, segment=segment, tag=tag,
                                          product_id=product_id, page=page, per=per)
    counts = services.segment_counts(g.store["id"])
    return render_template("app/customers.html", customers=rows, total=total, page=page, per=per,
                           pages=max(1, (total + per - 1) // per), q=q, segment=segment, tag=tag,
                           product_id=product_id, segments=SEGMENTS, counts=counts,
                           tags=services.tags_all(g.store["id"]), products=products(True),
                           state_badges=customer_state)


@bp.route("/app/customers/new", methods=["GET", "POST"])
@permission_required("customers.edit")
def customer_new():
    form = {"name": "", "phone": "", "memo": "", "tags": "", "first_visit_at": "",
            "birth_md": "", "interest_product_id": ""}
    if request.method == "POST":
        form.update({k: request.form.get(k, "").strip() for k in form})
        if request.form.get("contacts_json"):
            try:
                contacts = json.loads(request.form["contacts_json"])
            except ValueError:
                contacts = []
            rows = contact_rows(contacts if isinstance(contacts, list) else [])[:200]
            if not rows:
                flash("가져올 연락처를 선택해 주세요.", "error")
                return render_template("app/customer_form.html", form=form, products=products(True),
                                       mode="new")
            result = services.import_rows(g.store, rows, source="contact", user_id=g.user["id"],
                                          filename="연락처 선택")
            return redirect(url_for("app_store.import_result", job_id=result["job_id"]))
        try:
            cid = services.create_customer(
                g.store, name=form["name"], phone=form["phone"], memo=form["memo"],
                tags=form["tags"], marketing_consent=request.form.get("consent") == "1",
                interest_product_id=request.form.get("interest_product_id") or None,
                first_visit_at=form["first_visit_at"] or None,
                birth_md=form["birth_md"] or None,
                created_by=g.user["id"], source="direct", consent_path="매장 직접등록")
            flash("고객을 등록했습니다.", "success")
            return redirect(url_for("app_store.customer_detail", customer_id=cid))
        except services.ServiceError as exc:
            flash(exc.message, "error")
    return render_template("app/customer_form.html", form=form, products=products(True), mode="new")


@bp.route("/app/customers/<int:customer_id>")
@permission_required("customers.view")
def customer_detail(customer_id):
    customer = customer_or_404(customer_id)
    history = services.purchase_history(g.store["id"], customer_id)
    consents = [dict(r) for r in query(
        """SELECT k.*, u.name AS user_name FROM customer_consents k
           LEFT JOIN store_users u ON u.id=k.created_by
           WHERE k.store_id=? AND k.customer_id=? ORDER BY k.id DESC LIMIT 50""",
        (g.store["id"], customer_id))]
    expiring = points.expiring_soon(g.store["id"], customer_id)
    interest = None
    if customer["interest_product_id"]:
        interest = query("SELECT name FROM products WHERE id=? AND store_id=?",
                         (customer["interest_product_id"], g.store["id"]), one=True)
    return render_template("app/customer_detail.html", customer=customer, badges=customer_state(customer),
                           purchases=history, points=points.history(g.store["id"], customer_id, 30),
                           point_balance=customer["point_balance"], expiring=expiring,
                           consents=consents, products=products(True),
                           interest_name=interest["name"] if interest else None,
                           coupons=coupons.customer_issues(g.store["id"], customer_id),
                           coupon_list=[c for c in coupons.list_coupons(g.store["id"]) if c["is_active"]],
                           now=None)


@bp.route("/app/customers/<int:customer_id>/edit", methods=["GET", "POST"])
@permission_required("customers.edit")
def customer_edit(customer_id):
    customer = customer_or_404(customer_id)
    form = dict(customer)
    if request.method == "POST":
        form.update({k: request.form.get(k, "").strip() for k in
                     ("name", "phone", "memo", "tags", "birth_md")})
        try:
            services.update_customer(
                g.store, customer, name=form["name"], phone=form["phone"], memo=form["memo"],
                tags=form["tags"], interest_product_id=request.form.get("interest_product_id") or None,
                birth_md=form["birth_md"] or None, created_by=g.user["id"])
            flash("고객 정보를 수정했습니다.", "success")
            return redirect(url_for("app_store.customer_detail", customer_id=customer_id))
        except services.ServiceError as exc:
            flash(exc.message, "error")
    return render_template("app/customer_form.html", form=form, products=products(True), mode="edit",
                           customer=customer)


@bp.post("/app/customers/<int:customer_id>/delete")
@permission_required("customers.delete")
def customer_delete(customer_id):
    customer = customer_or_404(customer_id)
    services.soft_delete_customer(g.store, customer)
    flash("고객을 삭제했습니다. (기록은 감사 로그에 보관됩니다)", "success")
    return redirect(url_for("app_store.customers"))


@bp.post("/app/customers/<int:customer_id>/consent")
@permission_required("customers.edit")
def customer_consent(customer_id):
    customer = customer_or_404(customer_id)
    agreed = request.form.get("agreed") == "1"
    services.set_consent(g.store, customer, agreed, "매장 앱", g.user["id"], request.remote_addr or "")
    flash("마케팅 수신동의를 " + ("동의로 변경했습니다." if agreed else "철회로 변경했습니다."), "success")
    return redirect(url_for("app_store.customer_detail", customer_id=customer_id))


@bp.post("/app/customers/<int:customer_id>/points")
@permission_required("points.adjust")
def customer_points(customer_id):
    customer = customer_or_404(customer_id)
    try:
        delta = int(request.form.get("delta", "0"))
        points.adjust(g.store, customer, delta, request.form.get("reason", ""), g.user["id"])
        flash(f"포인트를 {delta:+,}P 조정했습니다.", "success")
    except (ValueError, points.PointError) as exc:
        flash(getattr(exc, "message", "포인트 값을 확인해 주세요."), "error")
    return redirect(url_for("app_store.customer_detail", customer_id=customer_id))


@bp.post("/app/customers/<int:customer_id>/purchases")
@permission_required("customers.edit")
def customer_purchase(customer_id):
    customer = customer_or_404(customer_id)
    product_id = request.form.get("product_id", type=int)
    amount = request.form.get("amount", "")
    quantity = request.form.get("quantity", type=int) or 1
    product = None
    if product_id:
        product = query("SELECT * FROM products WHERE id=? AND store_id=?",
                        (product_id, g.store["id"]), one=True)
        if not product:
            product_id = None
    if amount in ("", None) and product:
        amount = int(product["price"]) * quantity
    try:
        services.record_purchase(
            g.store, customer, product_id=product_id, amount=services.parse_amount(amount or 0),
            quantity=quantity, visited_on=request.form.get("visited_on") or None,
            note=request.form.get("note", ""), user_id=g.user["id"])
        flash("방문·구매를 기록했습니다.", "success")
    except services.ServiceError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.customer_detail", customer_id=customer_id))


@bp.post("/app/purchases/<int:purchase_id>/refund")
@permission_required("refunds.issue")
def purchase_refund(purchase_id):
    purchase = query("SELECT * FROM purchases WHERE id=? AND store_id=?",
                     (purchase_id, g.store["id"]), one=True)
    if not purchase:
        abort(404)
    try:
        services.refund_purchase(g.store, purchase_id, request.form.get("reason", ""), g.user["id"])
        flash("환불 처리했습니다. 적립 포인트를 회수했습니다.", "success")
    except services.ServiceError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.customer_detail", customer_id=purchase["customer_id"]))


@bp.post("/app/customers/<int:customer_id>/coupons")
@permission_required("coupons.manage")
def customer_coupon_issue(customer_id):
    customer = customer_or_404(customer_id)
    coupon = coupons.get_coupon(g.store["id"], request.form.get("coupon_id", type=int))
    if not coupon:
        flash("쿠폰을 선택해 주세요.", "error")
    else:
        try:
            coupons.issue(g.store, coupon, customer, user_id=g.user["id"], path="매장 발급")
            flash("쿠폰을 발급했습니다.", "success")
        except coupons.CouponError as exc:
            flash(exc.message, "error")
    return redirect(url_for("app_store.customer_detail", customer_id=customer_id))


# ───────────────────────── 가져오기 ─────────────────────────
@bp.route("/app/import", methods=["GET", "POST"])
@permission_required("customers.edit")
def import_customers():
    if request.method == "POST":
        if request.form.get("contacts_json"):
            import json as _json
            try:
                contacts = _json.loads(request.form["contacts_json"])
            except ValueError:
                contacts = []
            rows = contact_rows(contacts if isinstance(contacts, list) else [])[:200]
            if not rows:
                flash("가져올 연락처를 선택해 주세요.", "error")
                return redirect(url_for("app_store.import_customers"))
            result = services.import_rows(g.store, rows, source="contact", user_id=g.user["id"],
                                          filename="연락처 선택")
            flash(f"연락처 {result['created']}명을 등록했습니다.", "success")
            return redirect(url_for("app_store.import_result", job_id=result["job_id"]))
        storage = request.files.get("file")
        if not storage or not storage.filename:
            flash("파일을 선택해 주세요.", "error")
            return redirect(url_for("app_store.import_customers"))
        try:
            rows = parse_upload(storage.filename, storage.read())
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("app_store.import_customers"))
        if not rows:
            flash("등록할 고객이 없습니다. 파일 내용을 확인해 주세요.", "warning")
            return redirect(url_for("app_store.import_customers"))
        if len(rows) > 2000:
            flash("한 번에 2,000명까지 등록할 수 있습니다. 파일을 나눠 주세요.", "error")
            return redirect(url_for("app_store.import_customers"))
        result = services.import_rows(g.store, rows, source="csv", user_id=g.user["id"],
                                      filename=storage.filename)
        flash(f"총 {result['total']}명 중 {result['created']}명을 등록했습니다.", "success")
        return redirect(url_for("app_store.import_result", job_id=result["job_id"]))
    return render_template("app/import.html")


@bp.get("/app/import/template.csv")
@permission_required("customers.edit")
def import_template():
    return send_file(io.BytesIO(template_csv()), mimetype="text/csv", as_attachment=True,
                     download_name="모아온_고객명단_양식.csv")


@bp.get("/app/import/<int:job_id>")
@permission_required("customers.edit")
def import_result(job_id):
    job = services.get_import_job(g.store["id"], job_id)
    if not job:
        abort(404)
    return render_template("app/import_result.html", job=job)


# ───────────────────────── QR ─────────────────────────
@bp.route("/app/qr")
@permission_required("settings.manage")
def qr():
    url = services.store_join_url(g.store)
    return render_template("app/qr.html", join_url=url, svg=qr_svg_data_uri(url), store=g.store)


@bp.get("/app/qr/image.png")
@permission_required("settings.manage")
def qr_image():
    url = services.store_join_url(g.store)
    return Response(qr_png_bytes(url), mimetype="image/png",
                    headers={"Content-Disposition": "attachment; filename=moaon-qr.png"})


@bp.post("/app/qr/rotate")
@permission_required("settings.manage")
def qr_rotate():
    services.rotate_qr_token(g.store)
    from .. import audit
    audit.log("store.qr_rotate")
    flash("QR 가입 주소를 새로 만들었습니다. 이전 QR은 더 이상 가입에 사용할 수 없습니다.", "success")
    return redirect(url_for("app_store.qr"))


# ───────────────────────── 내려받기 ─────────────────────────
@bp.get("/app/customers/export.csv")
@permission_required("customers.view")
def export_customers():
    rows = query("""SELECT * FROM customers WHERE store_id=? AND deleted_at IS NULL ORDER BY id""",
                 (g.store["id"],))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["이름", "전화번호", "태그", "메모", "수신동의", "동의일시", "동의경로",
                "방문횟수", "최근방문", "누적금액", "포인트", "등록경로", "등록일"])
    for r in rows:
        try:
            tags = ", ".join(json.loads(r["tags"] or "[]"))
        except ValueError:
            tags = ""
        w.writerow([r["name"], format_phone(r["phone"]), tags, r["memo"],
                    "동의" if r["marketing_consent"] else "미동의", r["consent_at"] or "",
                    r["consent_path"] or "", r["visit_count"], r["last_visit_at"] or "",
                    r["total_spend"], r["point_balance"], r["source"], r["created_at"]])
    return send_file(io.BytesIO(("\ufeff" + buf.getvalue()).encode("utf-8")), mimetype="text/csv",
                     as_attachment=True, download_name="모아온_고객목록.csv")
