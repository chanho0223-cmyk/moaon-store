"""고객용 주문·픽업예약."""
import json
from datetime import timedelta

from flask import flash, redirect, render_template, request, url_for

from .. import coupons, orders, points, services
from ..utils import now_kst, parse_hours, format_phone
from .public_base import bp, customer_session, store_or_404, unavailable


def _store(slug):
    store = store_or_404(slug)
    if store["status"] != "active":
        return None, unavailable(store)
    return store, None


@bp.get("/s/<slug>/order")
def order_form(slug):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    if not customer:
        flash("본인 확인 후 주문할 수 있습니다.", "warning")
        return redirect(url_for("public.points", slug=slug))
    products = [dict(r) for r in __import__("moaon.db", fromlist=["query"]).query(
        """SELECT * FROM products WHERE store_id=? AND is_active=1
           ORDER BY sold_out, sort_order, id""", (store["id"],))]
    for p in products:
        try:
            p["options_list"] = json.loads(p["options"] or "[]")
        except ValueError:
            p["options_list"] = []
    try:
        slots = json.loads(store["pickup_slots"] or "[]")
    except ValueError:
        slots = []
    dates = [(now_kst() + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    return render_template("store/order.html", store=store, customer=customer, products=products,
                           products_json=json.dumps(products, ensure_ascii=False),
                           slots=slots, dates=dates)


@bp.post("/s/<slug>/order")
def order_submit(slug):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    if not customer:
        return redirect(url_for("public.points", slug=slug))
    try:
        product_id = int(request.form.get("product_id") or 0)
        qty = int(request.form.get("qty") or 1)
    except ValueError:
        flash("상품을 다시 선택해 주세요.", "error")
        return redirect(url_for("public.order_form", slug=slug))
    product = __import__("moaon.db", fromlist=["query"]).query(
        "SELECT * FROM products WHERE id=? AND store_id=?", (product_id, store["id"]), one=True)
    if not product:
        flash("상품을 찾을 수 없습니다.", "error")
        return redirect(url_for("public.order_form", slug=slug))
    try:
        defs = json.loads(product["options"] or "[]")
    except ValueError:
        defs = []
    selected = []
    for i, d in enumerate(defs):
        choice = request.form.get(f"opt_{i}", "")
        if choice:
            selected.append({"name": d.get("name"), "choice": choice})
    try:
        result = orders.create_order(
            store, customer, items=[{"product_id": product_id, "qty": qty, "options": selected}],
            pickup_date=request.form.get("pickup_date", ""), pickup_slot=request.form.get("pickup_slot", ""),
            note=request.form.get("note", ""),
            points_used=request.form.get("points_used", type=int) or 0,
            coupon_code=request.form.get("coupon_code", ""), payment_method="on_site",
            name=request.form.get("name", ""), phone=request.form.get("phone", ""))
    except (orders.OrderError, points.PointError) as exc:
        flash(getattr(exc, "message", "주문을 처리할 수 없습니다."), "error")
        return redirect(url_for("public.order_form", slug=slug))
    flash("주문을 접수했습니다. 매장 확인 후 준비합니다.", "success")
    return redirect(url_for("public.order_detail", slug=slug, order_no=result["order_no"]))


@bp.get("/s/<slug>/orders")
def order_list(slug):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    if not customer:
        return redirect(url_for("public.points", slug=slug))
    rows = [dict(r) for r in __import__("moaon.db", fromlist=["query"]).query(
        "SELECT * FROM orders WHERE store_id=? AND customer_id=? ORDER BY id DESC LIMIT 30",
        (store["id"], customer["id"]))]
    return render_template("store/orders.html", store=store, orders=rows)


@bp.get("/s/<slug>/orders/<order_no>")
def order_detail(slug, order_no):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    order = orders.order_by_no(store["id"], order_no)
    if not order or not customer or order["customer_id"] != customer["id"]:
        flash("본인 확인 후 주문을 볼 수 있습니다.", "warning")
        return redirect(url_for("public.points", slug=slug))
    return render_template("store/order_detail.html", store=store, order=order,
                           items=orders.order_items(store["id"], order["id"]))


@bp.get("/s/<slug>/reserve")
def reserve_form(slug):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    if not customer:
        flash("본인 확인 후 예약할 수 있습니다.", "warning")
        return redirect(url_for("public.points", slug=slug))
    dates = [(now_kst() + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(14)]
    return render_template("store/reserve.html", store=store, customer=customer, dates=dates)


@bp.post("/s/<slug>/reserve")
def reserve_submit(slug):
    store, resp = _store(slug)
    if not store:
        return resp
    customer = customer_session(store)
    if not customer:
        return redirect(url_for("public.points", slug=slug))
    try:
        orders.create_reservation(
            store, customer, reserved_date=request.form.get("reserved_date", ""),
            reserved_time=request.form.get("reserved_time", ""),
            party_size=request.form.get("party_size", type=int) or 1,
            name=request.form.get("name", ""), phone=request.form.get("phone", ""),
            note=request.form.get("note", ""))
        flash("예약을 접수했습니다. 매장 확인 후 확정됩니다.", "success")
        return redirect(url_for("public.store_home", slug=slug))
    except orders.OrderError as exc:
        flash(exc.message, "error")
        return redirect(url_for("public.reserve_form", slug=slug))
