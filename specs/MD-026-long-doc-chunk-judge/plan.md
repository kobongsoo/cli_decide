# Implementation Plan: MD-026 긴 문서 구간 분할 판정 + 최고 등급 집계

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-026 · **스펙**: `spec.md`

## Summary
문서 글 추출에 '전체 글 + 블록 위치' 모드를 더하고(`extract_text(..., keep_spans=True)`), 새 `src/classifier/text_chunk_judge.py` 가 블록 경계로 구간을 만들어 구간마다 기존 `classify_with_rationale` 로 판정한다. 결정 구간 · 확률 합치기는 음성 판정의 `pick_deciding_chunk` · `combine_noisy_or` 를 그대로 쓴다. 응답에 `document` 칸을 더하고, `DOC_CHUNK` 설정을 정책 지문에 넣는다. 기본은 꺼짐.
- 공수: Phase 0 평가셋 1MD, US1 2.5MD, US2 1MD, US3 0.5MD → **5MD** (+ 측정 시간).

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2 (새 패키지 없음)
- **재사용**:
  - `src/classifier/audio_classifier.py` — `pick_deciding_chunk`(GRADE_RANK 순, 같으면 확률), `_split_long_segment` 방식, outcome 모양(`deciding_chunk` · `chunks` · `combined`). → 공용 부분(`pick_deciding_chunk`)을 `src/classifier/chunk_common.py` 로 옮기고 음성은 import 만 바꾼다(동작 동일, `tests/test_audio.py` 회귀).
  - `src/server/container_merge.py` — `combine_noisy_or` · `combined_to_probs`
  - `src/classifier/llm_classifier.py` — `LlmClassifier.classify_with_rationale(text, max_chars)` (구간마다 그대로)
  - `src/extractor/text_extractor.py` — `extract_text(doc, max_chars, max_pages)` : 블록 type · page · text 를 돌며 글을 모음. → `keep_spans=True` 면 자르지 않고 블록별 `(start, end, page)` 목록을 함께 돌려줌(기본 동작 그대로).
  - `src/server/app.py` — `_extract_document_text`(텍스트 파일 앞자르기 · max_pages) · `_classify_document`(판정 → 응답) · 트리아지 호출 · `_g_policy_registry`
  - `src/server/triage.py` — 사유 목록 `REVIEW_REASONS_BY_RISK` 에 `doc_chunks_truncated` 추가(위험 순서는 low_confidence 근처)
  - `src/policy/policy_version.py` — 설정 절 지문 등록(다른 기능의 설정 절 등록 방식과 같게, Phase 0 확인)
- **저장소**: 결과 JSON(`processing_json` · 응답 dict)에 `document` 요약만. 새 컬럼 없음. 구간 글 없음.
- **테스트**: pytest — `tests/test_doc_chunks.py`(새), `tests/test_audio.py` · `tests/test_unit.py` · `tests/test_triage.py` · `tests/test_policy_version.py` 회귀. 가짜 LLM: `tests/fake_llm_server.py` 에 '심은 낱말 → S/C' 규칙.
- **성능 목표**: 켬일 때 문서당 판정 수 ≤ MAX_CHUNKS, 30쪽 p95 60초 이하(잠정). 끔일 때 추가 지연 0.

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml · 정책 파일 설정 주도 | ✅ 새 `DOC_CHUNK` 절(ENABLED=false 기본), 숫자는 모두 설정 |
| security.py 검사 | ✅ 입력 경로 · 다운로드 검사 그대로(추출 단계 변경 없음). 큰 문서 대비 `MAX_PAGES` · `MAX_CHUNKS` 상한 |
| logits 확률 유지 | ✅ 구간마다 같은 logits 판정, 합치기는 noisy-OR(확률 의미 유지), 구간 1개면 원래 확률 그대로(SC-002) |
| 정책 지문(MD-006) | ✅ `DOC_CHUNK` 설정 지문 등록, 켜고 끈 결과를 재분류 대상으로 구분 |
| 원문 미보관 | ✅ 구간 글은 응답 · DB 에 없음(발췌는 설정으로만, DB 저장 안 함) |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-22] MD-026 …` |

## Project Structure
```
moai_decide/
├── config/settings.yaml                # DOC_CHUNK 절 (ENABLED=false)
├── src/
│   ├── classifier/
│   │   ├── chunk_common.py             # 새: pick_deciding_chunk (audio 에서 옮김)
│   │   ├── audio_classifier.py         # import 만 바꿈
│   │   └── text_chunk_judge.py         # 새: build_doc_chunks · classify_doc_chunks
│   ├── extractor/text_extractor.py     # extract_text(keep_spans=True) → spans[{start,end,page,type}]
│   └── server/
│       ├── app.py                      # _extract_document_text: 켬이면 자르지 않음 · _classify_document: 구간 판정 분기 · document 칸
│       ├── schemas.py                  # ClassifyResult.document
│       └── triage.py                   # doc_chunks_truncated 사유
├── tests/
│   ├── test_doc_chunks.py              # 새
│   ├── make_long_doc_samples.py        # 새: 평가셋 만들기 (합성, 심은 위치 앞 · 중간 · 뒤)
│   ├── samples/long_docs/              # 생성물 (git 제외 여부는 기존 samples 규칙)
│   └── fake_llm_server.py              # 심은 낱말 규칙
└── tools/measure_doc_chunks.py         # US2 측정 (구간 크기별 표)
doc/
├── 긴문서구간판정_사용설명서_YYYYMMDD.md
└── 긴문서구간판정_평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. `extract_text` 의 structured · legacy 두 경로에서 블록 위치(start · end · page)를 잃지 않고 돌려줄 수 있는지. heading 블록에 붙이는 `\n## ` 꾸밈을 위치 계산에 넣는 방법.
2. 정책 지문에 설정 절을 넣는 기존 방식(다른 절이 어떻게 등록되는지) 확인.
3. 8082 판정 1회 시간(1,500자 · 600자 · 300자) → 30쪽(약 3만 자) 문서의 예상 판정 수 · 시간 표. MAX_CHUNKS 기본값 후보.
4. 평가셋 설계: 합성 공개 본문(보도자료 · 회의록 모양) 3,000~30,000자에 C/S 문장(가짜 단가표 · 가짜 인사 평가 · 가짜 협상 전략)을 앞 · 중간 · 뒤에 심음, 공개 문서 10건. 모두 가짜 정보(MD-023 합성 표본 규칙과 같게).

## Phase 1: Design
### data-model — 응답 `document` 칸
```json
"document": {
  "chunk_count": 21, "chunk_chars": 600, "overlap": 1,
  "deciding_chunk": {"index": 17, "start": 41210, "end": 41790, "page_from": 27, "page_to": 27,
                     "code": "S", "label": "secure", "confidence": 0.93},
  "chunks": [{"index": 0, "start": 0, "end": 598, "page_from": 0, "page_to": 1, "code": "O",
              "probs": {"open": 0.97, "secure": 0.02, "classified": 0.01}}],
  "stopped_early": false, "truncated_chunks": false
}
```
### 설정
```yaml
# [bong][2026-12-22] MD-026 긴 문서 구간 판정 (기본 끔 — 평가 뒤 켬)
DOC_CHUNK:
  ENABLED: false
  CHUNK_CHARS: 600          # Phase 0 · US2 측정으로 정함 (후보 1500 · 600 · 300)
  OVERLAP_BLOCKS: 1         # 다음 구간 앞에 겹칠 앞 구간 블록 수
  MAX_CHUNKS: 40            # 넘으면 앞에서 40개만 판정 + doc_chunks_truncated
  MAX_PAGES: 200            # 켬일 때 읽을 쪽 상한 (LIMITS.MAX_PAGES 대신)
  EARLY_STOP_ON_C: true
  COMBINE_MIN_P: 0.02       # 음성과 같은 값에서 시작
  INCLUDE_EXCERPT: false
```
### 판정 흐름 (`_classify_document`)
```
추출(켬: keep_spans, 자르지 않음, DOC_CHUNK.MAX_PAGES)
 └ 글 ≤ CHUNK_CHARS → 지금 경로 그대로 (구간 1개, document.chunk_count=1)
 └ 글 > CHUNK_CHARS → build_doc_chunks(spans) → classify_doc_chunks
      → 구간마다 classify_with_rationale → C 면 조기 종료(설정)
      → pick_deciding_chunk · combine_noisy_or → outcome
 → 이후(키워드 · 세부 호수 · 업무 기본등급 · 트리아지 · 저장)는 지금 경로 그대로, 입력 글 대신 결정 구간 글을 씀
```
### quickstart (검증 절차)
1. `pytest tests/test_doc_chunks.py tests/test_audio.py tests/test_unit.py tests/test_triage.py tests/test_policy_version.py`
2. `python tests/make_long_doc_samples.py` → 평가셋 40건
3. 서버(8082 + 9119)에서 `ENABLED=false` 로 40건 분류 → 기준값 저장
4. `ENABLED=true` 로 `python tools/measure_doc_chunks.py --sizes 1500,600,300` → 크기별 적중 · 오탐 · 판정 수 · 시간 표
5. 1,500자 이하 50건 켬 · 끔 비교(SC-002), DB 에 구간 글 없는지 grep(SC-005)

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 음성 구간 판정 함수 재사용 | 이미 실서버 e2e 로 검증된 결정 · 합치기 규칙 | 새 집계 규칙 |
| 구간 크기를 측정으로 정함 | 4B 판정기 희석(보고서 근거) — 1,500자도 위험 | 1,500자 고정 |
| 경량 판정기 · 키워드 필터는 2단계 | MD-020 이 아직 후보, 키워드 필터는 놓침 위험 | 1단계에 함께 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 판정 수가 늘어 처리량 저하 | 기본 끔, MAX_CHUNKS · 조기 종료, 비동기 API 권장, 시간 측정(SC-004) |
| 작은 구간에서 공개 문서 오탐 증가 | SC-003 로 측정, COMBINE_MIN_P · 트리아지로 검토 보냄 |
| 표 블록이 구간보다 큼 | 줄 단위로 쪼갬, 표 머리줄을 각 조각 앞에 붙이는 안은 Phase 0 에서 결정 |
| 응답 크기 증가(chunks 목록) | chunks 는 code · probs · 위치만, 40개 상한 |

## Phase 0 결과 · 구현하며 정한 것 (2026-12-22)

### 조사 결과 (T002)
1. **블록 위치**: `extract_text(keep_spans=True)` 가 이미 돌려준다(ec0d5b2). 구간 글은 늘 `전체 글[start:end]` 그대로다.
2. **쪽 번호**: 실제 파일로 보니 파서(sdp 0.7.0)는 PDF 쪽을 **1부터** 세고, docx · hwpx 는 블록에 쪽이 없다(`extract_text` 가 0 으로 채움), hwp 는 legacy 로 `None`. → 응답 `page_from · page_to` 는 1부터, 0 · None 은 `null`. (위 Phase 1 예시의 `page_from: 0` 은 옛 가정)
   - 참고(고치지 않음): 끔 경로의 `LIMITS.MAX_PAGES` 는 0부터 센다고 보고 `page >= max_pages` 를 건너뛰어, PDF 는 20쪽 설정이면 19쪽까지만 읽는다. 고치면 끔 결과가 바뀌므로(FR-010) 따로 결정할 일.
3. **정책 지문**: `PolicyRegistry.register_settings(name, values)`. 꺼져 있으면 등록하지 않는다 → 끔일 때 `policy_version` 이 예전과 같다. 켜면 묶음 지문이 바뀐다.
4. **8082 판정 1회 시간** (공개 글 5번씩, 다른 작업이 함께 돌고 있었을 수 있음):

| 구간 글자 | 5번(초) | 중앙(초) | 3만 자 합성 문서의 구간 수 | 어림 시간 |
|---|---|---|---|---|
| 1,500 | 1.38 · 0.82 · 0.69 · 0.66 · 0.67 | 0.69 | (안 셈) | - |
| 600 | 0.41 · 0.37 · 0.30 · 0.38 · 0.57 | 0.38 | 최대 72 | 약 28초 |
| 300 | 0.50 · 0.49 · 0.48 · 0.43 · 0.46 | 0.48 | 최대 198 | 약 95초 (60초 초과) |

   - 300자가 600자보다 빠르지 않았다. 5번뿐이라 까닭은 판단하지 않는다.
   - `MAX_CHUNKS` 기본값: 40 이면 3만 자 문서의 뒤쪽을 못 본다 → **100**(잠정, 어림 38초). T019 에서 확정.
5. **표 머리줄을 조각마다 붙이지 않음**: 붙이면 구간 글이 `전체 글[start:end]` 와 달라져 위치로 원문을 찾을 수 없다.

### 구현하며 정한 것
| 정한 것 | 이유 |
|---|---|
| ~~1,500자(`LIMITS.MAX_DOC_CHARS`)를 넘을 때만 나눈다~~ → **2026-12-22 사용자 결정으로 짧은 문서도 나눔** (글 전체 판정을 함께 해서 등급이 낮아지지 않음). 예전 결정: (FR-002 의 "`CHUNK_CHARS` 보다 길면" 과 다름) | `CHUNK_CHARS` 가 600 이면 1,200자 문서가 나뉘어 확률이 바뀐다 → SC-002 · US1 수용 2 와 어긋남. 그래서 600~1,500자 문서 안의 희석은 이 기능으로 풀리지 않는다 |
| `CHUNK_CHARS` 가 1,500 보다 크면 1,500 으로 낮춤 | LLM 에 한 번에 넣는 상한을 넘지 않게 |
| 겹침 = 앞 구간 끝 블록, 최대 `OVERLAP_MAX_CHARS`(100자) · 구간의 1/3 | 블록이 길 때 통째로 겹치면 판정 수가 두 배 가까이 늘어남 |
| 택소노미 · 문서유형은 앞 1,500자 그대로, **세부 호수만 결정 구간 글** | 문서 종류는 제목 · 머리말로 알 수 있음. 가운데 조각을 주면 지금보다 나빠질 수 있음 |
| `document` 에 `chunk_total · truncated_pages · truncated` 를 더함 | 안 본 구간 · 쪽이 있는지 알려야 함 (쪽 상한도 `doc_chunks_truncated` 로 검토) |
| 이미 C 면 `doc_chunks_truncated` 로 보내지 않음 | 더 높은 등급이 없음 |
| `TRIAGE.REVIEW_DOC_CHUNKS_TRUNCATED` 는 기본값 표에 넣지 않음 (적으면 동작) | 넣으면 기능을 안 켜도 triage 지문이 바뀜 |
| 요청 `max_pages` 가 기본값 20 이면 `DOC_CHUNK.MAX_PAGES`, 다른 값이면 요청 값 | 비동기 · 재분류는 옵션을 통째로 저장했다 다시 보내서 '직접 20 을 줬는지' 구분할 수 없음 |
| 발췌는 `SECURITY.INCLUDE_EXCERPT` 도 true 여야 나감, 비동기 결과에는 없음 | 비동기는 응답을 통째로 작업 DB 에 저장함 |
| DB 에는 `processing_json` 안의 `document` | 새 컬럼 없음 |
| 평가셋 긴 문서 40 → **50건** (심음 40 + 공개 10), 자리에 '부록' 추가 | SC-001 은 뒤쪽 20건이 필요 (뒤 10 + 부록 10) |
