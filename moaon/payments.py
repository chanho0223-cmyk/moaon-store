"""PG(결제대행) 연동 준비용 어댑터.

원칙:
- 카드번호·CVC·유효기간을 이 서버에 저장하지 않는다. PG 결제창/토큰만 사용한다.
- 계약 전에는 TestPaymentProvider 만 동작하며 실제 결제가 일어나지 않는다.
- 주문의 payment_status 는 주문 상태와 분리되어 있다.
"""
from dataclasses import dataclass


class PaymentError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class PaymentResult:
    ok: bool
    provider: str
    payment_id: str | None = None
    status: str = "unpaid"
    message: str = ""
    test_mode: bool = True


class PaymentProvider:
    name = "base"

    def create_payment(self, order) -> PaymentResult:
        raise NotImplementedError

    def refund(self, payment_id: str, amount: int) -> PaymentResult:
        raise NotImplementedError


class TestPaymentProvider(PaymentProvider):
    name = "test"

    def create_payment(self, order) -> PaymentResult:
        return PaymentResult(True, self.name, f"test-{order['id']}", "paid",
                             "테스트 결제입니다. 실제 승인 없음", True)

    def refund(self, payment_id: str, amount: int) -> PaymentResult:
        return PaymentResult(True, self.name, payment_id, "refunded",
                             "테스트 환불입니다. 실제 승인 취소 없음", True)


class TossPaymentProvider(PaymentProvider):
    """토스페이먼츠 연동 자리. 계약·키 발급 후 구현한다.

    - 결제창은 클라이언트 SDK로 띄우고, 서버는 결제키 승인 API만 호출한다.
    - 카드 정보는 서버로 오지 않는다.
    """
    name = "toss"

    def create_payment(self, order) -> PaymentResult:
        raise PaymentError("토스페이먼츠 계약·키 설정이 필요합니다.", "not_configured")

    def refund(self, payment_id: str, amount: int) -> PaymentResult:
        raise PaymentError("토스페이먼츠 계약·키 설정이 필요합니다.", "not_configured")


def get_provider(name: str = "test") -> PaymentProvider:
    if name == "toss":
        return TossPaymentProvider()
    return TestPaymentProvider()
