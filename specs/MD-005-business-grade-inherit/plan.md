# Implementation Plan: MD-005 업무 기본등급 상속

- **Spec**: `specs/MD-005-business-grade-inherit/spec.md` · **기준 커밋**: `ea75986`

## Summary
`src/policy/business_grades.py`가 매핑을 읽고 `resolve_business()`(키 우선순위·dc_id 조상 상속·AI 추정)와 `decide_final_grade()`를 제공한다. app.py는 각 분류 경로가 결과를 만든 뒤 저장 전에 한 곳(`_classify_and_save`)에서 이 함수를 적용한다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**: PyYAML
- **Storage**: classify_results에 final_grade·grade_source 컬럼(또는 processing_json) — MD-003 final_grade와 같은 컬럼 공유
- **Testing**: unittest `tests/test_business_grades.py`

## Constitution Check
- [x] 설정 주도: YAML 매핑 + settings `BUSINESS_GRADE`(ENABLED, PATH, TAXONOMY, INFER=false, INFER_MIN_PROB=0.8)
- [x] logits 확률 유지: 내용 판정 probs 불변
- [x] 경계 규칙 C>S>O와 동일 방향

## Project Structure
```
moai_decide/config/business_grades.yaml        # (신규) 예시
moai_decide/src/policy/business_grades.py      # (신규) load, resolve_business(code|dc_id|folder|inferred), decide_final_grade
moai_decide/src/server/schemas.py              # ClassifyOptions.business_code/dc_id/folder_path, ClassifyResult.final_grade/grade_source/business_default/business_key/business_inferred_candidate
moai_decide/src/server/triage.py               # (MD-003) inferred_business_raise 사유, 상향 위험을 최종 등급 기준으로
moai_decide/src/server/app.py                  # 저장 전 적용, GET /policy/business-grades, POST /policy/reload
moai_decide/src/server/result_store.py         # 컬럼
moai_decide/tests/test_business_grades.py      # (신규)
```

## Phase 0: Research
- **결정 1**: 적용 위치는 저장 직전 단일 지점. **근거**: 문서·이미지·동영상·CAD 경로가 모두 거친다.
- **결정 2 (2차 수정)**: 순서 = 내용 판정 → (US3면 택소노미 판정) → 업무 상속 → MD-003 트리아지. 트리아지의 과소 분류 위험은 **최종 등급보다 높은 등급의 확률**로 계산한다(MD-003 2차 기준: P(C) ≥ C_RISK, 최종 O면 P(S)+P(C) ≥ S_RISK). 업무 상속으로 이미 올라간 등급만큼은 위험으로 보지 않는다. `ALWAYS_REVIEW_GRADES`도 최종 등급 기준.
- **결정 3 (2차)**: 업무 키 우선순위 business_code > dc_id > folder_path > AI 추정. **근거**: 사람·시스템이 정한 값이 AI 추정보다 믿을 만하고, 코드가 폴더보다 구체적이다.
- **결정 4 (2차)**: dc_id 조상 상속 — 매핑에 없는 dc_id는 택소노미 트리를 위로 따라가 처음 만나는 매핑 값을 쓴다. 분류체계 28노드를 다 적지 않고 최상위 몇 개만 적어도 된다.
- **결정 5 (2차)**: AI 추정 상속은 확률 문턱(초기 0.8, MD-004 실측으로 조정) 이상만, 출처 `business_inferred`, 등급이 올라가면 MD-003 `inferred_business_raise`로 검토. **근거**: max 규칙이라 오류는 과잉 분류 방향이지만, 근거 없는 상향은 사용자 불만·검토 부담이 되므로 확신 높은 것만 쓰고 사람이 확인할 길을 둔다. **대안**: AI 추정은 쓰지 않음 → 업무 정보 없는 문서는 일관성 이득이 없음(INFER=false로 선택 가능).
- **결정 6 (2차)**: 사람 확정 등급(MD-003 manual_override)은 업무 상속보다 우선한다.

## Phase 1: Design
```yaml
# business_grades.yaml
BY_CODE:
  "A1234567": {grade: S, name: "인사평가 운영"}
BY_DC_ID:                        # 엠파워 문서분류체계(MD-004 택소노미) — 하위 분류는 조상에서 상속
  "DC_003": {grade: S, name: "조사/연구"}
BY_FOLDER:
  - {prefix: "/인사/", grade: S}
  - {prefix: "/홍보/보도자료/", grade: O}
```
- **결정 흐름 예**: 업무 정보 없음 → 택소노미 추정 `DC_003_002`(0.88) → 조상 `DC_003`=S → 내용 O → 최종 S, `grade_source=business_inferred`, 트리아지 `needs_review`/`inferred_business_raise`
- **quickstart**: 매핑 작성 → 서버 재시작 → `options.business_code` 넣고 분류 → 응답의 final_grade·근거 확인

## Complexity Tracking
해당 없음.

## 위험과 대책
- 잘못된 매핑이 전체 상향을 유발 → `GET /statistics`에 grade_source별 집계 추가로 감시.
- AI 추정 상속이 검토 목록을 채움 → `inferred_business_raise` 건수를 statistics에 따로 세고, 많으면 INFER_MIN_PROB를 올리거나 INFER를 끈다.
- dc_id 매핑과 택소노미 판(분류체계 개정) 불일치 → 로드 시 매핑의 dc_id가 택소노미에 없거나 폐지(status 0)면 경고.
