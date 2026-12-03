# 05. 기기 연동 API

안드로이드 앱이 서버와 통신하는 최소 API입니다. 웹 화면은 세션 쿠키 + CSRF를 사용하고,
기기 API는 **Bearer 기기 토큰**을 사용합니다.

- Base: `https://<서버>/api/v1`
- 인증: `Authorization: Bearer <device_token>`
- 기기 토큰은 사장님 앱 **전체 → 기기 연결**에서 1회 발급되며 서버에는 SHA-256 해시만 저장됩니다.
- 토큰은 매장에 귀속됩니다. 다른 매장 데이터는 조회·전송할 수 없습니다.

## 1. 상태 확인

```http
GET /api/v1/ping
```
```json
{"ok": true, "time": "2026-12-04T10:00:00+09:00", "service": "moaon-device-api"}
```

## 2. 내 기기·매장

```http
GET /api/v1/me
Authorization: Bearer <token>
```
```json
{
  "ok": true,
  "device": {"id": 1, "name": "사장님 휴대전화"},
  "store": {"id": 1, "name": "정담한우 정육점", "slug": "jeongdam-hanwoo",
            "status": "active", "sms_mode": "phone_plan", "call_after_enabled": 1}
}
```

## 3. 통화 이벤트

```http
POST /api/v1/call-events
Authorization: Bearer <token>
Content-Type: application/json

{
  "phone": "010-9000-0001",
  "direction": "outgoing",
  "duration": 42,
  "occurred_at": "2026-12-04 10:00:00",
  "source": "android",
  "dedupe_suffix": "1733274000123"
}
```

`direction`: `incoming` / `outgoing` / `missed`
`duration`: 초
`dedupe_suffix`: 같은 통화를 식별하는 값(기기 시각 등). 서버는 `store_id + phone + direction + occurred_at + suffix`로 중복을 1회만 처리합니다.

응답(휴대전화 요금제 모드):
```json
{
  "ok": true,
  "status": "prepared",
  "event_id": 12,
  "body": "정담한우 정육점입니다. 통화 감사합니다...",
  "composer_uri": "sms:01090000001?body=...",
  "delay_seconds": 30,
  "customer": "김철수",
  "notice": "문자 작성창을 열어 주세요. 발송 여부는 앱에서 확인해야 합니다."
}
```

응답(API 테스트 모드):
```json
{"ok": true, "status": "sent", "test_mode": true, "event_id": 13}
```

제외·차단:
```json
{"ok": true, "status": "skipped", "reason": "closed", "event_id": 14}
```
`reason`: `disabled`, `direction`, `too_short`, `optout`, `excluded_phone`, `closed`,
`same_number_interval`, `daily_limit`, `api_not_ready`, `provider_unconfigured`

> `status: "prepared"`는 **문자 작성창을 열 준비**일 뿐 발송 성공이 아닙니다.

## 4. 작성창 열림 보고(선택)

```http
POST /api/v1/messages/<message_id>/composer-opened
Authorization: Bearer <token>
```
```json
{"ok": true, "status": "composer_opened",
 "note": "발송 성공이 아닙니다. 실제 발송은 문자 앱에서 확인해야 합니다."}
```

## 5. 요약

```http
GET /api/v1/summary
Authorization: Bearer <token>
```
```json
{"ok": true, "customers": {"total": 10}, "today": {"n": 2, "amount": 63000},
 "orders_open": 2, "sms_mode": "phone_plan"}
```

## 6. 오류

| HTTP | 의미 |
|---|---|
| 401 | 토큰 없음·해제·매장 비활성 |
| 400 | JSON/방향 오류 |
| 404 | 해당 매장의 메시지 없음 |
| 413 | 업로드 용량 초과(웹) |

## 7. 웹 엔드포인트 요약

| 경로 | 설명 |
|---|---|
| `/app/*` | 사장님 앱(세션) |
| `/admin/*` | 운영자(세션) |
| `/s/<slug>/*` | 고객 웹(세션/OTP) |
| `/t/<code>` | 추적 링크 → 클릭 집계 후 이동 |
| `/healthz` | 헬스체크 |
| `/s/<slug>/qr.png` | 매장 QR PNG |
| `/s/<slug>/manifest.webmanifest` | 고객 PWA |

모든 웹 POST는 CSRF 토큰이 필요합니다(`_csrf` 필드). 기기 API만 예외입니다.
