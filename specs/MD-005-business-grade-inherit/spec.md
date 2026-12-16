# Feature Specification: 업무 기본등급 상속과 내용 기반 상향

- **Feature ID**: MD-005 · **폴더**: `specs/MD-005-business-grade-inherit/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-005(근거: 국정원 N2SF 참조가이드 초안 — BRM 5레벨부터 C/S/O를 매기고 포함 정보에 따라 상향, 1.0판은 2027-01 예정. 소프트캠프의 생성 시스템 기준 등급)
- **검토 반영**: 규칙 하나(`최종 = max(업무 기본등급, 내용 등급)`)라 단순하고, 현재 경계 규칙(가장 높은 등급 우선)과 일치한다. MD-004 없이 **YAML 매핑표만으로** 먼저 한다. 6~8MD → **3~4MD**.
- **검토 반영(2026-12-16, 2차)**: 업무를 **누가 알려 주느냐**에 따라 두 경우로 나눈다. ① 문서중앙화·전자문서 시스템이 업무 코드·폴더·분류(dc_id)를 요청에 실어 줌(US1, AI 판단 없음, 표 조회) ② 업무 정보가 없어 **AI(MD-004 택소노미 분류)가 업무를 추정**(US3). ②는 추정이 틀릴 수 있으므로 출처를 `business_inferred`로 구분하고, 확률 문턱 이상일 때만 상속하며, 그 때문에 올라간 등급은 MD-003 검토 사유로 표시한다. 규칙이 max라 추정 오류는 언제나 **과잉 분류 방향**(유출 위험 없음, 불편만)이다. 매핑 키에 엠파워 문서분류체계의 **dc_id**(MD-004 입력 형식)를 추가하고, 하위 분류는 상위 분류의 기본등급을 물려받는다. MD-003의 과소 분류 위험 판정은 **최종 등급 기준**으로 한다. 작업량 3~4MD → **4~5MD**(US3는 MD-004 뒤).

## User Scenarios & Testing

### User Story 1 — 업무 코드·폴더로 기본등급 적용 (Priority: P1)
요청에 `business_code`(BRM 단위과제 코드 등), `dc_id`(엠파워 문서분류체계) 또는 `folder_path`가 있으면, 매핑표의 기본등급이 출발점이 되고 내용 판정이 더 높으면 상향된다. 낮추지는 않는다. 이 값들은 **문서를 저장한 사용자·시스템이 정한 것**이라 AI는 업무를 판단하지 않는다(예: 사용자가 문서중앙화 "인사 > 평가" 폴더에 저장 → 문서중앙화가 folder_path 또는 dc_id를 함께 보냄).

**Why this priority**: N2SF 가이드와 정합하고, 같은 업무 문서의 판정 일관성을 높인다. 참조가이드 1.0 발표 전에 선제 대응할 수 있다.

**Independent Test**: 매핑표(업무 A=S, B=O)와 문서 4건(내용 O/S/C 조합)으로 최종 등급 표를 검증한다.

**Acceptance Scenarios**:
1. **Given** 업무 기본등급 S, 내용 판정 O, **When** 분류하면, **Then** 최종 S, 근거 "업무 기본등급 S(단위과제 …) 적용 — 내용 판정 O".
2. **Given** 업무 기본등급 S, 내용 판정 C, **When** 분류하면, **Then** 최종 C, 근거 "내용 기반 상향 S→C (2호 …)".
3. **Given** 매핑에 없는 코드, **When** 분류하면, **Then** 내용 판정 그대로, 근거에 "업무 매핑 없음".
4. **Given** 폴더 경로 `/인사/평가/2026`만 있고 매핑이 `/인사/*`=S이면, **Then** 가장 긴 접두 규칙이 적용된다.
5. **Given** `dc_id`가 하위 분류(예: `DC_003_002`)이고 매핑에는 상위 `DC_003`=S만 있으면, **When** 분류하면, **Then** 분류체계 트리를 따라 가장 가까운 조상의 기본등급 S를 쓰고 근거에 "상위 분류 DC_003에서 상속"을 적는다.

### User Story 2 — 매핑표 관리·확인 (Priority: P2)
운영자가 `GET /policy/business-grades`로 현재 매핑을 보고, 파일 변경 후 재로드(`POST /policy/reload`)할 수 있다.

### User Story 3 — 업무 정보가 없는 문서: AI 추정 업무로 상속 (Priority: P2)
요청에 업무 코드·dc_id·폴더가 모두 없고 `BUSINESS_GRADE.INFER=true`이며 택소노미가 설정돼 있으면, MD-004 택소노미 분류 결과(dc_id·확률)로 업무를 추정해 기본등급을 찾는다. 추정 확률이 `INFER_MIN_PROB`(초기 0.8) 이상일 때만 상속하고, 미만이면 내용 판정만 쓴다.

**Why this priority**: 개인 PC·수집 문서처럼 저장 위치 정보가 없는 문서도 업무 기준 일관성을 얻는다. 다만 AI 판단이 두 번(업무·내용) 겹치므로 시스템이 준 업무(US1)보다 약하게 다룬다.

**Independent Test**: 가짜 택소노미 결과(dc_id·확률)를 주입해 확률 0.9·0.6 두 경우의 최종 등급·grade_source·검토 사유를 확인한다.

**Acceptance Scenarios**:
1. **Given** 업무 정보 없음, 택소노미 추정 `DC_003_002`(확률 0.88), 매핑 `DC_003`=S, 내용 판정 O, **When** 분류하면, **Then** 최종 S, `grade_source:"business_inferred"`, 근거 "AI 추정 업무 DC_003_002(0.88) → 기본등급 S 적용 — 내용 판정 O".
2. **Given** 같은 조건에 추정 확률 0.62, **When** 분류하면, **Then** 최종 O(내용 판정 그대로), 근거 "업무 추정 확률 0.62 < 0.80 — 상속 안 함", `business_inferred_candidate`에 추정값을 남긴다.
3. **Given** 추정 업무 때문에 등급이 올라간 경우(최종 > 내용 판정), **When** MD-003 트리아지가 돌면, **Then** `needs_review`, `review_reason:"inferred_business_raise"`가 된다(`TRIAGE.REVIEW_INFERRED_RAISE`, 기본 true).
4. **Given** 요청에 시스템이 준 업무 정보가 하나라도 있으면, **Then** AI 추정은 하지 않는다(US1이 항상 우선).
5. **Given** 택소노미 결과가 `unassigned`이거나 택소노미가 설정돼 있지 않으면, **Then** 내용 판정 그대로, 근거 "업무 정보 없음".

### Edge Cases
- 업무 정보 우선순위: `business_code` > `dc_id` > `folder_path` > AI 추정(US3). 앞의 것이 매핑에 있으면 뒤는 보지 않는다.
- AI 추정 업무가 틀려도 max 규칙이라 등급이 내려가지 않는다. 오류는 과잉 분류 방향이며, US3-3 검토 사유로 사람이 확인한다.
- MD-003 트리아지의 과소 분류 위험(P(C)·P(S 이상))은 **최종 등급 기준**으로 계산한다. 예: 내용 O, 업무 S로 최종 S면 P(C)만 본다(P(S)는 이미 충족). 업무 상속으로 C가 된 문서는 상향 위험 검사 대상이 아니다.
- MD-003의 사람 확정 등급(`manual_override`)이 있으면 업무 상속보다 우선한다.
- 매핑 기본등급이 잘못된 값(C/S/O 외)이면 서버 시작 시 오류.
- 확률(probs)은 내용 판정 그대로 두고, `final_grade`와 `grade_source`(content | business)를 따로 준다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 `config/business_grades.yaml`(BY_CODE{code: grade, name}, BY_DC_ID{dc_id: grade}, BY_FOLDER[{prefix, grade}])을 로드해야 한다. BY_DC_ID는 `BUSINESS_GRADE.TAXONOMY`에 지정한 택소노미(MD-004)의 트리로 조상 상속을 계산한다.
- **FR-002**: 시스템은 요청 옵션 `business_code`, `dc_id`, `folder_path`를 받아야 한다.
- **FR-002a**: 시스템은 업무 정보가 없고 `INFER=true`이면 MD-004 택소노미 결과로 업무를 추정하고, 확률 ≥ `INFER_MIN_PROB`일 때만 상속해야 한다.
- **FR-003**: 시스템은 최종 등급 = max(기본등급, 내용등급)(C>S>O)로 정하고, 내용 판정 결과(label·probs)는 보존해야 한다.
- **FR-004**: 시스템은 근거(primary_reason·detail)에 기본등급 출처와 상향 사유를 적어야 한다.
- **FR-005**: 시스템은 결과에 `final_grade`, `grade_source`(content | business | business_inferred | manual), `business_default`, `business_key`(어느 키로 찾았는지), `business_inferred_candidate`(상속 안 한 추정값)를 넣고 저장해야 한다.
- **FR-007**: 시스템은 AI 추정 업무로 등급이 올라간 결과를 MD-003에 `inferred_business_raise` 검토 사유로 넘겨야 한다.
- **FR-006**: 시스템은 매핑 조회·재로드 API를 제공해야 한다.

### Key Entities
- **BusinessGradeRule**: code|prefix, grade, name
- **GradeDecision**: content_grade, business_default, business_key{kind: code|dc_id|folder|inferred, value, prob?}, final_grade, grade_source, business_inferred_candidate?

### Success Criteria
- **SC-001**: 규칙 표 시험 12조합(기본등급 3 × 내용 3 + 매핑 없음 3) 100% 통과, 키 우선순위·dc_id 조상 상속 시험 100% 통과.
- **SC-001a**: AI 추정 상속 시험(확률 문턱 위·아래, unassigned, 시스템 업무 우선, 검토 사유) 100% 통과.
- **SC-001b**: MD-004 평가 데이터(정답지)에서 `INFER_MIN_PROB` 이상으로 상속된 문서의 업무 추정 정확도 ≥ 95%가 되는 문턱을 평가 보고서에 기록(MD-004 실측 뒤).
- **SC-002**: 매핑 적용 시 추가 지연 < 5ms.

## Assumptions
- 문서중앙화 연동(MD-001) 시 폴더 경로, 업무 코드 또는 문서분류체계 dc_id를 요청에 함께 보낸다(US1).
- 공공 전자문서(온나라 등)는 기록물 등록 시 단위과제 지정이 필수라 business_code가 늘 있다.
- US3(AI 추정)는 MD-004 택소노미 분류가 먼저 구현돼야 한다. 그 전에는 `INFER=false`로 둔다.
