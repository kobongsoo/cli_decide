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
- **검토 반영(2026-12-16, 2차)** — 공수 5~6MD → **6~7MD**
  1. **zip 형식 문서 제외**: docx·xlsx·pptx(OOXML), hwpx·odt·ods·odp(ODF 계열), FCStd·3MF도 매직 바이트가 zip(`PK`)이다. 매직만 보면 모든 Office 문서를 zip으로 착각해 XML 조각을 분류한다. zip 매직이어도 `[Content_Types].xml`·`mimetype` 항목·FCStd `Document.xml` 같은 **문서 표지**가 있으면 문서로 본다(MD-002 `label/writer.py`도 Office를 zipfile로 연다).
  2. **다른 스펙 연동**: 하위 항목 하나라도 검토 필요면 컨테이너도 검토(MD-003), 일부를 못 봤거나(partial) 암호면 검토 사유 `container_partial`·`container_encrypted`. 라벨은 겉 파일에만 쓴다(MD-002). 항목이 많으면 비동기(MD-001).
  3. **겉 확률 합치기**: 겉 등급은 최고 등급이지만, 겉 P(C)·P(S)는 **noisy-OR**(`1 − Π(1 − P_i)`)로 합친다. 항목 10개가 각각 P(C)=0.08이면 하나하나는 MD-003 문턱(0.1) 아래지만 "그중 하나라도 C"일 확률은 약 0.57이다.
  4. **같은 항목은 한 번만**: 내용 sha256이 같은 항목은 한 번만 분류하고 결과를 재사용한다(메일 회신 체인의 반복 첨부, zip 안 중복 파일).
  5. **메일 세부**: 본문 HTML의 인라인 이미지(서명 로고 등)는 크기 기준으로 거르고, Outlook `winmail.dat`(TNEF) 첨부는 풀어서 항목으로 만든다.
  6. **암호 압축 기본값 결정**: `ENCRYPTED_AS: needs_review`(MD-003 과소 분류 위험 원칙 — 못 본 내용을 O로 확정하지 않는다).

## User Scenarios & Testing

### User Story 1 — zip 안의 파일을 모두 분류하고 최고 등급을 승계 (Priority: P1)
zip을 넣으면 안의 파일을 하나씩 분류한다. 응답에는 다음이 들어간다.
- 컨테이너 등급: 하위 결과 중 가장 높은 등급
- 항목별 결과: `children` 배열

**Why this priority**: 메일·압축 반출 검사 수요가 있고, 경쟁 제품 대비 공백인 포맷이다.

**Independent Test**: 문서 O 1개, 문서 S 1개, 이미지 C 1개를 넣은 zip으로 시험한다. 컨테이너 등급 C, children 3건, 각 등급이 맞는지 확인한다. 같은 묶음에 docx·hwpx·xlsx 단독 파일을 넣었을 때 컨테이너로 오인하지 않는지도 확인한다.

**Acceptance Scenarios**:
1. **Given** 위 zip, **When** `source_type=document`로 보내면, **Then** 확장자로 컨테이너임을 감지하고 결과 code=C, 근거에 "하위 항목 photo.jpg(C, 2호)로 승계"가 적힌다.
2. **Given** 중첩 zip(깊이 3), **When** `MAX_DEPTH: 2`이면, **Then** 깊이 3 항목은 "깊이 제한으로 미검사"로 표시되고, 컨테이너 상태에 `partial:true`가 붙는다.
3. **Given** 압축 해제 총량이 `MAX_TOTAL_MB`를 넘으면, **When** 처리하면, **Then** 거기서 멈추고 partial로 표시한다(압축 폭탄 방어).
4. **Given** 항목 경로가 `../../etc/passwd`처럼 작업 폴더 밖이면, **When** 풀면, **Then** 그 항목은 건너뛰고 경고를 남긴다(zip slip 방어).
5. **Given** `보고서.docx`(zip 매직 + `[Content_Types].xml`), **When** 분류하면, **Then** 컨테이너가 아니라 문서로 분류한다(지금 동작과 같다). hwpx(`mimetype`)·FCStd(`Document.xml`)도 같다.
6. **Given** 확장자가 `.zip`인데 안에 `[Content_Types].xml`이 있으면(확장자만 바꾼 docx), **Then** 문서로 분류하고 근거에 "확장자와 내용 형식 불일치"를 적는다.
7. **Given** 항목 10개가 모두 O이고 각 P(C)=0.08, **When** 분류하면, **Then** 겉 등급은 O, 겉 P(C)≈0.57(noisy-OR)이어서 MD-003 `underclass_risk_c` 검토가 된다.
8. **Given** 같은 내용의 파일 3개(이름만 다름), **Then** 분류는 1번만 하고 children 3건 모두 결과가 있으며 `dedup_of`로 원본 항목을 가리킨다.
9. **Given** 하위 항목 중 하나가 `needs_review`, **Then** 컨테이너도 `needs_review`(review_reason에 하위 사유와 항목 이름).

### User Story 2 — 이메일(eml·msg) 본문과 첨부 분류 (Priority: P1)
메일 본문(제목·보낸이·본문)과 각 첨부를 분류하고, 최고 등급을 메일 등급으로 정한다.

**Acceptance Scenarios**:
1. **Given** 본문 O, 첨부 hwpx S인 eml, **When** 분류하면, **Then** 메일 등급 S, children에 본문 1건과 첨부 1건이 있다.
2. **Given** HTML 본문에 서명 로고(인라인 이미지, `Content-ID` 참조, `INLINE_IMAGE_MIN_KB` 미만), **Then** 항목으로 분류하지 않고 children에 `skipped: inline_small`로 남긴다. 기준 이상인 인라인 이미지(본문에 붙인 캡처 등)는 분류한다.
3. **Given** Outlook에서 보낸 eml에 `winmail.dat`(TNEF) 첨부, **Then** TNEF를 풀어 안의 첨부들을 항목으로 분류한다.
4. **Given** 회신 체인으로 같은 첨부가 2번 들어 있으면, **Then** 1번만 분류한다(US1 시나리오 8).
5. **Given** 첨부로 들어간 메일(eml 안의 eml, `message/rfc822`), **Then** 컨테이너 깊이 1로 세어 재귀 처리한다.

### User Story 3 — 7z 지원 (Priority: P2)
py7zr로 7z도 같은 규칙으로 처리한다.

### Edge Cases
- 암호 걸린 zip이나 7z는 "암호화로 검사 불가"로 표시한다. 정책 옵션 `ENCRYPTED_AS`(needs_review | S | error, **기본 `needs_review`**)를 둔다. 일부 항목만 암호면 나머지는 분류하고 컨테이너는 검토(`container_encrypted`).
- partial(깊이·개수·총량 상한으로 일부 미검사)인 컨테이너는 본 항목이 모두 O여도 O로 자동 확정하지 않는다 → MD-003 `container_partial` 검토.
- 라벨 기록(MD-002): zip·eml·msg 안 항목에는 쓰지 않는다. 겉 파일에만 ADS(`moai.label`) 또는 sidecar로 쓴다(zip 안을 고쳐 다시 묶지 않는다 — 원본 변경·서명 깨짐).
- 항목 수가 `SYNC_MAX_ITEMS`(기본 10)를 넘는 동기 요청은 202와 함께 비동기(MD-001) 경로를 안내한다(비동기가 없으면 `MAX_ITEMS`까지 동기 처리).
- 중첩 컨테이너의 문서 표지 검사는 깊이마다 똑같이 한다(zip 안 docx는 문서).
- 하위 항목 수 상한 `MAX_ITEMS`를 넘으면 앞에서부터 처리하고 partial로 표시한다.
- 하위 항목 오류는 children에 error로 남기고, 컨테이너 등급은 성공한 항목으로 정한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 zip·eml·msg(1단계)와 7z(2단계)를 컨테이너로 감지해야 한다. 감지 기준은 확장자와 매직 바이트이며, **zip 매직이어도 문서 표지(`[Content_Types].xml`, `mimetype`, FCStd `Document.xml`, 3MF `3D/3dmodel.model`)가 있으면 컨테이너가 아니라 문서**로 본다(`CONTAINER.DOCUMENT_ZIP_MARKERS`).
- **FR-002**: 시스템은 요청별 작업 폴더에 안전하게 풀어야 한다(경로 정규화, 심볼릭 링크 거부).
- **FR-003**: 시스템은 `CONTAINER.MAX_DEPTH`, `MAX_ITEMS`, `MAX_TOTAL_MB`, `MAX_RATIO`(압축비)를 지켜야 한다.
- **FR-004**: 시스템은 하위 항목마다 확장자로 source_type을 정하고 `_classify_dispatch`를 재귀 호출해야 한다.
- **FR-005**: 시스템은 컨테이너 등급을 하위 최고 등급(C>S>O)으로 정하고, 근거에 결정 항목을 적어야 한다.
- **FR-005a**: 시스템은 컨테이너의 P(C)·P(S)를 하위 항목 확률의 noisy-OR(`1 − Π(1 − P_i)`, P(S)는 S 이상 확률로)로 합치고, confidence는 결정 항목의 confidence를 쓴다. MD-003 위험 계산은 이 합친 확률로 한다.
- **FR-005b**: 시스템은 하위 항목 중 하나라도 needs_review면 컨테이너를 needs_review로 하고, partial·암호 항목이 있으면 review_reason `container_partial`·`container_encrypted`를 붙여야 한다(MD-003).
- **FR-005c**: 시스템은 요청 하나 안에서 내용 sha256이 같은 항목은 한 번만 분류하고 결과를 재사용해야 한다(children에 `dedup_of`).
- **FR-006**: 시스템은 응답에 `children[{name, path_in_container, source_type, code, confidence, status, error}]`과 `partial`을 넣어야 한다.
- **FR-007**: 시스템은 처리가 끝나면 작업 폴더를 지워야 한다(`KEEP_WORK_DIR` 예외).
- **FR-008**: 시스템은 메일에서 `INLINE_IMAGE_MIN_KB`(기본 20) 미만의 인라인 이미지는 건너뛰고, TNEF(`winmail.dat`)는 풀어 항목으로, 첨부 메일(`message/rfc822`)은 깊이 1 컨테이너로 처리해야 한다.
- **FR-009**: 시스템은 라벨 기록(MD-002) 대상을 겉 파일로 한정해야 한다.

### Key Entities
- **ContainerResult**: container_type, children[], partial, skipped_reasons[], probs_combined{C,S,O}, deciding_child
- **ContainerChild**: name, path_in_container, depth, source_type, sha256, code, confidence, probs, status, review_status, dedup_of?, skipped?, error?

### Success Criteria
- **SC-001**: 압축 폭탄(42.zip 유형), zip slip 시험 파일, 암호 zip을 모두 안전하게 처리한다(서버 메모리·디스크 상한 내, 예외 없음).
- **SC-002**: 일반 zip(10개 항목) 처리 시간이 항목별 처리 시간 합의 +10% 이내다.
- **SC-003**: zip 형식 문서(docx·xlsx·pptx·hwpx·odt·FCStd 각 3건, 총 18건)를 컨테이너로 오인하는 경우 0건, 기존 문서 평가셋 결과가 그대로다(회귀 없음).
- **SC-004**: partial·암호·하위 검토 필요 시험 파일이 모두 needs_review가 되고 O로 자동 확정되는 경우 0건.
- **SC-005**: 같은 첨부가 3번 반복된 메일에서 분류 호출이 1번이다.

## Assumptions
- 하위 항목 분류는 순차 처리한다(모델 서버 1대 기준).

- ~~[NEEDS CLARIFICATION: 암호 걸린 압축파일의 기본 처리]~~ → **결정됨(2026-12-16)**: 기본 `needs_review`. 고객이 정책으로 `S`(간주)나 `error`로 바꿀 수 있다.
