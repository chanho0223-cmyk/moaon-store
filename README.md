# 모아온 단골매장

소상공인이 **단골 고객을 기억하고 다시 오게 만드는** 월 구독형 SaaS의 실행 가능한 풀스택 데모입니다.
갤럭시 사장님 앱(웹 + Android WebView 소스), 고객용 모바일 웹, 운영자 웹 관리자를 한 서버에서 제공합니다.

> **중요**: 실제 문자 발송, 카드 결제, 사업자 진위확인, AI API, 스토어 공개 배포는 계약/승인 전이므로 모두 **테스트 모드 또는 `연동 준비`** 상태입니다.
> 자세한 구분은 [`docs/03-demo-vs-real.md`](docs/03-demo-vs-real.md)를 보세요.

---

## 1. 5분 실행

```bash
cd moaon-store
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python app.py
```

- 사장님 앱: http://127.0.0.1:5000/app
- 고객 웹: http://127.0.0.1:5000/s/jeongdam-hanwoo · `/s/sodam-banchan`
- 운영자: http://127.0.0.1:5000/admin/login
- 서비스 소개: http://127.0.0.1:5000/

첫 실행 시 데모 DB가 자동 생성됩니다. 초기화는 `instance/moaon.sqlite3*` 삭제 후 재실행.

### 데모 계정

| 구분 | 아이디/전화 | 비밀번호 |
|---|---|---|
| 운영자 | `admin@moaon.kr` | `Moaon!2026` |
| 정담한우 대표 | `010-1111-2222` | `moaon1234` |
| 매장관리자 | `010-3333-4444` | `moaon1234` |
| 직원 | `010-5555-6666` | `moaon1234` |
| 소담 반찬 대표 | `010-7777-8888` | `moaon1234` |
| 고객(정육점) | `010-9000-0001` | 화면에 표시되는 인증번호 |

개발 모드에서는 인증번호가 화면과 `instance/sms_outbox.log`에 표시됩니다. 운영에서는 `MOAON_DEV_OTP=0`으로 반드시 끄세요.

---

## 2. 사양 대응표 (1~14번)

| 번호 | 요구 | 구현 |
|---|---|---|
| 1 | 서비스 구성·멀티테넌트·매장별 분리 | Flask + SQLite, 모든 업무 쿼리 `store_id` 격리, 교차 접근 404 테스트 |
| 2 | 가입·휴대전화 인증·사업자·역할·감사 | OTP, 체크섬 검증, Owner/Manager/Staff 14개 권한, 감사 로그 |
| 3 | 고객·수신동의·분류·QR·엑셀·연락처 | 고객 CRUD, 동의 이력, 5개 세그먼트, QR 발급/재발급, CSV/XLSX, Contact Picker |
| 4 | 문자 발송 방식 | `휴대전화 요금제 이용`(작성창) / `기업용 API`(테스트·연동 준비), 발신번호·SIM·한도 설정 |
| 5 | 홍보 발송 규칙 | 수신동의·수신거부·야간·중복·일한도·발송 전 확인·광고 표기·무료수신거부·자동 유료전환 금지 |
| 6 | 통화 후 안내 | 통화 방향·최소시간·지연·동일번호 간격·일한도·영업시간·제외번호·중복 이벤트 1회 |
| 7 | AI 홍보자료 | 규칙 기반 테스트 모드, 입력 사실만 사용, 사진 원본 유지, 미리보기·수정·승인·사용량 한도 |
| 8 | 포인트·쿠폰 | 적립률·조건·만료·FIFO 로트, 가입/생일/미방문 쿠폰, 1인 1쿠폰, 취소·환불 복원 |
| 9 | 주문·픽업예약 | 상품·옵션·재고·판매기간·품절, 픽업 시간 한도, 상태/결제 분리, 현장결제, 취소·환불 복원 |
| 10 | 요금제·구독 | 관리자 요금제 CRUD(가격·주기·한도), 무료체험·구독·해지, 테스트 청구, CSV 내보내기 |
| 11 | 성과 분석 | 방문·주문·쿠폰·문자·추적 링크 클릭. 전체 매출로 단정하지 않음 |
| 12 | 보안 | RBAC, CSRF, 세션, 로그인 제한, 매장 격리, 업로드 검증, 감사 로그, 카드정보 미저장 |
| 13 | 안드로이드 앱 | [`android-app/`](android-app/) Kotlin WebView + 네이티브 브릿지 + 통화 감지 + 듀얼 SIM, **debug APK 빌드 완료** |
| 14 | 데모·테스트·문서 | 정육점/반찬가게 2매장 시드, pytest 52개, 브라우저 테스트(환경에 따라 skip), `docs/` |

---

## 3. 주요 화면

### 사장님 앱 `/app`
- 홈: 오늘 방문·이번 달 구매·포인트·주문 대기·체험 잔여
- 고객: 검색·세그먼트·태그·상세·포인트·구매·쿠폰·수신동의 이력
- 문자: 모드 안내·대상/제외 확인·예상 비용·작성창/테스트 발송·수신거부 명단·예약
- AI 홍보: 상품 사진·가격·기간·수량 → 짧은/긴 문구·이미지 문구·주문 안내·쿠폰 문구 → 승인
- 주문/예약: 접수·승인·준비·수령, 결제 상태, 취소·환불
- 통화 후 안내: 설정·테스트 이벤트·최근 이벤트
- 쿠폰·성과 분석·상품·직원·기기·감사 로그·매장 설정

### 고객 모바일 웹 `/s/{slug}`
- 매장 정보·영업 상태·상품·QR 가입
- 본인 인증 후 포인트·쿠폰 조회
- 주문(옵션·픽업 시간)·예약·주문 상태
- 홈 화면 추가(PWA manifest)

### 운영자 웹 `/admin`
- 전체 매장·승인 대기·MRR·고객 수
- 매장 상세: 사업자·구독·사용량·계정·조치(승인/정지/해제/해지)
- 요금제 CRUD, 구독·테스트 청구, CSV, 전역 감사 로그

---

## 4. 프로젝트 구조

```
moaon-store/
  app.py                 실행 진입점
  config.py              환경설정
  moaon/
    __init__.py          앱 팩토리·보안 헤더·오류 화면
    schema.sql           전체 DB 스키마
    db.py / utils.py     SQLite·전화번호·시간·표시
    auth.py              세션·RBAC·CSRF·로그인 제한
    services.py          고객·가져오기·통계
    points.py            포인트 로트·만료
    coupons.py           쿠폰 발급·사용·복원
    orders.py            주문·재고·결제·예약
    comms.py             문자 규칙·통화 후 안내
    promo.py             AI(규칙 기반) 홍보자료
    subscription.py      요금제·구독·청구
    analytics.py         성과·추적 링크
    sms.py / otp.py / qr.py / importer.py / seed.py
    routes/              public, auth, app(5개), admin, api
  templates/             45+ 화면 (사장님/고객/관리자/랜딩)
  static/                CSS·JS·PWA 아이콘·업로드
  android-app/           Kotlin Android Studio 프로젝트
  tests/                 pytest 52개 + 브라우저 테스트
  docs/
    01-android-policy-feasibility.md
    02-install-deploy.md
    03-demo-vs-real.md
    04-test-results.md
  instance/              DB·키·문자 로그(운영 백업 대상)
```

---

## 5. 테스트

```bash
python -m pytest -q
```

- 테넌트 격리: 교차 매장 조회·쓰기·주문 404
- 문자: 동의·수신거부·야간·중복·한도·API 테스트·잔액 부족·자동 전환 금지
- 주문: 재고 차감·동시 주문 방지·취소/환불 시 재고·쿠폰·포인트 복원·중복 결제 방지
- 권한: 직원/매장관리자/대표/운영자
- 화면: 주요 페이지 200, 고객 QR 가입·OTP·주문
- API: 기기 토큰, 통화 이벤트, 중복 방지, 작성창 열기 ≠ 발송
- 결과: [`docs/04-test-results.md`](docs/04-test-results.md)

브라우저 테스트는 Playwright Chromium이 필요합니다. 이 실행 환경에는 시스템 라이브러리가 없어 skip되며, 일반 PC에서는 `python -m playwright install chromium` 후 실행됩니다.

---

## 6. 안드로이드 앱

[`android-app/`](android-app/)는 Android Studio에서 바로 열 수 있는 Kotlin 프로젝트이며, 빌드된 디버그 APK도 함께 있습니다.

- **APK**: [`dist/moaon-store-android-debug.apk`](dist/moaon-store-android-debug.apk) (3.4MB, debug 서명)
- 첫 실행 시 **서버 주소**와 **기기 토큰**을 입력합니다. (에뮬레이터는 `http://10.0.2.2:5000`)
- 실기기에서는 서버를 HTTPS로 배포하거나 같은 Wi‑Fi의 PC 주소를 입력하세요.

- 큰 글씨 WebView + 하단 큰 버튼(설정·새로고침·통화 감지)
- 서버 주소·기기 토큰·SIM 선택·직접 문자(정책 위험) 설정
- `CallMonitorService`: 통화 상태 감지 → 서버 `/api/v1/call-events`
- `CallLogReader`: 통화 종료 후 번호·방향·시간(권한 허용 시)
- `SmsSender`: `ACTION_SENDTO` 작성창 / `SmsManager` 직접 발송 분기
- `SubscriptionManager`: 듀얼 SIM 목록
- 통화 후 안내 알림 → 문자 앱 작성창
- 재부팅 복구, 배터리 최적화 설정 바로가기

빌드 방법과 실기기 체크리스트: [`android-app/README.md`](android-app/README.md), [`docs/01-android-policy-feasibility.md`](docs/01-android-policy-feasibility.md).

---

## 7. 운영 전 반드시

1. 데모 계정 비밀번호 변경·데모 데이터 삭제
2. `MOAON_DEV_OTP=0`, `MOAON_AUTO_SEED=0`, `MOAON_ENV=production`, `MOAON_COOKIE_SECURE=1`
3. HTTPS·도메인·`MOAON_BASE_URL` 설정
4. 문자 API·발신번호 등록, 사업자 진위확인 API, PG 계약(필요 시)
5. 개인정보 처리방침·수신동의 문구 매장별 확인
6. DB·업로드 백업, 감사 로그 보존 정책
7. 안드로이드 실기기 체크리스트 수행 후 배포

문의: 모아온 (데모 프로젝트)
