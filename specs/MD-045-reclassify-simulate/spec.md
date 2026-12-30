# Feature Specification: 정책 · 모델 변경 영향 시뮬레이션 (등급 이동 미리보기)

- **Feature ID**: MD-045 · **폴더**: `specs/MD-045-reclassify-simulate/`
- **작성일**: 2026-12-30 · **상태**: 구현 · 측정 끝 (2026-12-30, 기본 꺼짐). 열린 질문 3개는 1단계 기본값으로 만듦(정책 후보 중심 · 저장된 판정과 비교 · 경로 그대로 표시). 실제 후보 모델 확인 남음
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-045
- **선행**: MD-006(정책 지문 · 재분류 배치, `src/server/reclassify.py`) · MD-001(비동기 작업 큐) · MD-003(트리아지 · 사람 확정 유지) · MD-038(근거 가림 원칙)
- **입력(백로그 원문 요약)**: `cso_policy.yaml` · 기관 세부기준 · 택소노미 · LoRA 모델을 바꾸기 전에, 저장된 판정 결과에서 층화 표본을 뽑아 새 기준으로 다시 판정해 본다. 결과는 반영하지 않는다. 등급 이동 행렬(C→S, O→C 건수), 하향 목록, 근거가 달라진 문서를 리포트로 보여 주고, 승인한 뒤에만 실제 재분류(MD-006)를 시작한다. 근거: Microsoft Purview 자동 라벨링의 시뮬레이션 모드 · Insights 탭(2026-08). moai_decide 재분류는 대상 건수 미리보기만 있고 바뀔 등급 분포는 못 본다. 중 · 중 · 4~6MD.
- **검토 반영(2026-12-30)**: 개발 권장, 4~6MD.
  - 1단계는 **층화 표본(기본 200~500건) 재판정 → 등급 이동 행렬 · 하향 목록 JSON/md** 까지다. 원본이 없는 문서는 '재판정 불가'로 센다.
  - 승인 연결(시뮬레이션 ID를 `/reclassify`에 요구)은 2단계(US3, P3)로 둔다.
  - 코드에서 확인한 사실:
    - `GET /reclassify/preview`(`src/server/app.py` 5740행, 머리 주석 47행)와 `reclassify.select_targets`는 대상 건수와 **지금** 등급 분포(`by_grade` · `by_source_type`)만 센다. 새 기준으로 판정해 보지는 않는다.
    - `reclassify.enqueue_targets`는 결과의 `input_path`로 원본을 다시 찾는다(`source_exists`, `hash_func`=`job_queue.compute_source_hash`). 같은 경로로 표본을 다시 판정하면 된다.
    - 분류 본체 `_classify_and_save`(app.py 844행)는 판정 → 상향 사슬 → 트리아지 → 저장(`save_result`) → 망 경보를 한 함수에서 한다. 저장 없이 판정만 하는 길은 아직 없다.
    - 미리보기 형식은 이미 두 곳에 있다: `result_store.assign_tags(dry_run=True)`(1855행 부근 — 건수 · 표본만, 아무것도 안 바꿈)와 `cluster.ClusterService._confirm_response(dry_run=True)`(889행 — 건수 + 문서별 `items`).
    - 다른 정책으로 판정하는 선례: `_selfcheck_classifier`(app.py 1668행)가 `copy.copy(_g_classifier)`의 `policy`만 바꿔 쓴다. 요청 하나에서만 설정을 바꾸는 선례: `_g_chunk_overrides` ContextVar(413행, MD-042).

## User Scenarios & Testing

### User Story 1 — 후보 정책 파일로 표본을 다시 판정해 등급 이동을 봄 (Priority: P1) 🎯 MVP

정책 담당자는 `cso_policy.yaml`의 판정 문구를 고친 뒤, 운영에 넣기 전에 "몇 건이 어느 등급으로 바뀌는지, 특히 내려가는 문서가 있는지"를 알고 싶다. 지금은 미리보기를 해도 '대상 1,240건'만 나온다.

**Why this priority**: 하향(C→S, S→O)은 과소 분류 사고로 이어진다. 바꾸기 전에 숫자로 보여 주면 혼자서도 가치가 있다. 서버 쪽 재료(대상 고르기 · 원본 찾기 · 분류 경로)가 이미 있어 가장 작게 시작할 수 있다.

**Independent Test**: 시험용 결과 DB에 문서 결과 1,000건과 원본 파일을 만들고, 정해진 문서만 등급이 바뀌게 고친 후보 정책 파일을 둔다. `POST /reclassify/simulate`를 보내고 끝나기를 기다린 뒤, 리포트의 이동 행렬 · 하향 목록이 정답과 같은지, `classify_results` · `grade_history` 행이 하나도 바뀌지 않았는지 본다.

**Acceptance Scenarios**:
1. **Given** 기능이 켜져 있고 후보 폴더에 `cso_policy_2027.yaml`이 있다. **When** `POST /reclassify/simulate {"candidate_policy": "cso_policy_2027.yaml"}`을 보낸다. **Then** 202와 `simulation_id`(`sim_…`)가 오고, 응답에 모집단 수(예: 1,240), 표본 수(기본 300), 층(등급 × 업무 코드 × 확장자)별 표본 수, 후보 정책 지문과 후보 묶음 지문(`candidate_policy_version`)이 있다.
2. **Given** 시뮬레이션이 끝났다. **When** `GET /reclassify/simulate/{id}`를 부른다. **Then** `dry_run: true`, 이동 행렬 `matrix`(예: `{"C": {"C": 40, "S": 0, "O": 0}, "S": {"C": 12, "S": 180, "O": 3}, …}`), 하향 건수와 `lowered_items`(문서 키 · 지금 등급 → 새 등급 · 두 판정의 확률)가 나온다. 리포트를 보고 "C→S 12건, S→O 3건(하향 목록 첨부)"을 읽을 수 있다.
3. **Given** 표본 중 5건은 원본 파일이 지워졌고 2건은 판정 뒤 본문이 바뀌었다. **When** 리포트를 본다. **Then** 그 7건은 행렬에 넣지 않고 `unjudgeable: {"missing_source": 5, "content_changed": 2}`로 따로 센다.
4. **Given** 시뮬레이션이 돌고 있다. **When** 끝난 뒤 결과 DB를 본다. **Then** `classify_results` · `grade_history` · `review_history` · 군집 벡터 · 망 경보 기록이 시작 전과 같다(새 행 0건).
5. **Given** 사람이 확정한 문서(manual_override)가 표본에 있다. **When** 다시 판정한다. **Then** 새 최종 등급은 사람 등급 그대로라 행렬에서 '같음'으로 들어가고, 내용 판정만 달라진 건수는 `manual_kept`로 따로 센다.

---

### User Story 2 — 근거 차이 · md 리포트 · 후보 모델까지 (Priority: P2)

정책 담당자는 등급은 같아도 **근거가 바뀐 문서**(예: 호수 범위 5~8 → 1~4, 기관 세부항목이 다른 것)를 보고 싶다. 결재 문서에 붙일 md 리포트도 필요하다. 모델 담당자는 새로 학습한 LoRA를 두 번째 LLM 서버에 올려 같은 방식으로 견주고 싶다.

**Why this priority**: 등급 이동 숫자만으로 승인할 수는 있지만, 근거 변화와 모델 교체 영향을 보면 판단이 더 정확해진다. US1 위에 얹는 작업이다.

**Independent Test**: US1과 같은 시험 데이터로 `candidate_model`을 준 시뮬레이션과 `?format=md` 리포트를 만든다. 근거가 바뀐 문서 수가 정답과 같은지, md에 문서 본문 · 키워드 · 발췌가 한 글자도 없는지 합성 표식으로 grep한다.

**Acceptance Scenarios**:
1. **Given** 끝난 시뮬레이션. **When** `GET /reclassify/simulate/{id}?format=md`. **Then** 요약(모집단 · 표본 · 재판정 불가), 3×3 이동 표, 층 가중 추정치("전체로 치면 약 n건"), 하향 목록, 근거 바뀐 문서 수(예: 27건)와 바뀐 칸 이름이 든 md가 나온다. 문서 글은 없다.
2. **Given** `settings.yaml` `RECLASSIFY_SIMULATE.CANDIDATE_MODELS`에 `lora-2027a`(이 컴퓨터 · 사설망 주소의 LLM 서버)가 있다. **When** `{"candidate_model": "lora-2027a"}`로 시뮬레이션한다. **Then** 그 서버로 판정하고, 리포트 `candidate.model`에 LLM 이름 · LoRA 이름@지문이 남는다. 요청 본문에 주소를 직접 넣으면 400이다.
3. **Given** 표본 결과의 기록 지문이 지금 지문과 다른 것이 많다. **When** `"baseline": "rerun"`으로 보낸다. **Then** 같은 표본을 지금 기준으로도 판정해 그것과 견준다(작업 두 배). 리포트에 `baseline: rerun`이 남는다.
4. **Given** 진행 중인 시뮬레이션. **When** `POST /reclassify/simulate/{id}/cancel`. **Then** 남은 작업은 판정하지 않고 끝나며, 그때까지의 집계가 `status: cancelled`로 남는다.

---

### User Story 3 — 시뮬레이션을 보고 승인해야 재분류 시작 (Priority: P3, 2단계)

보안 책임자는 "시뮬레이션 리포트를 본 기준으로만 실제 재분류를 하라"는 통제를 걸고 싶다.

**Why this priority**: 운영 통제로 유용하지만, 1단계 리포트만으로도 사람이 절차로 지킬 수 있다. 검토 반영에서 2단계로 정했다.

**Independent Test**: `REQUIRE_FOR_RECLASSIFY: true`로 켜고 `POST /reclassify`를 `simulation_id` 없이, 다른 기준의 ID로, 만료된 ID로 보내 각각 거절되는지 본다. 끄면 지금과 같은지 `tests/test_reclassify.py`로 본다.

**Acceptance Scenarios**:
1. **Given** 요구 설정이 켜져 있다. **When** `simulation_id` 없이 `POST /reclassify`. **Then** 400 "먼저 POST /reclassify/simulate 로 영향을 확인하세요".
2. **Given** 시뮬레이션의 `candidate_policy_version`이 지금 서버 `policy_version`과 다르다(후보를 아직 반영하지 않았거나 다른 파일을 넣음). **When** 그 ID로 재분류를 요청한다. **Then** 409.
3. **Given** 기준이 같고 만료 전이다. **When** 요청한다. **Then** 배치가 만들어지고, 배치 기록에 `simulation_id`가 남는다.

### Edge Cases
- 후보를 하나도 안 줬다(`candidate_policy` · `candidate_model` 둘 다 없음): 400. 지금 기준과 똑같은 판정이 되기 때문이다.
- 후보 파일 이름에 `/` · `..` · 절대 경로가 있거나, 후보 폴더 밖을 가리키는 링크다: 400(경로 검사).
- 후보 정책 파일이 깨졌다(필수 키 없음 · YAML 오류) 또는 `POLICY.PROFILE`(MD-028)과 프로파일이 다르다: 400, 시뮬레이션을 만들지 않는다.
- 후보 파일 지문이 지금 `cso_policy` 지문과 같다: 400 "지금 정책과 같습니다".
- 이미 다른 시뮬레이션이 돌고 있다: 409(한 번에 하나). 끝나거나 취소한 뒤 다시.
- `ASYNC.ENABLED: false`: 503(재분류와 같은 규칙, 작업 큐를 씀).
- 모집단이 표본 크기보다 작다: 모두 판정한다(표본 = 모집단).
- 텍스트 판정 결과(MD-014, 원문 없음) · URL 입력: 1단계는 대상에서 빼고 `unjudgeable.unsupported_source`로 센다. 이미지 · 동영상 · CAD · 음성: 1단계는 `unsupported_type`으로 센다(문서 경로만 후보 판정기를 씀).
- 압축 · 메일(MD-011): 겉 파일이 문서 경로로 들어가므로 하위 항목도 같은 후보 판정기로 판정한다. [가정: 하위 항목도 `_classify_dispatch` → `_classify_document`를 탐]
- 판정 중 모델 오류: 작업 큐 재시도 규칙(`ASYNC.MAX_ATTEMPTS`)을 따르고, 끝내 실패하면 `unjudgeable.error`로 센다.
- 서버를 다시 시작했다: 남은 작업은 큐에서 이어서 돈다. 후보 파일을 다시 읽어 지문이 바뀌었으면 시뮬레이션을 `stale`로 끝낸다(다른 기준이 섞이지 않게).
- 결과 시각이 오래돼 기록 지문이 지금과 다르다: 행렬에는 넣되, 리포트에 "기록 지문이 지금과 다른 표본 n건"을 적고 `baseline: rerun`을 권한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 `POST /reclassify/simulate`로 후보 정책 파일(`candidate_policy`, 후보 폴더 안 파일 이름) 또는 후보 모델(`candidate_model`, 설정에 등록된 이름) 중 하나 이상을 받아야 한다. 대상 조건은 MD-006 재분류 조건(`ReclassifyRequest`와 같은 키)을 선택으로 받고, 없으면 문서마다 최신 성공 결과 전부가 모집단이다.
- **FR-002**: 시스템은 모집단에서 층(지금 등급 × 업무 코드 × 확장자)별 비례 배분으로 표본을 뽑아야 한다. 층마다 최소 건수(`MIN_PER_STRATUM`)를 보장하고, 같은 `seed`와 같은 결과 DB면 같은 표본을 뽑아야 한다. 표본 크기 기본값은 `SAMPLE_SIZE`(300), 상한은 `MAX_SAMPLE`(500)이다.
- **FR-003**: 시스템은 표본을 기존 분류 경로(추출 → LLM logits 판정 → 상향 사슬 → 트리아지)로 다시 판정하되, 후보 정책 · 모델만 바꿔 써야 한다. 확률(`probs`)과 판정 근거는 같은 형식으로 남겨야 한다.
- **FR-004**: 시스템은 시뮬레이션 판정 결과를 `classify_results` · `grade_history` · `review_history` · 작업 결과 본문 · 군집 벡터 · 망 경보 어디에도 남기면 안 된다. 시뮬레이션 기록은 별도 저장소에만 둔다.
- **FR-005**: 시스템은 판정 전에 재판정 불가를 가려 행렬에서 빼고 이유별로 세야 한다: `missing_source`(원본 없음 · 못 읽음), `content_changed`(저장된 본문 해시와 지금 파일 해시가 다름), `unsupported_source`(텍스트 · URL), `unsupported_type`(1단계 밖 유형), `error`(판정 실패).
- **FR-006**: 시스템은 리포트에 3×3 이동 행렬(지금 최종 등급 → 새 최종 등급), 올라간 수 · 내려간 수, 하향 목록(문서 키 · 키 약함 · 원래 request_id · 등급 · 두 판정의 확률 · 새 검토 사유), `manual_kept`, 재판정 불가 수를 JSON으로 내야 한다. 형식은 기존 미리보기와 같게 `dry_run: true`와 문서별 `items`를 쓴다.
- **FR-007**: 시스템은 리포트 어디에도 문서 본문 · 근거 키워드 · 발췌 글을 넣으면 안 된다(MD-038 원칙). 근거는 칸 이름과 정책 항목 값(호수 범위 · 기관 세부항목 ID · 등급 출처 · 검토 사유)만 쓴다.
- **FR-008**: 시스템은 시뮬레이션 작업을 비동기 작업 큐에 재분류보다 낮은 우선순위(`PRIORITY` 0)로 넣어, 실시간 · 재분류 작업이 먼저 처리되게 해야 한다. 한 번에 시뮬레이션 하나만 돌린다.
- **FR-009**: 시스템은 후보 정책을 `load_policy`로 읽어 형식 · 프로파일을 검사하고, 후보 폴더(`CANDIDATE_DIR`) 밖 경로를 거부해야 한다. 후보 모델은 `CANDIDATE_MODELS`에 있는 이름만 받고, 그 주소가 이 컴퓨터 · 사설망이 아니면 시작을 거부해야 한다.
- **FR-010**: 시스템은 후보를 반영했을 때의 묶음 지문(`candidate_policy_version`)을 계산해 리포트에 남겨야 한다(지금 등록부 지문에서 `cso_policy`만 후보 지문으로 바꿔 `bundle_version`).
- **FR-011**(US2): 시스템은 등급이 같아도 근거 칸(`policy_item` · `criteria_id` · `grade_source` · `review_reason`)이 바뀐 문서를 세고 목록을 내야 하며, `?format=md`로 md 리포트를 내야 한다. 층 가중 추정치(층 모집단 ÷ 층 표본)를 함께 보여야 한다.
- **FR-012**(US2): 시스템은 `baseline: "rerun"`이면 같은 표본을 지금 기준으로도 판정해 그것과 견줘야 하고, 진행 중인 시뮬레이션을 취소할 수 있어야 한다.
- **FR-013**(US3): 시스템은 `RECLASSIFY_SIMULATE.REQUIRE_FOR_RECLASSIFY`가 켜져 있으면 `POST /reclassify`에 끝난 시뮬레이션 ID를 요구하고, 그 `candidate_policy_version`이 지금 `policy_version`과 같고 만료(`APPROVAL_TTL_HOURS`) 전일 때만 배치를 만들어야 한다.
- **FR-014**: 시스템은 기능이 꺼져 있으면(`RECLASSIFY_SIMULATE.ENABLED: false`, 기본) 새 경로가 503이고, 분류 응답 · 정책 지문 · `/reclassify` 동작이 지금과 같아야 한다.

### Key Entities
- **Simulation**: simulation_id, 상태(queued · running · done · cancelled · stale · error), 후보(정책 파일 이름 · 지문 · 후보 묶음 지문 · 모델 이름), 지금 묶음 지문, 조건, seed, baseline, 모집단 수, 표본 수, 층 표, 만든 사람 · 시각, 끝난 시각.
- **SimulationItem**: 원래 request_id, 문서 키, 키 약함, 층 키, 지금(기록) 등급 · 확률 · 근거 칸, 새 등급 · 확률 · 근거 칸 · 검토 사유, 상태(judged · unjudgeable), 재판정 불가 이유. 글은 없다.
- **SimulationReport**: 이동 행렬 · 가중 추정 행렬 · 올라감/내려감 수 · 하향 목록 · 근거 바뀐 목록 · manual_kept · 재판정 불가 수 · 안내(notes). 저장하지 않고 항목에서 계산한다.

## Success Criteria
- **SC-001**: 시뮬레이션 300건 전후로 `classify_results` · `grade_history` · `review_history` 행 수와 최신 결과 내용이 같다(변화 0건). 작업 결과 본문(`classify_jobs.result_json`)에 판정 결과 칸이 없다.
- **SC-002**: 정해진 문서만 등급이 바뀌도록 만든 합성 시험(가짜 판정기)에서 이동 행렬 · 하향 목록 · 재판정 불가 수가 정답과 100% 같다.
- **SC-003**: 같은 seed · 같은 결과 DB로 두 번 만들면 표본 request_id 목록이 같다. 층마다 표본 수 합 = 표본 크기, 층 최소 건수를 지킨다.
- **SC-004**: 시뮬레이션이 도는 중 들어온 실시간 비동기 작업은 지금 처리 중인 시뮬레이션 작업 1건이 끝난 바로 다음에 처리된다(대기열 순서 시험).
- **SC-005**: 합성 표식을 넣은 문서로 만든 JSON · md 리포트와 시뮬레이션 저장소에서 그 표식이 0건 검색된다.
- **SC-006**: 기능이 꺼져 있을 때 기존 `tests/test_reclassify.py` · `test_policy_version.py` · `test_async_jobs.py`가 그대로 통과한다.
- **SC-007**: 맥북(MLX 4B) 표본 300건 문서의 시뮬레이션 소요 시간과 문서당 평균을 측정해 보고서에 적는다(목표 수치는 측정 뒤 정함).

## Assumptions
- 후보 정책 파일은 운영자가 후보 폴더(`config/candidates/`)에 직접 둔다. API로 파일을 올리지 않는다.
- 1단계 후보는 `cso_policy.yaml`(판정 문구 · 라벨 · 규칙) 하나와 LLM 모델이다. 기관 세부기준(MD-016) · 택소노미(MD-004) · 업무 매핑(MD-005) · `TRIAGE` 문턱 후보는 2단계에서 같은 방식으로 더한다. 후보 정책의 `SECRET_RULES`(MD-044)는 1단계에서 읽지 않는다(지금 규칙 그대로).
- "지금 등급"은 `list_latest_results`의 `grade`(`final_grade`, 없으면 `code`)다.
- 시뮬레이션 기록은 결과 DB와 다른 파일(`data/simulations.db`)에 두고 `KEEP_DAYS`가 지나면 지운다.
- 동기 `/classify` 요청은 작업 큐를 거치지 않으므로, 시뮬레이션과 같은 LLM 서버를 나눠 쓴다. 이 점은 MD-006 재분류와 같다.

## Open Questions
- [NEEDS CLARIFICATION: 후보 모델 시뮬레이션을 하려면 두 번째 LLM 서버(다른 포트 · 다른 LoRA)를 띄워야 합니다. 고객 서버 메모리로 두 모델을 함께 띄울 수 있나요, 아니면 1단계는 정책 파일 후보만 하고 모델은 MD-019 비교 도구로 볼까요?]
- [NEEDS CLARIFICATION: 기본 비교 대상을 '저장된 판정'(빠름)으로 둘까요, '지금 기준으로 다시 판정한 것'(작업 두 배, 다른 변경이 섞이지 않음)으로 둘까요?]
- [NEEDS CLARIFICATION: 하향 목록에 doc_id가 없는 결과는 파일 경로가 그대로 나옵니다. 리포트를 결재 문서로 돌린다면 경로를 가릴까요(MD-043 MASK_PATH처럼), 문서 ID만 보일까요?]
