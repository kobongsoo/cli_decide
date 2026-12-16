# Feature Specification: DWG 변환 백엔드 분리와 서드파티 라이선스 정리

- **Feature ID**: MD-008 · **폴더**: `specs/MD-008-dwg-backend-adapter/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-008(근거: LibreDWG는 GPLv3이며 FSF가 재라이선스를 거부했다. LibreCAD·FreeCAD도 비호환이다. ODA Drawings SDK는 상용이다. design.md 11-5-4 참조)
- **검토 반영**: `src/cad/cad_worker.py`의 `convert_dwg_to_dxf()`가 LibreDWG의 `dwg2dxf`를 별도 프로세스로 호출한다. 이 점은 직접 링크보다 위험이 낮다. 다만 설치 묶음에 바이너리를 넣어 배포하면 GPL 배포 의무(소스 제공 등)가 생긴다. 함수 하나를 분리하는 일이라 비용이 낮고, 납품 전에 필수다. 3~5MD는 유지한다(ODA 비용 별도).

## User Scenarios & Testing

### User Story 1 — 설정으로 DWG 변환기 고르기 (Priority: P1)
배포 담당자가 `CAD.DWG_BACKEND`를 `libredwg`, `oda`, `none` 중에서 고른다. 고객 배포판은 `oda` 또는 `none`으로 GPL 구성요소 없이 설치한다.

**Why this priority**: 조달·납품 시 라이선스 검토를 통과해야 한다.

**Independent Test**: 같은 DWG 시험 파일 3건을 `libredwg`와 `none`으로 돌린다. libredwg는 기존과 같은 결과를 낸다. none은 `UNSUPPORTED_FORMAT`(DWG 미지원 안내)을 낸다.

**Acceptance Scenarios**:
1. **Given** `DWG_BACKEND: libredwg`, **When** DWG를 분류하면, **Then** 현재와 같은 결과가 나온다(회귀 없음).
2. **Given** `DWG_BACKEND: none`, **When** DWG를 분류하면, **Then** 오류 코드 `UNSUPPORTED_FORMAT`과 "DWG 변환기 미설치(배포 구성)" 안내가 나온다. DXF·STEP 등은 정상 처리된다.
3. **Given** `DWG_BACKEND: oda`인데 변환기가 없으면, **When** 서버를 시작하면, **Then** `/models` 또는 `/health`에 CAD DWG 변환기 상태가 "없음"으로 보인다.

### User Story 2 — ODA File Converter 연결 (Priority: P2)
`oda` 백엔드는 ODA File Converter(무료 배포 도구, 명령줄)나 Drawings SDK 기반 변환기를 호출해 DWG를 DXF로 바꾼다.

### User Story 3 — 서드파티 라이선스 목록 (Priority: P1)
배포 묶음에 `THIRD_PARTY_LICENSES.md`가 들어간다. 이 목록에는 모든 의존성(파이썬 패키지, 네이티브 도구, 모델 가중치)의 라이선스와 배포 방식(번들 또는 고객 설치)이 적혀 있다.

**Why this priority**: 법무 검토의 입력 자료다.

### Edge Cases
- `dwg2dxf`는 경고가 있어도 0이 아닌 종료 코드를 낼 수 있다. 현재처럼 "출력 파일 생성 여부"로 판단하는 규칙을 모든 백엔드에 유지한다.
- ODA 변환기는 입력·출력 폴더 단위로 동작한다. 요청마다 작업 폴더를 분리해 동시 요청 충돌을 막는다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 DWG→DXF 변환을 `DwgConverter` 인터페이스(convert(dwg_path, out_dir, timeout) → (dxf_path, error))로 분리해야 한다.
- **FR-002**: 시스템은 `libredwg`, `oda`, `none` 구현을 제공하고 `CAD.DWG_BACKEND`로 고르게 해야 한다(기본은 현재와 같은 `libredwg`).
- **FR-003**: 시스템은 백엔드 경로를 `CAD.DWG2DXF`(libredwg)와 `CAD.ODA_CONVERTER`(oda)로 받아 워커 인자로 넘겨야 한다.
- **FR-004**: 시스템은 변환기 상태(백엔드 이름, 경로 존재 여부)를 `/models` 응답에 포함해야 한다.
- **FR-005**: 저장소는 `THIRD_PARTY_LICENSES.md`와, 배포 구성별(개발·고객)로 포함되는 구성요소 표를 가져야 한다.

### Key Entities
- **DwgConverter**: name, available(), convert()

### Success Criteria
- **SC-001**: libredwg 백엔드 결과가 기존과 100% 같다(tests/test_cad.py 통과).
- **SC-002**: 고객 배포 구성(`none` 또는 `oda`)의 설치 목록에 GPL 구성요소가 0개다.

## Assumptions
- ODA 사용 조건(회원 가입, 상용 SDK 비용)은 사업 측에서 결정한다.

[NEEDS CLARIFICATION: 고객 배포판에서 DWG를 아예 빼도(none) 되는지, ODA 라이선스를 구매할지?]
