# Implementation Plan: 워드 애드인 접속 키 없애기

- **Feature ID**: MD-048 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-30 · **상태**: 구현함 · **기준 커밋**: cli_decide `c8dfd33` · **백로그 ID**: 없음

## Summary
MD-047 관리자 키처럼 **지문(SHA-256)만 저장하는 무작위 토큰**을 PC 마다 발급한다. 관리자 도구가 등록 코드를 만들어 manifest 에 넣고, 작업창이 처음 열릴 때 그 코드로 `POST /addin/enroll` 을 불러 토큰을 받는다. 앱 전역 검사 `_verify_api_key` 는 이 토큰을 **작업창 경로 네 개에서만** 받아 준다. 윈도우 로그인은 앱이 직접 처리하지 않고 앞단 서버(IIS 등)가 확인한 계정을 비밀값과 함께 넘겨받는다.

## Technical Context
- **언어 · 의존성**: Python 3.12 · FastAPI · sqlite3 (새 패키지 없음). 작업창은 지금의 JS.
- **저장소**: 결과 DB 파일에 새 표 2개. 확정 기록 표에 칸 2개.
- **테스트**: unittest(진짜 uvicorn 을 빈 포트에 띄움, `tests/test_addin.py` 방식)와 작업창 JS 시험(`tests/addin/`).
- **대상**: 서버 맥 · 리눅스, 클라이언트 윈도우 Word.
- **성능**: 토큰 확인 p95 10ms 이하 (지문 색인 조회 1번).

## Constitution Check
| 원칙 | 확인 |
|---|---|
| 설정 주도 | `ADDIN.AUTH` 절 하나. `METHODS` 가 비면 지금과 같음 ✅ |
| security.py 로 검사 | `validate_addin_auth_settings()` 를 더함. 토큰 · 비밀값 비교는 `hmac.compare_digest` 또는 지문 색인 ✅ |
| logits 확률 유지 | 판정 경로를 고치지 않음 ✅ |
| 원문 비보관 | 새 표에 본문 · 문서 이름 없음 ✅ |
| 꺼져 있으면 불변 | 전역 검사에 더하는 가지는 `METHODS` 가 있을 때만 탐 ✅ |
| 주석 `[bong][날짜]` | 고친 곳마다 ✅ |

## Project Structure
```
moai_decide/
├── src/server/addin_auth.py          # 새 파일 : 등록 코드 · 토큰 · 앞단 서버 확인 (AddinAuthStore, authenticate)
├── src/server/addin_api.py           # 고침 : /addin/enroll · /addin/devices*, 확정 기록에 접속 방법 · 계정
├── src/server/addin_store.py         # 고침 : auth_method · verified_user 칸 (없으면 ALTER TABLE)
├── src/server/app.py                 # 고침 : _verify_api_key 에 작업창 토큰 가지
├── src/server/security.py            # 고침 : validate_addin_auth_settings()
├── src/server/schemas.py             # 고침 : 등록 요청 · 응답
├── addin/word/taskpane.js · taskpane.html   # 고침 : 자동 등록, 대기 · 막힘 안내, credentials
├── tools/make_addin_package.py       # 새 파일 : 등록 코드 + manifest + 설치 파일 묶음, 목록 · 끝내기
├── config/settings.yaml              # 고침 : ADDIN.AUTH
└── tests/test_addin_auth.py          # 새 파일
```

## Phase 0 Research

| # | 결정 | 근거 | 버린 안 |
|---|---|---|---|
| R1 | PC 마다 토큰을 발급하고 지문만 저장 | 지금 키는 하나라 모든 API 가 열리고 한 PC 만 막을 수 없다(`app.py` `_verify_api_key`). 지문 저장은 MD-047 `MANAGERS.KEY_SHA256` 과 같은 방식 | 키를 manifest 나 설치 파일에 넣기: 공용 키가 모든 PC 에 퍼짐 |
| R2 | 토큰은 허용 목록 네 경로만: `/addin/classify` · `/addin/confirm` · `/addin/confirm/{id}/written` · `/addin/label/verify` | `/addin/confirmations*` 는 전 직원 기록이라 관리자용 | `/addin/` 으로 시작하면 모두 허용: 기록 조회가 열림 |
| R3 | **(구현 때 바꿈)** 등록 코드는 작업창 주소의 `?enroll=…` 에 넣고, uvicorn 접속 로그에서 `enroll=***` 로 가린다 | 진짜 Word 가 `#` 뒤를 그대로 두는지 확인할 수 없었고, `office.js` 도 주소의 `#` 를 쓴다. 앞단 서버를 두면 그 로그에는 남으므로 기한 · 대수 · 승인으로 막는다 | `#enroll=…` |
| R4 | 열린 `/addin/word/manifest.xml` 에는 코드를 넣지 않고 도구로만 만든다 | 그 주소는 키 없이 열린다(`ADDIN_OPEN_PATHS`). 넣으면 누구나 등록 | 열린 주소에 넣기 |
| R5 | 코드와 토큰은 256비트 무작위. 횟수 제한은 두지 않음 | 맞혀 볼 수 없는 길이라 별도 잠금이 필요 없음 | 짧은 숫자 코드: 잠금 · 알림이 필요 |
| R6 | 윈도우 로그인은 앞단 서버가 처리하고, 앱은 `계정 헤더 + 비밀값` 을 받음 | 맥 · 리눅스 서버에서 도메인 인증을 직접 하면 새 패키지와 도메인 키 파일이 필요. IIS · Apache 는 이미 지원 | 앱에서 직접 |
| R7 | 앞단 서버 확인은 **비밀값이 기준**이고, 주소는 보조 | uvicorn 은 기본으로 `127.0.0.1` 이 보낸 `X-Forwarded-For` 를 믿어 `request.client` 를 바꾼다. 주소만 보면 속거나 정상 요청이 막힐 수 있다 | 주소만 확인 |
| R8 | US3 은 Word 작업창에서 되는지 먼저 실측 | Edge 의 로그인 허용 정책(`AuthServerAllowlist`)은 WebView2 앱에 적용되지 않는다고 문서에 적혀 있고, WebView2 정책 목록에도 같은 것이 없다. 작업창이 이 로그인에 어떻게 답하는지는 문서에 없다. 점(.)이 든 서버 이름은 기본으로 사내 영역이 아니다 | 된다고 보고 바로 구현 |
| R9 | Office 애드인의 공식 로그인 방식은 Microsoft 계정 중심이고, 사내 도메인 로그인은 언급이 없음 | 그래서 망분리 기관의 기본을 PC 자동 등록으로 정함 | Microsoft 365 로그인을 기본으로 |

출처(2026-12-30 확인): [Office 애드인 인증](https://learn.microsoft.com/en-us/office/dev/add-ins/develop/overview-authn-authz) · [Edge AuthServerAllowlist](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-policies/authserverallowlist) · [WebView2 기업 환경](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/enterprise) · [WebView2 정책 목록](https://learn.microsoft.com/en-us/deployedge/microsoft-edge-webview-policies) · [Chromium HTTP 인증](https://www.chromium.org/developers/design-documents/http-authentication/)

## Phase 1 Design

### 설정
```yaml
ADDIN:
  AUTH:
    METHODS: []                 # [] = 지금처럼 키 입력. ["device"] PC 자동 등록, ["windows", "device"] 둘 다
    APPROVAL: "manual"          # manual = 관리자 확인 | auto = ALLOWED_NETWORKS 안이면 바로 사용
    ALLOWED_NETWORKS: []        # 등록을 받을 주소 범위. auto 면 비울 수 없음
    TOKEN_DAYS: 365             # 이만큼 쓰지 않으면 기한 끝
    PROXY_USER_HEADER: "X-Moai-User"
    PROXY_SECRET: ""            # "env:이름" 으로 환경변수에서 읽음. windows 를 쓰면 필수
```

### 데이터
```sql
CREATE TABLE IF NOT EXISTS addin_enroll_codes (
    enroll_id TEXT PRIMARY KEY, code_sha256 TEXT NOT NULL UNIQUE, label TEXT NOT NULL,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL, max_devices INTEGER NOT NULL,
    used_count INTEGER NOT NULL DEFAULT 0, closed_at TEXT);
CREATE TABLE IF NOT EXISTS addin_devices (
    device_id TEXT PRIMARY KEY, token_sha256 TEXT NOT NULL UNIQUE, enroll_id TEXT NOT NULL,
    status TEXT NOT NULL,                      -- pending | active | revoked
    user_name TEXT, pc_name TEXT, client_ip TEXT,
    created_at TEXT NOT NULL, last_seen_at TEXT, expires_at TEXT NOT NULL);
-- addin_confirmations 에 더하는 칸 : auth_method TEXT (key|device|windows), verified_user TEXT, device_id TEXT
```
대수 제한은 `UPDATE … SET used_count = used_count + 1 WHERE … AND used_count < max_devices` 한 문장으로 지켜, 동시에 몰려도 넘지 않는다. `last_seen_at` 은 한 시간에 한 번만 고쳐 쓴다.

### API
| 경로 | 누가 | 하는 일 |
|---|---|---|
| `POST /addin/enroll` `{code, user_name?, pc_name?}` | 등록 코드 | `{device_id, token, status}`. 토큰은 이때 한 번만 나감 |
| `GET /addin/session` | 토큰 · 앞단 서버 | `{method, status, verified_user}`. 작업창이 첫 화면을 정할 때 |
| `GET /addin/devices` | 접속 키 | 목록 (토큰 · 지문 없음) |
| `POST /addin/devices/{id}/approve` · `/revoke` | 접속 키 | 승인 · 막기. 막을 때 `close_code: true` 면 등록 코드도 끝냄 |

토큰은 `X-Moai-Device` 헤더로 보낸다. `POST /addin/enroll` 은 접속 키 없이 열리므로 등록 코드 · `X-Moai-Addin` 헤더 · 허용 네트워크를 스스로 검사한다. 판정 전에 막힌 요청은 글을 읽지 않고 끝낸다.

### 작업창이 첫 화면을 정하는 순서
1. `/addin/word/config` 의 `auth_methods` 를 본다. 비었으면 지금 화면 그대로.
2. `/addin/session` 을 부른다. 되면 바로 시작, 대기면 안내.
3. 안 되고 주소에 등록 코드가 있으면 등록하고 토큰을 저장한다.
4. 그것도 안 되면 관리자에게 문의하라고 안내한다. 키 입력 칸은 보이지 않는다.

지금 `fetch` 는 `credentials: "omit"` 이다. 윈도우 로그인을 쓸 때만 `"same-origin"` 으로 바꾼다.

### quickstart (검증 절차)
1. `ADDIN.AUTH.METHODS: ["device"]` 로 서버를 켠다.
2. `python tools/make_addin_package.py make --label "본관 1차" --days 14 --max-devices 50 --out 배포/` → 폴더에 manifest 와 설치 파일
3. 윈도우 PC 에 깔고 Word 를 연다 → "승인을 기다립니다"
4. 관리자가 승인 → 작업창을 다시 열어 [등급 확인] → 등급이 나옴
5. 같은 토큰으로 `/results` 를 부름 → 401
6. 막기 → 작업창에서 거부 안내

## Complexity Tracking
| 더한 것 | 필요한 까닭 | 더 간단한 안을 버린 까닭 |
|---|---|---|
| 등록 코드와 토큰 두 단계 | 배포 파일은 모든 PC 가 같은데 출입증은 달라야 함 | 토큰 하나를 배포: 한 PC 만 막을 수 없음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 배포 파일이 새어 나감 | 기한 · 대수 · 네트워크 · 승인 네 겹. 관리자가 코드를 바로 끝냄 |
| 앞단 서버의 로그에 등록 코드가 남음 | 앞단 서버에서도 `enroll` 값을 가리거나, 배포가 끝나면 코드를 끝냄 |
| 직원이 토큰을 복사해 다른 PC 에서 씀 | 네 경로만 되고 막을 수 있음. 완전히 막지는 못한다고 설명서에 적음 |
| 앞단 서버를 거치지 않고 계정을 속임 | 비밀값 확인, 서버를 앞단 서버에서만 닿게 두기, 앞단 서버가 들어온 같은 헤더를 지우기 |
| 작업창에서 윈도우 로그인이 안 됨 | US3 을 멈추고 US1 을 씀. MD-049 는 작업창 밖에서 직접 로그인할 수 있어 대안이 됨 |
