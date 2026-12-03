"""고객용 모바일 웹 공통."""
from flask import Blueprint, abort, g, redirect, render_template, session, url_for

from ..db import query
from ..utils import now_kst, parse_hours, store_open_state

bp = Blueprint("public", __name__)


def store_or_404(slug: str):
    store = query("SELECT * FROM stores WHERE slug=?", (slug,), one=True)
    if not store:
        abort(404)
    return store


def ensure_active(store):
    if store["status"] != "active":
        return False
    return True


def unavailable(store):
    return render_template("store_unavailable.html", store=store), 200 if store["status"] != "terminated" else 410


def products_of(store_id: int):
    return [dict(r) for r in query(
        """SELECT * FROM products WHERE store_id=? AND is_active=1
           ORDER BY sold_out, sort_order, id""", (store_id,))]


def store_view(store):
    hours = parse_hours(store["business_hours"])
    return {
        "store": store,
        "hours": hours,
        "open_state": store_open_state(hours),
        "products": products_of(store["id"]),
    }


def customer_session(store):
    key = f"cust_{store['id']}"
    data = session.get(key)
    if not data:
        return None
    try:
        if now_kst().timestamp() - float(data.get("ts", 0)) > 30 * 60:
            session.pop(key, None)
            return None
    except (TypeError, ValueError):
        return None
    customer = query("SELECT * FROM customers WHERE store_id=? AND phone=? AND deleted_at IS NULL",
                     (store["id"], data.get("phone")), one=True)
    return dict(customer) if customer else None


def set_customer_session(store, phone: str):
    session[f"cust_{store['id']}"] = {"phone": phone, "ts": now_kst().timestamp()}


def require_customer(store):
    customer = customer_session(store)
    if not customer:
        return None
    return customer
