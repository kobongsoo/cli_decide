# Implementation Plan: MD-008 DWG 변환 백엔드 분리

- **Spec**: `specs/MD-008-dwg-backend-adapter/spec.md` · **기준 커밋**: `ea75986`

## Summary
`cad_worker.py`의 `convert_dwg_to_dxf()`를 `src/cad/dwg_backends.py`의 백엔드 클래스들로 옮긴다. `preview` 백엔드는 `src/cad/dwg_preview.py`(신규)로 DWG 내장 미리보기를 꺼내 PNG로 바꾸고, 워커는 이를 기존 CAD 그림 판정 경로(VLM)로 보낸다. 워커는 `--dwg-backend`와 `--oda-converter` 인자를 받는다. `cad_extractor.build_cad_config()`가 settings 값을 넘긴다. 라이선스 목록 문서를 작성한다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad` 파이썬이고 서버는 Python 3.9이다.
- **Primary Dependencies**: subprocess(표준). ODA File Converter는 외부 실행 파일이다.
- **Testing**: unittest. 가짜 변환기 스크립트로 성공·실패·시간 초과를 재현하고, 기존 `tests/test_cad.py`로 회귀를 확인한다.

## Constitution Check
- [x] 설정 주도: `CAD.DWG_BACKEND`(libredwg|oda|preview|none), `CAD.DWG_FALLBACK`(none|preview), `CAD.ODA_CONVERTER`, `CAD.PREVIEW_MIN_PX`
- [x] security.py: 변환기 경로는 설정값만 쓰고, 사용자 입력으로 실행 파일을 지정할 수 없다.
- [x] 주석 관례 `# [bong][2026-12-xx]`

## Project Structure
```
moai_decide/src/cad/dwg_backends.py      # (신규) LibreDwgConverter, OdaConverter, PreviewConverter, NoneConverter, get_converter()
moai_decide/src/cad/dwg_preview.py       # (신규) read_dwg_preview(path) → DwgPreview 목록, to_png() — 표준 라이브러리 + Pillow
moai_decide/src/cad/cad_worker.py        # convert_dwg_to_dxf → 백엔드 호출, argparse --dwg-backend --oda-converter
moai_decide/src/cad/cad_extractor.py     # build_cad_config에 백엔드 설정 전달
moai_decide/src/server/app.py            # /models 응답에 CAD 변환기 상태
moai_decide/config/settings.yaml         # CAD.DWG_BACKEND, CAD.ODA_CONVERTER
moai_decide/THIRD_PARTY_LICENSES.md      # (신규)
moai_decide/tests/test_dwg_backends.py   # (신규)
```

## Phase 0: Research
- **결정 1**: ODA File Converter 명령줄 형식(`ODAFileConverter <in_dir> <out_dir> <out_ver> DXF 0 1 <filter>`)에 맞춰 요청마다 임시 입력 폴더를 만든다.
- **결정 2**: 기본값은 libredwg로 둬 개발 환경에서 회귀가 없게 한다. 고객 배포 compose·설치 스크립트에서 none이나 oda를 지정한다.
- **결정 3**: 라이선스 목록은 pip-licenses 출력과 수작업 표(네이티브 도구, 모델)를 합쳐 만든다.
- **결정 4 (2차)**: `preview` 백엔드 추가. 미리보기 위치 = 파일 0x0D의 4바이트 위치값 → 16바이트 시작 센티널(`1F 25 6D 07 D4 36 28 28 9D 57 CA 3F 9D 44 10 2B`) → 전체 크기(4) → 항목 수(1) → 항목마다 코드(1: 헤더, 2: BMP, 3: WMF, 6: PNG)·시작·크기. BMP는 파일 머리(BITMAPFILEHEADER) 없이 DIB로 들어 있으므로 머리를 붙여 Pillow로 연다. **근거**: 사전 시험에서 R14(AC1014)~2018(AC1032) 공개 DWG 10건 모두 이 규칙으로 읽혔다. **대안**: LibreDWG로 미리보기 추출 → GPL(기각), WMF 변환 → 추가 도구 필요(범위 밖).
- **결정 5 (2차)**: 미리보기 판정은 기존 CAD 그림 판정(VLM) 경로를 그대로 쓰고, 프롬프트에 "저해상도 미리보기"임을 알린다. 짧은 변 < 300px이면 MD-003 `low_resolution_preview` 검토 사유. **근거**: 옛 판 미리보기(약 180×90)는 표식 글자를 읽기 어려워 C를 놓칠 수 있다.
- **결정 6 (2차)**: 구현은 ODA 공개 사양 문서만 보고 한다. LibreDWG 소스를 참고하지 않는다(GPL 오염 방지, 코드 리뷰 때 확인).

## Phase 1: Design
- **인터페이스**: `class DwgConverter: name:str; kind:str  # 'dxf' | 'image'; def available(self)->bool; def convert(self, dwg_path, out_dir, timeout_sec)->tuple[str,str]` — preview는 kind='image'로 PNG 경로를 돌려준다
- **사전 확인 도구**: `tools/dwg_preview_probe.py <DWG…>` — 판·미리보기 항목·크기를 표로(정답 도면 세트를 만들 때 미리보기 유무 확인용)
- **quickstart**: `DWG_BACKEND: none`으로 두고 DWG를 분류해 안내 오류가 나오는지 확인한다. `preview`로 바꿔 공개 DWG의 미리보기 판정과 `dwg_source` 를 확인한다. 그다음 `libredwg`로 바꿔 기존 결과와 비교한다.

## Complexity Tracking
해당 없음.

## 위험과 대책
- ODA 변환 결과 DXF는 LibreDWG 결과와 판(버전)·엔터티 표현이 다를 수 있다. CAD 평가셋으로 두 백엔드의 판정 차이를 측정한다.
- 미리보기 판정이 표식을 놓쳐 과소 분류 → 저해상도 검토 사유, 근거에 한계 명시, SC-004로 C 놓침률 측정.
- 정답 도면 6건에 미리보기가 없어 효과를 못 잼 → AutoCAD(또는 미리보기를 쓰는 CAD)로 정답 도면을 다시 저장한 세트를 만든다(확인 필요 항목).
- 악의적·깨진 파일로 파서가 큰 메모리를 잡음 → 위치·크기를 파일 크기 안으로 검사하고, 그림 크기 상한(예: 4096px)을 둔다.
