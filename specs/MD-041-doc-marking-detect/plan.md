# Implementation Plan: 문서 본문 등급 표시 문구 검출 + 표시·판정 불일치 검토

- **Feature ID**: MD-041 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-29 · **상태**: Draft
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬)
- **백로그 ID**: MD-041

## Summary
문서 파싱 블록에서 머리말·꼬리말·첫·끝 블록만 골라, CAD 표시 검출 코드(`src/cad/cad_markings.py` 의 `normalize_marking_config` · `match_text` · `find_negation`)를 그대로 써서 등급 표시 낱말을 찾는다. 결과는 `processing.text_markings` 에 남기고, 판정 등급·logits는 건드리지 않는다. 저장 직전 트리아지(`decide_review_status`)에 `text_marking_grade` 인자를 더해 표시와 최종 등급이 다르면 `marking_mismatch_over` / `marking_mismatch_under` 로 검토에 보낸다. 기본은 꺼짐.

## Technical Context
- **언어**: Python 3.11 (FastAPI 서버, 기존 그대로)
- **의존성**: 새 패키지 없음 (`re` 만)
- **입력**: `src/extractor/doc_parser.py` `parse_document()` 결과 `doc["blocks"]`(type: header|footer|paragraph|…, page). legacy 는 `raw_text`
- **설정**: `config/cso_policy.yaml`(사전) · `config/settings.yaml`(`DOC_MARKING` 켜기·범위, `TRIAGE.REVIEW_MARKING_MISMATCH`)
- **테스트**: `tests/` unittest (`python -m pytest tests/test_doc_markings.py tests/test_triage.py`)
- **성능 목표**: 문서당 +20ms 이하, 모델 호출 0
- **제약**: 등급 자동 변경 금지(경계 규칙 "표시가 아닌 내용"), 기능을 끄면 triage 지문 불변(MD-026·034·039 와 같은 방식: 기본값 표에 키를 넣지 않음)

## Constitution Check
| 원칙 | 확인 |
|---|---|
| settings.yaml · cso_policy.yaml 설정 주도 | 사전은 cso_policy.yaml `DOC_MARKING_*`, 켜기·범위는 settings.yaml `DOC_MARKING`, 검토 끄기는 `TRIAGE.REVIEW_MARKING_MISMATCH` ✅ |
| security.py 검사 | 새 외부 입력 경로 없음(기존 `/classify` 경로 안에서만 동작). 결과에 넣는 표시 주변 글은 `MAX_VALUE_CHARS` 로 자르고, MD-038 근거 가림 모드에서는 `snippet` 을 가림 대상에 넣음 ✅ |
| logits 확률 유지 | 판정 확률·등급 불변, 트리아지 사유만 추가 ✅ |
| 주석 `[bong][2026-12-29]` | 새·고친 함수마다 ✅ |
| 기존 동작 보존 | `ENABLED: false` 기본, CAD 경로(MD-010) 코드 변경 없음(공통 함수 import만) ✅ |

## Project Structure
```
moai_decide/
├── config/
│   ├── cso_policy.yaml                 # 고침: DOC_MARKING_KEYWORDS · DOC_MARKING_NEGATIONS · DOC_MARKING_NEGATION_WINDOW 추가
│   └── settings.yaml                   # 고침: DOC_MARKING 절, TRIAGE.REVIEW_MARKING_MISMATCH 주석
├── src/
│   ├── extractor/
│   │   └── doc_markings.py             # 새: 블록 고르기 + cad_markings 재사용 검출 + 호수 추출
│   ├── cad/cad_markings.py             # 그대로 (import 만)
│   └── server/
│       ├── app.py                      # 고침: _extract_document_text 에서 doc 블록을 넘겨 검출, _text_marking_review_grade(), 두 decide_review_status 호출부(3703 · 5786행 근처)
│       ├── triage.py                   # 고침: REASON_MARKING_MISMATCH_OVER/UNDER, text_marking_grade 인자, 규칙 2a' 자리
│       ├── schemas.py                  # 고침: ProcessingInfo.text_markings
│       └── evidence_redact.py          # 고침: text_markings.found[].snippet 가림 대상 추가 (MD-038 모드일 때)
└── tests/
    ├── make_doc_marking_samples.py     # 새: 합성 평가셋 생성 (docx · hwpx · pdf · txt)
    ├── test_doc_markings.py            # 새: 검출 · 부정어 · 범위 · 호수 · legacy
    └── test_triage.py                  # 고침: over · under · 같음 · 끔 · 우선순위
```

## Phase 0 Research
| 결정 | 근거 | 대안(버림) |
|---|---|---|
| 검출 코드를 cad_markings 에서 재사용 | 부정어 창·긴 낱말 우선·영문 'NO' 약어 예외까지 이미 시험됨(test_cad_markings.py) | 새 정규식 모듈 — 같은 버그를 두 번 고침 |
| 사전은 CAD 와 별도 키 `DOC_MARKING_*` | 도면용 'EAR'·'ITAR'·레이어 접두는 문서에서 오탐이 큼, 문서는 '비공개(n호)'·'Ⅱ급 비밀' 등 다른 표기 | 같은 키 공유 — 한쪽 고치면 다른 쪽이 흔들림 |
| 훑는 범위 = header·footer + 첫·끝 N블록 | 표시는 머리·꼬리·첫 쪽에 찍는 관례(Purview PSPF 도 머리말·꼬리말·제목 표기 사용), 본문 설명 문장 오탐 방지 | 전체 본문 — "대외비 관리 지침" 같은 설명에서 오탐 |
| text_extractor 는 고치지 않음 | 판정 글에서 머리말을 빼는 지금 동작을 유지(반복 장식이 판정을 흔들지 않게) | 머리말을 판정 글에 넣기 — logits 분포가 바뀜 |
| 표시 없음은 under 로 보지 않음(기본) | 검토 폭증 방지 | 표시 없음 = O 로 비교 — C 문서 전부 검토행 |
| 사유 자리 = CAD marking_not_supported 바로 다음 | 같은 성격(표시 신호), 과소분류 위험 규칙(3·4)보다 앞 | label_mismatch 자리 — 의미가 다름(파일 속성) |

## Phase 1 Design

### data-model
`processing.text_markings` (기능 켜짐 + 블록/글 있음일 때):
```json
{"marking_grade":"C","review_grade":"C",
 "found":[{"word":"대외비","grade":"C","item_no":null,"where":"header","block_index":0,"snippet":"대외비"}],
 "negated":[{"word":"비밀","negation":"해제","snippet":"비밀 해제"}],
 "scanned":{"blocks":6,"chars":812,"mode":"blocks|head_tail"}}
```

### 설정 계약
```yaml
# settings.yaml
DOC_MARKING:
  ENABLED: false          # [bong][2026-12-29] MD-041
  FIRST_BLOCKS: 5         # 첫 본문 블록 수 (header · footer 는 늘 봄)
  LAST_BLOCKS: 3
  HEAD_CHARS: 400         # legacy(블록 없음) 앞 글자 수
  TAIL_CHARS: 300
TRIAGE:
  REVIEW_MARKING_MISMATCH: true   # 기본값 표에는 넣지 않음 (끈 상태 지문 불변)

# cso_policy.yaml
DOC_MARKING_KEYWORDS:
  - {word: 군사기밀, grade: C}
  - {word: Ⅱ급 비밀, grade: C}
  - {word: Ⅲ급 비밀, grade: C}
  - {word: 대외비, grade: C}
  - {word: 비공개, grade: S, item_pattern: true}   # '비공개(5호)' · '비공개 5호'
  - {word: 취급주의, grade: S}
  - {word: 내부용, grade: S}
  - {word: FOUO, grade: S}
  - {word: 공개, grade: O, review: true}
DOC_MARKING_NEGATIONS: [아님, 아니, {word: 해제, side: both}, 공개 가능, 제외, "NOT"]
DOC_MARKING_NEGATION_WINDOW: {before: 6, after: 12}
```
- '공개'는 '비공개'와 겹치므로 긴 낱말 우선 규칙으로 처리됨(기존 `match_text` 동작).

### 함수 계약 (`src/extractor/doc_markings.py`)
- `select_marking_texts(doc:dict, settings:dict) -> list[dict]` → `[{"text","where","block_index"}]`
- `extract_doc_markings(doc:dict, settings:dict, config:dict) -> Optional[dict]` → 위 data-model 또는 None
- `load_doc_marking_config(policy_raw:dict) -> dict` → `cad_markings.normalize_marking_config` 결과(키 없으면 기본 사전, [] 이면 빈 사전)

### 트리아지 계약 (`src/server/triage.py`)
- `decide_review_status(..., text_marking_grade:Optional[str]=None)`
  - 규칙 2a'(2a 다음): `text_marking_grade` 가 GRADE_RANK 안이고 ≠ final_code 이고 `REVIEW_MARKING_MISMATCH` 이면
    - 높으면 `_needs_review(reason="marking_mismatch_over", provisional_grade=higher)`
    - 낮으면 `_needs_review(reason="marking_mismatch_under", provisional_grade=final_code)`
- `result_store.py` 의 사유 정렬 CASE 에 두 사유 추가(기존 `doc_chunks_truncated` 처럼).

### quickstart (검증 절차)
1. `python tests/make_doc_marking_samples.py --out /tmp/md041` (합성 80건)
2. settings.yaml `DOC_MARKING.ENABLED: true` 로 서버 시작
3. `curl -F file=@/tmp/md041/header_c_content_o.docx localhost:<port>/classify` → `processing.text_markings.found[0].word == "대외비"`, `review_reason == "marking_mismatch_over"`, 등급 O 그대로
4. `GET /results?review_reason=marking_mismatch_over` 에 그 문서가 보임
5. `python -m pytest tests/test_doc_markings.py tests/test_triage.py tests/test_cad_markings.py`
6. 평가 결과를 `report/문서표시검출_평가보고서_<날짜>.md` 로 남김

## Complexity Tracking
| 항목 | 이유 |
|---|---|
| triage 인자 하나 추가 | 기존 MD-039 `label_grade` 와 같은 모양, 우선순위 표 갱신 필요 |
| 두 호출부(app.py 3703 · 5786 근처) | 단일 문서와 압축 하위 항목 경로가 따로 있음 — 둘 다 고쳐야 하위 항목도 동작 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| '비밀번호'·'비밀유지' 오탐 | 단어 경계 + 예외 낱말 목록 시험, SC-002 로 측정 |
| 파서가 header/footer 를 구분 못 하는 형식 | 첫·끝 블록 규칙으로 대신, scanned.mode 에 기록 |
| 검토량 증가 | `review: false` 낱말, `REVIEW_MARKING_MISMATCH: false`, 표시 없음은 비교 안 함 |
| 표시 주변 글이 민감값 노출 | MD-038 근거 가림 모드에서 snippet 가림, 길이 상한 |
| 기존 지문·결과 변동 | 기본 꺼짐, 기본값 표에 새 키 미등록, 끈 상태 회귀 시험(SC-005) |
