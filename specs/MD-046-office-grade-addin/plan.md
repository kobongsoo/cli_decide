# Implementation Plan: 워드 작성 시점 등급 권고 애드인 (Office · Outlook)

- **Feature ID**: MD-046 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-30 · **상태**: Draft
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-046

## Summary
서버 쪽은 판정을 새로 만들지 않는다. 새 모듈 `src/server/addin_api.py`가 `/addin/*` 경로를 붙인다(MD-037 `web_ui.py`와 같은 방식). 하는 일은 넷이다. ① 작업창 파일과 manifest를 서버가 같은 HTTPS 주소에서 내보낸다(그래서 CORS가 필요 없다). ② `POST /addin/classify`는 `_classify_text`를 그대로 부르고, 결과를 MD-038 새 채널 `addin`으로 가린 뒤 권고 번호와 함께 돌려준다. ③ `POST /addin/confirm`은 서버가 기억한 권고로 MD-002 라벨 묶음을 서명해 `Moai*` 속성 목록을 돌려주고, 원문 없는 확정 기록을 새 표 `addin_confirmations`에 남긴다. ④ 확정 기록 조회 · 집계와 속성 서명 확인 API.

작업창은 새 폴더 `moai_decide/addin/word/`의 HTML · JS · CSS다. 빌드 도구 · npm 패키지 없이 Office.js만 쓴다. 본문은 '등급 확인'을 누를 때만 보내고, 확정하면 `Word.CustomPropertyCollection`으로 문서 속성에 쓴다. 설정은 `settings.yaml`의 새 절 `ADDIN`(기본 꺼짐)이다. Outlook · Excel · PowerPoint는 2단계, HWP는 범위 밖이다.

## Technical Context
- **언어 · 버전**: 서버 Python 3.11 · FastAPI · Pydantic(기존). 작업창 HTML5 · 표준 JavaScript(ES2020, 모듈 번들 없음) · Office.js(요구 집합 `WordApi 1.3` — 본문 글 읽기와 사용자 지정 속성 쓰기).
- **의존성**: 서버 새 패키지 없음. 작업창은 `office.js` 하나(`ADDIN.OFFICE_JS_URL`, 기본 Microsoft CDN, 망분리면 내부 사본 주소). 아이콘 PNG 3개(새 파일).
- **저장소**: 결과 DB 파일(`get_result_store().db_path`)에 새 표 `addin_confirmations`만 더한다(MD-029 `AgentGuardStore`와 같은 방식, `CREATE TABLE IF NOT EXISTS`). `classify_results`는 건드리지 않는다. 권고는 메모리 사전(TTL)에만 둔다.
- **테스트**: unittest(저장소 관례, `tests/test_web_ui.py`처럼 진짜 uvicorn을 빈 포트에 띄우고 `http.client`로 부름 — httpx 없음). 새 파일 `tests/test_addin.py`. 작업창 순수 함수(등급 표시 · 하향 판정 · 바뀐 비율 · 속성 나누기)는 `node --test`(맥북 Node 22, npm 없음)로 `tests/addin/test_grade_view.mjs`. Word 실기 점검은 quickstart 점검표로 한다.
- **대상 환경**: 서버 맥북(mlx) · 리눅스(vLLM, MD-019). 클라이언트 Windows Word(시범), 맥 Word는 개발 사이드로드용.
- **성능 목표**: 작업창 쪽 지연 1초 이하(SC-004). 서버는 `/classify/text`의 한도(동시 2 · 3초)를 그대로 따른다.
- **제약**: 원문을 저장 · 기록하지 않는다(FR-016). 꺼져 있으면 기존 응답 · 정책 지문 · 캐시 키 불변(FR-015). 작업창 주소는 HTTPS여야 Office가 연다.

## Constitution Check
| 원칙 | 확인 |
|---|---|
| settings.yaml · cso_policy.yaml이 설정을 주도 | 새 절 `ADDIN`(켜기 · 주소 · 보낼 글자 수 · TTL · 하향 사유 · 보관 기간 · office.js 주소)과 `EVIDENCE_REDACT.CHANNELS.addin`. 등급 · 정책 판단은 넣지 않으므로 `cso_policy.yaml`은 고치지 않는다(정책 지문 불변) ✅ |
| security.py로 입력 검사 | 본문은 기존 `validate_text_input`(길이 · NUL · 빈 글)을 그대로 탄다. 새 `validate_addin_settings`(HTTPS 주소 · 글자 수 상한 · office.js 주소 형식)와 `validate_addin_confirm`(등급 값 · 사유 길이 · 작성자 이름 글자 종류)을 `security.py`에 더한다 ✅ |
| logits 확률 유지 | 응답 · 라벨 묶음 · 확정 기록에 세 등급 확률을 그대로 넣고 작업창에 막대로 보인다. 확정 등급은 `grade`에만 들어가고 `probs`는 모델 값 그대로다 ✅ |
| 과소 분류 방지 | 하향 확정은 사유 필수 · `change=down` 기록 · 집계 API로 드러낸다. 문서중앙화 저장 때 MD-039가 작성자 등급과 판정을 다시 견준다 ✅ |
| 원문 비보관 | 권고 메모리 · 확정 기록 · 로그 모두 원문 없음. 문서 이름도 HMAC 해시로만 남긴다(`EVIDENCE_REDACT.HASH_SECRET`와 같은 읽기 방식) ✅ |
| 꺼져 있으면 결과 불변 | `ADDIN.ENABLED: false`면 라우트가 404, `TextContext`에 값만 더하고 캐시 키에는 넣지 않는다 ✅ |
| 주석 `[bong][날짜]` | 새로 만들거나 고치는 곳마다 `[bong][2026-12-30] MD-046 …`을 단다. JS · HTML 주석도 같다 ✅ |

## Project Structure
```
moai_decide/
├── addin/word/                                   # 새 폴더 : Word 작업창 애드인 (빌드 없음)
│   ├── manifest.template.xml                     # 새 파일 : XML manifest 틀 ({{BASE_URL}} · {{ADDIN_ID}} · {{VERSION}} 자리)
│   ├── taskpane.html                             # 새 파일 : 작업창 화면 (office.js 주소는 서버가 끼워 넣음)
│   ├── taskpane.js                               # 새 파일 : Word.run 으로 본문 읽기 · /addin/* 호출 · 속성 쓰기
│   ├── grade_view.js                             # 새 파일 : DOM · Office 없는 순수 함수 (등급 글, 하향 판정, 바뀐 비율, 속성 나누기)
│   ├── taskpane.css                              # 새 파일
│   └── icon-16.png · icon-32.png · icon-80.png   # 새 파일 : manifest 아이콘
├── src/server/addin_api.py                       # 새 파일 : AddinService · register_addin_routes() · 권고 TTL 사전 · manifest 만들기
├── src/server/addin_store.py                     # 새 파일 : AddinConfirmStore (addin_confirmations 표, 보관 기간 정리, 집계)
├── src/server/app.py                             # 고침 : import · _verify_api_key 열린 경로에 ADDIN_OPEN_PATHS · 파일 끝에 register_addin_routes · 시작 로그
├── src/server/schemas.py                         # 고침 : TextContext.OFFICE, AddinClassifyResponse · AddinConfirmRequest · AddinConfirmResponse · AddinConfirmation · 통계 모양
├── src/server/evidence_redact.py                 # 고침(작게) : CHANNELS 에 "addin" 추가
├── src/server/security.py                        # 고침 : validate_addin_settings(), validate_addin_confirm()
├── src/label/reader.py                           # 고침(작게, R5 결과에 따라) : MoaiLabelJson 이 나뉘어 있으면 이어 붙여 읽기
├── config/settings.yaml                          # 고침 : ADDIN 절(ENABLED false), EVIDENCE_REDACT.CHANNELS.addin 주석 예시
├── tests/test_addin.py                           # 새 파일 : 서버 경로 · 가림 · 권고 TTL · 서명 · 확정 기록 · 원문 누출 · 꺼짐 회귀
├── tests/addin/test_grade_view.mjs               # 새 파일 : node --test 로 순수 함수 시험
└── 워드애드인_설치안내_YYYYMMDD.md        # 새 파일 (Polish) : 인증서 · manifest · 공유 폴더 카탈로그 · 사이드로드
```

## Phase 0 Research

| # | 결정 | 근거 | 대안(버림) |
|---|---|---|---|
| R1 | 작업창 파일을 **moai_decide 서버가 직접** `/addin/word/*`로 내보낸다 | 작업창과 API가 같은 출처라 CORS가 필요 없다. app.py에는 CORS 설정이 없고, MD-037 `web_ui.py`의 `STATIC_FILES` · `OPEN_PATHS` 틀이 이미 검증됐다 | 따로 웹 서버: CORS 허용 출처 · 인증서를 두 곳에서 관리해야 함 |
| R2 | `/classify/text`를 그대로 쓰지 않고 **`POST /addin/classify` 입구**를 둔다. 안에서는 `_classify_text`를 부른다 | `/classify/text`는 MD-038 가림이 걸리지 않고(채널 없음), 권고 번호도 없다. 기존 API 모양을 바꾸지 않으려면 입구를 따로 두는 편이 안전하다 | `/classify/text`에 가림을 넣기: AI 게이트 · MCP 호출자 응답이 바뀜 |
| R3 | 가림은 텍스트 결과를 `{code, final_grade, rationale:{primary_reason, detail, keywords}}` 모양으로 옮겨 `redact_result(channel="addin")`에 넣고 되돌린다. spans는 빼고 보낸다 | `redact_result`는 `rationale` 모양을 받는다(evidence_redact.py 465행). spans의 keyword는 원문 조각이라 가림을 거치지 않는다 | 텍스트 전용 가림 함수 새로 만들기: 규칙이 두 벌이 됨 |
| R4 | 확정은 **서버가 기억한 권고**(메모리 TTL, 기본 1,800초)로만 서명한다 | 작업창 JS는 사용자가 고칠 수 있다. 확률 · 정책 지문을 받아 서명하면 위조 라벨이 '서명됨'이 된다 | 작업창이 보낸 값으로 서명: 위조 가능. 권고를 DB에 저장: 원문 해시가 남을 위험 · 표 하나 더 |
| R5 | 속성 이름 · 서명은 MD-002 그대로(`build_copy_properties` 결과). 단 Word 사용자 지정 속성 문자열 길이 한도를 **실측**한다(T003). 한도가 있으면 `MoaiLabelJson`을 `MoaiLabelJson`, `MoaiLabelJson_2`, …로 나눠 쓰고 MD-039 `reader.py`가 이어 붙여 읽는다 | 라벨 묶음 JSON은 서명 · 지문 때문에 수백 자가 된다. Word 화면의 속성 값은 255자까지라는 제약이 알려져 있어 API도 같은지 확인이 필요하다 | `customXmlParts`에 묶음 저장: MD-002 · MD-039가 읽는 `docProps/custom.xml`과 달라 연동이 깨짐 |
| R5a | **(2026-12-30 진짜 Word 시험 뒤 더함)** Word 에는 `MoaiGrade` · `MoaiLabel` · `MoaiLabelSig` · `MoaiLabelJson`(+조각) · `MoaiBodyChars`만 쓴다. `MoaiDecidedAt` · `MoaiPolicyVersion` · `MoaiPolicyItem` · `MoaiKeyId` · `MoaiDocId` · `MoaiContentSha256`은 서명된 묶음 안에만 둔다. 읽는 쪽은 이 여섯 가지가 없으면 넘어가고, 있는데 다르면 지금처럼 위조로 본다 | Word 가 날짜처럼 생긴 `MoaiDecidedAt`을 날짜 형식으로 바꿔, 다시 읽은 값이 서명한 값과 달라졌다. 묶음에 같은 값이 있어 잃는 것이 없다 | 바뀐 날짜를 되돌려 견주기: Word 판 · 지역 설정마다 모양이 다를 수 있음. 비교를 느슨하게 하기: 손으로 고친 것을 놓침 |
| R6 | 묶음의 `content_sha256` · `doc_id`는 null, `review_status`는 `author_confirmed`, `request_id`는 확정 번호 | 작성 중 문서는 계속 바뀌어 본문 해시가 뜻이 없다. 스키마(bundle.py `LABEL_JSON_SCHEMA`)가 두 칸에 null을 허용하고 `review_status`는 문자열이면 된다 | 저장 때 해시: Office.js로 저장된 파일 바이트를 얻기 어렵고 저장마다 바뀜 |
| R7 | manifest는 **XML(애드인 전용) 형식**, 배포는 공유 폴더 카탈로그 또는 고객 관리자 중앙 배포. `GET /addin/word/manifest.xml`이 `ADDIN.PUBLIC_BASE_URL`로 틀을 채워 준다 | 망분리 사내망에서는 클라우드 관리 센터를 못 쓸 수 있다. 공유 폴더 카탈로그는 XML manifest만 받는다 | 통합(JSON) manifest: Microsoft 365 클라우드 배포가 전제 |
| R8 | 서버 HTTPS는 uvicorn `--ssl-certfile` · `--ssl-keyfile`(고객 사내 CA 인증서) 또는 앞단 역방향 프록시. 코드는 TLS를 직접 다루지 않고, `PUBLIC_BASE_URL`이 https인지만 검사한다 | Office는 HTTPS 작업창만 연다(개발용 localhost 예외). 시작 스크립트(`start-moai-decide.command`)는 고치지 않고 설치 안내에 적는다 | 서버 코드에서 인증서 읽기: 운영마다 방식이 달라 설정이 늘어남 |
| R9 | `office.js` 주소를 `ADDIN.OFFICE_JS_URL`로 바꿀 수 있게 하고, 작업창 HTML은 서버가 그 주소를 끼워 넣어 내보낸다. CSP `script-src`에도 그 출처를 넣는다 | 망분리 PC는 Microsoft CDN에 못 닿을 수 있다. 내부 사본 사용 가능 여부와 지원 범위는 시범 전에 확인한다(위험 표) | 작업창에 CDN 주소 고정: 망분리 고객에서 작업창이 빈 화면 |
| R10 | 작업창 보안 헤더는 `web_ui.SECURITY_HEADERS`를 본뜨되 `frame-ancestors 'none'`은 뺀다 | Office는 작업창을 내장 웹뷰 · iframe으로 띄운다. `frame-ancestors 'none'`이면 웹 Word 등에서 열리지 않는다 | 같은 헤더 재사용: 일부 환경에서 빈 작업창 |
| R11 | 인증은 기존 `X-API-Key` + 새 헤더 `X-Moai-Addin: 1`. 키는 작업창에서 한 번 넣고 `OfficeRuntime.storage` 대신 `localStorage`(애드인 출처별로 나뉨)에 둔다 | MD-037 화면과 같은 운영 방식. 로그인 연동은 고객 계정 체계를 알아야 해서 2단계(spec 질문 3) | 키를 작업창 파일에 박기: 누구나 읽음 |
| R12 | 지원 Word 판: `WordApi 1.3`이 되는 판만 단추를 켜고, 안 되면 "이 Word 판은 지원하지 않습니다"를 보인다(`Office.context.requirements.isSetSupported`). 고객 판(영구판 2016 · 2019 · 2021 · Microsoft 365)별 실측은 T004 | 공공기관에 영구판이 많고, 판마다 지원 요구 집합이 다르다 | 판 검사 없이 호출: 오래된 판에서 오류만 남 |

## Phase 1 Design

### data-model
```python
# src/server/addin_api.py (메모리)
@dataclass
class AddinRecommendation:
    recommendation_id:str      # 'rec-' + uuid4 hex
    request_id:str             # _classify_text 의 request_id
    code:str                   # 내용 판정 C|S|O
    final_grade:Optional[str]  # MD-044 상향이 있으면 그 등급
    probs:dict                 # {critical, secure, open}
    primary_reason:str         # 가린 뒤 글
    policy_item:str
    policy_version:Optional[str]
    engine_version:Optional[str]
    created_at:float           # time.time(), TTL 계산용
```
```sql
-- src/server/addin_store.py
CREATE TABLE IF NOT EXISTS addin_confirmations (
    confirm_id TEXT PRIMARY KEY,          -- 'cfm-…'
    recommendation_id TEXT NOT NULL,
    host TEXT NOT NULL,                   -- 'word' (2단계 'excel' · 'powerpoint' · 'outlook')
    recommended_grade TEXT NOT NULL,      -- final_grade 가 있으면 그것, 없으면 code
    recommended_probs TEXT NOT NULL,      -- JSON
    confirmed_grade TEXT NOT NULL,
    change TEXT NOT NULL,                 -- same | up | down
    reason TEXT,                          -- 하향 사유 (1~200자)
    author TEXT,                          -- 작업창에 적은 이름 (최대 64자)
    doc_name_hash TEXT,                   -- HMAC 앞 12자, 문서 이름 없으면 NULL
    policy_version TEXT,
    signed INTEGER NOT NULL,              -- 0 | 1
    written INTEGER,                      -- 문서 속성 기록 결과 NULL(아직) | 0 | 1
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_addin_confirmations_created ON addin_confirmations(created_at);
```

### 설정 계약
`config/settings.yaml`
```yaml
#----------------------------------------------------------------------
# [bong][2026-12-30] MD-046 Word 작성 시점 등급 권고 애드인 (src/server/addin_api.py · addin/word/)
#   => 켜면 /addin/word/taskpane.html · manifest.xml 을 내보내고 /addin/classify · /addin/confirm 을 받는다
#   => Office 는 HTTPS 작업창만 연다. 서버를 사내 인증서로 HTTPS 로 띄우거나 앞단 프록시를 둘 것
#----------------------------------------------------------------------
ADDIN:
  ENABLED: false                  # true 여야 /addin/* 가 열림 (false 면 404)
  PUBLIC_BASE_URL: ""             # PC 에서 보이는 서버 주소 (https://… , 개발은 https://localhost:9100). manifest 에 들어감
  ADDIN_ID: ""                    # manifest Id (GUID). 비면 시작 때 경고, 고객마다 한 번 정해 바꾸지 않음
  OFFICE_JS_URL: "https://appsforoffice.microsoft.com/lib/1/hosted/office.js"   # 망분리면 내부 사본 주소
  MAX_SEND_CHARS: 20000           # 작업창이 보내는 본문 앞 글자 수 (TEXT_API.MAX_INPUT_CHARS 이하)
  RECOMMENDATION_TTL_SEC: 1800    # 권고를 기억하는 시간. 지나면 확정 410
  MAX_RECOMMENDATIONS: 5000       # 메모리에 두는 최대 권고 수 (넘으면 오래된 것부터 버림)
  REQUIRE_SIGNATURE: true         # true 면 LABEL.KEYS 가 없을 때 확정 503
  DOWNGRADE_REASON_REQUIRED: true # 권고보다 낮게 확정하면 사유 필수
  RECHECK_CHANGE_RATIO: 0.3       # 확정 뒤 본문 글자 수가 이만큼 바뀌면 다시 확인 안내 (작업창 계산)
  KEEP_DAYS: 365                  # 확정 기록 보관 일수 (0 이면 지우지 않음)
  LIST_LIMIT: 1000                # /addin/confirmations 한 번에 돌려줄 최대 건수

EVIDENCE_REDACT:
  CHANNELS:
    addin: redact                 # [bong][2026-12-30] MD-046 Word 작업창 응답 (빠지면 redact)
```
검사(`security.validate_addin_settings`): `PUBLIC_BASE_URL`이 `https://`가 아니면(호스트가 localhost · 127.0.0.1이면 예외) · `MAX_SEND_CHARS > TEXT_API.MAX_INPUT_CHARS` · `OFFICE_JS_URL`이 https가 아니면 → 시작 로그에 까닭을 남기고 애드인만 끈다(서버는 뜸, FR-014).

### API 계약
모든 `/addin/*`는 `ADDIN.ENABLED`가 아니면 404. 화면 틀(`/addin/word/taskpane.html` · `.js` · `.css` · 아이콘 · `manifest.xml`)은 API 키 없이 열리고, 나머지는 `X-API-Key`(전역 검사) + `X-Moai-Addin: 1`이 있어야 한다(없으면 403). 키가 빈 서버면 localhost 요청만(MD-037 `check_access`와 같은 규칙).

`GET /addin/word/config` — 화면이 처음 읽는 값(자료 없음): `{needs_key, max_send_chars, recheck_change_ratio, downgrade_reason_required, labels}`. API 키 없이 열림(MD-037 `/ui/config`와 같음).

`POST /addin/classify`
```json
// 요청
{"text": "<본문 앞 20,000자>", "sent_chars": 20000, "body_chars": 35120, "doc_name": "보고서.docx"}
// 응답 200
{"recommendation_id": "rec-3f…", "request_id": "…", "code": "S", "final_grade": null,
 "probs": {"critical": 0.06, "secure": 0.82, "open": 0.12}, "confidence": 0.82,
 "primary_reason": "개인정보 포함", "detail": "…", "keywords": ["[주민등록번호 1건 가림]"],
 "policy_item": "5~8", "truncated": true, "judged_chars": 1500, "sent_truncated": true,
 "secrets": [], "display": null, "redaction": {"applied": true, "reason": "grade"},
 "policy_version": "sha256:…", "cached": false, "elapsed_ms": 431}
```
오류는 `_classify_text`의 오류 코드 · HTTP 상태를 그대로 넘긴다(`TEXT_EMPTY` 400 · `TEXT_TOO_LONG` 413 · `BUSY` 503 + Retry-After · `MODEL_TIMEOUT` 504). `doc_name`은 해시로만 쓰고 응답 · 로그에 다시 내지 않는다. 내부에서는 `TextClassifyRequest(text=…, context=TextContext.OFFICE, include_spans=False)`로 부른다.

`POST /addin/confirm`
```json
// 요청
{"recommendation_id": "rec-3f…", "confirmed_grade": "O", "reason": "공개 예정 보도자료 초안", "author": "홍길동"}
// 응답 200
{"confirm_id": "cfm-…", "change": "down", "signed": true,
 "properties": {"MoaiGrade": "O", "MoaiLabel": "open", 
                "MoaiLabelSig": "…", "MoaiLabelJson": "{…}"}}
```
410 `RECOMMENDATION_EXPIRED` · 422 `REASON_REQUIRED`(하향인데 사유 없음) · 422 등급 값 틀림 · 503 `LABEL_KEY_MISSING`(`REQUIRE_SIGNATURE`이고 키 없음). 묶음은 `build_label_bundle`에 넣을 결과 dict(`status: success`, `request_id=confirm_id`, `final_grade=확정 등급`, `probs`, `rationale.policy_item`, `policy_version`, `engine_version`, `created_at`, `review_status: author_confirmed`, `doc_id`·`content_sha256` None)를 만들어 그대로 서명한다.

`POST /addin/confirm/{confirm_id}/written` — `{"written": true}` 또는 `{"written": false, "error": "readonly"}`. 확정 기록의 `written`만 고친다.

`POST /addin/label/verify` — `{"properties": {Moai*…}}` → `{"grade": "S", "decided_at": "…", "signature": "valid|invalid|unknown_key|none"}`. 안에서 `verify_bundle`과 MD-039 `_moai_label`과 같은 '보이는 속성 비교'를 한다.

`GET /addin/confirmations?since&until&change&author&limit` — 최근 순 목록(원문 · 이름 원문 없음, `doc_name_hash`만).
`GET /addin/confirmations/stats?since&until` — `{total, by_change{same,up,down}, matrix{"S>O": 2, …}, signed, written_failed}`.

### 작업창 흐름 (`addin/word/taskpane.js`)
1. `Office.onReady` → `isSetSupported("WordApi", "1.3")` 아니면 안내만. 키가 필요하면(`/addin/word/config`의 `needs_key`) 키 입력 칸.
2. 열릴 때: `context.document.properties.customProperties` 읽기 → `Moai*`가 있으면 `/addin/label/verify` → "확정 등급 S · 날짜 · 서명 확인됨". `MoaiBodyChars`(작업창이 쓰는 보조 속성, 서명 밖)와 지금 글자 수를 `grade_view.changeRatio`로 견줘 다시 확인 안내.
3. '등급 확인': `body.load("text")` → 앞 `MAX_SEND_CHARS`자 → `/addin/classify` → 등급 · 확률 막대 · 근거 · 잘림 안내. 등급 이름은 `display.labels`가 있으면 그것.
4. 등급 고르기 → `grade_view.isDowngrade`면 사유 칸 필수 → `/addin/confirm` → 받은 `properties`를 `customProperties.add(name, value)`로 쓰기(R5 결과에 따라 `grade_view.splitLongValue`) → `context.sync()` → `/addin/confirm/{id}/written`.
5. 본문 원문은 변수에만 두고, 콘솔 · localStorage에 남기지 않는다.

### quickstart (검증 절차)
1. 사내 CA(시험은 openssl 자체 서명)로 인증서를 만들고 맥북 키체인에 믿음으로 넣는다.
2. `settings.yaml` `ADDIN.ENABLED: true`, `PUBLIC_BASE_URL: "https://localhost:9100"`, `LABEL.ENABLED: true` · `KEYS` 설정.
3. `uvicorn src.server.app:app --host 127.0.0.1 --port 9100 --ssl-certfile cert.pem --ssl-keyfile key.pem`
4. `curl -k https://localhost:9100/addin/word/manifest.xml -o manifest.xml` → Word 사이드로드(맥: `~/Library/Containers/com.microsoft.Word/Data/Documents/wef`에 복사, Windows: 공유 폴더 카탈로그).
5. 합성 개인정보 문서를 열어 '등급 확인' → 등급 · 확률 · 가린 근거 확인 → S 확정 → 저장 → `python -c "from src.label.reader import …"`로 `signature: valid` 확인.
6. `.venv/bin/python -m unittest tests.test_addin` · `node --test tests/addin/` 통과. `ENABLED: false`로 되돌려 `tests.test_text_api tests.test_web_ui tests.test_label tests.test_existing_labels tests.test_evidence_redact tests.test_policy_version` 통과(SC-005).
7. 로그 · DB에서 합성 문장 grep 0줄(SC-003).

## Complexity Tracking
| 항목 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| `/addin/classify` 입구 따로 둠 | 가림 · 권고 번호가 필요하고 기존 `/classify/text` 모양을 지켜야 함 | `/classify/text` 직접 호출: 근거 가림이 안 걸림 |
| 권고 메모리 TTL | 위조 라벨 방지 | 작업창 값 서명: 위조 가능 |
| 새 표 `addin_confirmations` | 확정 기록은 판정 결과가 아니고 원문도 없다 | `classify_results`에 넣기: 통계 · 재분류 대상과 섞임 |
| 작업창 순수 함수 node 시험 | JS 분기(하향 · 나누기 · 비율)가 서명 검증에 직접 영향 | 손 점검만: 회귀를 못 잡음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 망분리 PC가 Microsoft CDN `office.js`에 못 닿아 작업창이 빈 화면 | `ADDIN.OFFICE_JS_URL`로 내부 사본 주소를 쓰게 함. 내부 사본의 지원 여부 · 갱신 방식은 시범 전 고객 환경에서 확인(T004). 안 되면 시범 대상을 인터넷 허용 단말로 좁힘 |
| HTTPS 인증서를 PC가 믿지 않아 작업창이 안 열림 | 고객 사내 CA 인증서 사용을 선행 조건으로 설치 안내에 적음. `PUBLIC_BASE_URL` https 검사(FR-014) |
| 고객 Word 판이 `WordApi 1.3`을 지원하지 않음 | 판 검사 후 안내(R12). 판별 실측표를 설치 안내에 둠 |
| 사용자 지정 속성 값 길이 한도로 `MoaiLabelJson`이 잘림 → 서명 실패 | T003 실측 → 나눠 쓰기 + `reader.py` 이어 붙이기, SC-002로 검증 |
| 작업창 JS 조작으로 위조 라벨 | 서버 기억 권고로만 서명(R4), 보이는 속성 비교로 손 고침 탐지(MD-039 규칙) |
| API 키가 PC 브라우저 저장소에 남음 | 키 대신 애드인 전용 키를 따로 두는 안은 2단계. 1단계는 MD-037과 같은 운영 수준임을 설치 안내에 적음 |
| 본문 전송이 잦아 서버가 `BUSY` | 단추를 누를 때만 보냄(FR-002), `Retry-After` 존중, 같은 글은 텍스트 캐시 적중 |
| 판정이 앞 1,500자만 봐서 뒤쪽 민감 내용을 놓침 | `truncated` 안내, 비밀값은 MD-044가 보낸 글 전체를 훑음. 긴 문서 구간 판정(MD-026)은 저장 시점 문서 판정이 맡음 |
| 작성자가 습관적으로 하향 확정 | 사유 필수 · `change=down` 집계 · 저장 시점 MD-039 대조. 막을지는 spec 질문 2 |

## 구현하면서 달라진 점 (2026-12-30)
- R5: Microsoft 문서([Word.CustomProperty](https://learn.microsoft.com/en-us/javascript/api/word/word.customproperty))에 데스크톱 Word 는 문자열 값을 255자(UTF-16)에서 자른다고 적혀 있다. 실측(T003) 전이지만 나눠 쓰기로 정했다. 한 조각은 250자다.
- 나누기는 작업창이 아니라 서버(`src/label/writer.py` `split_long_properties`)가 한다. 읽기는 `join_long_properties` 를 MD-039 와 `/addin/label/verify` · `read_copy_properties` 가 함께 쓴다. 그래서 `grade_view.splitLongValue` 는 없다.
- 작업창은 쓰기 전에 옛 `Moai*` 속성을 모두 지우고, 쓴 뒤 다시 읽어 값이 같은지 본다.
- JS 시험은 `node` 가 없으면 맥의 `jsc` 로 돈다. 그래서 `node --test` 대신 `node tests/addin/test_grade_view.mjs` 다.
- `frame-ancestors` 는 빼고 나머지 보안 헤더는 유지했다. 진짜 office.js 의 사용 기록 전송 창은 이 헤더가 막는다.
- 문서 이름은 서버에서 해시 12자로만 남긴다.
