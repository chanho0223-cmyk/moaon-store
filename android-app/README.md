# 모아온 단골매장 — 사장님 Android 앱 (Kotlin)

갤럭시용 WebView 앱입니다. 매장 웹(`/app`)을 그대로 띄우고, 네이티브 브릿지로
통화 감지·듀얼 SIM·문자 작성창 열기를 제공합니다.

> **빌드된 디버그 APK**: `../dist/moaon-store-android-debug.apk` (v2 서명 검증 완료)
> 실기기 설치는 아래 `adb install` 또는 파일 전송으로 한다. 통화 감지 실기기 테스트는 아직 필요하다.
> 실기기 체크리스트는 [`../docs/01-android-policy-feasibility.md`](../docs/01-android-policy-feasibility.md) 6장.

---

## 1. 빌드

### 준비물
- Android Studio (Ladybug 이상 권장)
- JDK 17
- Android SDK 35
- 갤럭시 실기기(USB 디버깅)

### 순서
1. Android Studio → **Open** → `android-app/` 폴더 선택.
2. Gradle 동기화(처음이면 자동 다운로드).
3. 서버 주소는 앱 첫 화면에서 입력할 수 있습니다. 빌드 기본값을 넣고 싶으면 `app/build.gradle.kts` 의 `MOAON_BASE_URL` 을 수정하세요.
   - 에뮬레이터: `http://10.0.2.2:5000`
   - 실기기: 같은 Wi-Fi의 PC IP(예 `http://192.168.0.10:5000`) 또는 HTTPS 도메인
4. `Build > Build Bundle(s)/APK(s) > Build APK(s)`.
5. APK 경로: `app/build/outputs/apk/debug/app-debug.apk`
6. 설치:
   ```bash
   adb install -r app/build/outputs/apk/debug/app-debug.apk
   ```

### 서명된 릴리스(선택)
- `Build > Generate Signed Bundle / APK` → 키스토어 생성.
- `applicationId`·버전·서명키를 실제 서비스 값으로 변경.
- `usesCleartextTraffic` 제거, `network_security_config.xml`에서 HTTP 제거.

### GitHub Actions
`build-apk.yml.example` 을 저장소 `.github/workflows/android.yml` 로 복사하면
클라우드에서 디버그 APK를 만들 수 있습니다. (서명·스토어 배포는 별도)

---

## 2. 처음 실행

1. 앱 실행 → **기기 설정** 대화상자.
2. 서버 주소 입력.
3. 사장님 앱 웹에서 **전체 → 기기 연결 → 기기 토큰 발급** 후 토큰 입력.
4. SIM 선택(듀얼 SIM이면 목록 표시).
5. 저장 → `/app` 웹 화면 로드 → 사장님 로그인.
6. 전화 상태·알림 권한 허용.
7. 하단 **통화 감지 켜기**.
8. 배터리 최적화 예외(설정 → 배터리) 권장.

> 토큰은 발급 시 한 번만 표시됩니다. 분실 시 기존 기기를 해제하고 새로 발급하세요.

---

## 3. 동작

### WebView
- `https://서버/app` 로드, 로그인 쿠키 유지.
- `tel:`, `sms:`, `smsto:`, `mailto:` 링크는 네이티브로 처리.
- `sms:` 링크의 `body` 파라미터를 문자 앱 작성창에 채움.
- 파일 업로드(로고·CSV·사진) 지원.

### 자바스크립트 브릿지 `MoaonAndroid`
| 메서드 | 설명 |
|---|---|
| `getDeviceToken()` | 저장된 기기 토큰 |
| `getServerUrl()` | 서버 주소 |
| `getSims()` | 듀얼 SIM JSON |
| `getSimSubId()` | 선택 회선 |
| `openSmsComposer(phone, body, subId)` | 문자 앱 작성창 |
| `sendSmsDirect(phone, body, subId)` | 직접 발송(설정에서 허용한 경우만) |
| `startMonitoring()` / `stopMonitoring()` / `isMonitoring()` | 통화 감지 |
| `openBatterySettings()` | 배터리 최적화 설정 |

### 통화 감지
- `CallMonitorService` 가 Foreground Service(상시 알림)로 동작.
- Android 12+: `TelephonyCallback.CallStateListener`, 이하: `PhoneStateListener`.
- `OFFHOOK → IDLE` 또는 `RINGING → IDLE`(부재중) 시 1회 이벤트.
- 상대 번호는 `READ_CALL_LOG` 허용 시 `CallLog` 마지막 통화에서 확인.
  - 권한이 없으면 수신 중 들어온 번호만 사용하고, 없으면 이벤트를 보내지 않음.
- 서버 응답이 `composer_uri`를 주면 지연 후 **알림**을 띄우고, 알림을 누르면 문자 작성창이 열림.
  - Android 10+ 백그라운드 활동 시작 제한 때문에 알림을 사용한다.
- 같은 통화는 서버 `dedupe_key`로 한 번만 처리.

### 문자
- 기본: `ACTION_SENDTO` + `smsto:` → 문자 앱 작성창.
- SIM 선택: `subscription` / `subscription_id` extra를 넣지만 **표준 강제 API가 아니므로**
  갤럭시에서 OS 회선 선택창이 뜰 수 있다.
- 직접 발송: 설정에서 “직접 문자 발송(정책 위험)”을 켜고 `SEND_SMS`를 허용한 경우만.
  Google Play 공개 배포에서는 사용하지 말 것.

---

## 4. 권한

| 권한 | 용도 | 정책 위험 |
|---|---|---|
| `READ_PHONE_STATE` | 통화 상태·SIM 목록 | 낮음 |
| `READ_PHONE_NUMBERS` | 기기 전화번호(선택) | 낮음 |
| `READ_CALL_LOG` | 통화 상대 번호·방향 | **높음 — Play 제한** |
| `SEND_SMS` | 직접 문자 발송(기본 꺼짐) | **높음 — Play 제한** |
| `POST_NOTIFICATIONS` | 통화 후 안내 알림 | 낮음 |
| `FOREGROUND_SERVICE(_SPECIAL_USE)` | 통화 감지 서비스 | 심사 소명 |
| `RECEIVE_BOOT_COMPLETED` | 재부팅 후 복구 | 낮음 |

Play 공개 배포 시 `READ_CALL_LOG`·`SEND_SMS`를 제거하거나 정책 소명이 필요합니다.

---

## 5. 문제 해결

| 증상 | 확인 |
|---|---|
| 웹이 안 열림 | 서버 주소·HTTPS·같은 네트워크, `usesCleartextTraffic` |
| 로그인 풀림 | WebView 쿠키 삭제 여부, 서버 `SECRET_KEY` 고정 |
| 통화 감지 안 됨 | 전화 상태 권한, 배터리 최적화, 상시 알림, One UI 자동 실행 |
| 번호가 비어 있음 | `READ_CALL_LOG` 권한/Play 정책, 수신 전화만 번호 제공 |
| 작성창이 안 열림 | 기본 문자 앱 설정, SIM 상태 |
| 401 | 기기 토큰 만료/해제, 서버에서 재발급 |
| 알림 안 뜸 | 알림 권한, 채널 차단, 절전 |

---

## 6. 파일

```
android-app/
  settings.gradle.kts, build.gradle.kts, gradle.properties
  app/build.gradle.kts
  app/src/main/AndroidManifest.xml
  app/src/main/java/com/moaon/store/
    MainActivity.kt        WebView + 설정 + 브릿지
    CallMonitorService.kt  통화 상태 감지
    CallLogReader.kt       마지막 통화 조회(권한 시)
    DeviceApi.kt           서버 통화 이벤트 전송
    SmsSender.kt           작성창/직접 발송
    Sims.kt                듀얼 SIM
    Notifications.kt       채널·통화 후 알림
    SmsComposeActivity.kt  알림→작성창
    AfterCallReceiver.kt, BootReceiver.kt
  app/src/main/res/...     레이아웃·테마·아이콘
```
