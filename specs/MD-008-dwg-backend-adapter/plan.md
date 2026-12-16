# Implementation Plan: MD-008 DWG 변환 백엔드 분리

- **Spec**: `specs/MD-008-dwg-backend-adapter/spec.md` · **기준 커밋**: `ea75986`

## Summary
`cad_worker.py`의 `convert_dwg_to_dxf()`를 `src/cad/dwg_backends.py`의 백엔드 클래스들로 옮긴다. 워커는 `--dwg-backend`와 `--oda-converter` 인자를 받는다. `cad_extractor.build_cad_config()`가 settings 값을 넘긴다. 라이선스 목록 문서를 작성한다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad` 파이썬이고 서버는 Python 3.9이다.
- **Primary Dependencies**: subprocess(표준). ODA File Converter는 외부 실행 파일이다.
- **Testing**: unittest. 가짜 변환기 스크립트로 성공·실패·시간 초과를 재현하고, 기존 `tests/test_cad.py`로 회귀를 확인한다.

## Constitution Check
- [x] 설정 주도: `CAD.DWG_BACKEND`, `CAD.ODA_CONVERTER`
- [x] security.py: 변환기 경로는 설정값만 쓰고, 사용자 입력으로 실행 파일을 지정할 수 없다.
- [x] 주석 관례 `# [bong][2026-12-xx]`

## Project Structure
```
moai_decide/src/cad/dwg_backends.py      # (신규) LibreDwgConverter, OdaConverter, NoneConverter, get_converter()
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

## Phase 1: Design
- **인터페이스**: `class DwgConverter: name:str; def available(self)->bool; def convert(self, dwg_path, out_dir, timeout_sec)->tuple[str,str]`
- **quickstart**: `DWG_BACKEND: none`으로 두고 DWG를 분류해 안내 오류가 나오는지 확인한다. 그다음 `libredwg`로 바꿔 기존 결과와 비교한다.

## Complexity Tracking
해당 없음.

## 위험과 대책
- ODA 변환 결과 DXF는 LibreDWG 결과와 판(버전)·엔터티 표현이 다를 수 있다. CAD 평가셋으로 두 백엔드의 판정 차이를 측정한다.
