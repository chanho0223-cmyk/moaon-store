"""문자 발송(휴대전화 요금제/API 테스트)·수신거부·예약, AI 홍보자료."""
import json
from datetime import datetime

from flask import flash, g, redirect, render_template, request, url_for

from .. import comms, promo, services
from ..auth import permission_required
from ..db import query
from ..segments import SEGMENTS
from ..sms import sms_byte_length
from ..utils import KST, format_phone, now_kst, parse_db_dt, utc_iso
from .app_base import bp, products


@bp.route("/app/sms", methods=["GET"])
@permission_required("sms.send")
def sms():
    seg = request.args.get("segment", "consent")
    counts = services.segment_counts(g.store["id"])
    schedules = [dict(r) for r in query(
        "SELECT * FROM sms_schedules WHERE store_id=? ORDER BY id DESC LIMIT 20", (g.store["id"],))]
    optouts = [dict(r) for r in query(
        "SELECT * FROM sms_optouts WHERE store_id=? ORDER BY id DESC LIMIT 30", (g.store["id"],))]
    recent = [dict(r) for r in query(
        """SELECT * FROM sms_campaigns WHERE store_id=? ORDER BY id DESC LIMIT 10""", (g.store["id"],))]
    draft = None
    if request.args.get("draft"):
        draft = promo.get_draft(g.store["id"], request.args.get("draft", type=int))
    draft_body = ""
    if draft:
        draft_body = (draft["outputs_dict"].get("short_sms") or "")
    return render_template("app/sms.html", counts=counts, segments=SEGMENTS, segment=seg,
                           schedules=schedules, optouts=optouts, recent=recent,
                           today_used=comms.today_sent_count(g.store["id"]),
                           draft=draft, draft_body=draft_body,
                           test_prices=comms.PRICE)


@bp.post("/app/sms/preview")
@permission_required("sms.send")
def sms_preview():
    body = request.form.get("body", "")
    kind = request.form.get("kind", "promo")
    segment = request.form.get("segment", "consent")
    draft_id = request.form.get("draft_id", type=int)
    try:
        pv = comms.preview(g.store, body=body, kind=kind, segment=segment)
    except comms.SmsError as exc:
        flash(exc.message, "error")
        return redirect(url_for("app_store.sms", segment=segment, draft=draft_id or None))
    return render_template("app/sms_preview.html", pv=pv, body=body, kind=kind, segment=segment,
                           draft_id=draft_id)


@bp.post("/app/sms/send")
@permission_required("sms.send")
def sms_send():
    body = request.form.get("body", "")
    kind = request.form.get("kind", "promo")
    segment = request.form.get("segment", "consent")
    draft_id = request.form.get("draft_id", type=int)
    if request.form.get("confirm") != "1":
        flash("발송 전 확인에 체크해 주세요.", "error")
        return redirect(url_for("app_store.sms"))
    try:
        result = comms.send(g.store, g.user, body=body, kind=kind, segment=segment, confirmed=True,
                            title="AI 홍보자료" if draft_id else "매장 문자")
    except comms.SmsError as exc:
        flash(exc.message, "error")
        return redirect(url_for("app_store.sms"))
    if draft_id:
        promo.mark_sent(g.store, draft_id, result.get("campaign_id"))
    return render_template("app/sms_result.html", result=result, kind=kind)


@bp.get("/app/sms/history")
@permission_required("sms.send")
def sms_history():
    campaigns = [dict(r) for r in query(
        """SELECT * FROM sms_campaigns WHERE store_id=? ORDER BY id DESC LIMIT 100""", (g.store["id"],))]
    messages = [dict(r) for r in query(
        """SELECT m.*, c.name AS customer_name FROM sms_messages m
           LEFT JOIN customers c ON c.id=m.customer_id
           WHERE m.store_id=? ORDER BY m.id DESC LIMIT 300""", (g.store["id"],))]
    return render_template("app/sms_history.html", campaigns=campaigns, messages=messages)


@bp.post("/app/sms/pause")
@permission_required("sms.send")
def sms_pause():
    new_value = 0 if g.store["sms_paused"] else 1
    from ..db import execute
    execute("UPDATE stores SET sms_paused=? WHERE id=?", (new_value, g.store["id"]))
    flash("문자 발송을 일시중지했습니다." if new_value else "문자 발송 중지를 해제했습니다.",
          "success" if not new_value else "warning")
    return redirect(url_for("app_store.sms"))


@bp.post("/app/sms/optout")
@permission_required("sms.send")
def sms_optout():
    phone = request.form.get("phone", "")
    action = request.form.get("action", "add")
    try:
        if action == "remove":
            comms.remove_optout(g.store, phone)
            flash("수신거부를 해제했습니다. (본인 동의 확인 필요)", "success")
        else:
            comms.add_optout(g.store, phone, request.form.get("reason", "고객 요청"))
            flash("수신거부 명단에 추가했습니다. 광고성 문자에서 자동 제외됩니다.", "success")
    except comms.SmsError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.sms"))


@bp.post("/app/sms/schedule")
@permission_required("sms.send")
def sms_schedule():
    try:
        scheduled = request.form.get("scheduled_at", "").replace("T", " ")
        comms.create_schedule(g.store, g.user, body=request.form.get("body", ""),
                              kind=request.form.get("kind", "promo"),
                              segment=request.form.get("segment", "consent"),
                              scheduled_at=scheduled)
        flash("예약 발송을 등록했습니다. (문자 API 모드·테스트 모드)", "success")
    except comms.SmsError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.sms"))


@bp.post("/app/sms/schedule/<int:schedule_id>/retry")
@permission_required("sms.send")
def sms_schedule_retry(schedule_id):
    try:
        comms.retry_schedule(g.store, schedule_id, g.user)
        flash("예약을 1분 뒤 재시도로 등록했습니다.", "success")
    except comms.SmsError as exc:
        flash(exc.message, "error")
    return redirect(url_for("app_store.sms"))


@bp.post("/app/sms/schedule/<int:schedule_id>/cancel")
@permission_required("sms.send")
def sms_schedule_cancel(schedule_id):
    comms.cancel_schedule(g.store, schedule_id, g.user)
    flash("예약을 취소했습니다.", "success")
    return redirect(url_for("app_store.sms"))


# ───────────────────────── AI 홍보자료 ─────────────────────────
@bp.route("/app/promo", methods=["GET", "POST"])
@permission_required("promo.use")
def promo_page():
    if request.method == "POST":
        image_path = ""
        try:
            image_path = promo.save_image(g.store, request.files.get("image"))
            inputs = {k: request.form.get(k, "").strip() for k in
                      ("product_name", "price", "event_period", "quantity", "extra", "tone")}
            draft_id = promo.generate(g.store, g.user, inputs, image_path=image_path or None)
            flash("홍보자료 초안을 만들었습니다. 내용을 확인하고 승인해 주세요.", "success")
            return redirect(url_for("app_store.promo_detail", draft_id=draft_id))
        except promo.PromoError as exc:
            flash(exc.message, "error")
    used, limit = promo.used_this_month(g.store["id"]), promo.limit_for(g.store)
    return render_template("app/promo.html", drafts=promo.list_drafts(g.store["id"]),
                           products=products(True), used=used, limit=limit)


@bp.get("/app/promo/<int:draft_id>")
@permission_required("promo.use")
def promo_detail(draft_id):
    draft = promo.get_draft(g.store["id"], draft_id)
    if not draft:
        from flask import abort
        abort(404)
    return render_template("app/promo_detail.html", draft=draft)


@bp.post("/app/promo/<int:draft_id>/update")
@permission_required("promo.use")
def promo_update(draft_id):
    draft = promo.get_draft(g.store["id"], draft_id)
    if not draft:
        from flask import abort
        abort(404)
    if draft["status"] not in ("draft", "approved"):
        flash("발송·폐기된 자료는 수정할 수 없습니다.", "error")
        return redirect(url_for("app_store.promo_detail", draft_id=draft_id))
    outputs = draft["outputs_dict"]
    for key in ("short_sms", "long_text", "image_title", "image_description", "order_guide", "coupon_text"):
        if key in request.form:
            outputs[key] = request.form.get(key, "").strip()[:3000]
    outputs["short_bytes"] = sms_byte_length(outputs.get("short_sms", ""))
    from ..db import execute
    execute("UPDATE promo_drafts SET outputs=? WHERE id=? AND store_id=?",
            (json.dumps(outputs, ensure_ascii=False), draft_id, g.store["id"]))
    from .. import audit
    audit.log("promo.update", target_type="promo_draft", target_id=draft_id,
              detail={"fields": [k for k in ("short_sms", "long_text", "coupon_text") if k in request.form]})
    flash("홍보 문구를 수정했습니다.", "success")
    return redirect(url_for("app_store.promo_detail", draft_id=draft_id))


@bp.post("/app/promo/<int:draft_id>/approve")
@permission_required("promo.use")
def promo_approve(draft_id):
    draft = promo.get_draft(g.store["id"], draft_id)
    if not draft:
        from flask import abort
        abort(404)
    promo.approve(g.store, draft, g.user)
    flash("승인했습니다. 문자 발송 화면에서 보낼 수 있습니다.", "success")
    return redirect(url_for("app_store.promo_detail", draft_id=draft_id))


@bp.post("/app/promo/<int:draft_id>/discard")
@permission_required("promo.use")
def promo_discard(draft_id):
    draft = promo.get_draft(g.store["id"], draft_id)
    if not draft:
        from flask import abort
        abort(404)
    promo.discard(g.store, draft)
    flash("초안을 폐기했습니다.", "success")
    return redirect(url_for("app_store.promo_page"))
