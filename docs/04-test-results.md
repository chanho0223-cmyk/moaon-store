# 04. 테스트 결과 요약

실행: 2026-12-04 (Asia/Seoul)
명령: `python -m pytest -q`

```
52 passed, 3 skipped in 31.35s
```

- 3 skipped: Playwright Chromium 기반 **실제 브라우저 테스트**. 이 실행 환경에는 Chromium이 요구하는 시스템 라이브러리(`libnss3`, `libatk`, `libdbus` 등)가 없어 브라우저를 띄울 수 없다. 일반 PC/CI에서는 `python -m playwright install chromium` 후 실행된다.
- Android debug APK는 **빌드 성공**(JDK 17 + Android SDK 35 + Gradle 8.9)했고 v2 서명을 검증했다. 갤럭시 실기기 설치·통화 감지 테스트는 미수행.
  - 산출물: `dist/moaon-store-android-debug.apk` (3.4MB)
  - `aapt dump badging`: package `com.moaon.store`, versionName 1.0.0, minSdk 26, targetSdk 35
  - `apksigner verify`: v2 서명 검증 통과

---

## 1. 자동 테스트 내역

| 파일 | 개수 | 검증 내용 |
|---|---:|---|
| `test_auth_signup.py` | 4 | 사업자번호 체크섬, 휴대전화 인증→매장 등록, 잘못된 번호/중복 주소 거부, 승인 대기 차단, 운영자 승인 |
| `test_tenancy.py` | 6 | 같은 번호가 두 매장에 각각 존재, 교차 조회 404, 교차 쓰기 차단, 교차 주문 404, 고객 목록 분리, 기기 토큰 매장 스코프 |
| `test_customers.py` | 7 | 고객 등록·중복, 수정·동의 이력, 포인트 조정/음수 차단, 구매→환불 복원, CSV 중복 제외, 연락처 선택만 등록, 소프트 삭제·감사 |
| `test_sms_compliance.py` | 10 | 수신동의 제외, 야간 광고 차단(안내는 허용), 수신거부 제외·이력, 확인 전 미발송, 휴대전화 요금제=작성창 준비(발송 아님), 중복 제한, 일한도, API 테스트 시뮬레이션·잔액 차감, 잔액 부족 시 자동 전환 없음, API 미연동 차단, 예약은 API 모드만 |
| `test_orders.py` | 6 | 주문 시 재고 차감·쿠폰·포인트, 취소 시 전부 복원, 초과 주문 차단, 중복 취소 차단, 수령 완료→환불 복원, 중복 결제 차단, 예약 상태 |
| `test_platform.py` | 6 | 운영자 페이지, 정지→고객/사장님 차단→해제, 해지 로그인 차단, 요금제 변경·테스트 청구·감사, 요금제 생성/수정, 비운영자 차단 |
| `test_permissions_pages.py` | 6 | 대표 26개 화면 200, 직원 조회만·설정/포인트 403, 매장관리자 설정/포인트 허용, 고객 공개 화면, QR 가입 동의 경로, 잘못된 QR 토큰 |
| `test_promo_api.py` | 5 | AI가 없는 가격을 만들지 않음, 승인 후 문자 연결, 월 한도, 기기 토큰·통화 이벤트·중복 방지·작성창 열림≠발송, 수신거부/제외번호 차단 |
| `test_loyalty.py` | 3 | 포인트 만료, 쿠폰 중복 사용 차단, 생일 쿠폰 자동 발급 |
| `test_browser_ui.py` | 3 (skip) | 사장님 로그인·대시보드, 운영자 대시보드, 고객 매장 화면을 실제 Chromium으로 열고 스크린샷 |

합계: **52 passed / 3 skipped**

---

## 2. 요구사항별 확인

| 요구 | 확인 방법 | 결과 |
|---|---|---|
| 매장 간 데이터 접근 차단 | 교차 고객 조회/쓰기/주문, 목록 분리, 기기 토큰 | ✅ |
| 수신거부·야간·중복·유료 전환 승인 | 단위/통합 테스트 10건 | ✅ |
| 취소·환불·재고·포인트 복원 | 주문·구매 환불 테스트 6건 | ✅ |
| 웹 관리자/사장님/고객 웹 통합 | HTTP 클라이언트 26개 화면 + QR/OTP/주문 | ✅ |
| 브라우저 통합 | Playwright 테스트 작성, 환경상 skip | ⚠️ 미실행 |
| 안드로이드 실기기 | debug APK 빌드·서명 검증 완료, 설치/통화 감지 미수행 | ⚠️ 부분 |

---

## 3. 수동 스모크 체크(개발 중 수행)

- `/`, `/s/jeongdam-hanwoo`, `/s/sodam-banchan`, `/healthz` 200
- 사장님 로그인 후 26개 화면 200, 500 없음
- 운영자 로그인 후 6개 화면 200
- QR 가입 → 고객 생성 → 포인트 OTP → 주문 → 매장 취소 → 재고/포인트 복원
- CSV 업로드 3행: 1등록·1중복제외·1오류
- SMS 미리보기 → 확인 → 요금제 모드 작성창 목록 확인
- API 모드 테스트 발송 → `simulated` 기록·테스트 잔액 차감
- 기기 토큰 발급 → `/api/v1/call-events` → 작성창 URI, 중복 이벤트 1회

---

## 4. 미검증·제한

1. **갤럭시 실기기 통화 감지**: One UI 버전, 듀얼 SIM, 배터리 최적화, Android 14 FGS 타입은 실기기 확인 필요.
2. **Play 정책 심사**: `READ_CALL_LOG`·`SEND_SMS`·`specialUse` FGS 는 공개 배포 전 심사·소명 필요.
3. **실제 문자/결제/AI/사업자 진위확인**: 모두 테스트 모드. 외부 계약 없음.
4. **안드로이드 실기기**
   - APK를 갤럭시에 설치해 통화 감지·듀얼 SIM·배터리 최적화를 확인해야 한다.
5. **브라우저 렌더링**: Chromium 미실행으로 스크린샷·레이아웃 자동 검증 없음. CSS는 반응형으로 작성했으나 실기기 브라우저 확인 권장.
6. **부하/동시성**: SQLite 조건부 재고 차감으로 기본 동시 주문을 막지만, 대규모 트래픽 부하 테스트는 없음.
7. **2차 인증**: 운영자 계정 2FA 미구현.

---

## 5. 재현 방법

```bash
cd moaon-store
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q

# 브라우저 테스트(일반 PC)
python -m playwright install chromium
python -m pytest tests/test_browser_ui.py -q
```
