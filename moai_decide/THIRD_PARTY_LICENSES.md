# 서드파티 라이선스 목록 (moai_decide)

> 작성 2026-12-16 (MD-008 US3). **법무 검토용 입력 자료**이며 법률 판단이 아니다.
> 조사 방법: 각 파이썬 환경에서 `importlib.metadata` 로 패키지 메타데이터(License-Expression, 분류자)를 읽음 — `pip-licenses` 는 설치돼 있지 않아 같은 정보를 직접 읽었다. 네이티브 도구는 `--version` 출력, 모델은 가중치 폴더의 `README.md` `license:` 줄.
> 판은 이 개발 기기(macOS)에 실제 설치된 것. 고객 배포판을 새로 만들 때 다시 조사한다(아래 "다시 조사하는 법").

## 1. 결론 — 배포 구성별 GPL 구성요소

| 구성 | DWG 처리 | GPL 구성요소 | 비고 |
|---|---|---|---|
| 개발 (지금 기기) | `libredwg` | **LibreDWG(dwg2dxf, GPLv3)**, **동영상 워커의 ffmpeg 실행 파일(GPL 빌드)** | 사내 개발 · 시험 전용 |
| 고객 — `none` | DWG 안 읽음 | 0개 (동영상 기능을 빼거나 ffmpeg 를 LGPL 빌드로 바꿀 때) | DXF 로 내보내 달라고 안내 |
| 고객 — `preview` | DWG 내장 미리보기 | 0개 (같은 조건) | 미리보기 해석은 자체 코드(`src/cad/dwg_preview.py`, ODA 공개 사양만 참고) |
| 고객 — `oda` | ODA File Converter | 0개 (같은 조건) | ODA 도구는 무료 배포 · 별도 약관 — 고객이 직접 설치 권장 |

**SC-002 확인**: DWG 쪽은 고객 구성 세 가지 모두 LibreDWG 를 넣지 않으므로 GPL 0개다.
**다만 DWG 와 별개로**, 동영상 분류 워커가 쓰는 `imageio-ffmpeg` 의 ffmpeg 실행 파일이 `--enable-gpl --enable-libx264 --enable-libx265` 로 빌드돼 있다(아래 4절). 고객 배포판에 동영상 분류를 넣는다면 **LGPL 빌드 ffmpeg 로 바꾸거나 고객이 직접 설치**하게 해야 GPL 0개가 된다. → 법무 확인 필요 항목.

## 2. 서버 (Python 3.9, `/usr/bin/python3`) — 배포: 번들(설치 스크립트가 pip 로 설치)

| 패키지 | 판 | 라이선스 | 비고 |
|---|---|---|---|
| fastapi | 0.128.8 | MIT | |
| starlette | 0.49.3 | BSD-3-Clause | fastapi 의존 |
| uvicorn | 0.39.0 | BSD-3-Clause | |
| h11 | 0.16.0 | MIT | |
| anyio | 4.12.1 | MIT | |
| click | 8.1.8 | BSD | |
| pydantic | 2.13.5 | MIT | |
| pydantic_core | 2.46.5 | MIT | |
| annotated-types | 0.7.0 | MIT | |
| typing-inspection | 0.4.2 | MIT | |
| typing_extensions | 4.16.0 | PSF-2.0 | |
| exceptiongroup | 1.3.2 | MIT | |
| PyYAML | 6.0.3 | MIT | |
| requests | 2.32.5 | Apache-2.0 | |
| urllib3 | 2.6.3 | MIT | |
| idna | 3.20 | BSD-3-Clause | |
| charset-normalizer | 3.5.3 | MIT | |
| certifi | 2026.11.20 | **MPL-2.0** | 파일 단위 약한 copyleft — 고치지 않고 그대로 배포하면 소스 공개 의무 없음(원본 위치 안내) |
| pikepdf | 9.11.0 | **MPL-2.0** | 위와 같음. 안에 qpdf(Apache-2.0) 포함 |
| lxml | 6.2.1 | BSD-3-Clause | pikepdf 의존 |
| Deprecated | 1.3.1 | MIT | pikepdf 의존 |
| wrapt | 2.5.2 | BSD-2-Clause | |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | |
| pillow | 11.3.0 | MIT-CMU (HPND) | 그림 처리 · DWG 미리보기 PNG 변환 |
| numpy | 2.0.2 | BSD-3-Clause | |
| openpyxl | 3.1.5 | MIT | 개발 도구(tools/taxonomy_eval.py)만 — 배포판 제외 가능 |
| et_xmlfile | 2.0.0 | MIT | openpyxl 의존 |

## 3. CAD 워커 (Python 3.12, `.venv_cad`) — 배포: 번들

| 패키지 | 판 | 라이선스 | 비고 |
|---|---|---|---|
| ezdxf | 1.4.5 | MIT | DXF 읽기 · 그리기 |
| matplotlib | 3.11.2 | PSF 기반(matplotlib License) | DXF 미리보기 그림 |
| contourpy | 1.4.0 | BSD-3-Clause | |
| cycler | 0.12.1 | BSD | |
| kiwisolver | 1.5.1 | BSD | |
| fonttools | 4.69.1 | MIT | |
| pyparsing | 3.3.3 | MIT | |
| python-dateutil | 4.0.0 | BSD-3-Clause | |
| tzdata | 2026.6 | Apache-2.0 | |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | |
| pillow | 13.0.0 | MIT-CMU (HPND) | |
| olefile | 0.47 | BSD | 상용 원본(OLE) 미리보기 |
| trimesh | 5.2.5 | MIT | STL 등 3D |
| vtk | 9.6.2 | BSD | |
| cadquery-ocp | 8.0.1.1.0 | Apache-2.0 | 안에 **OpenCASCADE(LGPL-2.1 + 예외)** 포함 — 동적 링크 그대로 배포, 수정 안 함 |
| cadquery-ocp-proxy | 8.0.1.1.0 | Apache-2.0 | |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | |
| typing_extensions | 4.16.0 | PSF-2.0 | |

## 4. 동영상 워커 (`VIDEO.WORKER_PYTHON` 환경) — 배포: 번들(동영상 기능을 넣을 때만)

| 패키지 | 판 | 라이선스 | 비고 |
|---|---|---|---|
| opencv-python-headless | 5.1.0.95 | Apache-2.0 | 프레임 읽기 |
| imageio-ffmpeg | 0.8.2 | BSD (파이썬 부분) | **함께 오는 ffmpeg 9.0 실행 파일은 GPL 빌드**(`--enable-gpl`, x264 · x265) |
| mlx | 0.32.5 | MIT | 애플 실리콘 전용 |
| mlx-whisper | 0.4.3 | MIT | |
| yt-dlp | 2026.11.23 | Unlicense | URL 동영상 받기 — 고객판에서 뺄지 검토 |
| numpy | 2.5.5 | (위와 같음) | |

## 5. 네이티브 도구 · 동봉 라이브러리

| 도구 | 판 | 라이선스 | 배포 방식 | 구성 |
|---|---|---|---|---|
| LibreDWG `dwg2dxf` | 0.15 | **GPLv3** | 번들 안 함 — 개발 기기에서 `brew install libredwg` | 개발(`DWG_BACKEND: libredwg`)만 |
| ODA File Converter | 27.11 (macOS arm64, 2026-12-16 설치 · 검증) | ODA 무료 배포 도구(guestfiles), 별도 사용 약관 — 받을 때 동의 절차 없음, 재배포 조건은 법무 확인 필요 | 고객 직접 설치 권장 (`CAD.ODA_CONVERTER` 에 경로) | `oda` |
| ffmpeg (imageio-ffmpeg 동봉) | 9.0 | **GPL**(이 빌드) | 파이썬 패키지와 함께 들어옴 | 동영상 기능 |
| struct_docparse (sdp) 0.4.0 | 0.4.0 | MIT (자체) | 번들 (`lib/`) | 문서 파서 |
| └ pdfium | (동봉) | BSD-3-Clause / Apache-2.0 | 번들 | `lib/…/licenses/pdfium` 참고 |
| └ onnxruntime | (동봉) | MIT | 번들 | `lib/…/licenses/onnxruntime` 참고 |

DWG 내장 미리보기 해석(`src/cad/dwg_preview.py`)은 자체 작성 코드다. **ODA 공개 사양서(Open Design Specification for .dwg files)만 보고** 구현했고 LibreDWG 소스는 보지 않았다(GPL 오염 방지, 파일 머리 주석에 같은 내용).

## 6. 모델 가중치 — 배포: 고객 설치(모델 서버에 따로 올림)

| 모델 | 설정 키 | 라이선스 | 근거 |
|---|---|---|---|
| Qwen3.5-4B-MLX-4bit (+ 자체 LoRA `qwen35-4b-mc-lora`) | `MODELS.LLM_MODEL` · `LLM_ADAPTER_PATH` | Apache-2.0 | 가중치 폴더 README `license: apache-2.0` · LoRA 는 자체 학습 |
| qwen4-35b-a3b-reap25-ssd (REAP 25% 가지치기 · 양자화 파생본) | `MODELS.VLM_MODEL` | Apache-2.0 | 가중치 폴더 README `license: apache-2.0` (파생본이라 원본 모델 카드도 확인 필요) |
| whisper-large-v3-turbo (MLX) | `VIDEO.STT_MODEL_PATH` | MIT (OpenAI Whisper) | 원본 모델 카드 기준 — 이 폴더 README 에는 라이선스 줄 없음, **확인 필요** |
| BAAI/bge-m3 | `MODELS.EMBEDDING_MODEL` | MIT | 원본 모델 카드 기준 — 로컬 폴더 미확인 |

## 7. 다시 조사하는 법

```bash
# 각 환경에서 (서버 · CAD 워커 · 동영상 워커)
python -c "import importlib.metadata as m
for d in sorted(m.distributions(), key=lambda d: d.metadata['Name'].lower()):
    meta = d.metadata
    print(meta['Name'], d.version, meta.get('License-Expression') or meta.get('License','')[:60])"
# ffmpeg 빌드 설정 (GPL 여부)
python -c "import imageio_ffmpeg,subprocess;print(subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-version'],capture_output=True,text=True).stdout[:400])"
dwg2dxf --version
```
