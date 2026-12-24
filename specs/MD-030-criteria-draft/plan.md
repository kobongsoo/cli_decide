# Implementation Plan: MD-030 기관 규정 · 세부기준 문서 → 오버레이 YAML 자동 초안

- **기준 커밋**: c66c19b (cli_decide) · **백로그 ID**: MD-030 · **작성일**: 2026-12-23 · **Spec**: `specs/MD-030-criteria-draft/spec.md`

## Summary
오프라인 CLI `tools/criteria_draft.py` 를 새로 만든다. 규정 문서를 기존 `parse_document()` → `extract_text(keep_spans)` 로 읽고, **표의 행 / 조 · 항** 단위 후보로 나눈 뒤 근거 호를 **규칙 먼저 · LLM은 숫자 표기가 없을 때만** 정한다. 같은 호의 후보를 묶어(호당 9개 이하) `config/agency_criteria/{기관}.draft.yaml` 과 검토표 csv를 쓴다. 검증은 MD-016의 `load_agency_file()` 와 `tools/agency_criteria_eval.py` 를 그대로 쓰고, 오프라인 채점 도구 `tools/criteria_draft_eval.py` 를 더한다. 서버 쪽 변경은 **로더가 `.draft.yaml` 을 건너뛰게 하는 한 곳**뿐이다. API · 관리 화면은 2단계.
- 1단계(PoC) 공수 **3~4MD**: 평가셋 · 정답 0.5, 파싱 · 후보 나누기 1, 호 배정 · 묶기 1, 검증 · 평가 · 보고서 1(+승인 명령 0.5).

## Technical Context
- **언어 · 실행**: Python 3.12 `.venv` (`cd moai_decide && .venv/bin/python tools/criteria_draft.py …`). 서버(9100)를 거치지 않는 오프라인 도구.
- **파싱**: `src/extractor/doc_parser.py` `parse_document(file_path, lib_dir)`(ctypes 우선, CLI 폴백) — `settings.yaml` `DOCPARSER.LIB_DIR`. 블록 → 글은 `src/extractor/text_extractor.py` `extract_text()` 의 블록 위치 정보(`spans`: start · end · page · type, 12-22 MD-026에서 추가)를 써서 원문 위치를 만든다. 표 블록은 파서 결과의 표 칸 구조를 그대로 읽는다(Phase 0에서 표 블록 형식 확인).
- **호 배정 규칙**: "제9조 제1항 제6호" · "법 제9조①6" · "6호" · "제6호" 정규식, 복수 표기("5호, 6호" · "5·6호") 처리. 규칙으로 못 정한 후보만 LLM.
- **LLM**: 판정 서버 8082는 C/S/O LoRA + 첫 토큰 logits 전용이라 쓰지 않는다. **LoRA 없는 생성 모델**을 `CRITERIA_DRAFT.LLM_BASE_URL` 로 지정(후보: 같은 Qwen3.5-4B 기본 모델을 다른 포트로, 또는 VLM 8085). 요청은 OpenAI 호환 `/v1/chat/completions`, `temperature 0`, JSON 한 객체만 답하게 하고 파이썬에서 스키마 검사(형식 틀리면 1회 재시도 후 `unassigned`). 호 고르기는 보기 9개(1~8 · 해당 없음) **logits 다지선다**도 시험해 본다(`src/classifier/logits.py` 방식 재사용 가능 — 확률이 남음).
- **묶기**: 같은 호 안 후보의 "대상 정보" 글을 bge-m3 임베딩(`CLUSTER.EMBED_URL` 서버, MD-013)으로 군집하고, 군집 이름 · 설명만 LLM이 짓는다. 임베딩 서버가 없으면 글자 n-gram 유사도로 대신한다.
- **검증**: `src/policy/agency_criteria.py` `load_agency_file()` — 초안을 임시 폴더에 `{기관}.yaml` 이름으로 복사해 검사(파일 이름 = AGENCY 규칙 때문). 알 수 없는 키(`SOURCE_SPAN` · `CONFIDENCE`)는 로더가 무시하므로 형식 변경 없음.
- **보안**: 입력 경로는 `src/server/security.py` `validate_source_path()`(ALLOWED_LOCAL_DIRS), LLM 주소는 `is_private_host()` 로 사내 주소만. 원문 글은 결과 DB에 쓰지 않음.
- **테스트**: `tests/test_criteria_draft.py`(pytest, 파서 · LLM 모의 객체), 실기는 서울시 PDF.
- **성능 목표**: 41쪽 표 문서 ≤ 30분(SC-005).

## Constitution Check (moai_decide 원칙)
| 원칙 | 이 설계에서 | 판정 |
|---|---|---|
| 설정 주도(`settings.yaml` · `cso_policy.yaml`) | 모델 주소 · 시간 한도 · 묶기 문턱 · 호당 상한(=`AGENCY_CRITERIA.MAX_CHOICES`) · 출력 폴더를 `CRITERIA_DRAFT` 절에. `cso_policy.yaml` 은 바꾸지 않음 | ✅ |
| `security.py` 검사 | 입력 파일 `validate_source_path`, LLM 주소 `is_private_host`, 출력 폴더 `is_output_dir_allowed` | ✅ |
| logits 확률 유지 | C/S/O 판정 경로는 건드리지 않는다. 초안은 승인 전 미적용, 승인 뒤에도 MD-016과 같이 **등급 · 확률을 바꾸지 않음**(SC-004에서 41/41 확인) | ✅ |
| 정책 지문(MD-006) | 승인본은 기존대로 `agency_criteria:<키>` 지문 등록. 초안은 등록 안 됨 | ✅ |
| 원문 저작권(MD-016 README) | 원문 PDF는 저장소에 넣지 않음. 예시는 원문을 짧게 줄인 글, 인용은 80자 이내 | ✅ |
| `[bong][날짜]` 주석 | 새 파일 머리 · 로더 변경 줄에 `[bong][2026-12-xx] MD-030` | ✅ |

## Project Structure
```
moai_decide/
├── tools/
│   ├── criteria_draft.py            # 새로: 초안 만들기 · --approve 승인 (CLI)
│   ├── criteria_draft_eval.py       # 새로: 초안 ↔ 정답 오프라인 채점
│   └── agency_criteria_eval.py      # 그대로 재사용 (--tag draft 로 매칭 비교)
├── src/policy/
│   ├── agency_criteria.py           # 고침: load_agency_dir 에서 *.draft.yaml 건너뜀 (한 곳)
│   └── criteria_draft/              # 새로: 도구가 쓰는 순수 함수 (서버는 import 안 함)
│       ├── __init__.py
│       ├── segment.py               # 블록 → 후보(표 행 · 조항), 원문 위치
│       ├── assign.py                # 근거 호 규칙 · LLM 배정
│       ├── group.py                 # 같은 호 묶기(호당 상한), 이름 짓기
│       └── writer.py                # YAML · 검토표 쓰기, 로더 검사, 승인 반영
├── config/
│   ├── settings.yaml                # 고침: CRITERIA_DRAFT 절 추가
│   └── agency_criteria/README.md    # 고침: 초안 파일 · 승인 방법 절 추가
├── tests/
│   ├── test_criteria_draft.py       # 새로
│   ├── test_agency_criteria.py      # 고침: draft 건너뜀 시험 추가
│   └── samples/criteria_draft/      # 새로: 정답 jsonl(행 단위), 작은 합성 표 · 조문 샘플 (원문 PDF 없음)
└── data/criteria_draft/             # 실행 결과(검토표 csv · 중간 파일, git 제외)
doc/
├── 규정초안생성_사용설명서_2026MMDD.md
└── 규정초안생성_평가보고서_2026MMDD.md
```

## Phase 0 결과 (2026-12-23)
1. **표 형식**: 파서가 표마다 `rows`(칸 목록)를 준다. 서울시 41쪽 중 34쪽은 표 그대로, 7쪽(5 · 9 · 11 · 16 · 21 · 39 · 40)은 표가 깨져 글 줄과 섞인다 → 이 쪽은 글머리표 단위로 다시 읽음. 기관마다 호를 적는 자리가 다르다(근거 칸: 서울 · 보령 · 서울시설공단 / 표 위 제목: 인천 · TBS · 강동구 · 시설공단 일부).
2. **모델**: 호를 가린 144행에서 VLM 8085(qwen4-35b-a3b-reap25) 0.833 · 0.41초, Qwen3.5-4B 기본 0.674 · 0.22초 → **8085**. 문턱 0.7(배정 86%, 그중 90% 정답).
3. **호 고르기 방식**: JSON 대신 첫 토큰 확률 다지선다(0 = 해당 없음). 서버가 확률을 안 주면 모든 보기가 같은 확률로 보이므로 오류로 처리.
4. **묶기**: bge-m3 서버(8090)가 이 컴퓨터에 없음 → 모델이 호마다 이름을 최대 9개 제안하고 행마다 숫자로 고름. 원문 행이 없는 묶음은 버림.
5. **정답**: 무작위 10쪽 106행 + 깨진 쪽 확인용 2쪽 33행(Claude 가 읽음, 잠정).

## Phase 0: Research
1. **표 블록 형식**: 서울시 PDF를 `parse_document()` 로 읽어 표가 `table` 블록(칸 구조)으로 나오는지, 쪽을 넘는 표 · 머리행 반복이 어떻게 보이는지 확인. 칸 구조가 없으면 줄 단위 + 열 위치로 나누는 대안.
2. **hwp/hwpx 입력**: 같은 파서로 hwp · hwpx 조문형 규정 1건을 읽어 조 · 항 경계("제n조(…)", "①") 정규식이 맞는지 확인.
3. **추출 모델**: Qwen3.5-4B 기본(LoRA 없이) vs VLM 8085를 후보 30행 표본으로 비교(JSON 형식 성공률 · 호 정답 · 시간). 8085는 세부 호수 추정과 같은 서버라 운영 시간대 제약 기록.
4. **호 배정 방식**: 자유 생성(JSON) vs logits 다지선다(보기 9개) — 정확도 · 확률 보정 비교.
5. **정답 만들기**: 서울시 원문 행 중 100행 이상 표본에 사람이 근거 호 · 묶음을 단다(검수자 미정 → NEEDS CLARIFICATION). seoul.yaml 예시 → 원문 행 대응표도 만든다(SC-003용).

## Phase 1: Design
### data-model
- 후보 `Candidate{cid, page, block, text_sha256, quote(≤80자), target_text, reason_text, dept?, numbers:[int], method: rule|llm|none, confidence, status}`
- 초안 항목 `DraftItem{ID, NAME, DESCRIPTION, EXAMPLES[≤5], DEFAULT_GRADE?, SOURCE_SPAN:[{page, block, text_sha256, quote, article?}], CONFIDENCE}`
- 초안 파일 머리 주석: `# MD-030 초안 — 승인 전 (서버가 읽지 않음)`, 원문 파일 이름 · sha256 · SOURCE_VERSION · 도구 판 · 모델 · 생성 일시.

### CLI 계약
```
tools/criteria_draft.py --agency <키> --name <표시 이름> --source <파일> [--source-version YYYY-MM-DD]
                         [--out-dir config/agency_criteria] [--resume] [--dry-run]
  종료 코드 0 성공 · 2 입력 거부 · 3 모델 오류(중간 파일 남김) · 4 로더 검사 실패
tools/criteria_draft.py --approve <키> [--review data/criteria_draft/<키>_review.csv]
  검토표 status=drop 반영 → 다시 검사 → <키>.yaml (있으면 거부하고 <키>_v2 제안)
tools/criteria_draft_eval.py --draft <초안.yaml> --gold tests/samples/criteria_draft/seoul_rows_gold.jsonl
                         --reference config/agency_criteria/seoul.yaml --out <폴더>
  → summary.json {assign_acc, example_recall, unsupported_items, span_valid_rate, per_number}
```

### 설정 (`settings.yaml`)
```yaml
CRITERIA_DRAFT:                 # [bong][2026-12-xx] MD-030 규정 → 오버레이 초안 (오프라인 도구만 사용)
  LLM_BASE_URL: "http://127.0.0.1:8083"   # LoRA 없는 생성 모델 (예시 값, 사설 주소만)
  LLM_MODEL: ""                 # 비우면 서버 기본 모델
  TIMEOUT_SEC: 60
  ASSIGN_MODE: "rule_then_llm"  # rule_only | rule_then_llm
  GROUP_SIM_THRESHOLD: 0.75     # 묶기 유사도 문턱
  MAX_EXAMPLES: 5
  OUT_DIR: "config/agency_criteria"
  WORK_DIR: "data/criteria_draft"
```

### quickstart (검증 절차)
1. `pytest tests/test_criteria_draft.py tests/test_agency_criteria.py` — 모의 파서 · LLM으로 초안 생성 · 검사 · draft 건너뜀.
2. 서울시 PDF로 `criteria_draft.py --agency seoul_draft …` → `seoul_draft.draft.yaml` · 검토표 생성 확인.
3. `criteria_draft_eval.py` → SC-001 · 002 · 003 수치.
4. 초안을 `--approve` 로 `seoul_draft.yaml` 로 만든 뒤 시험 서버(9116)의 `AGENCY_CRITERIA.DEFAULT=seoul_draft` 로 `agency_criteria_eval.py --tag draft` → 손작업본 `--tag on` 결과와 호 정답 · 매칭 비율 · C/S/O 동일 비교(SC-004).
5. DIR에 `.draft.yaml` 만 둔 상태로 `/policy/reload` → 기관 목록 불변(SC-006).

## Complexity Tracking
| 추가 복잡도 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 규칙 + LLM 두 단계 호 배정 | 원문 대부분이 호 번호를 적어 둠 → 규칙이 정확 · 빠름 | LLM만 쓰면 시간 · 오류 증가, 규칙만 쓰면 번호 없는 조문형 규정을 못 다룸 |
| 묶기(군집) 단계 | 로더가 호당 9개 상한 · 원문은 호당 수십 행 | 행을 그대로 넣으면 로더가 그 호 매칭을 건너뜀 |
| 별도 패키지 `src/policy/criteria_draft/` | 시험 가능한 순수 함수로 분리 | 도구 한 파일이면 600줄 이상 · 시험 어려움 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 4B 모델 추출 오류로 잘못된 기준이 들어감 | 승인 전 미적용(FR-008), 원문 위치 필수(SC-002), 검토표에 확신도 · 방법 표시 |
| 비교 기준 seoul.yaml 자체가 검수 전 | 행 단위 사람 검수 정답(SC-001)을 따로 두고, SC-003 · 004는 잠정 표시 |
| 표 파싱이 깨짐(병합 칸 · 쪽 넘김) | Phase 0에서 확인, 대안 경로(줄 + 열 위치), 깨진 행은 `unassigned` |
| 판정 서버 자원 경합(8085 사용 시) | 별도 포트의 LoRA 없는 4B 기본 모델을 기본값으로, 야간 실행 권장 |
| 원문 저작권 · 비공개 규정 유출 | 원문 · 검토표는 git 제외 폴더, 외부 LLM 금지(사설 주소 검사) |
| 실제 기관 문서 미확보 | 1단계는 서울시 공개본으로 PoC, 2~3종 확보 뒤 SC 재측정을 2단계 착수 조건으로 |
