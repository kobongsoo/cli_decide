# Feature Specification: 압축파일·이메일 재귀 분류

- **Feature ID**: MD-011 · **폴더**: `specs/MD-011-container-recursive/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-011
  - 근거: Netwrix는 zip·rar·7z·eml·msg를 지원하고, Varonis는 Outside-In으로 ZIP을 처리한다.
  - moai_decide는 포맷 비교표에서 이 칸이 비어 있다.
- **검토 반영**: 로더(`src/loader/`)에 zip·eml·msg 처리가 없음을 확인했다.
  - 하위 항목은 기존 `_classify_dispatch`를 재귀 호출하면 구조가 깔끔하다.
  - 압축 폭탄과 zip slip 방어가 필수이고, `security.py`의 허용 폴더 검사와 맞춰야 한다.
  - rar는 라이선스(unrar)를 확인한 뒤 2단계로 미룬다.
  - 공수는 5~6MD로 유지한다.

## User Scenarios & Testing

### User Story 1 — zip 안의 파일을 모두 분류하고 최고 등급을 승계 (Priority: P1)
zip을 넣으면 안의 파일을 하나씩 분류한다. 응답에는 다음이 들어간다.
- 컨테이너 등급: 하위 결과 중 가장 높은 등급
- 항목별 결과: `children` 배열

**Why this priority**: 메일·압축 반출 검사 수요가 있고, 경쟁 제품 대비 공백인 포맷이다.

**Independent Test**: 문서 O 1개, 문서 S 1개, 이미지 C 1개를 넣은 zip으로 시험한다. 컨테이너 등급 C, children 3건, 각 등급이 맞는지 확인한다.

**Acceptance Scenarios**:
1. **Given** 위 zip, **When** `source_type=document`로 보내면, **Then** 확장자로 컨테이너임을 감지하고 결과 code=C, 근거에 "하위 항목 photo.jpg(C, 2호)로 승계"가 적힌다.
2. **Given** 중첩 zip(깊이 3), **When** `MAX_DEPTH: 2`이면, **Then** 깊이 3 항목은 "깊이 제한으로 미검사"로 표시되고, 컨테이너 상태에 `partial:true`가 붙는다.
3. **Given** 압축 해제 총량이 `MAX_TOTAL_MB`를 넘으면, **When** 처리하면, **Then** 거기서 멈추고 partial로 표시한다(압축 폭탄 방어).
4. **Given** 항목 경로가 `../../etc/passwd`처럼 작업 폴더 밖이면, **When** 풀면, **Then** 그 항목은 건너뛰고 경고를 남긴다(zip slip 방어).

### User Story 2 — 이메일(eml·msg) 본문과 첨부 분류 (Priority: P1)
메일 본문(제목·보낸이·본문)과 각 첨부를 분류하고, 최고 등급을 메일 등급으로 정한다.

**Acceptance Scenarios**:
1. **Given** 본문 O, 첨부 hwpx S인 eml, **When** 분류하면, **Then** 메일 등급 S, children에 본문 1건과 첨부 1건이 있다.

### User Story 3 — 7z 지원 (Priority: P2)
py7zr로 7z도 같은 규칙으로 처리한다.

### Edge Cases
- 암호 걸린 zip이나 7z는 "암호화로 검사 불가"로 표시한다. 정책 옵션 `ENCRYPTED_AS`(기본 `needs_review`)를 둔다.
- 하위 항목 수 상한 `MAX_ITEMS`를 넘으면 앞에서부터 처리하고 partial로 표시한다.
- 하위 항목 오류는 children에 error로 남기고, 컨테이너 등급은 성공한 항목으로 정한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 zip·eml·msg(1단계)와 7z(2단계)를 컨테이너로 감지해야 한다. 감지 기준은 확장자와 매직 바이트다.
- **FR-002**: 시스템은 요청별 작업 폴더에 안전하게 풀어야 한다(경로 정규화, 심볼릭 링크 거부).
- **FR-003**: 시스템은 `CONTAINER.MAX_DEPTH`, `MAX_ITEMS`, `MAX_TOTAL_MB`, `MAX_RATIO`(압축비)를 지켜야 한다.
- **FR-004**: 시스템은 하위 항목마다 확장자로 source_type을 정하고 `_classify_dispatch`를 재귀 호출해야 한다.
- **FR-005**: 시스템은 컨테이너 등급을 하위 최고 등급(C>S>O)으로 정하고, 근거에 결정 항목을 적어야 한다.
- **FR-006**: 시스템은 응답에 `children[{name, path_in_container, source_type, code, confidence, status, error}]`과 `partial`을 넣어야 한다.
- **FR-007**: 시스템은 처리가 끝나면 작업 폴더를 지워야 한다(`KEEP_WORK_DIR` 예외).

### Key Entities
- **ContainerResult**: container_type, children[], partial, skipped_reasons[]

### Success Criteria
- **SC-001**: 압축 폭탄(42.zip 유형), zip slip 시험 파일, 암호 zip을 모두 안전하게 처리한다(서버 메모리·디스크 상한 내, 예외 없음).
- **SC-002**: 일반 zip(10개 항목) 처리 시간이 항목별 처리 시간 합의 +10% 이내다.

## Assumptions
- 하위 항목 분류는 순차 처리한다(모델 서버 1대 기준).

[NEEDS CLARIFICATION: 암호 걸린 압축파일의 기본 처리(검토 필요 / S로 간주 / 오류)를 어떻게 할까요?]
