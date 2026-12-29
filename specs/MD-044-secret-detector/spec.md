# Feature Specification: 인증정보 · 암호키 노출 탐지기

- **Feature ID**: MD-044 · **폴더**: `specs/MD-044-secret-detector/`
- **작성일**: 2026-12-29 · **상태**: 구현 · 측정 끝 (2026-12-29). 고객 실제 문서 확인 남음
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬, 2026-12-29 확인)
- **백로그 ID**: MD-044
- **선행**: MD-038(근거 가림 · `src/server/sensitive_types.py`) · MD-014(짧은 글 판정 API) · MD-029(에이전트 등급 가드) · MD-003(트리아지 · 검토 흐름)
- **입력(백로그 원문 요약)**: 문서 · 설정 파일 · 메일 · 짧은 글에 섞인 비밀번호, 개인키(PEM), 클라우드 접근키, 토큰을 정규식 · 형식 검증 · 엔트로피로 결정적으로 찾는다. 찾으면 정책에서 정한 등급(기본 S, 검토) 이상으로 올리고, 근거는 가린 형태로 남긴다. 근거: Thales CipherTrust DDC는 AES 키 · 인증 비밀값 · SSH 키 등 비밀값 30종 이상을 전용 유형으로 탐지한다. moai_decide classifier에는 비밀값 탐지가 없다(2026-12-29 경쟁력 보고서). 하 · 중 · 3~4MD.
- **검토 반영(2026-12-29)**: 개발 권장, 3~4MD.
  - 1단계는 **PEM 개인키, AWS · GCP 키 형식, JWT, '비밀번호:' 패턴**만 다룬다. 기본 동작은 S로 올리고 검토로 보내는 것이다. 근거는 MD-038 방식으로 가리고, `/classify/text`(MD-014)에도 같이 적용한다.
  - 코드에서 확인한 사실:
    - `src/classifier/`에는 llm · vlm · taxonomy · doc_type 등 판정기만 있고, 비밀값 규칙(PEM 헤더 · AKIA · JWT)이나 엔트로피 검사는 없다. `secret`이라는 말은 `settings.yaml`의 `CALLBACK_SECRET` · `HASH_SECRET` 설정에만 나온다.
    - 규칙으로 값을 찾는 틀은 이미 `src/server/sensitive_types.py`(주민번호 · 카드 · 계좌 · 인명, `SensitiveMatch.value`를 repr에서 뺌)에 있고, 가림은 `src/server/evidence_redact.py`(MD-038)에 있다.
    - 최종 등급을 올리는 단계는 `src/server/app.py`의 `_apply_detector_grade` → `_apply_fewshot_grade` → `_g_fingerprint.apply_grade`로 이어진다(트리아지 앞). 트리아지 사유는 `src/server/triage.py`의 `decide_review_status`에서 정한다.

## User Scenarios & Testing

### User Story 1 — 문서 속 비밀값을 찾아 S로 올리고 검토로 보냄 (Priority: P1) 🎯 MVP

보안 담당자는 서버 이관 메모, 설정 파일, 작업 보고서처럼 겉보기에는 평범한 업무 문서에 비밀번호나 키가 섞여 있으면, 내용 판정이 O로 나와도 S 이상으로 올라가기를 원한다. 근거에는 "비밀번호 패턴 1건"처럼 **무엇을 찾았는지만** 남고, 값은 어디에도 보이지 않아야 한다.

**Why this priority**: 비밀값은 법령 조문 판정만으로는 놓치기 쉬운 고위험 정보다. 하나만 새도 시스템 전체 침해로 이어질 수 있다. 결정적 규칙이라 모델 없이 근거가 분명하고, 혼자서도 가치를 낸다.

**Independent Test**: 합성 비밀값이 든 txt · docx · hwpx 문서를 `/classify`에 넣는다. 응답의 `final_grade`가 S 이상이고, `review_reason`이 `secret_detected`이며, `result.secrets`에 유형과 건수가 있는지 본다. 응답 · DB · 로그 어디에도 원래 값이 없는지 grep으로 확인한다.

**Acceptance Scenarios**:
1. **Given** 기능이 켜져 있고 '서버이관_작업메모.txt'에 `DB 비밀번호: <합성 값 10자>` 한 줄이 있다. **When** 분류한다. **Then** 내용 판정 `code`는 O 그대로 두고, `final_grade`=S, `grade_source`=`secret`, `review_status`=`needs_review`, `review_reason`=`secret_detected`가 된다. `result.secrets`=[{type: `password_assignment`, label_ko: "비밀번호 패턴", count: 1, grade: S}]가 나온다.
2. **Given** 문서에 `-----BEGIN … PRIVATE KEY-----` 머리줄로 시작하는 합성 개인키 블록이 있다. **When** 분류한다. **Then** `private_key_pem` 1건으로 S 이상이 되고, 근거 상세에 "개인키(PEM) 1건"만 적힌다.
3. **Given** 내용 판정이 이미 C인 문서에 비밀값이 있다. **When** 분류한다. **Then** 등급은 C를 유지한다(하향 없음). `result.secrets`는 남고, 검토 사유는 더 위험한 사유가 있으면 그것을 따른다.
4. **Given** 모델이 근거 키워드로 비밀값 문자열을 그대로 돌려준다. **When** 응답을 만든다. **Then** `rationale.keywords` · `detail` · 발췌에 있는 그 값은 `****`(유형 표시)로 바뀌어 나가고 저장된다. 이 동작은 `EVIDENCE_REDACT.ENABLED`와 상관없이 일어난다.
5. **Given** 기능이 꺼져 있다. **When** 같은 문서를 분류한다. **Then** 응답 · 정책 지문(policy_version) · 트리아지 결과가 지금과 똑같다.

---

### User Story 2 — 짧은 글 판정과 에이전트 가드에도 같은 탐지 (Priority: P2)

AI 게이트웨이나 에이전트가 외부 모델에 보내려는 프롬프트에 키나 비밀번호가 섞여 있으면 `/classify/text`가 바로 알려 주기를 원한다.

**Why this priority**: 키 유출은 문서보다 붙여 넣기 · 프롬프트로 더 자주 일어난다. MD-014 · MD-029 경로를 재사용하면 작은 작업으로 넓은 효과를 얻는다.

**Independent Test**: `/classify/text`에 합성 JWT가 든 짧은 글을 보내 `secrets`와 상향된 등급을 확인한다. MCP 도구(`src/server/mcp_server.py`)에서도 같은 결과가 나오는지 본다.

**Acceptance Scenarios**:
1. **Given** 텍스트 API가 켜져 있다. **When** "이 토큰으로 호출해 줘: <합성 JWT>"를 판정한다. **Then** 응답에 `secrets`=[{type: `jwt`, count: 1}]가 있고, 등급은 S 이상이며, `review_reason`은 `secret_detected`이고, 응답 어디에도 토큰 원문이 없다.
2. **Given** 같은 글을 두 번 보낸다. **When** 두 번째 요청이 캐시에서 나온다. **Then** 캐시 결과에도 `secrets`가 같게 들어 있다(캐시에 값은 없음).
3. **Given** 에이전트 가드(`AGENT_GUARD`)가 observe 모드다. **When** 비밀값이 든 글을 판정한다. **Then** 가드 기록에 등급과 비밀값 유형 · 건수만 남고 값은 남지 않는다.

---

### User Story 3 — 유형별 등급과 예외를 정책으로 조정 (Priority: P3)

고객 보안 담당자는 "개인키는 C, 비밀번호는 S"처럼 유형마다 등급을 정하고, 개발 교육 자료의 예시 키처럼 알려진 가짜 값은 예외로 두고 싶다.

**Why this priority**: 기본값만으로 MVP는 돌지만, 고객마다 위험도 판단이 다르고 교육 · 개발 문서에서 오탐이 생길 수 있다.

**Independent Test**: `config/cso_policy.yaml`의 `SECRET_RULES`에서 `private_key_pem: C`로 바꾸고 `POST /policy/reload`를 보낸 뒤, 같은 문서가 C로 올라가고 policy_version이 바뀌는지 본다.

**Acceptance Scenarios**:
1. **Given** `SECRET_RULES.private_key_pem.grade: C`. **When** 개인키가 든 문서를 분류한다. **Then** `final_grade`=C, `secrets[0].grade`=C가 된다.
2. **Given** 공식 문서의 예시 키 형식(끝이 `EXAMPLE`인 값 등)이나 `****` · `<비밀번호>` · `xxxx` 같은 자리 표시 값이 있다. **When** 분류한다. **Then** 탐지하지 않는다.
3. **Given** `SECRET_RULES.jwt.enabled: false`. **When** JWT가 든 글을 판정한다. **Then** JWT는 탐지하지 않고, 다른 유형은 그대로 탐지한다.

### Edge Cases
- 값이 이미 가려져 있다(`P****`, `●●●●`). 자리 표시로 보고 탐지하지 않는다(`sensitive_types.MASK_CHARS` 재사용).
- "비밀번호를 변경하세요", "비밀번호: 사내 규정에 따름"처럼 값이 아닌 설명 문장이다. 값 후보가 한글 낱말뿐이거나 6자 미만이면 버린다.
- 같은 키가 문서에 여러 번 나온다. 건수는 고유 값 기준으로 센다(값 대신 키 있는 해시로 비교하고, 해시는 저장하지 않음).
- 문서가 길어 LLM 판정은 앞부분만 봤다(MD-026 상한). 비밀값 탐지는 추출한 글 전체(`MAX_SCAN_CHARS` 상한 안)를 본다. 상한에 걸리면 `secrets_note: "truncated"`를 남긴다.
- 압축 · 메일 컨테이너(MD-011)의 하위 항목: 1단계는 하위 항목마다 같은 단계를 거치고, 부모는 하위 최고 등급 규칙을 그대로 따른다. [가정: 하위 항목도 `_classify_document` 경로를 탐]
- 이미지 · CAD · 동영상 · 음성: 1단계 범위 밖이다. OCR · STT 글 적용은 2단계에서 한다.
- 소스코드 파일(.py · .java)과 설정 파일(.env · .yaml · .json): `file_kind.DOCUMENT_EXTENSIONS`에 없는 확장자는 지금처럼 받지 않는다. 확장자 추가는 2단계에서 한다. 단, txt · md · csv · html은 1단계에서 다룬다.
- 탐지기에서 예외가 나도 내용 판정 결과는 저장해야 한다. 이때 `secrets_note: "error"`를 남긴다(`_apply_detector_grade`와 같은 원칙).

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 추출한 문서 글과 짧은 글에서 다음 유형을 규칙(정규식) · 형식 검증 · 엔트로피로 찾아야 한다: `private_key_pem`(PEM 개인키 머리줄), `aws_access_key`(AWS 접근키 ID 형식, 근처에 비밀 접근키 이름이 있으면 함께), `gcp_api_key`(GCP API 키 형식), `gcp_service_account`(서비스 계정 JSON의 개인키 칸), `jwt`(세 조각 base64url이고 머리 조각이 `alg`를 가진 JSON), `password_assignment`(password · passwd · pwd · 비밀번호 · 암호 · 패스워드 뒤 `:` · `=` 값). 판정에 LLM을 쓰지 않는다.
- **FR-002**: 시스템은 자리 표시 값(가림 글자, `<…>`, `xxxx`, `changeme`류)과 공식 예시 키를 버려야 한다. `password_assignment`는 값 길이 6자 이상, 한글 낱말만인 값 제외, 엔트로피 문턱(`MIN_ENTROPY`) 이상일 때만 인정한다.
- **FR-003**: 시스템은 찾은 유형마다 정책 등급(`SECRET_RULES`, 기본 S)을 정하고, 그것이 지금 최종 등급보다 높을 때만 `final_grade`를 올리고 `grade_source`=`secret`로 표시해야 한다. 내용 판정 `code` · `probs`는 바꾸지 않는다(하향 없음).
- **FR-004**: 시스템은 비밀값을 하나라도 찾으면, 더 위험한 사유가 없을 때 트리아지 사유 `secret_detected`로 검토에 보내야 한다(`TRIAGE.REVIEW_SECRET_DETECTED`, 기본 켬). 잠정 등급은 비밀값 등급 이상이어야 한다.
- **FR-005**: 시스템은 결과에 `secrets`=[{type, label_ko, count, grade, first_offset 또는 page}]만 남겨야 한다. 원래 값 · 값의 일부 · 값의 해시는 응답 · DB · 로그 · 콜백 · MCP · 웹 화면 어디에도 남기면 안 된다.
- **FR-006**: 시스템은 비밀값을 찾은 응답에서 `rationale.keywords` · `detail` · 발췌 · 구간 excerpt에 그 값이 있으면, `EVIDENCE_REDACT` 설정과 상관없이 `****(비밀번호)`처럼 유형 표시로 바꿔야 한다. 그 밖의 가림은 MD-038 설정을 따른다.
- **FR-007**: 시스템은 `/classify/text`와 MCP 판정 도구에도 같은 탐지 · 상향 · 사유 · 가림을 적용해야 한다. 캐시 결과에도 같은 `secrets`가 나와야 한다.
- **FR-008**: 시스템은 기능이 꺼져 있으면(`SECRET_DETECT.ENABLED: false`. 2026-12-29 부터 저장소 기본값은 true) 응답 · 정책 지문 · 트리아지가 지금과 같아야 한다.
- **FR-009**: 시스템은 `SECRET_RULES`에서 유형별 켜기 · 끄기, 등급(O|S|C), 예외 값 형식(허용 목록 정규식)을 받아야 한다. 잘못된 값이면 시작 · 다시 읽기를 거부해야 한다. 바뀌면 policy_version이 바뀐다.
- **FR-010**: 시스템은 문서 하나를 `MAX_SCAN_CHARS`(기본 200,000자)까지만 훑고, 넘으면 `secrets_note: "truncated"`를 남겨야 한다. 탐지 시간은 이 상한 안에서 문서당 50ms를 넘지 않아야 한다.

### Key Entities
- **SecretRule**: 유형 이름, 한글 이름, 정규식들, 검증 함수, 기본 등급, 켜짐 여부. 코드 기본값 위에 `SECRET_RULES`를 덮어쓴다.
- **SecretFinding**: type, start, end, value(메모리에서만, repr 제외). 응답으로는 내보내지 않는다.
- **SecretSummary**(결과 칸 `secrets`): type, label_ko, count, grade, first_offset · page. 값은 없다.

## Success Criteria
- **SC-001**: 합성 양성 평가셋 200건(유형마다 30건 이상, txt · docx · hwpx · 짧은 글)에서 재현율 95% 이상
- **SC-002**: 음성 평가셋 300건(기존 `tests/samples` 문서, 비밀번호 안내문, 가린 값, 공식 예시 키, 긴 base64 이미지 글)에서 오탐 2% 이하
- **SC-003**: 평가 중 생성한 응답 · DB(`classify_results`) · 로그 · 콜백 본문에서 합성 원래 값이 0건 검색됨
- **SC-004**: 200,000자 문서 탐지 시간 p95 50ms 이하(맥북, 모델 호출 없음)
- **SC-005**: 기능이 꺼져 있을 때 기존 `tests/test_triage.py` · `test_text_api.py` · `test_evidence_redact.py` · `test_policy_version.py`가 모두 그대로 통과(policy_version 불변)

## Assumptions
- 평가셋의 비밀값은 실행할 때 무작위로 만든 합성 값만 쓴다. 실제 키나 공식 예시 키를 저장소에 넣지 않는다(예외 규칙 시험은 형식만 흉내 낸 값으로 함).
- detect-secrets(Apache-2.0) 규칙은 **참고만** 하고 패키지로 넣지 않는다(표준 라이브러리만, 망분리 반입 부담 없음).
- 1단계 대상은 문서 경로(`_classify_document`)와 짧은 글 경로(`_classify_text`)다. 이미지 · CAD · 영상 · 음성은 2단계에서 한다.
- 등급을 올리는 것은 최종 등급뿐이고, 사람이 확정한 등급(MD-003 manual_override)은 그대로 이어받는다.

## Open Questions
- [NEEDS CLARIFICATION: PEM 개인키 · 서비스 계정 키처럼 바로 시스템에 들어갈 수 있는 값은 기본 등급을 C로 둘까요, 모두 S로 시작할까요?]
- [NEEDS CLARIFICATION: 기관 내부 시스템 계정 표기(예: 행정망 아이디/비밀번호를 표로 적은 형식)를 1단계 '비밀번호 패턴'에 넣을까요? 넣는다면 실제 양식 예시(값을 지운 것)가 필요합니다.]
- [NEEDS CLARIFICATION: 에이전트 가드 BLOCK_GRADES가 ["C"]라 비밀값이 든 프롬프트(S)는 지금 통과 기록만 남습니다. 비밀값이 있으면 등급과 별도로 would_block=true로 표시할까요?]
