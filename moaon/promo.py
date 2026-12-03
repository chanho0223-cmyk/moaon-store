"""AI 홍보자료 생성 — 외부 AI 계약 없이 동작하는 '규칙 기반 테스트 모드'.

원칙: 입력하지 않은 사실(가격·기간·수량·할인)을 만들어 넣지 않는다.
사진과 로고는 변형하지 않고 그대로 미리보기만 한다. 생성 후 사장님 승인 전에는 발송하지 않는다.
"""
import json
import secrets
from datetime import datetime

from flask import current_app

from . import audit
from .db import execute, query
from .sms import sms_byte_length
from .utils import now_kst

TONES = {"friendly": "친근하게", "polite": "정중하게", "urgent": "긴급하게"}


class PromoError(Exception):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.message = message
        self.field = field


def used_this_month(store_id: int) -> int:
    return query(
        """SELECT COUNT(*) AS n FROM ai_usage WHERE store_id=?
           AND strftime('%Y-%m', created_at, '+9 hours')=strftime('%Y-%m','now','+9 hours')""",
        (store_id,), one=True)["n"]


def limit_for(store) -> int:
    plan = query("SELECT ai_limit FROM plans WHERE code=?", (store["plan_code"],), one=True)
    plan_limit = plan["ai_limit"] if plan else 30
    return max(0, min(int(store["ai_monthly_limit"] or 0), int(plan_limit or 0)))


def _fmt_price(value) -> str:
    try:
        return f"{int(value):,}원"
    except (TypeError, ValueError):
        return ""


def generate(store, user, inputs: dict, image_path: str | None = None) -> int:
    used, limit = used_this_month(store["id"]), limit_for(store)
    if limit and used >= limit:
        raise PromoError(f"이번 달 AI 홍보자료 생성 한도({limit}회)를 모두 사용했습니다. 요금제를 확인해 주세요.")
    product = (inputs.get("product_name") or "").strip()[:60]
    if not product:
        raise PromoError("상품명을 입력해 주세요.", "product_name")
    price = _fmt_price(inputs.get("price"))
    period = (inputs.get("event_period") or "").strip()[:60]
    quantity = (inputs.get("quantity") or "").strip()[:30]
    extra = (inputs.get("extra") or "").strip()[:200]
    tone = inputs.get("tone") if inputs.get("tone") in TONES else "friendly"
    missing = [label for key, label in (("price", "가격"), ("event_period", "행사 기간"),
                                        ("quantity", "수량")) if not inputs.get(key)]
    order_url = ""
    from .services import store_join_url
    if store["order_enabled"]:
        order_url = store_join_url(store)

    facts = [product]
    if price:
        facts.append(price)
    if period:
        facts.append(period)
    if quantity:
        facts.append(quantity)

    lead = {"friendly": "이번 주 준비했어요.", "polite": "고객님께 안내드립니다.",
            "urgent": "수량이 한정되어 있습니다."}[tone]
    short = f"{lead} {store['name']} {product}"
    if price:
        short += f" {price}"
    if period:
        short += f", {period}"
    if quantity:
        short += f" ({quantity})"
    if order_url:
        short += f" 주문 {order_url}"
    elif store["phone"]:
        short += f" 문의 {store['phone']}"
    if sms_byte_length(short) > 90:
        short = f"{store['name']} {product}"
        if price:
            short += f" {price}"
        if sms_byte_length(short) > 90:
            short = f"{product} 안내 - {store['name']}"

    long_lines = [f"{store['name']}에서 안내드립니다.", "", f"■ 상품: {product}"]
    if price:
        long_lines.append(f"■ 금액: {price}")
    if period:
        long_lines.append(f"■ 기간: {period}")
    if quantity:
        long_lines.append(f"■ 수량: {quantity}")
    if extra:
        long_lines.append(f"■ 안내: {extra}")
    long_lines.append("")
    if order_url:
        long_lines.append(f"주문·예약: {order_url}")
    if store["address"]:
        long_lines.append(f"주소: {store['address']}")
    if store["phone"]:
        long_lines.append(f"문의: {store['phone']}")
    long_text = "\n".join(long_lines)

    outputs = {
        "short_sms": short,
        "short_bytes": sms_byte_length(short),
        "long_text": long_text,
        "image_title": " ".join(x for x in (product, price) if x),
        "image_description": " ".join(x for x in (product, price, period, quantity) if x),
        "order_guide": (f"주문·예약 링크: {order_url}" if order_url else
                        "주문·예약 기능을 사용하지 않는 매장입니다. 전화로 문의해 주세요."),
        "coupon_text": (f"{store['name']} 재방문 쿠폰\n다음 방문 시 사용할 수 있는 쿠폰입니다. "
                        "할인 금액과 사용 조건은 매장에서 확인해 주세요."),
        "tone": tone,
        "missing_fields": missing,
        "notice": ("입력하지 않은 정보(" + ", ".join(missing) + ")는 문구에 넣지 않았습니다. "
                   "사진·로고는 변형하지 않았습니다. 발송 전에 꼭 확인해 주세요."
                   if missing else "입력한 정보만 사용해 문구를 만들었습니다. 사진·로고는 변형하지 않았습니다."),
    }
    draft_id = execute(
        """INSERT INTO promo_drafts (store_id, title, inputs, outputs, image_path, status, created_by)
           VALUES (?,?,?,?,?,?,?)""",
        (store["id"], product + " 홍보", json.dumps(inputs, ensure_ascii=False),
         json.dumps(outputs, ensure_ascii=False), image_path, "draft", user["id"]))
    execute("INSERT INTO ai_usage (store_id, user_id, kind) VALUES (?,?,?)",
            (store["id"], user["id"], "promo"))
    audit.log("promo.generate", store_id=store["id"], target_type="promo_draft", target_id=draft_id,
              detail={"product": product, "tone": tone, "image": bool(image_path)})
    return draft_id


def get_draft(store_id: int, draft_id: int):
    row = query("SELECT * FROM promo_drafts WHERE store_id=? AND id=?", (store_id, draft_id), one=True)
    if not row:
        return None
    d = dict(row)
    try:
        d["inputs_dict"] = json.loads(d["inputs"] or "{}")
        d["outputs_dict"] = json.loads(d["outputs"] or "{}")
    except ValueError:
        d["inputs_dict"], d["outputs_dict"] = {}, {}
    return d


def list_drafts(store_id: int, limit=50):
    rows = []
    for r in query("SELECT * FROM promo_drafts WHERE store_id=? ORDER BY id DESC LIMIT ?",
                   (store_id, limit)):
        d = dict(r)
        try:
            d["outputs_dict"] = json.loads(d["outputs"] or "{}")
        except ValueError:
            d["outputs_dict"] = {}
        rows.append(d)
    return rows


def approve(store, draft, user) -> None:
    execute("UPDATE promo_drafts SET status='approved', approved_by=?, approved_at=datetime('now') "
            "WHERE id=? AND store_id=?", (user["id"], draft["id"], store["id"]))
    audit.log("promo.approve", store_id=store["id"], target_type="promo_draft", target_id=draft["id"],
              detail={"title": draft["title"]})


def mark_sent(store, draft_id, campaign_id=None) -> None:
    execute("UPDATE promo_drafts SET status='sent' WHERE id=? AND store_id=?", (draft_id, store["id"]))
    audit.log("promo.sent", store_id=store["id"], target_type="promo_draft", target_id=draft_id,
              detail={"campaign_id": campaign_id})


def discard(store, draft) -> None:
    execute("UPDATE promo_drafts SET status='discarded' WHERE id=? AND store_id=?", (draft["id"], store["id"]))
    audit.log("promo.discard", store_id=store["id"], target_type="promo_draft", target_id=draft["id"])


def save_image(store, file_storage) -> str:
    """상품 사진을 원본 그대로 저장한다(변형 금지)."""
    from pathlib import Path
    if not file_storage or not file_storage.filename:
        return ""
    ext = Path(file_storage.filename).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        raise PromoError("사진은 JPG·PNG·WEBP만 올릴 수 있습니다.", "image")
    data = file_storage.read()
    if len(data) > 5 * 1024 * 1024:
        raise PromoError("사진은 5MB 이하만 올릴 수 있습니다.", "image")
    name = f"promo_{store['id']}_{secrets.token_hex(6)}{ext}"
    upload_dir = Path(current_app.static_folder) / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / name).write_bytes(data)
    return f"uploads/{name}"
