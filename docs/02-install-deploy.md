# 02. 설치·배포·외부 계약·운영비

## 1. 로컬 실행 (5분)

```bash
cd /workspace/moaon-store
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python app.py
# http://127.0.0.1:5000
```

- 첫 실행 시 `instance/moaon.sqlite3` 생성 + 스키마 적용 + 데모 데이터 자동 입력 (`MOAON_AUTO_SEED=1` 기본).
- 데모를 끄려면 `MOAON_AUTO_SEED=0`.
- DB 초기화: 서버를 끄고 `instance/moaon.sqlite3*` 삭제 후 다시 실행.
- 수동 초기화/시드:
  ```bash
  python -m flask --app app init-db
  python -m flask --app app seed-demo
  ```
- 테스트:
  ```bash
  python -m pytest -q
  ```

### 데모 계정

| 구분 | 아이디/전화 | 비밀번호 | 매장 |
|---|---|---|---|
| 서비스 운영자 | `admin@moaon.kr` | `Moaon!2026` | `/admin/login` |
| 대표(정육점) | `010-1111-2222` | `moaon1234` | 정담한우 정육점 |
| 매장관리자 | `010-3333-4444` | `moaon1234` | 정담한우 정육점 |
| 직원 | `010-5555-6666` | `moaon1234` | 정담한우 정육점 |
| 대표(반찬가게) | `010-7777-8888` | `moaon1234` | 소담 반찬가게 |
| 고객(정육점) | `010-9000-0001` | 인증번호(개발 화면 표시) | 김철수 |

- 고객 화면: `http://127.0.0.1:5000/s/jeongdam-hanwoo`, `/s/sodam-banchan`
- 개발 모드에서는 인증번호가 화면과 `instance/sms_outbox.log`에 표시된다.
  **운영에서는 반드시 `MOAON_DEV_OTP=0`.**

---

## 2. 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `MOAON_SECRET_KEY` | 자동 생성(`instance/secret_key`) | 세션 서명 키. 운영은 고정·비밀 관리 |
| `MOAON_DATABASE` | `instance/moaon.sqlite3` | SQLite 경로 |
| `MOAON_INSTANCE` | `./instance` | 업로드·로그·키 저장 폴더 |
| `MOAON_BASE_URL` | (자동) | QR·문자 링크에 넣을 공개 주소. 예 `https://moaon.example.com` |
| `MOAON_ENV` | `development` | `production` 권장 |
| `MOAON_COOKIE_SECURE` | `0` | HTTPS 운영 시 `1` |
| `MOAON_TRUST_PROXY` | `0` | Nginx 뒤에서 `1` |
| `MOAON_DEV_OTP` | `1` | 인증번호 화면 표시. **운영 `0`** |
| `MOAON_AUTO_SEED` | `1` | 데모 자동 입력. 운영 `0` |
| `MOAON_SMS_PROVIDER` | `console` | `console`(로그만) / `aligo`(미구현) |
| `MOAON_SMS_SENDER` | `모아온` | 기본 발신자 표시 |
| `PORT` | `5000` | 개발 서버 포트 |
| `MOAON_DEBUG` | `0` | Flask 디버그(운영 금지) |

---

## 3. 운영 배포 예시 (단일 서버)

### 3.1 구성
```
[Nginx 443] → [gunicorn 127.0.0.1:8000] → [Flask] → [SQLite WAL] + [instance/uploads]
```

```bash
python3 -m venv /opt/moaon/venv
/opt/moaon/venv/bin/pip install -r requirements.txt

export MOAON_ENV=production
export MOAON_SECRET_KEY='...충분히 긴 랜덤...'
export MOAON_BASE_URL='https://moaon.example.com'
export MOAON_COOKIE_SECURE=1
export MOAON_TRUST_PROXY=1
export MOAON_DEV_OTP=0
export MOAON_AUTO_SEED=0

cd /opt/moaon
/opt/moaon/venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 --timeout 60 'app:app'
```

- SQLite는 WAL 모드로 동작하며 소규모(수십~수백 매장)에 충분하다. 쓰기 경합이 커지면 PostgreSQL로 이전한다.
  - 이전 시 `moaon/db.py`의 연결·쿼리 계층만 교체하면 된다. SQL은 표준에 가깝게 작성했다.
- `instance/`는 영구 볼륨이어야 한다. 업로드(로고·상품 사진·홍보 사진)와 DB가 여기에 있다.
- 백업: `sqlite3 instance/moaon.sqlite3 ".backup 'backup.sqlite3'"` 를 일 1회, `instance/uploads`는 별도 동기화.
- HTTPS 필수. QR·문자 링크가 `http`면 고객 브라우저에서 경고가 뜬다.
- 모바일 앱 WebView는 HTTPS 권장. 개발용 HTTP는 `usesCleartextTraffic`로 허용되어 있다.

### 3.2 Nginx 예시
```nginx
server {
  listen 443 ssl http2;
  server_name moaon.example.com;
  ssl_certificate     /etc/letsencrypt/live/moaon.example.com/fullchain.pem;
  ssl_certificate_key /etc/letsencrypt/live/moaon.example.com/privkey.pem;
  client_max_body_size 10m;

  location /static/ { alias /opt/moaon/static/; expires 7d; }
  location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
```

---

## 4. 외부 계약·가입 목록 (이 저장소에서 실행하지 않음)

| 항목 | 필요한 이유 | 상태 | 비고 |
|---|---|---|---|
| 문자 API 공급자 (알리고/솔라피 등) | 서버 자동 발송 | **미계약·`연동 준비`** | `moaon/sms.py` 어댑터 자리만 있음 |
| 발신번호 사전등록 | 광고·안내 문자 발신 | **미등록** | 통신사·공급자 심사 |
| 국세청 사업자 진위확인 API | 사업자 정보 실확인 | **미계약** | 현재는 체크섬 형식검증만 |
| PG (토스페이먼츠/포트원 등) | 카드 결제 | **미계약** | 현재 현장결제·테스트 상태만, 카드정보 저장 없음 |
| AI 생성 API | 자연어 홍보문구 고도화 | **미계약** | 현재 규칙 기반 테스트 모드 |
| Google Play Console | 앱 공개 배포 | **미가입** | $25 1회, 민감권한 심사 |
| 도메인·SSL | QR·문자 링크 | **미구매** | Let's Encrypt 무료 가능 |
| 서버 호스팅 | 웹·DB | **미계약** | 소규모 VPS |

> 외부 유료 계약, 실제 문자 발송, 실제 카드 결제, 스토어 공개 배포는 사용자 승인 없이 진행하지 않는다.

---

## 5. 운영비 산정

### 5.1 공식
```
월 운영비 =
  서버 호스팅
+ 도메인/SSL(연비/12)
+ 문자 발송량 × 단가(SMS/LMS/MMS)
+ AI 사용량 × 단가(도입 시)
+ PG 수수료(결제액 × %)
+ 스토어/심사 비용(연 1회성)
```

### 5.2 테스트 기준 단가(가정)
| 항목 | 가정 단가 | 비고 |
|---|---|---|
| SMS (90바이트 이하) | 20원/건 | 공급자·계약량에 따라 8~25원 |
| LMS (2,000바이트) | 50원/건 | 25~60원 |
| MMS | 100원/건 | 100~200원 |
| 발신번호 등록 | 무료~소액 | 공급자 정책 |
| 서버 | 10,000원/월 | 2 vCPU/2GB 가정 |
| 도메인 | 15,000원/년 | .com 기준 |
| Play Console | $25 1회 | 약 35,000원 |
| PG 카드 수수료 | 2~3% | 계약 조건 |

### 5.3 예시
- 매장 100곳, 월 3,000건 SMS: 3,000 × 20원 = **60,000원**
- 서버 10,000 + 도메인 1,250 + 문자 60,000 = **약 71,250원/월** (AI·PG 제외)
- 매장 100곳 × 29,000원 구독 = 2,900,000원 매출(테스트 가정) → 원가 비중 약 2.5%

> 실제 단가는 계약서 기준으로 갱신한다. 화면의 “예상 비용”은 테스트 단가임을 명시한다.

---

## 6. 보안·개인정보 운영 체크

- [ ] 데모 계정 비밀번호 변경, 데모 데이터 삭제
- [ ] `MOAON_DEV_OTP=0`, `MOAON_DEBUG=0`, `MOAON_AUTO_SEED=0`
- [ ] `MOAON_SECRET_KEY` 고정·비밀 보관, 주기적 교체
- [ ] HTTPS, `MOAON_COOKIE_SECURE=1`, `TRUST_PROXY=1`
- [ ] DB·업로드 백업, 복구 훈련
- [ ] 매장별 데이터 분리 테스트(제공된 pytest) 정기 실행
- [ ] 개인정보 처리방침·수집 동의 문구 매장별 확인
- [ ] 문자 수신동의·수신거부·야간 광고 차단 로그 보관
- [ ] 카드 정보는 절대 저장하지 않음(PG 위임)
- [ ] 감사 로그 보존 기간·접근 권한 정책 수립
- [ ] 직원 퇴사 시 계정 즉시 중지
- [ ] 서버 접근 IP 제한·SSH 키 인증·방화벽

---

## 7. 안드로이드 앱 빌드

> 빌드된 디버그 APK: `dist/moaon-store-android-debug.apk` (3.4MB, v2 서명 검증 완료)
> 서버 주소는 앱 첫 화면 **기기 설정**에서 입력한다. 실기기에서는 HTTPS 배포 주소 또는 같은 Wi‑Fi의 PC IP를 사용한다.

1. Android Studio(최신)에서 `android-app/` 폴더를 연다.
2. JDK 17, Android SDK 35 설치.
3. `app/build.gradle.kts`의 `MOAON_BASE_URL`을 서버 주소로 바꾼다.
   - 에뮬레이터: `http://10.0.2.2:5000`
   - 실제 폰: 같은 Wi-Fi의 PC IP 또는 HTTPS 도메인
4. `Build > Build Bundle(s)/APK(s) > Build APK(s)`.
5. 갤럭시에 APK 설치(USB 디버깅 또는 파일 전송 후 설치).
6. 앱 실행 → 서버 주소·기기 토큰 입력(사장님 앱 → 기기 연결에서 발급).
7. 전화 상태·알림 권한 허용 → “통화 감지 켜기”.
8. 배터리 최적화 예외(설정 버튼) 권장.

> Play 공개 배포 시 `READ_CALL_LOG`·`SEND_SMS` 제거 또는 정책 소명이 필요하다. `docs/01` 참고.

### GitHub Actions로 APK 빌드(선택)
`.github/workflows/android.yml` 예시를 `android-app/build-apk.yml.example`에 두었다. 저장소에 복사하고 서명·버전을 설정하면 클라우드에서 APK를 만들 수 있다. (워크플로 파일은 자동 등록되지 않는다.)
