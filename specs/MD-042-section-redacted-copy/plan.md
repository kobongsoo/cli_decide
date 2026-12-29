# Implementation Plan: 구간(문단)별 등급 표시 + 부분공개 가림 사본

- **Feature ID**: MD-042 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-29 · **상태**: Draft
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬)
- **백로그 ID**: MD-042

## Summary

이미 결과 DB(`processing_json` → `processing.document.chunks`)에 저장된 MD-026 구간 판정 결과를 꺼내 **구간 목록 API**로 보여 주고(US1), 원본을 다시 읽어 같은 위치의 C · S 구간 글을 자리표시로 바꾼 **txt 가림 사본**을 출력 폴더에 새로 만든다(US2). 구간 글은 여전히 저장하지 않고, 사본을 만들 때만 원본에서 다시 뽑는다. 새 코드는 `src/server/section_view.py` 한 파일에 모으고, app.py 에는 라우트 두 개만 더한다. 설정은 settings.yaml `SECTION_VIEW` 한 절(기본 꺼짐).

## Technical Context

- **언어 · 버전**: Python 3.12 (`moai_decide/.venv`), FastAPI (기존 `src/server/app.py`)
- **의존성**: 새 패키지 없음. 재사용 — `src/classifier/text_chunk_judge.py`(구간 · 판정), `src/classifier/item_estimator.py`(호수 추정), `src/server/evidence_redact.py`(자리표시 · 가림 규칙 공통화), `src/server/security.py`(`validate_source_path` · `is_output_dir_allowed` · `is_path_inside_dir`), `src/server/result_store.py`(`get_result` · `add_review_history` · `save_result`), app.py `_extract_document_text(keep_full=True)`
- **저장소**: 기존 SQLite 결과 DB. 새 테이블 없음(사본 기록은 검토 이력 행).
- **테스트**: `unittest` (`.venv/bin/python -m unittest tests.test_section_view -v`), 가짜 LLM(`tests/fake_llm_server.py`), 합성 긴 문서(`tests/make_long_doc_samples.py` 방식으로 새 생성기)
- **대상 환경**: 맥 arm64 로컬 서버, 리눅스(MD-019) 동일 코드
- **성능 목표**: `/sections` 0.5초 이내(DB 읽기만), 사본 10초 이내(300구간, 다시 뽑기 포함, 호수 추정 제외)
- **제약**: 구간 글을 DB · 로그 · 응답에 남기지 않음(MD-026 SC-005), 원본 불변, 출력은 허용 폴더만, 기본 꺼짐

## Constitution Check

| 원칙 | 이 설계 |
|---|---|
| settings.yaml · cso_policy.yaml 로 설정 주도 | `SECTION_VIEW` 절(ENABLED · REDACT_GRADES · INCLUDE_WEAK · PLACEHOLDER_ITEM · PLACEHOLDER_GRADE · OUTPUT_DIR · ALLOW_REJUDGE). 등급 정책(cso_policy.yaml)은 건드리지 않음 ✅ |
| security.py 로 검사 | 원본은 `validate_source_path`, 출력 폴더는 `is_output_dir_allowed`, 최종 파일은 `is_path_inside_dir` 로 다시 확인 ✅ |
| logits 확률 유지 | 구간 `probs` 는 저장값 그대로 보여 줌. 호수 추정도 기존 첫 토큰 logits 추정기 사용. 등급 · 확률을 바꾸지 않음 ✅ |
| 주석 `[bong][날짜]` | 새 파일 머리말 · 고친 줄마다 `[bong][2026-12-29] MD-042` ✅ |
| 글 비저장 (MD-026) | 응답 · 이력 · 로그에 구간 글 없음. 다시 뽑은 글은 사본 파일에만 ✅ |

## Project Structure

```
moai_decide/
├── config/settings.yaml                    # [고침] SECTION_VIEW 절 추가 (기본 ENABLED: false)
├── src/
│   ├── classifier/text_chunk_judge.py      # [고침·작게] 구간 요약에 status(form_skipped·weak) 표시 칸, 전 구간 판정 옵션(early_stop 끄기) 인자
│   ├── server/
│   │   ├── section_view.py                 # [새] 구간 목록 만들기 · 묶음 · 가림 범위 계산 · txt 사본 쓰기
│   │   ├── evidence_redact.py              # [고침·작게] 자리표시 문구 함수 공개(placeholder_text) — 두 기능이 같은 규칙
│   │   ├── schemas.py                      # [고침] SectionsResponse · RedactedCopyRequest · RedactedCopyResponse
│   │   └── app.py                          # [고침] GET /results/{id}/sections · POST /results/{id}/redacted-copy, 머리말 라우트 목록
│   └── web/app.js · style.css              # [고침·P3] 결과 상세 구간 띠 · 사본 단추
└── tests/
    ├── make_section_samples.py             # [새] 합성 긴 문서(정답 문단 등급 표) 생성
    ├── test_section_view.py                # [새] 목록 · 묶음 · 겹침 합치기 · 누출 0 · 해시 불일치 · 덮어쓰기 금지
    └── samples/section/                    # [새] 생성된 합성 문서
report/
└── 구간보기_평가보고서_<날짜>.md · 구간보기_사용설명서_<날짜>.md   # [새]
```

## Phase 0 Research

| 결정 | 근거 | 대안(버림) |
|---|---|---|
| 구간 목록은 저장값에서 바로 만든다 | `_build_document_info()` 가 위치 · 등급 · 확률을 이미 저장. 다시 판정하면 느리고 결과가 달라질 수 있음 | 요청마다 다시 판정 — 느리고 결정적이지 않음 |
| 사본은 원본을 다시 뽑아 위치로 자른다 | 구간 글을 DB 에 두지 않는 원칙(MD-026 SC-005) 유지 | 구간 글 저장 — 비공개 글이 DB 에 쌓임 |
| 다시 뽑은 글 검증 = 본문 해시 + 전체 글 길이 ≥ 마지막 구간 end + 정책 지문의 파서 버전 | 파서가 바뀌면 같은 위치가 다른 글을 가리킴 → 덜 가림 위험 | 검증 없이 자르기 — 누출 위험 |
| 겹친 구간은 합집합으로 한 번만 바꿈, 자리표시는 높은 등급 | OVERLAP_BLOCKS=1 로 구간이 겹침 | 구간마다 따로 바꿈 — 위치가 밀려 어긋남 |
| 조기 종료 문서는 기본 거절, `rejudge_all` 로 다시 판정 | C 뒤 S 구간을 모르면 덜 가림 | 판정 안 한 구간을 통째로 가림 — 과다 가림, 쓸모 없음 |
| 1단계 출력은 txt | hwpx 블록 경계 쓰기 미검증(검토 조건) | docx · hwpx 바로 — 2단계 |
| 호수 자리표시는 요청할 때만 | 구간마다 VLM 호출 추가(지연) | 늘 추정 — NEEDS CLARIFICATION 2 |

## Phase 1 Design

### data-model

- 저장 데이터 변경 없음. `processing.document.chunks[]` 를 읽어 만든다.
- 구간 상태 판정: `form_skipped`(판정에서 뺀 서식 구간 — 저장 칸이 없으면 이번에 `status` 칸 추가), `weak`(code ≠ O 이고 1 − P(O) < RAISE_MIN_P), `judged`, `not_judged`(index ≥ chunk_count 인데 chunk_total 안).
- 사본 기록: `add_review_history(request_id, action="redacted_copy", actor, note={"format":"txt","redacted":N,"file":"이름"})`.

### API 계약

```
GET /results/{request_id}/sections?estimate_items=false
200 {"request_id":"…","coverage":"full|partial","coverage_reason":"stopped_early|truncated|null",
     "document_code":"C","chunk_chars":150,
     "sections":[{"index":3,"start":4200,"end":4350,"page_from":12,"page_to":12,"code":"C",
                  "probs":{"C":0.99,"S":0.01,"O":0.0},"status":"judged","raised":true,"item":null}],
     "ranges":[{"page_from":12,"page_to":14,"code":"C","chunk_indexes":[3,4,5]}],
     "summary":{"C":3,"S":1,"O":40,"weak":2,"form_skipped":1,"not_judged":0}}
409 {"detail":"NO_SECTIONS: 구간 판정 결과가 없습니다"}   503 기능 꺼짐   404 결과 없음

POST /results/{request_id}/redacted-copy
     {"format":"txt","rejudge_all":false,"estimate_items":false,"actor":"담당자"}
200 {"output_path":"…/사업 추진 보고서_부분공개사본.txt","redacted_sections":4,"placeholder_kind":"grade",
     "rejudged_request_id":null,"warnings":["약한 구간 2개도 가림(검토 표시)"]}
400 FORMAT_NOT_SUPPORTED · OUTPUT_DIR_NOT_ALLOWED   409 SOURCE_CHANGED · PARTIAL_COVERAGE · NO_SECTIONS · NO_SOURCE
```

- 두 라우트 모두 기존 API 키 미들웨어를 탄다. 응답은 `_redact_stored_row` 와 같은 채널 규칙(MD-038)을 거친다.

### 가림 흐름 (US2)

1. 결과 읽기 → 구간 판정 결과 · `content_sha256` · 원본 경로 확인.
2. `validate_source_path` → 원본 해시 계산, 다르면 409 SOURCE_CHANGED.
3. `_extract_document_text(keep_full=True, full_max_pages=…)` 로 전체 글을 다시 뽑음 → 마지막 구간 end 보다 짧거나 정책 지문의 파서 버전이 다르면 409.
4. coverage partial → `rejudge_all` 이면 `judge_document(…, chunk_settings{EARLY_STOP_ON_C:false})` 로 다시 판정 · 새 결과 저장, 아니면 409.
5. 가릴 구간 고르기(REDACT_GRADES, INCLUDE_WEAK) → 구간 합집합 → 뒤에서부터 자리표시로 바꿈.
6. 출력 폴더 확인 → 이름 충돌이면 `_2`, `_3` … → 머리말 + 본문 쓰기(UTF-8) → 이력 기록.

### quickstart (검증 절차)

```bash
cd moai_decide
.venv/bin/python tests/make_section_samples.py            # 합성 문서 + 정답표
.venv/bin/python -m unittest tests.test_section_view -v
# 서버(설정 DOC_CHUNK.ENABLED·SECTION_VIEW.ENABLED true) 띄운 뒤
curl -s -X POST localhost:8000/classify -d '{"source_type":"document","path":"…/section_long_01.hwpx"}'
curl -s localhost:8000/results/<id>/sections | jq .summary
curl -s -X POST localhost:8000/results/<id>/redacted-copy -d '{"format":"txt"}' | jq .
```

## Complexity Tracking

| 늘어나는 것 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 원본 다시 뽑기 + 3중 검증 | 위치가 어긋나면 덜 가림(유출) | 저장 글 사용은 비저장 원칙 위반 |
| `rejudge_all` 경로 | 조기 종료 문서가 흔함(C 하나면 멈춤) | 거절만 하면 C 문서 대부분 사본 불가 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 구간 판정 오탐(긴 공개 문서 16%)으로 과다 가림 | 사본은 "초안" 머리말, 목록에서 약한 구간 · 등급 반영 여부를 따로 보임, 보고서에 과다 가림률(SC-003) 측정 |
| 경계가 문장 중간이라 앞뒤 글 일부가 남음 | 구간이 블록 경계로 나뉘므로 대부분 문단 단위. 합성 시험으로 누출 0 확인, 남는 글자 수 보고 |
| 파서 버전이 바뀌어 위치 어긋남 | 정책 지문(MD-006)의 파서 버전 비교 + 길이 검사, 다르면 거절 |
| 사본 파일이 허용 폴더 밖에 쓰임 | `is_output_dir_allowed` + 최종 경로 `is_path_inside_dir` 재검사, 심볼릭 링크 거절 |
| 웹 업로드 결과는 원본이 지워짐 | US3 에서 단추 비활성, API 는 409 NO_SOURCE |
| 호수 추정 지연 | 기본 끔, 켜면 C · S 구간만, TIMEOUT_SEC 적용 |
