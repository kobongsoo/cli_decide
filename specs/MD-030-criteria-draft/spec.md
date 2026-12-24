# Feature Specification: 기관 규정 · 세부기준 문서 → 오버레이 YAML 자동 초안

- **Feature ID**: MD-030 · **폴더**: `specs/MD-030-criteria-draft/`
- **작성일**: 2026-12-23 · **상태**: 1단계 구현 · 측정 끝 (12-23, 잠정 정답)
- **기준 커밋**: c66c19b (cli_decide, 맥북 로컬)
- **백로그 ID**: MD-030
- **입력(백로그 원문 요약)**: 기관이 가진 보안업무규정 · 비공개 세부기준(hwp · pdf)을 올리면 조항 단위로 읽어 정보공개법 호수 · 세부항목 · 예시 · 기본 등급 · 예외를 뽑아 `config/agency_criteria` 형식의 초안 YAML을 만든다. 항목마다 원문 위치를 남기고, 담당자 승인 전에는 적용하지 않는다. 근거: Bedrock Data Natural Language Policy(정책 문서 → 실행 가능한 통제), 국정원 참조가이드 초안(12-03, 기관 비공개 세부기준 약 1만3천 항목 → 기관별 정리 공수 큼). 기대 효과: 기관별 맞춤 설정 공수 절감(수일 → 수시간), 납품 PoC 속도 향상. 난이도 중 · 우선순위 중 · 5~7MD.
- **검토 반영(2026-12-23, 조건부 권장)** — 1단계는 **PoC 3~4MD**로 줄인다
  1. 오버레이 로더 `src/policy/agency_criteria.py`(`load_agency_file` 검사: AGENCY = 파일 이름, 호 키 "1"~"8", ID `호-` 접두 · 중복 금지, DEFAULT_GRADE C/S/O, 호당 `MAX_CHOICES-1`=9개 상한)와 매칭 평가 도구 `tools/agency_criteria_eval.py`(MD-016)가 이미 있다 → **검증 경로는 새로 만들지 않고 재사용**한다.
  2. 지금 오버레이는 손으로(Claude가 PDF를 읽어) 만든 `config/agency_criteria/seoul.yaml` 하나뿐이다(60개 세부항목, "사람 검수 전 잠정"). 이 파일을 **첫 비교 기준**으로 쓴다. 단 기준 자체가 검수 전이므로 정확도 수치는 잠정이다.
  3. 실제 기관 규정 2~3종과 추출 정답이 없어 4B 모델의 추출 정확도를 아직 모른다 → **평가셋 · 정답을 먼저** 만들고, 1단계는 CLI `tools/criteria_draft.py` 로 규정 1종 → `{기관}.draft.yaml` 까지만 한다.
  4. API(`POST /policy/agency-criteria/draft` · `/approve`)와 서버 안 승인 흐름은 **2단계**로 미룬다. 1단계의 "승인"은 담당자가 초안 파일을 검토해 이름을 `{기관}.yaml` 로 바꾸는 것이다(로더는 `*.yaml` 중 `.draft.yaml` 을 읽지 않게 함).
  5. 백로그는 "조항 단위"라 했지만, 서울시 세부기준 원문은 **표(소관부서 · 소관사항 · 비공개 대상 정보 · 근거 호 · 구체적 사유)**이고 항목 번호가 없다. 추출 단위는 "조항"과 "표의 행" 둘 다 받아야 한다.
  6. 판정 LLM 8082는 C/S/O LoRA가 붙은 첫 토큰 logits 전용이라 JSON 생성에 맞지 않는다. 추출은 **LoRA 없는 생성 모델**(같은 Qwen 기본 모델 또는 VLM 8085)로 한다 — Phase 0에서 정한다.

> 이 문서의 입력 · 출력 예시는 구현 전에 쓴 설명용 예시이며 실제 결과가 아니다.

## 1. 한눈에 보기

```
지금:  담당자가 기관 규정 hwp/pdf 를 읽고 seoul.yaml 같은 파일을 손으로 작성 (기관당 수일)

적용 후:
$ .venv/bin/python tools/criteria_draft.py --agency busan --name "부산광역시" \
      --source 부산_비공개세부기준.pdf --source-version 2026-03-01
읽은 블록 412 · 후보 행 187 · 호 배정 181 (미배정 6) · 세부항목 52 (호당 최대 9)
초안: config/agency_criteria/busan.draft.yaml  (로더 검사 통과, 적용 안 됨)
검토표: data/criteria_draft/busan_review.csv

busan.draft.yaml 일부:
  "6":
    - ID: "6-02"
      NAME: "감사 · 징계 대상자 신상"
      EXAMPLES: ["징계 의결서 중 대상자 인적사항", "감사 지적 대상 공무원 명단"]
      SOURCE_SPAN: {page: 14, block: 233, text_sha256: "…", quote: "징계위원회 회의록 중 대상자…"}
      CONFIDENCE: 0.71
```

## User Scenarios & Testing

### User Story 1 — 규정 문서 1종으로 오버레이 초안 파일을 만든다 (Priority: P1)
납품 엔지니어가 기관의 비공개 세부기준 문서(pdf · hwp · hwpx · docx)를 CLI에 넣으면, 정보공개법 호(1~8)별 세부항목 · 예시 · (있으면) 기본 등급이 담긴 `{기관}.draft.yaml` 과 검토표 csv가 나온다. 항목마다 원문 위치(쪽 · 블록 · 인용 일부)가 붙는다.

**Why this priority**: 기능의 전부이자, 수일 걸리던 손작업을 줄이는 최소 단위다. 이것만으로도 납품 PoC에서 바로 쓸 수 있다.

**Independent Test**: 서울시 세부기준 원문 PDF로 초안을 만들고, `load_agency_file()` 로 적재되는지와 원문 위치가 모든 항목에 있는지 확인한다(모델 대신 고정 응답 모의 객체로도 돌아가야 함).

**Acceptance Scenarios**:
1. **Given** 서울시 세부기준 PDF(표 형식), **When** `criteria_draft.py --agency seoul_draft` 실행, **Then** `seoul_draft.draft.yaml` 이 생기고 `load_agency_file()` 검사를 통과하며, 모든 세부항목에 `SOURCE_SPAN` 이 있다.
2. **Given** 조문형 규정(제n조 · 항 · 호), **When** 실행, **Then** 조 · 항 경계로 나눈 단위마다 후보를 뽑고 `SOURCE_SPAN.article`("제12조 제2항")을 남긴다.
3. **Given** 한 호에 10개 이상 묶음이 나옴, **When** 묶기, **Then** 비슷한 항목을 합쳐 호당 9개 이하로 만들고, 합친 원래 행은 검토표에 모두 남긴다.
4. **Given** 근거 호를 정하지 못한 행, **When** 실행, **Then** YAML에는 넣지 않고 검토표에 `unassigned` 로 남긴다(지어내지 않음).
5. **Given** 같은 이름의 `{기관}.yaml`(승인본)이 이미 있음, **When** 실행, **Then** 승인본은 건드리지 않고 `.draft.yaml` 만 새로 쓴다(이미 있으면 `-2` 를 붙임).

### User Story 2 — 손으로 만든 기준과 견주어 추출 정확도를 잰다 (Priority: P1)
개발자가 평가 명령으로 초안과 정답(사람이 검수한 행 단위 정답 + `seoul.yaml`)을 비교해 호 배정 정확도 · 예시 재현율 · 지어낸 항목 비율을 보고, 같은 초안으로 MD-016 매칭 평가(41건)를 돌려 손작업본과의 차이를 본다.

**Why this priority**: 정확도를 모르면 담당자 검토 시간을 줄였는지 판단할 수 없다. 조건부 권장의 조건이 바로 이 측정이다.

**Independent Test**: 정답 jsonl과 초안 YAML만으로 오프라인 채점이 돈다(서버 없이). 매칭 비교는 시험 서버(9116)에서 `--tag draft` 로 돌린다.

**Acceptance Scenarios**:
1. **Given** 정답 파일(행마다 근거 호 · 정답 묶음), **When** `criteria_draft_eval.py` 실행, **Then** 호 배정 정확도 · 예시 재현율 · 근거 없는 항목 수 · 원문 위치 유효율이 `summary.json` 으로 나온다.
2. **Given** 초안을 `AGENCY_CRITERIA.DEFAULT` 로 쓴 시험 서버, **When** `agency_criteria_eval.py --tag draft` 를 돌리고 손작업본 결과와 비교, **Then** 호 정답률과 `criteria_status=matched` 비율의 차이를 보고서에 적는다(세부항목 ID가 달라 ID 대신 호 · 매칭 여부로 비교).

### User Story 3 — 담당자가 검토하고 승인본으로 바꾼다 (Priority: P2)
담당자가 검토표(csv)에서 항목을 고치거나 지운 뒤 승인 명령을 내리면, 초안이 다시 검사를 거쳐 `{기관}.yaml` 로 저장되고 `POST /policy/reload` 로 적용된다. 승인 전 초안은 서버가 읽지 않는다.

**Why this priority**: 잘못 뽑힌 기준이 판정 근거에 섞이는 사고를 막는 안전장치다. 다만 1단계에서는 파일 이름 바꾸기 수준으로도 원칙은 지켜지므로 P2.

**Independent Test**: `.draft.yaml` 을 DIR에 둔 채 서버를 다시 읽어도 기관 목록에 나오지 않고, `--approve` 뒤에만 나온다.

**Acceptance Scenarios**:
1. **Given** DIR에 `busan.draft.yaml` 만 있음, **When** `POST /policy/reload`, **Then** `GET /policy/agency-criteria` 에 busan이 없다.
2. **Given** 검토표에서 2개 항목을 `drop` 표시, **When** `criteria_draft.py --approve busan`, **Then** 그 2개가 빠진 `busan.yaml` 이 생기고 머리 주석에 승인 일시 · 초안 지문 · 원문 sha256이 남는다.

### User Story 4 — 서버 API로 초안 · 승인 (Priority: P3, 2단계)
관리 화면이 `POST /policy/agency-criteria/draft`(파일 업로드 → 비동기 작업) · `/approve` 를 부른다. 1단계 PoC 정확도가 SC-001 · 002를 넘은 뒤에만 한다.

**Why this priority**: 정확도 확인 전에 API를 열면 승인 없이 쓰는 경로가 생길 위험이 있다.

**Independent Test**: 2단계 계획서에서 정한다.

### Edge Cases
- 스캔 PDF(글 없음): Struct-DocParse OCR 결과를 쓰되, OCR 블록 비율을 검토표 머리에 적는다. 글이 거의 없으면 초안을 만들지 않고 이유를 알린다.
- 한 행에 근거 호가 여럿(예 "5호, 6호"): seoul.yaml과 같이 두 호에 모두 넣고 검토표에 `multi` 표시.
- 원문이 "법 제9조 제1항 제6호" · "6호" · "개인정보" 처럼 호를 다르게 적음: 숫자 표기는 규칙으로 먼저 정하고, 숫자가 없을 때만 모델이 고른다.
- 표가 쪽을 넘어감(머리행 반복): 머리행을 다시 후보로 만들지 않는다.
- 보안업무규정처럼 비공개 세부기준이 아닌 문서(비밀 분류 · 취급 절차 위주): 호를 정할 수 있는 행만 뽑고, 나머지는 `unassigned` 로 둔다.
- 원문 글이 LLM 입력 한도를 넘는 긴 표 칸: 칸 단위로 자르고 원문 위치는 원래 칸을 가리킨다.
- 모델 서버가 꺼져 있거나 시간 초과: 이미 처리한 행은 중간 파일에 남기고, 다시 실행하면 이어서 한다.
- 기관 키가 영소문자 · 숫자 · `_` 가 아님: 실행 전에 거부한다(로더 규칙과 같음).

## Functional Requirements
- **FR-001**: 시스템은 pdf · hwp · hwpx · docx 규정 문서를 기존 `parse_document()`(Struct-DocParse) → `extract_text()` 블록(쪽 · 종류 · 위치)으로 읽어야 한다.
- **FR-002**: 시스템은 블록을 "표의 행" 또는 "조 · 항" 단위의 후보로 나눠야 하며, 후보마다 원문 위치(쪽 · 블록 번호 · 글 sha256 · 앞 80자 인용)를 가져야 한다.
- **FR-003**: 시스템은 후보마다 근거 호(1~8, 복수 가능)를 정해야 한다. 숫자 표기가 있으면 규칙으로, 없을 때만 LoRA 없는 생성 모델로 정하고, 못 정하면 `unassigned` 로 둬야 한다.
- **FR-004**: 시스템은 같은 호의 후보를 세부항목으로 묶어 호당 `MAX_CHOICES-1`(기본 9)개 이하로 만들고, 세부항목마다 NAME · DESCRIPTION · EXAMPLES(원문 대상 정보를 줄인 글) · SOURCE_SPAN 목록을 만들어야 한다.
- **FR-005**: 시스템은 원문에 기본 등급이 적힌 경우에만 DEFAULT_GRADE를 넣어야 하며, 원문에 없는 등급을 지어내지 않아야 한다.
- **FR-006**: 시스템은 결과를 `config/agency_criteria/{기관}.draft.yaml` 로 쓰고, 쓰기 전에 `load_agency_file()` 과 같은 검사를 통과시켜야 한다. 머리 주석에 원문 파일 이름 · sha256 · 판 · 만든 도구 판 · 모델 이름 · "승인 전 초안"을 적어야 한다.
- **FR-007**: 시스템은 묶기 전 모든 후보 행을 검토표 csv(후보 ID · 원문 위치 · 인용 · 배정 호 · 배정 방법 rule/llm · 확신도 · 묶인 세부항목 ID · 상태)로 남겨야 한다.
- **FR-008**: 서버 로더는 `.draft.yaml` 로 끝나는 파일을 읽지 않아야 한다(승인 전 미적용).
- **FR-009**: 시스템은 승인 명령으로 검토표의 `drop` · 수정을 반영해 `{기관}.yaml` 을 만들고, 이미 승인본이 있으면 덮어쓰지 않고 판을 올린 새 이름을 제안해야 한다.
- **FR-010**: 평가 도구는 정답 jsonl과 초안을 비교해 호 배정 정확도 · 예시 재현율 · 근거 없는 항목 수 · 원문 위치 유효율을 내야 한다.
- **FR-011**: 원문 글은 결과 DB · 로그에 남기지 않고, 외부 LLM으로 보내지 않아야 한다(로컬 모델 주소만, `security.py` 경로 검사 적용).
- **FR-012**: 추출 모델 주소 · 이름 · 시간 한도 · 묶기 문턱은 `settings.yaml` `CRITERIA_DRAFT` 절에서 정해야 한다.

## Key Entities
- **규정 문서(Source)**: 파일 경로 · sha256 · 기관 키 · 표시 이름 · 판(기준일) · 형식(table / article / mixed).
- **후보 행(Candidate)**: 후보 ID · 원문 위치(page, block, text_sha256, quote) · 대상 정보 글 · 사유 글 · 배정 호 목록 · 배정 방법 · 확신도 · 상태(assigned / multi / unassigned / dropped).
- **세부항목 초안(DraftItem)**: ID(호-순번) · NAME · DESCRIPTION · EXAMPLES · DEFAULT_GRADE(원문 근거 있을 때만) · SOURCE_SPAN 목록 · CONFIDENCE.
- **초안 파일(DraftFile)**: 오버레이 형식 + 머리 주석(출처 · 지문 · 승인 전) — 승인 뒤 승인본(AgencyCriteria).
- **정답(Gold)**: 행 단위 정답 호 · 정답 묶음(사람 검수) + 비교 기준 `seoul.yaml`.

## Success Criteria
- **SC-001**: 서울시 원문에서 근거 호 배정 정확도(행 단위, 복수 호는 하나라도 맞으면 부분 점수 아님 → 모두 맞아야 정답) ≥ 0.90.
- **SC-002**: 근거 없는 세부항목(원문 위치가 없거나 인용이 원문에 없는 항목) 0건. 원문 위치 유효율 100%.
- **SC-003**: 손작업본(seoul.yaml) 예시의 재현율 ≥ 0.80 (예시 글이 초안의 어느 항목 원문 위치에 포함되는지로 판정).
- **SC-004**: 초안으로 바꾼 시험 서버에서 MD-016 검증셋 41건의 호 정답률이 손작업본 대비 −0.05 이내, C/S/O 라벨 · 확률은 41/41 같음(세부기준은 등급을 바꾸지 않음).
- **SC-005**: 41쪽 표 문서 1건 초안 생성 ≤ 30분(맥북 로컬 모델), 담당자 검토 시간은 보고서에 실측 기록(목표: 손작업 대비 절반 이하).
- **SC-006**: `.draft.yaml` 이 DIR에 있어도 `/policy/reload` 뒤 기관 목록 · 판정 결과가 바뀌지 않음(시험으로 확인).

## Assumptions
- 첫 대상은 공개된 서울특별시 비공개 세부기준(2026.6.25., 41쪽 PDF)이다. 원문 PDF는 저장소에 넣지 않는다(MD-016 규칙과 같음).
- `seoul.yaml` 은 사람 검수 전이므로 SC-003 · 004는 잠정 기준이며, 행 단위 정답(SC-001)은 사람이 검수한 표본으로 따로 만든다.
- 추출에는 LoRA 없는 로컬 생성 모델을 쓰며, 판정 서버(8082) 운영에 영향을 주지 않는 시간대 또는 별도 서버에서 돌린다.
- 2단계 API · 관리 화면 · 국정원 가이드 1.0(MD-018)과의 병합은 이번 범위 밖이다.

## 구현하며 정한 것 (2026-12-23)
- **범위(사용자 결정)**: 이 기능은 `agency_criteria/{기관}.yaml` 만 만든다. 보존기간 규칙 초안은 **MD-032**, 정부 지침 ↔ `cso_policy.yaml` 비교표는 **MD-033** 으로 나눴다. 나머지 정책 yaml 은 자동 생성 대상이 아니다.
- **검증 문서**: 이미 가진 공개 문서 — 서울시 · 인천시 · 보령시 · 강동구 · TBS · 서울시설공단 세부기준, 한국교육개발원 정보공개규정(조문형). (질문 1)
- **추출 모델**: VLM 8085. (질문 2, 근거는 plan Phase 0 결과)
- **정답**: Claude 가 PDF 그림을 읽어 만든 잠정값. 사람 검수가 남아 있다. (질문 3)
- 승인은 파일 이름 바꾸기가 아니라 `--approve` 로만 한다(검토표 반영 · 재검사 · 덮어쓰기 방지 때문).

## [NEEDS CLARIFICATION] — 위와 같이 기본값으로 진행함
1. 1단계 검증에 쓸 실제 기관 규정 2~3종을 어디서 받나요? (서울시 공개본 외에 협력 기관의 비공개 세부기준 · 보안업무규정 파일 제공 가능 여부)
2. 추출 모델은 판정 서버 장비의 Qwen3.5-4B 기본 모델(LoRA 없이 별도 띄움)과 VLM 8085(qwen 35b-a3b) 중 무엇을 기본으로 할까요? (8085는 정확도가 높을 것으로 보이나 세부 호수 추정과 같은 서버를 씀)
3. 행 단위 정답 검수는 누가 하나요? (사람 검수가 없으면 SC-001 수치도 잠정으로만 보고)
