# Feature Specification: DWG 변환 백엔드 분리와 서드파티 라이선스 정리

- **Feature ID**: MD-008 · **폴더**: `specs/MD-008-dwg-backend-adapter/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-008(근거: LibreDWG는 GPLv3이며 FSF가 재라이선스를 거부했다. LibreCAD·FreeCAD도 비호환이다. ODA Drawings SDK는 상용이다. design.md 11-5-4 참조)
- **검토 반영**: `src/cad/cad_worker.py`의 `convert_dwg_to_dxf()`가 LibreDWG의 `dwg2dxf`를 별도 프로세스로 호출한다. 이 점은 직접 링크보다 위험이 낮다. 다만 설치 묶음에 바이너리를 넣어 배포하면 GPL 배포 의무(소스 제공 등)가 생긴다. 함수 하나를 분리하는 일이라 비용이 낮고, 납품 전에 필수다. 3~5MD는 유지한다(ODA 비용 별도).
- **검토 반영(2026-12-16, 2차)**: `none`과 `oda` 사이에 **`preview` 백엔드**를 추가한다. DWG 파일 안에 저장된 **미리보기 그림**(R13 이후 형식: 헤더 0x0D의 위치값 → IMAGE DATA 센티널 → BMP·WMF·PNG 항목, ODA 공개 사양)을 GPL 도구 없이 직접 꺼내 VLM으로 판정한다. 변환기 없이도 도면에 찍힌 큰 표식·제목 정도는 볼 수 있게 하려는 것이다. 사전 확인(2026-12-16, `/Volumes/데이터/dataset/캐드` DWG 16건): 공개 DWG 10건은 모두 미리보기가 있었다(R14~2007판 BMP 약 180×90~256×160, 2010판 이후 약 600~850×448). 등급 정답이 있는 시험 도면 6건(S·C·H)은 **미리보기가 없었다**(미리보기를 쓰지 않는 도구로 만든 파일). 그래서 효과 측정에는 AutoCAD 등으로 저장한 정답 있는 도면이 따로 필요하다. 작업량 +1~1.5MD.

## User Scenarios & Testing

### User Story 1 — 설정으로 DWG 변환기 고르기 (Priority: P1)
배포 담당자가 `CAD.DWG_BACKEND`를 `libredwg`, `oda`, `preview`, `none` 중에서 고른다. 고객 배포판은 `oda`, `preview`, `none` 가운데 하나로 GPL 구성요소 없이 설치한다.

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

### User Story 4 — 변환기 없이 내장 미리보기로 판정 (Priority: P2)
`DWG_BACKEND: preview`(또는 다른 백엔드가 실패했을 때의 대체 `DWG_FALLBACK: preview`)면, DWG 안의 미리보기 그림을 꺼내 PNG로 바꾸고 기존 CAD 그림 판정 경로(VLM)로 등급을 낸다. 미리보기가 없으면 `UNSUPPORTED_FORMAT`과 "미리보기 없음 — DXF로 내보내 다시 보내 주세요" 안내를 낸다.

**Why this priority**: 고객 배포판이 ODA 없이 `none`이면 DWG가 전부 판정 불가가 된다. 미리보기는 대부분의 AutoCAD 저장 파일에 있어(기본 설정) 비용 없이 "최소한의 판정"을 줄 수 있다. 다만 그림이 작아 작은 글자(도각 세부 칸)는 읽기 어렵다.

**Independent Test**: 공개 DWG 10건에서 미리보기 추출 성공 10/10, 꺼낸 그림이 PNG로 열리고 크기가 기록과 같다. 미리보기 없는 시험 도면 6건은 안내 오류.

**Acceptance Scenarios**:
1. **Given** `DWG_BACKEND: preview`와 미리보기가 있는 DWG, **When** 분류하면, **Then** 결과 `processing.cad.dwg_source = "embedded_preview"`, 미리보기 크기(`preview_px`)와 형식(BMP·PNG)이 남고, 등급·근거가 나온다. 근거에 "DWG 내장 미리보기(저해상도)로 판정 — 도각 세부는 확인 못 함"이 붙는다.
2. **Given** BMP와 PNG가 함께 있거나 BMP가 여럿이면, **Then** 가장 큰 그림을 쓴다. WMF만 있으면 쓰지 않는다(벡터 메타파일 변환 도구가 필요해 범위 밖).
3. **Given** 미리보기가 없는 DWG, **When** 분류하면, **Then** `UNSUPPORTED_FORMAT`과 DXF 내보내기 안내.
4. **Given** 미리보기 짧은 변 < `CAD.PREVIEW_MIN_PX`(기본 300), **When** 판정하면, **Then** 결과는 내되 MD-003 트리아지 사유 `low_resolution_preview`로 검토 목록에 올린다(저해상도는 표식을 놓치기 쉬움 = 과소 분류 위험).
5. **Given** `DWG_BACKEND: oda`, `DWG_FALLBACK: preview`이고 ODA 변환이 실패하면, **Then** 미리보기로 판정하고 근거에 대체 사실을 적는다.
6. **Given** 깨진 파일(위치값이 파일 밖, 센티널 불일치, 항목 크기 초과), **Then** 미리보기 없음으로 처리하고 서버는 오류 없이 안내를 낸다(파서는 읽기 범위를 파일 크기로 제한).

### Edge Cases
- `dwg2dxf`는 경고가 있어도 0이 아닌 종료 코드를 낼 수 있다. 현재처럼 "출력 파일 생성 여부"로 판단하는 규칙을 모든 백엔드에 유지한다.
- ODA 변환기는 입력·출력 폴더 단위로 동작한다. 요청마다 작업 폴더를 분리해 동시 요청 충돌을 막는다.
- 미리보기는 마지막으로 **저장할 때의 화면**이다(모형 공간·배치 중 저장 시점 화면). 도면 전체가 아닐 수 있다. 근거에 이 한계를 적는다.
- AutoCAD에서 미리보기 저장을 끈 파일(`THUMBSAVE`/`RASTERPREVIEW` 끔)·변환 도구로 만든 파일은 미리보기가 없다.
- R12 이하 옛 형식(AC1009 등)은 미리보기 위치가 달라 PoC에서는 지원하지 않는다(미리보기 없음 처리).
- 미리보기 판정 결과는 확률이 있어도 저해상도 한계 때문에 자동 확정하지 않을 수 있다(US4-4).

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 DWG→DXF 변환을 `DwgConverter` 인터페이스(convert(dwg_path, out_dir, timeout) → (dxf_path, error))로 분리해야 한다.
- **FR-002**: 시스템은 `libredwg`, `oda`, `preview`, `none` 구현을 제공하고 `CAD.DWG_BACKEND`로 고르게 해야 한다(기본은 현재와 같은 `libredwg`). `CAD.DWG_FALLBACK`(none|preview, 기본 none)으로 주 백엔드 실패 시 대체를 정한다.
- **FR-002a**: `preview` 백엔드는 DXF를 만들지 않고 미리보기 그림(PNG)을 돌려주며, 워커는 이를 기존 CAD 그림 판정 경로로 보낸다. 미리보기 추출은 표준 라이브러리와 기존 그림 라이브러리(Pillow)만 쓴다(GPL 도구 없음).
- **FR-002b**: 시스템은 결과에 `dwg_source`(dxf_libredwg | dxf_oda | embedded_preview), `preview_px`, `preview_format`을 남기고, 미리보기 짧은 변이 `PREVIEW_MIN_PX` 미만이면 MD-003 검토 사유 `low_resolution_preview`를 붙여야 한다.
- **FR-003**: 시스템은 백엔드 경로를 `CAD.DWG2DXF`(libredwg)와 `CAD.ODA_CONVERTER`(oda)로 받아 워커 인자로 넘겨야 한다.
- **FR-004**: 시스템은 변환기 상태(백엔드 이름, 경로 존재 여부)를 `/models` 응답에 포함해야 한다.
- **FR-005**: 저장소는 `THIRD_PARTY_LICENSES.md`와, 배포 구성별(개발·고객)로 포함되는 구성요소 표를 가져야 한다.

### Key Entities
- **DwgConverter**: name, available(), convert() → DXF 경로 또는 미리보기 그림 경로(+종류)
- **DwgPreview**: format(BMP|PNG|WMF), width, height, byte_size, png_path

### Success Criteria
- **SC-001**: libredwg 백엔드 결과가 기존과 100% 같다(tests/test_cad.py 통과).
- **SC-002**: 고객 배포 구성(`none`·`preview`·`oda`)의 설치 목록에 GPL 구성요소가 0개다.
- **SC-003**: 공개 DWG 10건(`/Volumes/데이터/dataset/캐드`)의 미리보기 추출 10/10 성공, 깨진 파일 시험에서 서버 오류 0건.
- **SC-004**: 미리보기가 있는 **정답 도면 세트**(AutoCAD 등으로 저장, 등급별 최소 5건)를 만들어 `preview`와 `libredwg`의 판정을 비교하고, 미리보기 판정의 **C 놓침(과소 분류)** 비율을 보고서에 적는다. 목표값은 첫 측정 뒤 정한다(저해상도라 낮을 수 있음).

## Assumptions
- ODA 사용 조건(회원 가입, 상용 SDK 비용)은 사업 측에서 결정한다.
- DWG 미리보기 형식은 ODA가 공개한 *Open Design Specification for .dwg files*를 따른다. 사양 문서를 읽고 직접 구현하는 것은 LibreDWG(GPL) 코드를 쓰지 않으므로 GPL 의무와 무관하다(구현 시 LibreDWG 소스를 참고하지 않는다).

[NEEDS CLARIFICATION: 고객 배포판에서 DWG를 미리보기 판정(preview)으로만 지원해도 되는지, ODA 라이선스를 구매할지, 아예 뺄지(none)?]

[NEEDS CLARIFICATION: 미리보기가 있는 정답 도면 세트(SC-004)를 AutoCAD로 만들 수 있는 환경이 있나? — 지금 정답 도면 6건은 미리보기가 없다]
