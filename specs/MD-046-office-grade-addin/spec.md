# Feature Specification: 워드 작성 시점 등급 권고 애드인 (Office · Outlook)

- **Feature ID**: MD-046 · **폴더**: `specs/MD-046-office-grade-addin/`
- **작성일**: 2026-12-30 · **상태**: 서버 · 작업창 구현 끝 (2026-12-30, 기본 꺼짐). 진짜 윈도우 Word 첫 시험에서 1 ~ 4 · 7번 정상, 5 · 6번(확정 기록 · 다시 열기) 실패 → 원인 고침, **진짜 Word 재시험 남음(T033)**. T003 · T004 · T018 과 시범(SC-006) 남음. 열린 질문 3개는 1단계 기본값(원문 저장 안 함 · 사유만 받고 허용 · 작성자가 적은 이름)으로 만듦
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-046
- **선행**: MD-014(짧은 글 판정 `/classify/text`) · MD-002(등급 라벨 규격 `moai.label/v1` · `Moai*` 문서 속성) · MD-038(판정 근거 가림) · MD-044(비밀값 탐지 · 가림) · MD-039(파일에 붙은 라벨 읽기) · 사내망 HTTPS 인증서와 애드인 배포(중앙 배포 또는 사이드로드)
- **입력(백로그 원문 요약)**: Word · Excel · PowerPoint · Outlook 작업창 애드인이 작성 중인 본문을 moai_decide 짧은 글 판정 API로 보내 등급 · 확률 · 근거를 보여 주고, 작성자가 확정한 등급을 문서 속성에 기록한다. 저장 · 발송 전에 등급이 정해지므로 사후 재분류와 검토 부담이 줄고, 사용자 확정 등급이 학습 자료로 쌓인다. 근거: Digital Guardian 사용자 주도 분류(Office 내장), Fortra Data Classification Suite(구 Titus) 작성 시점 분류, Purview 권장 라벨. 구현 방안: Office.js 작업창 애드인(manifest + 작업창) → 본문 발췌를 `/classify/text`(MD-014)로 → 등급 · 확률 · 근거(MD-038 비노출) 표시 → 확정하면 Office 사용자 지정 문서 속성에 MD-002 규격으로 기록 + 감사 기록. Outlook은 OnMessageSend로 C/S 발송 경고. 한글(HWP)은 Office.js가 없어 문서중앙화 저장 시점 판정으로 보완. 중 · 중 · 6~10MD.
- **검토 반영(2026-12-30)**: 조건부 권장, 6~10MD. 조건은 사내망 HTTPS와 중앙 배포다.
  - 1단계는 **Word 작업창 하나**다: 본문 발췌 → 등급 · 확률 · 근거 표시 → 문서 속성 기록.
  - Outlook 발송 경고 · Excel · PowerPoint는 2단계다. 한글(HWP)은 지원하지 않는다(범위 밖).
  - 코드에서 확인한 사실:
    - 짧은 글 판정은 `src/server/app.py`의 `POST /classify/text`(6961행) → `_classify_text`(6773행)에 있다. 원문은 `TEXT_API.MAX_INPUT_CHARS`(기본 20,000자)까지 받고, LLM에는 앞 `JUDGE_MAX_CHARS`(0이면 `LIMITS.MAX_DOC_CHARS` 1,500자)만 넣는다. 제한 시간은 `TIMEOUT_SEC` 3초, 동시 2건, 넘으면 `BUSY`(503)다. 원문은 저장하지 않는다(`SAVE_RESULTS: false`).
    - MD-038 근거 가림(`src/server/evidence_redact.py`의 `redact_result`)은 채널이 `response · jobs · callback · results_api · web_ui · mcp` 여섯 개뿐이다. **`/classify/text` 응답에는 걸리지 않는다**(결과 모양이 `rationale`이 아닌 평평한 칸이라). 비밀값만은 MD-044가 따로 가린다.
    - 인증은 앱 전역 의존성 `_verify_api_key`(313행, 헤더 `X-API-Key`, `SECURITY.API_KEY`가 비면 검사 안 함)뿐이다. CORS 설정은 없다. 서버는 `uvicorn … --port 9100`으로 HTTP만 연다(TLS 설정 없음).
    - 정적 화면을 서버가 내보내는 틀은 MD-037 `src/server/web_ui.py`(`STATIC_FILES`, `OPEN_PATHS`, `SECURITY_HEADERS`, `check_access`)에 있다.
    - MD-002 문서 속성 이름은 `src/label/writer.py`의 `build_copy_properties`(`MoaiGrade` · `MoaiLabel` · `MoaiPolicyItem` · `MoaiDocId` · `MoaiContentSha256` · `MoaiPolicyVersion` · `MoaiDecidedAt` · `MoaiKeyId` · `MoaiLabelSig` · `MoaiLabelJson`)이고, 서명은 `src/label/bundle.py`의 `sign_bundle`(HMAC-SHA256, `LABEL.KEYS`)이다. MD-039 `src/label/reader.py`가 이 속성을 읽고 서명을 확인한다.
    - `src/server/audit_store.py` · `audit_api.py`는 MD-012 **등록부 점검** 저장소라, 작성자 확정 기록을 넣을 곳이 아니다. 저장소에 Office.js 애드인 · manifest는 없다.

## User Scenarios & Testing

### User Story 1 — 쓰는 중에 작업창에서 등급 권고를 본다 (Priority: P1) 🎯 MVP

작성자는 보고서를 다 쓰고 문서중앙화에 올린 뒤에야 등급을 아는 대신, 쓰는 중에 Word 옆 작업창에서 "이 문서는 S등급으로 보입니다"를 보고 싶다. 확률과 근거 한 줄이 같이 나와야 믿을 수 있다. 근거에 주민번호 같은 값이 그대로 보이면 안 된다.

**Why this priority**: 작성 시점 권고가 이 기능의 핵심 가치다. 서버 판정은 이미 있으니, 작업창 하나와 서버의 작은 입구만으로 혼자서도 쓸 수 있다.

**Independent Test**: 시험용 Word에 사이드로드한 작업창에서 합성 개인정보가 든 문서를 열고 '등급 확인'을 누른다. 등급 · 확률 · 근거가 보이고, 서버 응답 · 로그에 원문이 없으며, 근거 값이 가려졌는지 본다. 자동 시험은 서버 입구(`/addin/classify`)를 HTTP로 불러 확인한다.

**Acceptance Scenarios**:
1. **Given** 애드인이 켜져 있고 작성자가 '보고서.docx'에 개인정보가 든 본문을 쓰고 있다. **When** 작업창에서 '등급 확인'을 누른다. **Then** 작업창에 "등급 S (0.82) · 근거: 개인정보 포함"처럼 판정 등급, 그 등급의 확률, 주 근거 한 줄, 세 등급 확률 막대가 보인다. 문서는 바뀌지 않는다.
2. **Given** `EVIDENCE_REDACT.ENABLED: true`이고 판정이 C다. **When** 권고를 받는다. **Then** 근거의 주민번호 · 이름 같은 값은 "[주민등록번호 1건 가림]"처럼 유형 · 개수로 바뀌어 나온다. 등급 · 확률은 그대로다.
3. **Given** 본문이 `ADDIN.MAX_SEND_CHARS`보다 길다. **When** '등급 확인'을 누른다. **Then** 앞부분만 보내고 작업창에 "앞 20,000자만 보냈습니다"를 알린다. LLM이 앞 1,500자만 봤으면 그 사실도 알린다(`truncated`).
4. **Given** 서버가 바쁘거나(`BUSY`) 3초를 넘겼다(`MODEL_TIMEOUT`). **When** 권고를 받는다. **Then** 작업창은 "잠시 뒤 다시 눌러 주세요"를 보이고 등급을 지어내지 않는다. 문서 작성은 막지 않는다.
5. **Given** 애드인 기능이 꺼져 있다(`ADDIN.ENABLED: false`). **When** 아무 요청이 온다. **Then** `/addin/*`는 404이고, `/classify/text` 등 기존 API 응답 · 정책 지문은 지금과 같다.

---

### User Story 2 — 작성자가 등급을 확정하면 문서 속성에 서명된 라벨이 남는다 (Priority: P2)

작성자는 권고를 보고 등급을 고른 뒤 '확정'을 누른다. 그러면 문서 안에 등급이 남아, 문서중앙화 · 반출 검사 같은 다른 시스템과 moai_decide가 나중에 그 등급을 읽을 수 있어야 한다. 보안 담당자는 누가 언제 어떤 권고를 받고 무엇으로 확정했는지 원문 없이 기록으로 보고 싶다.

**Why this priority**: 확정이 문서에 남아야 사후 재분류가 줄어든다. 다만 권고 화면(US1)만으로도 가치가 있어서 두 번째다.

**Independent Test**: US1에서 받은 권고 번호로 `/addin/confirm`을 부른다. 돌아온 속성 묶음이 MD-002 서명 검증(`verify_bundle`)을 통과하는지, 확정 기록 표에 원문 없이 한 줄이 생기는지 본다. Word에서는 확정 뒤 저장한 docx를 MD-039 `read_existing_labels`로 읽어 `grade`와 `signature: valid`를 확인한다.

**Acceptance Scenarios**:
1. **Given** 권고가 S(0.82)다. **When** 작성자가 S로 '확정'한다. **Then** 문서 사용자 지정 속성에 `MoaiGrade=S`, `MoaiLabel=secure`, `MoaiLabelSig`, `MoaiLabelJson`이 기록된다. 확정 시각 · 정책 지문 · 키 이름은 서명된 `MoaiLabelJson` 안에만 있다. 이미 있던 다른 속성(예: MS 보안 라벨 `MSIP_Label_*`)은 그대로다.
2. **Given** 권고가 S다. **When** 작성자가 C로 올려 확정한다. **Then** 바로 기록되고, 확정 기록에 `change=up`이 남는다.
3. **Given** 권고가 S다. **When** 작성자가 O로 낮춰 확정하려 한다. **Then** 작업창은 사유 입력을 요구한다. 사유 없이는 확정하지 않는다. 사유를 넣으면 기록되고 확정 기록에 `change=down`과 사유가 남는다.
4. **Given** 권고 번호가 만료됐거나(`ADDIN.RECOMMENDATION_TTL_SEC`) 서버가 다시 시작됐다. **When** 확정한다. **Then** 410으로 거절하고 작업창은 "다시 확인한 뒤 확정해 주세요"를 보인다. 작업창이 보낸 확률 · 정책 값은 믿지 않는다(서버가 기억한 권고만 씀).
5. **Given** 확정한 docx를 저장해 문서중앙화에 올렸다. **When** moai_decide가 그 파일을 `/classify`로 판정하고 `EXISTING_LABEL.READ_MOAI`가 켜져 있다. **Then** `result.existing_labels`에 작성자 확정 등급이 `signature: valid`로 나오고, 판정과 다르면 MD-039 규칙대로 검토로 간다.

---

### User Story 3 — 다시 열면 확정 등급이 보이고, 관리자는 확정 기록을 모아 본다 (Priority: P3)

작성자는 문서를 다시 열었을 때 작업창에 "확정 등급 S (2026-12-30)"가 보이고, 본문을 많이 고친 뒤에는 다시 확인하라는 안내를 받고 싶다. 보안 담당자는 권고와 확정이 얼마나 일치하는지, 하향 확정이 몇 건인지 기간별로 보고 싶다.

**Why this priority**: 운영 품질(재확인 · 통계)을 올리지만, 확정 기록(US2)이 있어야 의미가 있다.

**Independent Test**: 확정 속성이 있는 docx를 Word에서 열어 작업창 첫 화면을 본다. `GET /addin/confirmations` · `GET /addin/confirmations/stats`를 불러 건수 · 일치율 · 하향 건수가 확정 기록과 맞는지 본다.

**Acceptance Scenarios**:
1. **Given** 문서에 `MoaiGrade=S`와 서명이 있다. **When** 작업창을 연다. **Then** "확정 등급 S · 2026-12-30 확정"이 먼저 보인다. 서명이 틀리면 "속성이 바뀌었습니다. 다시 확인해 주세요"를 보인다.
2. **Given** 확정 뒤 본문 글자 수가 `ADDIN.RECHECK_CHANGE_RATIO`(기본 0.3) 넘게 바뀌었다. **When** 작업창을 연다. **Then** "본문이 많이 바뀌었습니다. 다시 확인을 권합니다"를 보인다. 자동으로 다시 보내지는 않는다.
3. **Given** 하루에 확정 10건(일치 7 · 상향 1 · 하향 2)이 있다. **When** 그날로 `GET /addin/confirmations/stats`를 부른다. **Then** `total=10`, `by_change={same:7, up:1, down:2}`, 권고 등급 × 확정 등급 표가 나온다. 목록에는 원문 · 본문 해시가 없다.

### Edge Cases
- 본문이 비었거나 공백뿐이다: 서버의 `TEXT_EMPTY`를 그대로 받아 "판정할 글이 없습니다"를 보인다. 확정 단추는 숨긴다.
- 본문에 비밀번호 · 키가 있다(MD-044): 권고 응답의 `secrets`(유형 · 건수)를 "비밀번호 패턴 1건 발견"으로 보이고, 등급은 `final_grade`(상향된 등급)를 권고로 쓴다. 확정 기록에도 값은 남기지 않는다.
- 표 · 머리글 · 각주 · 메모: 1단계는 Word 본문(`body.text`)만 보낸다. 머리글 · 바닥글 · 메모 · 변경 추적 삭제 글은 보내지 않고 작업창에 "본문만 봅니다"라고 적는다.
- 그림 속 글자 · 붙인 개체: 보내지 않는다(범위 밖). 저장 뒤 문서중앙화 판정이 맡는다.
- 정책 프로파일(MD-028, 예: 영업비밀)을 쓰는 서버: 등급 이름은 응답의 `display.labels`(극비 · 대외비 · 일반)로 보인다. 속성 값은 여전히 C/S/O 코드다.
- 서명 키가 없다(`LABEL.KEYS` 비었음): `ADDIN.REQUIRE_SIGNATURE: true`면 확정을 503으로 거절하고 까닭을 알린다. `false`면 서명 없는 속성(`MoaiGrade` · `MoaiLabel`)만 쓰고 `signed=false`로 기록한다.
- Word가 속성 값의 형식을 바꾼다(날짜처럼 생긴 글 → 날짜): 바뀔 수 있는 값은 따로 쓰지 않는다. 그래도 쓴 값과 다시 읽은 값이 다르면 쓴 `Moai*` 속성을 지우고, 어긋난 속성의 이름만 보이며, `written=false`로 기록한다.
- 같은 문서를 두 번 확정한다: 속성은 마지막 확정으로 덮어쓰고, 확정 기록은 두 줄이 된다.
- 문서가 읽기 전용 · 보호 모드다: 속성 쓰기가 실패하면 작업창이 알리고, 서버 확정 기록은 `written=false`로 고친다(작업창이 결과를 다시 알림).
- 한글(HWP) · 웹 브라우저용 Word · 맥 Word: 1단계 범위 밖이다. HWP는 지원하지 않고 문서중앙화 저장 시점 판정으로 보완한다. 맥 Word는 개발 시험용으로만 쓴다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 Word 작업창 애드인(작업창 화면 + manifest)을 제공해야 한다. 작업창 파일과 manifest는 moai_decide 서버가 같은 주소(HTTPS)에서 내보낸다.
- **FR-002**: 작업창은 '등급 확인'을 누를 때만 본문을 보내야 한다(자동 · 주기 전송 없음). 보내는 글은 Word 본문 앞 `ADDIN.MAX_SEND_CHARS`자(기본 20,000, `TEXT_API.MAX_INPUT_CHARS` 이하)다.
- **FR-003**: 시스템은 애드인 전용 판정 입구를 두고, 판정은 MD-014 `/classify/text`와 같은 함수(캐시 · 동시 한도 · 제한 시간 · MD-044 비밀값 탐지 포함)로 해야 한다. 판정 규칙을 새로 만들지 않는다.
- **FR-004**: 애드인 응답은 판정 등급, 최종 등급(있으면), 세 등급 확률(logits), 주 근거 · 상세 근거, 근거 낱말, 잘림 여부, 비밀값 요약, 정책 지문, 권고 번호를 담아야 한다. 키워드 위치(spans)는 담지 않는다.
- **FR-005**: 애드인 응답의 근거에는 MD-038 가림을 새 채널 `addin`으로 적용해야 한다(`EVIDENCE_REDACT` 설정을 따름, 꺼져 있으면 지금 `/classify/text`와 같은 근거).
- **FR-006**: 시스템은 권고마다 권고 번호를 만들고, 등급 · 확률 · 정책 지문 · 주 근거를 서버 메모리에 `ADDIN.RECOMMENDATION_TTL_SEC` 동안 기억해야 한다. 확정은 이 권고 번호로만 받고, 작업창이 보낸 확률 · 정책 값은 쓰지 않는다.
- **FR-007**: 시스템은 확정 요청(권고 번호, 확정 등급, 사유, 작성자 이름)을 받아 MD-002 `moai.label/v1` 묶음을 서명하고, 문서에 쓸 `Moai*` 속성 목록을 돌려줘야 한다. 묶음의 `grade`는 확정 등급, `probs`는 권고 확률, `review_status`는 `author_confirmed`, `content_sha256` · `doc_id`는 null이다.
- **FR-008**: 확정 등급이 권고 등급(최종 등급 우선)보다 낮으면 사유(1~200자)를 반드시 받아야 한다(`ADDIN.DOWNGRADE_REASON_REQUIRED`, 기본 true). 1단계는 하향을 막지 않고 기록만 한다.
- **FR-009**: 작업창은 돌려받은 속성을 Word 문서 사용자 지정 속성에 써야 한다. `Moai`로 시작하지 않는 속성은 건드리지 않는다. 쓴 뒤 다시 읽어 그대로인지 확인하고, 다르면 쓴 것을 지운다. 쓰기 결과(성공 · 실패)를 서버에 알린다.
- **FR-010**: 시스템은 확정마다 원문 · 본문 해시 없이 확정 기록 한 줄(확정 번호, 권고 번호, 권고 등급 · 확률, 확정 등급, 변화 same|up|down, 사유, 작성자 이름, 문서 이름의 해시, 정책 지문, 서명 여부, 속성 기록 여부, 시각)을 결과 DB의 새 표에 남겨야 한다. `ADDIN.KEEP_DAYS`가 지나면 지운다.
- **FR-011**: 시스템은 확정 기록 목록과 집계(기간별 건수, 변화별 건수, 권고 × 확정 표)를 조회 API로 줘야 한다.
- **FR-012**: 작업창은 열릴 때 문서의 `Moai*` 속성을 읽어 확정 등급 · 확정 시각 · 서명 상태를 먼저 보여야 한다. 서명 확인은 서버(`verify_bundle`)가 한다.
- **FR-013**: 작업창 파일 · manifest 주소는 API 키 없이 열리되(화면 틀뿐), 판정 · 확정 · 조회는 기존 `X-API-Key` 검사와 애드인 표시 헤더(`X-Moai-Addin: 1`)를 모두 통과해야 한다. API 키가 비어 있으면 같은 컴퓨터(localhost)에서 온 요청만 받는다(MD-037 규칙과 같음).
- **FR-014**: 시스템은 `ADDIN.PUBLIC_BASE_URL`이 `https://`가 아니거나(localhost 제외), `MAX_SEND_CHARS`가 `TEXT_API.MAX_INPUT_CHARS`보다 크면 시작 때 애드인을 끄고 까닭을 로그에 남겨야 한다.
- **FR-015**: 기능이 꺼져 있으면(`ADDIN.ENABLED: false`, 기본) 기존 API 응답 · 정책 지문 · 텍스트 캐시 키가 지금과 같아야 한다.
- **FR-016**: 로그 · 확정 기록 · 오류 응답 어디에도 본문 원문이나 그 일부를 남기면 안 된다(MD-014 FR-007과 같은 원칙).

### Key Entities
- **AddinRecommendation**(메모리): recommendation_id, request_id, code, final_grade, probs, primary_reason(가린 것), policy_version, display_labels, created_at. 원문 없음. TTL이 지나면 사라짐.
- **AuthorConfirmation**(새 표 `addin_confirmations`): confirm_id, recommendation_id, recommended_grade, recommended_probs, confirmed_grade, change(same|up|down), reason, author, doc_name_hash, policy_version, signed, written, host(`word`), created_at.
- **AddinLabelProperties**: 문서에 쓸 `Moai*` 속성 이름 → 값. 이름 · 서명 방식은 MD-002를 따름.

## Success Criteria
- **SC-001**: 서버 시험에서 `/addin/classify` 응답의 등급 · 확률이 같은 글을 `/classify/text`로 보낸 결과와 100% 같다(합성 글 50건, 가짜 LLM 서버).
- **SC-002**: 확정으로 받은 속성을 docx에 써 넣은 시험 파일 30건을 MD-039 `read_existing_labels`로 읽으면 30건 모두 `signature: valid`이고 등급이 확정 등급과 같다.
- **SC-003**: 시험 중 생긴 응답 · 로그 · 결과 DB(`addin_confirmations`, `classify_results`) · 가드 기록에서 합성 본문 문장과 합성 개인정보 값이 0건 검색된다.
- **SC-004**: 맥북 가짜 LLM 기준 '등급 확인' 단추부터 작업창 표시까지 p95가 서버 `/classify/text` p95 + 1초 이하다(작업창 쪽 지연 1초 이하). 실제 모델 지연은 사내 시범에서 따로 잰다.
- **SC-005**: 기능이 꺼져 있을 때 기존 `tests/test_text_api.py` · `test_web_ui.py` · `test_label.py` · `test_existing_labels.py` · `test_evidence_redact.py` · `test_policy_version.py`가 모두 그대로 통과한다.
- **SC-006**: 사내 시범(작성자 10명 이상, 2주)에서 확정 기록의 권고 · 확정 일치율과 하향 건수를 집계 API로 낼 수 있다(수치 목표는 시범 뒤 정함).

## Assumptions
- 1단계 대상은 Windows용 Microsoft 365 · 영구판 Word(작업창 애드인과 사용자 지정 속성 API를 지원하는 판)다. 지원 판의 정확한 범위는 plan의 Research에서 실측으로 정한다.
- 고객 PC는 moai_decide 서버 주소에 HTTPS로 닿고, 서버 인증서는 고객 사내 CA가 발급해 PC가 믿는다.
- 애드인 배포는 고객 관리자가 한다(공유 폴더 카탈로그 또는 중앙 배포). moai_decide는 manifest 파일과 설치 안내만 준다.
- 작성자 이름은 작업창에 적은 대로 믿는다(MD-037 웹 화면과 같음). 로그인 · SSO는 1단계에 없다.
- 확정 기록에 원문을 두지 않으므로, "확정 등급이 학습 자료로 쌓인다"는 1단계에서는 등급 · 확률 쌍(보정 · 문턱 조정용)까지다.
- Excel · PowerPoint · Outlook(OnMessageSend 발송 경고) · 승인 흐름 연결은 2단계다. 한글(HWP)은 지원하지 않는다.

## Open Questions
- [NEEDS CLARIFICATION: 확정 등급을 모델 학습 자료로 쓰려면 본문 발췌가 필요합니다. 1단계처럼 원문을 저장하지 않고 등급 · 확률만 남길까요, 아니면 작성자 동의를 받아 앞 N자 발췌를 별도 보관소에 남길까요?]
- [NEEDS CLARIFICATION: 작성자가 권고보다 낮게 확정(하향)할 때, 1단계처럼 사유만 받고 허용할까요, C → O 같은 두 단계 하향은 막을까요, 아니면 MD-003 검토 · 승인으로 보낼까요?]
- [NEEDS CLARIFICATION: 확정 기록의 '누가'를 작업창에 적은 이름으로 둘까요, 아니면 Office 로그인 계정(사내 계정)을 받아야 할까요? 사내 계정을 쓰려면 고객의 계정 연동 방식(AD · SSO)을 알아야 합니다.]
