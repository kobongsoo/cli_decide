# Implementation Plan: MD-006 정책 버전·재분류·이력

- **Spec**: `specs/MD-006-policy-version-reclassify/spec.md` · **기준 커밋**: `ea75986`

## Summary
1단계: `src/policy/policy_version.py`(신규)의 **구성 요소 등록부**가 판정 기준 파일·설정(cso_policy, triage, business_grades, taxonomy, synonyms)의 지문과 묶음 지문을 계산하고, 각 분류 경로가 실제로 쓴 구성 요소를 결과에 표시한다. `ProcessingInfo`에 정책·모델 필드를 추가한다. 2단계: `src/server/reclassify.py`가 조건으로 대상을 고르고 MD-001 JobStore에 넣으며, 결과 저장 시 등급 변화를 grade_history에 남긴다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**: hashlib, 기존 logits.loaded_model, MD-001 job_queue
- **Storage**: classify_results 컬럼(policy_hash 등), reclassify_batches·grade_history 테이블
- **Testing**: unittest `tests/test_policy_version.py`, `tests/test_reclassify.py`

## Constitution Check
- [x] 설정 주도: `RECLASSIFY`(MAX_BATCH, PRIORITY), 구성 요소 목록은 코드 등록부(새 기준 파일은 등록 한 줄로 추가)
- [x] cso_policy.yaml 원본 불변, 해시만 계산
- [x] 1단계는 기존 API와 완전 호환(필드 추가만)

## Project Structure
```
moai_decide/src/policy/policy_version.py  # (신규) PolicyRegistry: register(name, kind, source), snapshot() → {version, components}, reload()
moai_decide/src/policy/policy_loader.py   # load_policy() → (policy, code) 유지, 적재 때 등록부에 cso_policy 등록
moai_decide/src/server/schemas.py          # ProcessingInfo: policy_version, policy_components, policy_loaded_at, models, engine_version
moai_decide/src/server/app.py              # 결과 생성 시 채움(적용 구성 요소 표시), GET /policy/version, reload 때 지문 다시 계산, statistics 집계
moai_decide/src/server/result_store.py     # 컬럼, grade_history, reclassify_batches
moai_decide/src/server/reclassify.py       # (신규, 2단계) 대상 선정·작업 등록·진행률
moai_decide/tests/test_policy_version.py   # (신규)
moai_decide/tests/test_reclassify.py       # (신규, 2단계)
```

## Phase 0: Research
- **결정 1**: 해시는 파일 바이트 sha256(공백 변경도 다른 버전). **대안**: 정규화 YAML 해시 → 의미 같은 수정 구분 불가하지만 혼란 적음 → 단순성 우선.
- **결정 2**: 모델 이름은 시작 시 1회 조회 후 캐시, 점검(LLM_SELFCHECK) 때 갱신. LoRA 어댑터는 어댑터 폴더의 `adapters.safetensors` 지문 앞 12자를 함께 남긴다(같은 이름으로 다시 학습한 경우 구분).
- **결정 3 (2차)**: 묶음 지문 + 구성 요소별 지문. **근거**: MD-003·004·005가 판정 기준 파일을 늘렸고, 업무 매핑만 바뀐 경우처럼 원인별로 재분류 대상을 골라야 한다. **대안**: cso_policy 하나만 → 업무 매핑·택소노미 변경을 못 잡음(기각). 모든 파일을 한 지문으로만 → 무엇이 바뀌었는지 모름(기각).
- **결정 4 (2차)**: 결과에는 **적용된 구성 요소만** 기록. **근거**: taxonomy 옵션 없는 결과가 분류체계 개정으로 재분류 대상이 되면 안 된다. 적용 여부는 각 분류 경로가 `ctx.used("business_grades")`처럼 표시한다.
- **결정 5 (2차)**: 설정 절(TRIAGE)은 파일이 아니므로 해당 절 값을 키 정렬 JSON으로 만들어 지문을 낸다. settings.yaml 전체 지문은 쓰지 않는다(포트·경로 같은 판정 무관 값이 섞임).
- **결정 6 (2차)**: 묶음 지문 = sha256(이름순 `이름=지문` 줄들). MD-002 라벨의 `policy_version`, MD-001 콜백의 `policy_version`에 그대로 쓴다.

## Phase 1: Design
- **응답 추가 필드(processing)**
```json
"policy_version": "sha256:9e1f…",
"policy_components": {"cso_policy": "sha256:ab12…", "triage": "sha256:77c0…", "business_grades": "sha256:5d3a…"},
"policy_loaded_at": "2026-12-17T09:00:00+09:00",
"models": {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "cso-lora@3f9a21c0b4de", "vlm": "qwen4-35b-a3b-reap25"},
"engine_version": "moai_decide 0.4.0"
```
- **재분류 요청**: `POST /reclassify {"policy_version_not":"sha256:…","grades":["S","O"],"since":"2026-11-01"}` 또는 `{"component_changed":["business_grades"]}` · `{"model_changed":["lora"]}` → `{batch_id,total}`. 먼저 `GET /reclassify/preview?…`로 대상 수 확인.
- **quickstart(1단계)**: 서버 재시작 → `GET /policy/version` → 분류 → processing.policy_components 확인 → 정책 수정 → 재시작(또는 reload) → `GET /statistics`

## Complexity Tracking
해당 없음.

## 위험과 대책
- 대량 재분류가 실시간 요청을 막음 → MD-001 priority로 재분류는 낮은 우선순위.
- 주석·공백만 고친 변경이 대량 재분류를 부름 → preview로 대상 수 확인, 재분류는 운영자가 명시적으로 요청할 때만(자동 재분류 없음).
- 새 판정 기준 파일을 등록부에 빼먹음 → 등록부에 없는 정책 파일을 로더가 읽으면 시작 로그에 경고(정책 폴더의 *.yaml 목록과 등록부 비교).
