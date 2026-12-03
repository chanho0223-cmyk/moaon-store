# 01. 안드로이드 기술·정책 검증 문서

> 대상: 갤럭시(삼성 Android) 사장님 앱 — 통화 종료 감지, 상대 번호 확인, 문자 발송.
> 이 문서는 **설계 판단용**이며, 실제 스토어 공개 전에는 Google Play 최신 정책과 삼성 펌웨어 동작을 다시 확인해야 합니다.
> 각 항목의 `검증` 표시: `문서` = 공식 문서·정책으로 확인, `실기기` = 갤럭시 실기기 테스트 필요, `미검증` = 이 저장소에서 확인 불가.

## 0. 결론 요약

| 기능 | 가능 여부 | 권장 구현 | 핵심 제약 | 검증 |
|---|---|---|---|---|
| 통화 종료 감지 | 가능(권한 허용 시) | Foreground Service + `TelephonyCallback`/`PhoneStateListener` | `READ_PHONE_STATE`, Android 14 FGS 타입, 배터리 최적화 | 문서 + 실기기 |
| 상대 번호 확인(수신) | 제한적 | `CallScreeningService`(기본 통화 차단 앱 역할) 또는 통화 중 `EXTRA_INCOMING_NUMBER` | `READ_CALL_LOG`는 Play 정책상 제한, 수신만 가능 | 문서 + 실기기 |
| 상대 번호 확인(발신) | 제한적 | `READ_CALL_LOG` 조회(기본 전화 앱/허용 예외만) | 발신 번호는 통화 상태 API로 직접 제공되지 않음 | 문서 + 실기기 |
| 문자 자동 발송(서버) | 가능 | 기업용 문자 API | 발신번호 사전등록, 요금, 광고 규제 | 문서 |
| 문자 앱 작성창 열기 | 가능 | `ACTION_SENDTO` + `smsto:` | 사용자가 문자 앱에서 직접 전송, 발송 성공 확인 불가 | 문서 + 실기기 |
| 듀얼 SIM 회선 선택 | 부분 가능 | `SubscriptionManager` 목록 + 작성창 extras / `SmsManager`(직접 발송) | 작성창 회선 선택은 제조사·OS 동작 차이 | 실기기 |
| 접근성 서비스로 화면 자동 조작 | 금지 | 사용하지 않음 | Play 정책 위반·오용 | 문서 |

**이 앱은 통화 내용을 녹음·전사·저장하지 않습니다.** 서버로 보내는 것은 통화 방향·길이·상대 번호·시각뿐입니다.

---

## 1. 통화 종료 감지

### 1.1 사용 API
- `TelephonyManager` 의 통화 상태: `CALL_STATE_IDLE`, `CALL_STATE_RINGING`, `CALL_STATE_OFFHOOK`.
- Android 12(API 31) 이상: `TelephonyCallback.CallStateListener` + `registerTelephonyCallback`.
- Android 11 이하: `PhoneStateListener`(deprecated) + `LISTEN_CALL_STATE`.
- 본 프로젝트 구현: `CallMonitorService.kt`.

### 1.2 권한
- `READ_PHONE_STATE`: 필수(런타임).
- Android 13+: `POST_NOTIFICATIONS`(알림 표시).
- Android 14+: Foreground Service 타입 선언. 본 앱은 `specialUse` + `FOREGROUND_SERVICE_SPECIAL_USE` 를 사용하고 subtype 을 `call-state-monitoring-for-after-call-guidance` 로 명시했다.
  - `phoneCall` 타입은 통화 앱(VoIP/통화 관리) 성격이 강해, 단순 상태 감지에는 `specialUse`가 적합할 수 있으나 **Play 심사에서 사유 소명이 필요**하다.
  - 정책·심사 결과에 따라 `phoneCall` 또는 `dataSync` 등으로 조정해야 한다. (`검증: 문서 + 심사 필요`)

### 1.3 백그라운드 실행
- Android 8+ 백그라운드 서비스 제한 → **Foreground Service**로만 지속 감지.
- 상시 알림이 표시된다(사용자에게 명확히 고지).
- 제조사 배터리 최적화(삼성 `절전`, `앱 절전`)가 서비스를 종료할 수 있다.
  - 앱 설정에서 `배터리 최적화 예외` 화면을 열 수 있게 했다(`openBatterySettings` 브릿지).
  - `REQUEST_IGNORE_BATTERY_OPTIMIZATIONS`는 Play 정책상 제한적 허용. 내부 배포/기업 배포에서 우선 사용하고, 공개 배포 시 사용 목적을 소명해야 한다.
- 재부팅 후 복구: `BOOT_COMPLETED` 리시버 + 사용자가 켠 경우에만 서비스 재시작.
- 실기기 체크: One UI 버전별로 `자동 실행`, `절전 예외`, `최근 앱에서 제거` 후 동작이 다르다. (`검증: 실기기`)

### 1.4 통화 종료 이벤트 정확도
- `CALL_STATE_OFFHOOK` → `CALL_STATE_IDLE` 전환 시 종료로 판단.
- 부재중: `RINGING → IDLE`(OFFHOOK 없음). 이 경우 통화 시간 0초.
- 같은 통화에 상태 콜백이 여러 번 올 수 있어 **서버에서 `dedupe_key`로 1회만 처리**한다.
- 지연: 앱이 통화 종료 직후 서버로 전송하고, 서버 응답의 `delay_seconds`만큼 기다렸다가 알림을 띄운다.
- 통화 중 앱이 강제 종료되면 이벤트가 유실될 수 있다. (`검증: 실기기`)

---

## 2. 상대 번호 확인과 Google Play 정책

### 2.1 수신 번호
- `PhoneStateListener.onCallStateChanged(state, incomingNumber)` 는 일부 OS·제조사에서 수신 번호를 준다. Android 9+에서 `READ_CALL_LOG` 또는 `READ_PHONE_STATE`+통화 상태에 따라 제한된다.
- `CallScreeningService` 는 **수신 전화**를 걸러내는 서비스로, 사용자가 이 앱을 `기본 통화 차단 앱`으로 설정해야 동작한다.
  - 수신 번호를 받을 수 있지만, 발신 전화·부재중 전화의 번호는 얻기 어렵다.
  - Play 정책상 `ROLE_CALL_SCREENING` 사용 목적을 소명해야 한다.
  - 본 프로젝트는 구현하지 않았고, 대안으로만 문서화한다.
- `CallLog.Calls` 조회(`READ_CALL_LOG`)는 통화 종료 후 마지막 통화의 번호·방향·시간을 가져오는 데 쓴다.
  - **Play 정책: `READ_CALL_LOG`는 기본 전화 앱, 백업/복원, 일부 예외 외에는 승인되지 않는다.** 일반 매장 관리 앱은 승인 대상이 아니다.
  - 따라서 **Play 공개 배포용 빌드에서는 `READ_CALL_LOG`를 제거**하고, 수신 번호만 사용하거나 기업 내부 배포(MDM)로 운영해야 한다.

### 2.2 발신 번호
- Android 공개 API로 발신 통화의 상대 번호를 직접 얻는 방법은 사실상 `READ_CALL_LOG` 조회뿐이다.
- 통화 상태 API는 번호를 주지 않는다.
- 대안:
  1. 기업용 통화 연동(CTI/PBX, 통신사 기업 서비스)에서 통화 이벤트·번호를 받는다.
  2. 사용자가 통화 후 앱에서 번호를 확인·입력한다.
  3. 수신 전화만 대상으로 한다.

### 2.3 결론
- **Play 공개 배포**: 수신 전화 위주 + `CallScreeningService` 또는 번호 없는 통화 길이 기반 안내. `READ_CALL_LOG` 제거.
- **기업 내부 배포(APK/MDM)**: `READ_CALL_LOG` 사용 가능하나, 개인정보 처리방침·사전 동의·목적 제한이 필요.
- 본 프로젝트는 두 모드를 모두 설명하고, 코드는 권한이 없으면 번호 없이 동작하도록 방어한다. (`검증: 문서`, 실기기 확인 필요)

---

## 3. 문자 발송 정책

### 3.1 직접 SMS/MMS 발송 (`SEND_SMS`)
- Google Play `SMS or Call Log Permission Groups` 정책:
  - 기본 문자 앱이거나,
  - 백업/복원, 동기화, 기기 관리 등 제한된 예외에만 `SEND_SMS` 허용.
  - 일반 마케팅/고객관리 앱은 **승인되지 않는다.**
- 따라서 기본 동작은 **`ACTION_SENDTO` + `smsto:` 로 문자 앱 작성창을 여는 것**이다.
  - 사용자가 문자 앱에서 전송 버튼을 눌러야 실제 발송된다.
  - 앱은 발송 성공을 알 수 없고, **작성창이 열린 것을 발송 성공으로 표시하지 않는다.** (본 프로젝트 `sms_messages.status='prepared'`)
- `SmsManager.sendTextMessage` 직접 발송은 `SEND_SMS` 권한이 있을 때만 동작하며, Play 정책 위험을 앱 설정에 명시하고 기본값을 꺼 두었다.
- 기업 내부 배포/MDM에서는 직접 발송을 사용할 수 있으나, 통신사 스팸 정책·광고 규제를 별도로 준수해야 한다.

### 3.2 듀얼 SIM
- `SubscriptionManager.getActiveSubscriptionInfoList()` 로 회선 목록(subscriptionId, slotIndex, 통신사)을 가져온다. `READ_PHONE_STATE` 필요.
- 작성창(`ACTION_SENDTO`)에서 특정 회선을 강제하는 **표준 API는 없다.**
  - 일부 제조사가 `subscription`/`subscription_id` extra를 참고한다. 갤럭시 동작은 실기기 확인 필요.
  - 확실한 선택은 사용자가 문자 앱 상단에서 SIM을 고르는 것이다.
- `SmsManager.getSmsManagerForSubscriptionId(subId)` 로 직접 발송하면 회선을 지정할 수 있지만 `SEND_SMS` 정책 제약이 따른다.
- 실기기 체크: SIM 2개, 통신사 교차, 기본 SMS SIM 변경, 작성창에서 선택 유지 여부. (`검증: 실기기`)

### 3.3 서버 문자 API
- 기업용 문자 API(알리고/솔라피 등)는 서버에서 발송하며 앱 권한·Play 정책과 무관하다.
- 필요 조건: 공급자 계약, **발신번호 사전등록**, 충전 잔액, 광고성 정보 표기·수신거부.
- 본 프로젝트는 어댑터(`moaon/sms.py`)와 테스트 모드만 제공하며 실제 계약·발송은 하지 않는다.

---

## 4. 접근성·우회 금지 원칙

- `AccessibilityService` 로 다른 앱의 화면을 읽거나 버튼을 자동으로 누르는 방식은 **사용하지 않는다.**
  - Play 정책: 접근성 API는 장애 보조 목적 외 사용 금지, 자동화·광고 클릭·우회에 사용 시 앱 삭제.
- 루팅, 시스템 앱 설치, `adb` 자동화, 통신사 우회, 스팸 필터 회피 기능을 넣지 않는다.
- 문자 앱 작성창을 여는 것과 실제 발송을 혼동해 표시하지 않는다.
- 발송 실패 시 유료 API로 자동 전환하지 않는다. (사용자가 비용을 확인하고 승인해야 함)

---

## 5. 대체안(권장 배포 경로)

| 경로 | 통화 감지 | 번호 | 문자 | Play 심사 | 권장 |
|---|---|---|---|---|---|
| Play 공개 + 기업 문자 API | 수신/발신 상태 | 수신만(가능 시) | 서버 API | FGS·민감권한 소명 | 소상공인 다수 공급 |
| Play 공개 + 작성창 열기 | 상태 | 수신만 | 사용자 전송 | `READ_CALL_LOG` 제거 | 무료·소규모 |
| 기업 내부 APK/MDM | 상태 | 수신·발신(CallLog) | 직접/API | Play 미게시 | 특정 매장·프랜차이즈 |
| 통신사/PBX 연동 | 서버 이벤트 | 정확 | API | 없음 | 콜센터·예약 매장 |

---

## 6. 갤럭시 실기기 체크리스트 (미검증)

앱을 빌드한 뒤 아래를 실제 기기에서 확인하고 결과를 기록한다.

### 6.1 권한·설치
- [ ] Android 12/13/14/15 각각 설치·실행
- [ ] `READ_PHONE_STATE` 허용/거부 시 동작
- [ ] `READ_CALL_LOG` 허용/거부 시 동작(거부해도 앱이 죽지 않아야 함)
- [ ] `POST_NOTIFICATIONS` 거부 시 안내
- [ ] 배터리 최적화 예외 설정 화면 진입
- [ ] 재부팅 후 통화 감지 자동 재시작

### 6.2 통화
- [ ] 수신 전화: 벨 → 받음 → 끊음, 1회 이벤트
- [ ] 수신 전화: 벨 → 안 받음(부재중), 1회 이벤트
- [ ] 발신 전화: 끊음, 1회 이벤트
- [ ] 짧은 통화(설정 최소 시간 미만) 제외
- [ ] 같은 번호 연속 통화 시 재안내 간격 적용
- [ ] 영업시간 외 제외
- [ ] 가족/직원/거래처 제외 번호
- [ ] 수신거부 번호
- [ ] 하루 한도
- [ ] 앱을 최근 앱에서 제거한 뒤에도 감지(One UI 정책 확인)
- [ ] 절전 모드·배터리 15% 이하 동작

### 6.3 문자·듀얼 SIM
- [ ] SIM 1/2 각각 작성창 열기, 선택 회선 표시
- [ ] 문자 앱에서 실제 전송 후 서버에는 '작성창 준비'만 남는지
- [ ] 직접 발송 모드(SEND_SMS) 동작과 정책 경고
- [ ] `sms:` 링크의 본문이 작성창에 채워지는지
- [ ] 문자 앱이 여러 개일 때 선택 창

### 6.4 웹뷰
- [ ] 로그인 쿠키 유지, 앱 재시작 후 로그인 유지
- [ ] 파일 업로드(로고·CSV) 선택
- [ ] QR 이미지 저장
- [ ] 뒤로가기 동작
- [ ] 다크 모드/글자 크기 확대 시 레이아웃

---

## 7. 참고 문서(공식)

- Android 통화 상태: https://developer.android.com/reference/android/telephony/TelephonyManager
- `TelephonyCallback`: https://developer.android.com/reference/android/telephony/TelephonyCallback
- `CallScreeningService`: https://developer.android.com/reference/android/telephony/CallScreeningService
- Foreground service types (Android 14): https://developer.android.com/develop/background-work/services/fgs/service-types
- 배터리 최적화: https://developer.android.com/training/monitoring-device-state/doze-standby
- Google Play SMS/Call Log 권한 정책: https://support.google.com/googleplay/android-developer/answer/10208820
- Google Play 접근성 API 정책: https://support.google.com/googleplay/android-developer/answer/10964491
- `SubscriptionManager`: https://developer.android.com/reference/android/telephony/SubscriptionManager
- `SmsManager`: https://developer.android.com/reference/android/telephony/SmsManager

> 정책 링크와 심사 기준은 수시로 바뀐다. 배포 직전에 반드시 최신 문서를 확인한다.
