"""감사 로그 — 주요 작업의 담당자·시간·변경 내용을 남긴다."""
import json

from flask import g, has_request_context, request

from .db import execute

ACTION_LABELS = {
    "platform.login": "운영자 로그인",
    "store.approve": "매장 승인",
    "store.suspend": "매장 정지",
    "store.reactivate": "매장 정지 해제",
    "store.terminate": "매장 해지",
    "store.plan_change": "요금제 변경",
    "store.subscription": "구독 상태 변경",
    "store.settings_update": "매장 설정 변경",
    "store.slug_change": "전용 주소 변경",
    "store.qr_rotate": "QR 가입 주소 재발급",
    "auth.login": "로그인",
    "auth.login_failed": "로그인 실패",
    "auth.logout": "로그아웃",
    "auth.signup": "매장 가입 신청",
    "auth.password_change": "비밀번호 변경",
    "customer.create": "고객 등록",
    "customer.update": "고객 정보 수정",
    "customer.delete": "고객 삭제",
    "customer.consent": "수신동의 변경",
    "customer.import": "고객 일괄 등록",
    "customer.qr_join": "QR 가입",
    "purchase.create": "구매(방문) 기록",
    "purchase.refund": "구매 환불",
    "points.adjust": "포인트 수정",
    "sms.send": "문자 발송",
    "sms.schedule": "문자 예약",
    "sms.schedule_cancel": "문자 예약 취소",
    "sms.optout": "수신거부 등록",
    "sms.optin": "수신거부 해제",
    "call.settings": "통화 후 안내 설정",
    "call.event": "통화 이벤트",
    "call.after": "통화 후 안내 발송",
    "promo.generate": "AI 홍보자료 생성",
    "promo.approve": "AI 홍보자료 승인",
    "promo.sent": "AI 홍보자료 발송",
    "promo.discard": "AI 홍보자료 폐기",
    "coupon.create": "쿠폰 만들기",
    "coupon.update": "쿠폰 수정",
    "coupon.issue": "쿠폰 발급",
    "coupon.use": "쿠폰 사용",
    "coupon.restore": "쿠폰 복원",
    "coupon.cancel": "쿠폰 취소",
    "order.create": "주문 접수",
    "order.status": "주문 상태 변경",
    "order.payment": "결제 상태 변경",
    "order.cancel": "주문 취소",
    "order.refund": "주문 환불",
    "reservation.create": "예약 접수",
    "reservation.status": "예약 상태 변경",
    "link.create": "추적 링크 생성",
    "points.expire": "포인트 만료 처리",
    "plan.create": "요금제 추가",
    "plan.update": "요금제 변경",
    "subscription.invoice": "구독 청구(테스트)",
    "product.create": "상품 등록",
    "product.update": "상품 수정",
    "device.create": "기기 연결",
    "device.revoke": "기기 연결 해제",
    "staff.create": "직원 추가",
    "staff.update": "직원 정보·권한 수정",
    "staff.disable": "직원 사용 중지",
    "staff.enable": "직원 사용 재개",
    "staff.password_reset": "직원 비밀번호 초기화",
}


def _client_ip() -> str:
    if not has_request_context():
        return ""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or ""


def log(action: str, *, store_id=None, actor_type=None, actor_id=None, actor_name=None,
        target_type=None, target_id=None, detail=None, ip=None, conn=None) -> None:
    user = g.get("user") if has_request_context() else None
    admin = g.get("admin") if has_request_context() else None
    store = g.get("store") if has_request_context() else None

    if actor_type is None:
        if admin:
            actor_type, actor_id, actor_name = "platform", admin["id"], admin["name"]
        elif user:
            actor_type, actor_id, actor_name = "store", user["id"], user["name"]
        else:
            actor_type, actor_name = "system", "시스템"
    if store_id is None and store:
        store_id = store["id"]
    payload = json.dumps(detail or {}, ensure_ascii=False, default=str)
    params = (store_id, actor_type, actor_id, actor_name, action, target_type, target_id, payload,
              ip if ip is not None else _client_ip())
    if conn is not None:
        conn.execute(
            """INSERT INTO audit_logs
               (store_id, actor_type, actor_id, actor_name, action, target_type, target_id, detail, ip)
               VALUES (?,?,?,?,?,?,?,?,?)""", params)
    else:
        execute(
            """INSERT INTO audit_logs
               (store_id, actor_type, actor_id, actor_name, action, target_type, target_id, detail, ip)
               VALUES (?,?,?,?,?,?,?,?,?)""", params)


def label(action: str) -> str:
    return ACTION_LABELS.get(action, action)
