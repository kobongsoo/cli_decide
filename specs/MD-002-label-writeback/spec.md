# Feature Specification: 등급 라벨 내보내기와 파일 사본 기록

- **Feature ID**: MD-002 · **폴더**: `specs/MD-002-label-writeback/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-002 "등급 메타데이터 write-back"(근거: 디파스 아크 중앙 DB+파일 메타 동시 기록, BigID·Varonis 라벨 적용, 파수 문서 고유 ID)
- **검토 반영**: 고객 원본을 직접 고치면 서명·DRM·해시가 바뀌는 위험이 크다. **1단계(P1)는 표준 라벨 묶음(JSON)과 사이드카 파일만 만든다.** 문서중앙화가 그 값을 자기 메타에 기록한다. **2단계(P2)는 원본이 아닌 사본에만** Office·PDF 속성을 기록한다. DXF·STEP·HWPX 내부 기록은 범위 밖. MD-001 선행.
- **검토 반영(2026-12-16, 2차)**: 등급의 **기준값은 문서중앙화 DB(문서 ID)와 moai DB(본문 sha256 → 라벨)** 두 곳이다. 파일에 붙는 꼬리표(ADS·사이드카)는 **없어져도 되는 보조 수단**이다. 속성을 넣을 수 없는 형식(hwp·dwg 등)의 보조 꼬리표는 사이드카 대신 **NTFS 대체 데이터 스트림(ADS, `파일:moai.label`)**을 기본으로 하고, NTFS가 아니면 사이드카로 대신한다. 꼬리표가 사라지면 **본문 해시로 라벨을 다시 찾는다**(`GET /label/by-hash`).

## User Scenarios & Testing

### User Story 1 — 표준 라벨 묶음 받기 (Priority: P1)
문서중앙화가 분류 결과(또는 콜백)에서 표준 라벨 묶음을 받아 자기 메타데이터 칸에 그대로 저장한다.

**Why this priority**: 원본을 건드리지 않고 등급 영속성을 얻는 가장 안전한 방법이며, N2SF 망연계 사후 검증의 기준값이 된다.

**Independent Test**: `GET /label/{request_id}`가 정해진 스키마(등급·근거 조항·세부 호수·확률·정책 버전·판정일·판정 엔진 버전·서명)를 돌려주는지 JSON Schema로 검증한다.

**Acceptance Scenarios**:
1. **Given** 분류가 끝난 결과, **When** 라벨을 요청하면, **Then** `moai.label/v1` 묶음과 서명(HMAC)이 반환된다.
2. **Given** 라벨 묶음의 등급을 누가 고치면, **When** `POST /label/verify`로 검사하면, **Then** 서명 불일치로 `valid:false`가 나온다.

### User Story 2 — 사본에 등급 속성 기록 (Priority: P2)
담당자가 `POST /label/apply`(copy=true)로 요청하면 원본 옆이 아닌 지정 출력 폴더에 등급 속성을 넣은 사본을 만든다(docx·xlsx·pptx 사용자 정의 속성, PDF XMP).

**Why this priority**: 메일·USB 반출본처럼 파일만 이동하는 경우 등급이 따라가야 한다.

**Acceptance Scenarios**:
1. **Given** docx 원본, **When** apply(copy=true)하면, **Then** 출력 폴더 사본의 custom property `MoaiGrade=S`, `MoaiPolicyItem=6`, `MoaiLabelSig=…`가 있고 원본 해시는 변하지 않는다.
2. **Given** 지원하지 않는 형식(hwp, dwg 등), **When** apply하면, **Then** 보조 꼬리표만 만든다(US3 규칙: NTFS면 ADS, 아니면 사이드카 `<파일명>.moai-label.json`).

### User Story 3 — 보조 꼬리표: NTFS ADS 우선, 사이드카 대체 (Priority: P2)
속성을 넣을 수 없는 형식이나 DRM 파일에는 탐색기에 보이지 않는 NTFS 대체 데이터 스트림(`<파일>:moai.label`)에 라벨 묶음을 넣는다. 본문(기본 스트림) 바이트는 바뀌지 않는다. NTFS가 아니거나 ADS 쓰기에 실패하면 사이드카로 대신한다.

**Why this priority**: 사이드카는 보이는 별도 파일이라 실수로 지워지거나 원본과 떨어지기 쉽다. ADS는 보이지 않고 NTFS끼리 복사·이동·이름 바꾸기에 따라간다. 다만 편집 후 저장·USB(FAT/exFAT)·메일·zip·문서중앙화 업로드에서는 사라지므로 **기준값이 아니라 힌트**로만 쓴다.

**Independent Test**: 윈도우 NTFS에서 hwp 1건에 ADS를 쓰고, 본문 sha256 불변·`dir /r` 표시·탐색기 복사 후 유지·FAT32 복사 후 소실을 확인한다(시험 항목표는 tasks.md T015).

**Acceptance Scenarios**:
1. **Given** NTFS 위의 hwp, **When** apply하면, **Then** `보고서.hwp:moai.label`에 라벨 묶음이 기록되고 본문 sha256은 그대로이며 결과의 mode는 `ads`다.
2. **Given** NTFS가 아닌 경로(또는 ADS 쓰기 실패·`LABEL.TAG_MODE=sidecar`), **When** apply하면, **Then** 사이드카를 만들고 mode는 `sidecar`다.
3. **Given** 다른 파일의 ADS를 복사해 붙인 파일, **When** `POST /label/verify`(파일 경로)로 검사하면, **Then** 라벨 안 `content_sha256`과 실제 본문 해시가 달라 `valid:false, reason:"content_mismatch"`가 나온다.

### User Story 4 — 본문 해시로 라벨 다시 찾기 (Priority: P1)
꼬리표가 사라진 파일(편집 전 반출본, USB에서 돌아온 파일 등)도 본문 sha256으로 moai DB에서 마지막 라벨을 다시 찾는다.

**Why this priority**: 파일에 붙는 꼬리표는 모두 사라질 수 있으므로, 사라져도 등급을 복원할 수 있는 길이 있어야 보조 수단을 믿을 수 있다. N2SF 망연계 사후 검증에도 이 조회를 그대로 쓴다.

**Acceptance Scenarios**:
1. **Given** 분류가 끝난 파일, **When** `GET /label/by-hash/{sha256}`을 호출하면, **Then** 그 해시의 최신 라벨 묶음(여러 doc_id면 목록)을 돌려준다.
2. **Given** 내용이 한 바이트라도 바뀐 파일, **When** 조회하면, **Then** 404와 `"재분류 필요"`를 돌려준다(내용이 바뀌면 등급도 다시 판정해야 하므로).
3. **Given** 꼬리표 없는 hwp·dwg 반출 요청, **When** 반출 검사 쪽이 해시로 조회하면, **Then** 등급을 얻는다(반출 정책은 운영 문서에 둔다).

### Edge Cases
- 암호화·DRM 걸린 파일은 사본 기록을 시도하지 않고 보조 꼬리표(ADS 또는 사이드카)만 만든다.
- 한글·AutoCAD·Word는 저장할 때 임시 파일과 바꿔치기하는 경우가 많아 **일반 저장만으로도 ADS가 사라질 수 있다**. 이는 정상 동작으로 보고 해시 조회(US4)로 보완한다. 단, 저장으로 내용이 바뀌면 해시도 달라지므로 재분류 대상이다.
- 백신·EDR·DLP가 ADS를 경고하거나 지울 수 있다. 고객사 보안 점검에 대비해 스트림 이름(`moai.label`)과 내용(JSON 라벨뿐, 실행 코드 없음)을 연동 문서에 공개한다. `LABEL.TAG_MODE`로 ADS를 끌 수 있어야 한다.
- moai 서버가 윈도우가 아니면 ADS를 직접 쓸 수 없다. 이때는 사이드카로 대신하고, ADS 쓰기는 윈도우 에이전트나 SMB(스트림 지원 공유) 경유를 2단계로 검토한다.
- 사이드카와 ADS는 모두 **참고용**이다. 꼬리표의 값과 DB 값이 다르면 DB 값이 이긴다.
- 출력 폴더는 `SECURITY.ALLOWED_LOCAL_DIRS` 안이어야 한다.
- 라벨 서명 키 교체 시 이전 키로 서명된 라벨도 검증되도록 키 id를 묶음에 넣는다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 결과마다 `moai.label/v1` 묶음을 만들어야 한다: doc_id, **content_sha256(본문 해시, 서명 대상)**, grade(C/S/O), label, policy_item, estimated_item, probs, policy_version(MD-006 정책 묶음 지문), engine_version, decided_at, review_status(MD-003 후), key_id, signature.
- **FR-002**: 시스템은 `GET /label/{request_id}`, `POST /label/verify`를 제공해야 한다. verify는 라벨 묶음 또는 파일 경로를 받으며, 경로를 받으면 꼬리표(ADS → 사이드카 순)를 읽어 서명과 `content_sha256`을 함께 검사한다.
- **FR-003**: 시스템은 MD-001 콜백 본문에 라벨 묶음을 포함해야 한다.
- **FR-004**: 시스템은 `POST /label/apply`에서 원본 본문을 절대 수정하지 않고, 사본(Office custom properties, PDF XMP) 또는 보조 꼬리표(ADS 또는 사이드카)를 만들어야 한다.
- **FR-005**: 시스템은 사본·꼬리표 생성 전후 원본 본문 sha256이 같음을 검증하고 결과에 남겨야 한다(ADS는 기본 스트림 해시만 본다).
- **FR-006**: 시스템은 보조 꼬리표 방식을 `LABEL.TAG_MODE`(auto|ads|sidecar|off, 기본 auto)로 정해야 한다. auto는 NTFS·윈도우면 ADS, 아니면 사이드카다. ADS 쓰기가 실패하면 사이드카로 대신하고 그 사실을 결과에 남긴다.
- **FR-007**: 시스템은 `result_store`에 본문 sha256을 색인해 저장하고, `GET /label/by-hash/{sha256}`으로 최신 라벨을 돌려줘야 한다.

### Key Entities
- **LabelBundle(moai.label/v1)**, **ApplyResult**: output_path, mode(copy|ads|sidecar), fallback_reason, original_sha256, copy_sha256

### Success Criteria
- **SC-001**: 라벨 묶음이 JSON Schema 검증 100% 통과.
- **SC-002**: apply 시험 50건에서 원본 해시 변화 0건.
- **SC-003**: 사본을 Office·Acrobat에서 열었을 때 손상 0건.
- **SC-004**: ADS를 쓴 hwp·dwg 20건을 한글·AutoCAD에서 열었을 때 손상 0건, 본문 해시 변화 0건.
- **SC-005**: 꼬리표를 지운 파일 50건 모두 `GET /label/by-hash`로 등급 복원.
- **SC-006**: ADS 생존 시험표(tasks.md T015)의 결과를 연동 문서에 그대로 싣는다(살아남는 경로·사라지는 경로).

## Assumptions
- 문서중앙화 메타 칸 이름·형식은 연동 시 합의(지식 ID 필드 포함).
- ADS 보조 꼬리표는 고객 PC·파일 서버가 윈도우 NTFS인 경우에만 의미가 있다.

[NEEDS CLARIFICATION: 라벨 서명 키를 moai_decide가 관리할지, 문서중앙화(엠파워)의 키를 받아 쓸지?]

[NEEDS CLARIFICATION: 문서중앙화(엠파워) 업로드·다운로드 때 ADS가 남는지, 그리고 고객사 백신·DLP가 ADS 붙은 파일을 막는지?]

[NEEDS CLARIFICATION: 등급 꼬리표가 없는 hwp·dwg를 반출할 때 해시 조회를 의무로 할지(반출 정책)?]
