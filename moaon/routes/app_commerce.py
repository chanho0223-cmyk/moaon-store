"""쿠폰·주문·예약·성과 분석."""
from flask import abort, flash, g, redirect, render_template, request, url_for

from .. import analytics, coupons, orders, services
from ..auth import permission_required
from ..db import query
from ..segments import SEGMENTS
from ..utils import fmt_dt, format_phone, page_args
from .app_base import bp, customer_or_404


# ───────────────────────── 쿠폰 ─────────────────────────
@bp.route("/app/coupons", methods=["GET", "POST"])
@permission_required("coupons.manage")
def coupon_page():
    if request.method == "POST":
        try:
            coupons.create_coupon(
                g.store, name=request.form.get("name", ""),
                discount_type=request.form.get("discount_type", "amount"),
                discount_value=request.form.get("discount_value", 0),
                min_amount=request.form.get("min_amount", 0),
                valid_from=request.form.get("valid_from", ""),
                valid_until=request.form.get("valid_until", ""),
                issue_limit=request.form.get("issue_limit", 0),
                auto_issue=request.form.get("auto_issue", "none"),
                inactive_days=request.form.get("inactive_days", 60),
                description=request.form.get("description", ""), user_id=g.user["id"])
            flash("쿠폰을 만들었습니다.", "success")
            return redirect(url_for("app_store.coupon_page"))
        except coupons.CouponError as exc:
            flash(exc.message, "error")
    return render_template("app/coupons.html", coupons=coupons.list_coupons(g.store["id"]),
                           segments=SEGMENTS)


@bp.post("/app/coupons/<int:coupon_id>/toggle")
@permission_required("coupons.manage")
def coupon_toggle(coupon_id):
    coupon = coupons.get_coupon(g.store["id"], coupon_id)
    if not coupon:
        abort(404)
    coupons.set_active(g.store, coupon_id, not coupon["is_active"])
    flash("쿠폰 사용 상태를 바꿨습니다.", "success")
    return redirect(url_for("app_store.coupon_page"))


@bp.post("/app/coupons/<int:coupon_id>/issue")
@permission_required("coupons.manage")
def coupon_bulk_issue(coupon_id):
    coupon = coupons.get_coupon(g.store["id"], coupon_id)
    if not coupon:
        abort(404)
    segment = request.form.get("segment", "consent")
    clause, params = __import__("moaon.segments", fromlist=["segment_clause"]).segment_clause(segment)
    customers = query(f"SELECT c.* FROM customers c WHERE {clause} AND c.store_id=?",
                      (*params, g.store["id"]))
    issued = skipped = 0
    for c in customers:
        try:
            coupons.issue(g.store, coupon, dict(c), user_id=g.user["id"], path=f"일괄:{segment}")
            issued += 1
        except coupons.CouponError:
            skipped += 1
    flash(f"쿠폰을 {issued}명에게 발급했습니다. (제외 {skipped}명)", "success")
    return redirect(url_for("app_store.coupon_page"))


@bp.get("/app/coupons/<int:coupon_id>")
@permission_required("coupons.manage")
def coupon_detail(coupon_id):
    coupon = coupons.get_coupon(g.store["id"], coupon_id)
    if not coupon:
        abort(404)
    issues = [dict(r) for r in query(
        """SELECT i.*, c.name AS customer_name, c.phone FROM coupon_issues i
           JOIN customers c ON c.id=i.customer_id
           WHERE i.store_id=? AND i.coupon_id=? ORDER BY i.id DESC LIMIT 300""",
        (g.store["id"], coupon_id))]
    return render_template("app/coupon_detail.html", coupon=coupon, issues=issues)


# ───────────────────────── 주문 ─────────────────────────
@bp.route("/app/orders")
@permission_required("orders.manage")
def order_page():
    page, per = page_args(request)
    status = request.args.get("status", "all")
    q = request.args.get("q", "")
    total, rows = orders.list_orders(g.store["id"], status=status, q=q, page=page, per=per)
    counts = {}
    for st in ("all", "received", "accepted", "ready", "done", "canceled"):
        if st == "all":
            counts[st] = query("SELECT COUNT(*) AS n FROM orders WHERE store_id=?",
                               (g.store["id"],), one=True)["n"]
        else:
            counts[st] = query("SELECT COUNT(*) AS n FROM orders WHERE store_id=? AND status=?",
                               (g.store["id"], st), one=True)["n"]
    return render_template("app/orders.html", orders=rows, total=total, page=page, per=per,
                           pages=max(1, (total + per - 1) // per), status=status, q=q, counts=counts)


@bp.get("/app/orders/<int:order_id>")
@permission_required("orders.manage")
def order_detail(order_id):
    order = orders.get_order(g.store["id"], order_id)
    if not order:
        abort(404)
    items = orders.order_items(g.store["id"], order_id)
    customer = customer_or_404(order["customer_id"]) if order["customer_id"] else None
    coupon = None
    if order["coupon_issue_id"]:
        coupon = query("SELECT i.*, c.name AS coupon_name FROM coupon_issues i JOIN coupons c ON c.id=i.coupon_id "
                       "WHERE i.id=? AND i.store_id=?", (order["coupon_issue_id"], g.store["id"]), one=True)
    return render_template("app/order_detail.html", order=order, items=items, customer=customer,
                           coupon=coupon)


@bp.post("/app/orders/<int:order_id>/status")
@permission_required("orders.manage")
def order_status(order_id):
    order = orders.get_order(g.store["id"], order_id)
    if not order:
        abort(404)
    try:
        orders.update_status(g.store, order, request.form.get("status", ""), g.user["id"])
        flash("주문 상태를 바꿨습니다.", "success")
    except orders.OrderError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.order_detail", order_id=order_id))


@bp.post("/app/orders/<int:order_id>/payment")
@permission_required("orders.manage")
def order_payment(order_id):
    order = orders.get_order(g.store["id"], order_id)
    if not order:
        abort(404)
    try:
        orders.set_payment(g.store, order, request.form.get("payment_status", ""), g.user["id"])
        flash("결제 상태를 바꿨습니다. (테스트 처리, 실제 결제 아님)", "success")
    except orders.OrderError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.order_detail", order_id=order_id))


@bp.post("/app/orders/<int:order_id>/cancel")
@permission_required("orders.manage")
def order_cancel(order_id):
    order = orders.get_order(g.store["id"], order_id)
    if not order:
        abort(404)
    try:
        orders.cancel_order(g.store, order, request.form.get("reason", "매장 취소"), g.user["id"])
        flash("주문을 취소했습니다. 재고·쿠폰·포인트를 복원했습니다.", "success")
    except orders.OrderError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.order_detail", order_id=order_id))


@bp.post("/app/orders/<int:order_id>/refund")
@permission_required("refunds.issue")
def order_refund(order_id):
    order = orders.get_order(g.store["id"], order_id)
    if not order:
        abort(404)
    try:
        orders.refund_order(g.store, order, request.form.get("reason", "고객 요청"), g.user["id"])
        flash("환불했습니다. 재고·쿠폰·포인트를 복원했습니다.", "success")
    except orders.OrderError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.order_detail", order_id=order_id))


# ───────────────────────── 예약 ─────────────────────────
@bp.route("/app/reservations")
@permission_required("orders.manage")
def reservation_page():
    status = request.args.get("status", "all")
    rows = orders.list_reservations(g.store["id"], status=status)
    return render_template("app/reservations.html", reservations=rows, status=status)


@bp.post("/app/reservations/<int:reservation_id>/status")
@permission_required("orders.manage")
def reservation_status(reservation_id):
    row = query("SELECT * FROM reservations WHERE id=? AND store_id=?",
                (reservation_id, g.store["id"]), one=True)
    if not row:
        abort(404)
    try:
        orders.update_reservation(g.store, row, request.form.get("status", ""), g.user["id"])
        flash("예약 상태를 바꿨습니다.", "success")
    except orders.OrderError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.reservation_page"))


# ───────────────────────── 성과 분석 ─────────────────────────
@bp.route("/app/analytics")
@permission_required("analytics.view")
def analytics_page():
    days = request.args.get("days", type=int) or 30
    days = max(1, min(365, days))
    metrics = analytics.store_metrics(g.store["id"], days)
    return render_template("app/analytics.html", metrics=metrics, links=analytics.links(g.store["id"]),
                           days=days)


@bp.post("/app/links")
@permission_required("analytics.view")
def link_create():
    label = request.form.get("label", "")
    target = request.form.get("target_path", "/")
    if not target.startswith("/s/"):
        target = f"/s/{g.store['slug']}"
    link = analytics.track_create(g.store, label=label, target_path=target, user_id=g.user["id"])
    flash("추적 링크를 만들었습니다.", "success")
    return redirect(url_for("app_store.analytics_page"))
