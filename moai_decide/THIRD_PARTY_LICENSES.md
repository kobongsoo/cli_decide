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

**MD-011 확인 (2026-12-16)**: 압축파일 · 이메일 분류에 더한 서버 패키지는 BSD · MIT · LGPL 뿐이다(2절 끝). GPL 인 `extract-msg` 는 빼고 자체 .msg 읽기 모듈로 바꿨다. → 위 표의 'GPL 구성요소' 결론은 그대로다. LGPL 패키지(tnefparse · py7zr 와 그 의존 넷)는 고치지 않고 별도 패키지로 설치 · import 하므로 고객이 바꿔 끼울 수 있다 — LGPL 고지 · 원본 위치 안내는 법무 확인 필요 항목에 함께 둔다.

**SC-002 확인**: DWG 쪽은 고객 구성 세 가지 모두 LibreDWG 를 넣지 않으므로 GPL 0개다.
**다만 DWG 와 별개로**, 동영상 분류 워커가 쓰는 `imageio-ffmpeg` 의 ffmpeg 실행 파일이 `--enable-gpl --enable-libx264 --enable-libx265` 로 빌드돼 있다(아래 4절). 고객 배포판에 동영상 분류를 넣는다면 **LGPL 빌드 ffmpeg 로 바꾸거나 고객이 직접 설치**하게 해야 GPL 0개가 된다. → 법무 확인 필요 항목.

## 2. 서버 (Python 3.12, 서버 전용 `.venv`) — 배포: 번들(설치 스크립트가 pip 로 설치)

> [bong][2026-12-17] 시스템 파이썬 3.9(`/usr/bin/python3`)에서 서버 전용 가상환경 `.venv`(3.12)로 옮기며 판을 새 환경 기준으로 고침. 3.12 에서 필요 없어져 빠진 것: exceptiongroup(3.11 부터 표준), Deprecated · wrapt(pikepdf 10 부터 안 씀), pyzstd(py7zr 1.1 부터 backports-zstd), numpy(서버 코드는 안 씀 — CAD · 동영상 워커만 씀).

| 패키지 | 판 | 라이선스 | 비고 |
|---|---|---|---|
| fastapi | 0.168.1 | MIT | |
| annotated-doc | 0.0.7 | MIT | fastapi 의존 (3.12 환경에서 새로 들어옴) |
| opentelemetry-api | 1.46.1 | Apache-2.0 | fastapi 의존 (3.12 환경에서 새로 들어옴) |
| starlette | 1.10.0 | BSD-3-Clause | fastapi 의존 |
| uvicorn | 0.58.0 | BSD-3-Clause | |
| h11 | 0.16.0 | MIT | |
| anyio | 4.16.0 | MIT | |
| click | 8.5.1 | BSD | |
| pydantic | 2.14.4 | MIT | |
| pydantic_core | 2.50.5 | MIT | |
| annotated-types | 0.8.0 | MIT | |
| typing-inspection | 0.4.5 | MIT | |
| typing_extensions | 4.16.0 | PSF-2.0 | |
| PyYAML | 6.0.5 | MIT | |
| requests | 2.34.2 | Apache-2.0 | |
| urllib3 | 2.8.1 | MIT | |
| idna | 3.22 | BSD-3-Clause | |
| charset-normalizer | 3.5.3 | MIT | |
| certifi | 2026.11.20 | **MPL-2.0** | 파일 단위 약한 copyleft — 고치지 않고 그대로 배포하면 소스 공개 의무 없음(원본 위치 안내) |
| pikepdf | 10.18.4 | **MPL-2.0** | 위와 같음. 안에 qpdf(Apache-2.0) 포함 |
| lxml | 6.2.1 | BSD-3-Clause | pikepdf 의존 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | |
| pillow | 13.0.0 | MIT-CMU (HPND) | 그림 처리 · DWG 미리보기 PNG 변환 |
| openpyxl | 3.1.5 | MIT | 개발 도구(tools/taxonomy_eval.py)만 — 배포판 제외 가능 |
| et_xmlfile | 2.0.0 | MIT | openpyxl 의존 |
| **— 압축파일 · 이메일 재귀 분류 (MD-011, 2026-12-16 추가) —** | | | |
| olefile | 0.47 | BSD | Outlook .msg(OLE) 읽기 — 자체 모듈 `src/loader/msg_reader.py` 가 씀 |
| compressed-rtf | 1.0.7 | MIT | (선택) RTF 본문만 있는 .msg 풀기 · tnefparse 의 선택 의존 |
| tnefparse | 1.4.0 | **LGPLv3** | winmail.dat(TNEF) 풀기. 순수 파이썬 · 고치지 않고 별도 패키지로 import — 고객이 바꿔 끼울 수 있음 |
| py7zr | 1.1.4 | **LGPL-2.1-or-later** | 7z 풀기. 순수 파이썬 · 고치지 않음 |
| pyppmd | 1.3.3 | **LGPL-2.1-or-later** | py7zr 의존 (C 확장, 동적 로드) |
| pybcj | 1.0.8 | **LGPL-2.1-or-later** | py7zr 의존 (C 확장, 동적 로드) |
| backports-zstd | 1.9.0 | PSF-2.0 | py7zr 의존 (pyzstd 대신, 3.12 환경에서 새로 들어옴) |
| inflate64 | 1.0.4 | **LGPL-2.1-or-later** | py7zr 의존 (C 확장, 동적 로드) |
| multivolumefile | 0.2.3 | **LGPL-2.1+** | py7zr 의존 |
| pycryptodomex | 3.24.2 | BSD, Public Domain | py7zr 의존 (암호 7z 판별) |
| brotli | 1.2.1 | MIT | py7zr 의존 |
| psutil | 7.2.2 | BSD-3-Clause | py7zr 의존 |
| texttable | 1.7.5 | MIT | py7zr 의존 |
| **— 에이전트 등급 가드 MCP 어댑터 (MD-029, 2026-12-23 추가) —** | | | GPL · LGPL 없음 |
| mcp · mcp-types | 2.4.0 | MIT | 공식 MCP Python SDK. `src/server/mcp_server.py` 만 씀 (판정 서버는 import 하지 않음) |
| httpx2 · httpcore2 | 2.18.1 | BSD-3-Clause | mcp 의존 (어댑터의 HTTP 클라이언트) |
| sse-starlette | 4.0.1 | BSD-3-Clause | mcp 의존 |
| python-multipart | 0.0.37 | Apache-2.0 | mcp 의존 |
| pyjwt | 2.15.1 | MIT | mcp 의존 |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | mcp 의존 |
| cffi | 2.1.1 | MIT-0 | cryptography 의존 |
| pycparser | 3.12 | BSD-3-Clause | cffi 의존 |
| jsonschema · jsonschema-specifications | 4.26.0 · 2025.9.1 | MIT | mcp 의존 |
| referencing · rpds-py · attrs | 0.37.0 · 2026.9.1 · 26.1.0 | MIT | jsonschema 의존 |
| truststore | 0.10.5 | MIT | mcp 의존 |

> **MD-011 에서 뺀 것**: `extract-msg` 0.58.3 은 **GPL** 이라 서버 의존에서 뺐다(2026-12-16, `requirements.txt`). .msg 는 자체 모듈 `src/loader/msg_reader.py`(olefile 위, Microsoft 공개 사양 [MS-OXMSG] · [MS-OXPROPS] 만 보고 작성, extract-msg 소스는 보지 않음)로 읽는다.
> 이 개발 기기의 user site 에는 extract-msg 가 아직 설치돼 있고, 그것이 끌고 온 **`RTFDE`(LGPLv3) → `oletools`(BSD) → `pcodedmp`(GPLv3)** 도 남아 있다. 서버 코드는 이들을 import 하지 않으며 `tnefparse` 도 RTFDE 를 쓰지 않는다(tnefparse 의 선택 의존은 compressed-rtf 뿐). **고객 배포판은 `requirements.txt` 로 새 환경에 설치하므로 이 넷(extract-msg · RTFDE · oletools · pcodedmp)은 들어가지 않는다.** 배포판을 만든 뒤 7절 명령으로 GPL 이 0개인지 다시 확인한다.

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

### 6-1. 리눅스 추론 서버 (MD-019 1단계, 2026-12-18 추가) — 배포: 고객이 GPU 서버에 따로 설치

> moai_decide 서버 코드는 vLLM 을 import 하지 않는다 (HTTP 로만 부름 — 서버 쪽 새 의존성 0, 변환 도구도 표준 라이브러리만). 아래는 **고객 서버에 함께 설치를 안내할 때** 고지할 후보이며, 판 · 의존 라이선스는 리눅스 GPU 서버 확보 후 실제 설치본으로 다시 조사한다(미검증).

| 구성요소 | 설정 키 | 라이선스 | 비고 |
|---|---|---|---|
| vLLM | `MODELS.LLM_BACKEND: vllm` · `LLM_BASE_URL` | Apache-2.0 | 공개 저장소 기준 — 설치 판 미확인. PyTorch(BSD-3-Clause) · CUDA 런타임(NVIDIA EULA) 등 의존은 설치 후 `pip-licenses` 로 조사 |
| Qwen3.5-4B 원본 가중치 (+ 자체 LoRA 의 PEFT 변환본) | `LLM_MODEL`(LoRA 이름) · `LLM_ADAPTER_PATH` | Apache-2.0 (예상) | MLX 4bit 판과 같은 원본 — **원본 모델 카드 확인 필요**. 변환본은 자체 LoRA(`tools/convert_lora_mlx_to_peft.py`) |

### 6-2. 이미지 유형 예시 임베딩 (MD-022 1단계, 2026-12-18 추가) — 배포: 기능을 켤 때만 선택 설치 · 반입

> 기능 끔(`FEWSHOT.ENABLED: false`, 기본)이면 서버는 아래 패키지를 import 하지 않고 가중치도 읽지 않는다. 패키지는 `requirements-fewshot.txt`(판 잠정 고정), 가중치는 오프라인 반입(`models/<이름>/`, safetensors · SHA256SUMS · LICENSE · 모델 카드 사본). **판 · HF 커밋 해시는 모델 반입(T002a, GPU 사용 가능해지면 실행) 때 실제 반입본으로 기입한다(미검증).** 조사 근거: `specs/MD-022-image-fewshot-examples/research.md`.

| 구성요소 | 설정 키 | 라이선스 | 비고 |
|---|---|---|---|
| torch 2.7.1 (맥) · 2.7.1+cpu (리눅스) | `requirements-fewshot.txt` | BSD-3-Clause | 리눅스는 CPU 휠만 (CUDA 휠의 NVIDIA 라이브러리 · 약관 회피) |
| transformers 4.53.2 | 〃 | Apache-2.0 | `local_files_only=True` 로컬 적재만 |
| safetensors 0.5.3 | 〃 | Apache-2.0 | pickle `.bin` 가중치는 받지 않음 (코드에서 거부) |
| tokenizers (transformers 의존) | 〃 | Apache-2.0 | 글자부는 안 쓰지만 설치됨 |
| DINOv2-B/14 `facebook/dinov2-base` | `FEWSHOT.MODEL: dinov2` · `MODEL_PATH` | Apache-2.0 (가중치 · 코드) | 기본. 커밋 해시 · LICENSE 사본은 반입 때 기입. 저장소의 비상업 부속물(XRay-DINO · Cell-DINO)은 반입 안 함 |
| SigLIP2-B/16 영상부 `google/siglip2-base-patch16-224` | `FEWSHOT.MODEL: siglip2` | Apache-2.0 | A/B 비교 후보 (T015). 커밋 해시는 반입 때 기입 |

### MD-049 망분리용 워드 설치 프로그램 (`addin/word-native/`, 서버에는 들어가지 않음)

| 구성요소 | 쓴 곳 | 라이선스 | 비고 |
|---|---|---|---|
| WebView2 SDK 1.0.2903.40 (`Microsoft.Web.WebView2.Core.dll` · `WebView2Loader.dll`) | MSI 안에 넣음 | SDK 묶음의 LICENSE.txt | 시험용 MSI 는 Visual Studio 에 든 파일로 만듦. **납품용은 NuGet 의 정식 묶음과 그 LICENSE.txt 로 다시 만들 것** |
| WebView2 런타임 | 넣지 않음 | Microsoft 약관 | 없는 PC 는 기관이 오프라인 설치본으로 따로 설치 |

### MD-040 직원 PC 문서 에이전트 (`agent/`, 서버에는 들어가지 않음)

| 구성요소 | 쓴 곳 | 라이선스 | 비고 |
|---|---|---|---|
| 파이썬 3.12 와 표준 라이브러리 | `moai_agent.exe` 안에 들어감 | PSF-2.0 | 함께 묶이는 OpenSSL(Apache-2.0) · SQLite(퍼블릭 도메인) 등은 파이썬 배포본의 LICENSE.txt 참고 |
| PyInstaller 6.22.3 의 부트로더 | `moai_agent.exe` 안에 들어감 | GPL-2.0-or-later + 부트로더 예외 | 예외 조항으로, 만든 exe 는 원하는 라이선스로 배포할 수 있음. PyInstaller 자체는 납품하지 않음 |

### 참고만 한 공개 프로젝트 (코드 · 패키지를 넣지 않음)

| 이름 | 쓴 곳 | 라이선스 | 비고 |
|---|---|---|---|
| detect-secrets (Yelp) | `src/classifier/secret_detector.py` (MD-044) | Apache-2.0 | 탐지 유형 구성만 참고. 정규식 · 검증은 직접 작성 |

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
