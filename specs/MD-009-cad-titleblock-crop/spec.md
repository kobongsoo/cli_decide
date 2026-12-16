# Feature Specification: CAD 표제란 고해상도 크롭(1단계: 규칙 기반)

- **Feature ID**: MD-009 · **폴더**: `specs/MD-009-cad-titleblock-crop/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-009 "CAD 표제란 영역 검출·고해상도 크롭 판독". 근거는 다음과 같다.
  - FELD 벤치마크: 표제란 검출에서 RF-DETR이 mAP 0.989를 냈다.
  - Blueprint(arXiv 2602.13345): 영역을 검출한 뒤 VLM으로 필드를 판독한다.
  - Sentra: 표제란 속성을 추출한다.
- **검토 반영**
  - `render_dxf()`는 `CAD.RENDER_DPI`(기본 120)로 도면 한 장만 그린다.
  - 1단계는 **해상도 옵션 + 우하단 비율 규칙 크롭을 두 번째 이미지로 함께 넣는 것**으로 한다(3~4MD). 검출 모델(RF-DETR/YOLO)은 실제 고객 도면 검증셋이 생긴 뒤로 미룬다.
  - 상용 CAD 원본(내장 미리보기)은 해상도가 낮아 효과가 적으므로 대상에서 뺀다.

## User Scenarios & Testing

### User Story 1 — 작은 표제란 글씨도 읽게 하기 (Priority: P1)
DXF·DWG 2D 도면이면 전체 미리보기와 함께 표제란 후보 영역(우하단 등)을 고해상도로 잘라 VLM에 두 번째 이미지로 넣는다. 그러면 작성 부서·보안 표시·프로젝트명을 판독할 수 있다.

**Why this priority**: 도면 전체를 1200px로 그리면 표제란 글씨가 몇 픽셀이 되어 VLM이 놓친다. 판정 근거의 질과 S/C 탐지율이 바로 오른다.

**Independent Test**
- 대상: 표제란에만 회사명·"대외비" 표시가 있는 시험 도면 10건(`tests/make_cad_s_samples.py` 확장).
- 방법: 크롭을 켰을 때와 껐을 때를 비교한다.
- 측정: 판정 근거에 표제란 필드가 언급되는 비율, 그리고 S 판정 정확도.

**Acceptance Scenarios**:
1. **Given** `CAD.TITLEBLOCK_CROP: true`인 A1 도면, **When** 분류하면, **Then** VLM 요청에 이미지가 2장 들어가고, 결과 detail에 "표제란 판독: …"이 있다.
2. **Given** 표제란이 좌하단에 있는 도면, **When** 우하단 크롭에 글자가 거의 없으면(잉크 비율이 기준 미만), **Then** 후보 순서(우하단 → 좌하단 → 하단 띠)대로 다음 후보를 쓴다.
3. **Given** 3D 모델이나 상용 CAD 원본, **When** 분류하면, **Then** 크롭하지 않는다(현재 동작과 같다).

### User Story 2 — 크롭 판독을 근거에 구조화 (Priority: P2)
결과 근거에 표제란 필드(기관·부서·도면명·도번·작성자·보안 표시)를 따로 적는다.

### Edge Cases
- 도면 범위(extents)가 비정상적으로 크면(외곽 쓰레기 엔터티) 비율 크롭이 빗나간다. 이 경우 실제 엔터티 밀도로 경계를 다시 잡는다.
- VLM 이미지 2장은 토큰과 시간을 늘린다. 이미지 크기 상한은 `TITLEBLOCK_MAX_PX`로 둔다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 2D 도면 렌더링 시 크롭 옵션이 켜져 있으면 표제란 후보 영역을 `TITLEBLOCK_DPI`(기본 300)로 다시 그려 저장해야 한다.
- **FR-002**: 시스템은 후보 규칙(우하단 30%×25% → 좌하단 → 하단 20% 띠)과 잉크 비율 기준으로 크롭을 고른다.
- **FR-003**: 시스템은 combined 모드 VLM 판정에 크롭 이미지를 두 번째 이미지로 넣고, 프롬프트에 "두 번째 그림은 표제란 확대"라는 안내를 추가한다.
- **FR-004**: 시스템은 `CAD.TITLEBLOCK_CROP`(기본 false), `TITLEBLOCK_DPI`, `TITLEBLOCK_MAX_PX`로 기능을 제어한다.
- **FR-005**: 시스템은 결과 processing에 크롭 사용 여부와 영역 좌표를 기록한다.

### Key Entities
- **TitleBlockCrop**: image_path, region(x0,y0,x1,y1 비율), ink_ratio, candidate_rank

### Success Criteria
- **SC-001**: 표제란 표시 시험 도면 10건의 S 판정 정확도가 크롭 사용 시 기존보다 20%p 이상 오른다.
- **SC-002**: 공개(O) 도면 43건의 오탐(S/C 판정)이 늘지 않는다(CAD_VLM통합판정 평가셋).
- **SC-003**: 도면당 추가 지연이 4초 이하다.

## Assumptions
- 국내 도면 표제란은 대부분 우하단에 있다(KS/ISO 관례).
