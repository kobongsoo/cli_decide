# moai_decide 설계서

> **프로젝트명** : moai_decide
> **버전** : v0.1 (설계 단계)
> **작성일** : 2026-12-08
> **최종 수정** : 2026-12-15 — CAD 분류(DXF · DWG · STEP · IGES · STL · FreeCAD FCStd) 추가, 상용 CAD 원본은 STEP · DXF · DWG 로 내보내 보내야 함 (5-5 · 6-5 · 11-4 · 13장 Phase 7)
> **참조 프로젝트** : `/project/Decide` (logits 기반 분류 실험, C/S/O 파인튜닝, 유튜브 AV 분류)

---

## 1. 프로젝트 개요

### 1-1. 한 줄 요약

**문서·이미지·동영상·CAD(2D 도면·3D 모델)를 입력하면 AI가 C/S/O(보안등급)로 분류하고, 등급·근거·확률을 JSON으로 돌려주는 콘텐츠 분류 시스템.**

### 1-2. 배경

공공기관·기업에서는 방대한 양의 문서·이미지·동영상이 오가지만, 어떤 등급(민감도)인지 일일이 사람이 판단하기에는 시간이 너무 오래 걸린다.
기존 `/project/Decide` 프로젝트에서 Qwen3.6 logits(logprob) 방식을 텍스트 분류에 적용해 94%+ 정확도를 확인했고, C/S/O 3등급 분류에 대한 LoRA 파인튜닝까지 완료한 상태다.
본 프로젝트(`moai_decide`)는 그 기반 위에 **다양한 미디어 유형(문서·이미지·동영상)** 을 받아 자동으로 C/S/O 등급을 판정하는 파이프라인을 구축하는 것이 목표다.

### 1-3. 목표

| 구분 | 내용 |
|------|------|
| **입력** | 문서경로, 이미지경로, 동영상경로, CAD 경로 (로컬 파일 + HTTP/HTTPS URL 모두 허용) — CAD 는 2026-12-15 추가 |
| **출력** | C/S/O 분류 결과, 분류 근거, 각 등급 확률 (JSON) |
| **분류 기준** | 공공기관의 정보공개에 관한 법률 제9조 비공개 대상 정보 1~8호 → C(1~4호) / S(5~8호) / O(해당 없음) |
| **AI 모델** | LLM(텍스트 분류), VLM(이미지·동영상 프레임 이해), STT(동영상 음성 전사), 임베딩(유사 문서 검색 보강) |

---

## 2. 분류 기준 (C/S/O 정의)

기준 문서는 `/project/Decide/finetune/cso/cso_policy.yaml` 이며, 아래 표는 그 요약이다.

### 2-1. 등급 정의

| 등급 | 코드 | 근거 조문 | 내용 요약 |
|------|------|-----------|-----------|
| **Critical** | C | 제9조 1~4호 | 법령상 비밀, 국가안보·국방·통일·외교, 국민의 생명·신체·재산 보호, 진행 중인 재판·수사 |
| **Secure** | S | 제9조 5~8호 | 감사·입찰·인사·의사결정 과정, 개인정보, 법인 영업비밀, 부동산 투기 우려 |
| **Open** | O | 해당 없음 | 위 비공개 사유에 해당하지 않는 정보 (보도자료·공고·공개 통계·확정 결과 등) |

### 2-2. 경계 판단 규칙

1. 여러 등급 사유가 섞이면 **가장 높은 등급**을 따른다 (C > S > O).
2. `'비공개'`, `'대외비'` 같은 표시 문구가 아니라 **실제 내용**으로 판단한다.
3. 국방·수사·외교 주제를 다루도 **이미 공표된 보도자료**이면 O.
4. 직무 공무원의 성명·직위만 있는 문서는 개인정보 사유(6호)에 해당하지 않는다.
5. 일반 개인정보(소수)는 S(6호). **주민등록번호·계좌 목록 등 대량·고위험 개인정보**는 C(3호).
6. 의사결정·입찰이 **완료되어 결과가 공표**되면 O.

---

## 3. 전체 아키텍처

```
┌─────────────────────────────────────────────────────────────────────┐
│                        moai_decide 파이프라인                        │
└─────────────────────────────────────────────────────────────────────┘

[입력]                          [전처리]                     [분류 AI]                  [출력]
문서 경로/URL   ──────────►   텍스트 추출(OCR/PDF)  ──►   LLM (logits C/S/O)   ──►   JSON 결과
이미지 경로/URL ──────────►   VLM 이미지 설명 생성  ──►   VLM (이미지→텍스트)  ──►
동영상 경로/URL ──────────►   장면 추출(OpenCV)       ──►   VLM (장면 모자이크)  ──►
                              음성 전사(STT)          ──►   LLM (통합 판정)     ──►
CAD 경로/URL    ──────────►   CAD 워커(글·그림 추출)  ──►   LLM (도면 글) 또는   ──►
                              (.venv_cad, 3.12)              VLM (미리보기 그림)
                              임베딩 검색(보강)       ──►   유사 문서 컨텍스트
```

### 3-1. 계층 구조

```
moai_decide/
├── src/
│   ├── loader/          # 입력 경로/URL → 원본 데이터 로딩
│   ├── extractor/       # 문서 텍스트, 이미지 설명, 동영상 프레임·음성 추출
│   ├── classifier/      # C/S/O 분류 (LLM logits, VLM, STT 통합)
│   ├── policy/          # cso_policy.yaml 로드 및 경계 규칙 처리
│   ├── worker/          # 동영상 추출 워커 (Decide/samples/.venv, Python 3.12)
│   ├── cad/             # [2026-12-15] CAD 분류 블록 — cad_worker(3.12) · cad_extractor · cad_classifier
│   └── server/          # FastAPI 서버 (JSON 입출력 API)
├── config/
│   ├── settings.yaml    # 서버·모델·경로 설정
│   └── cso_policy.yaml  # 분류 기준 (Decide 프로젝트에서 복사)
├── models/              # LoRA 어댑터, VLM, STT 모델 경로
├── .venv_cad/           # [2026-12-15] CAD 워커 전용 가상환경 (ezdxf · trimesh · OCP, git 제외)
├── tests/
└── doc/
```

---

## 4. 입력 specifications

### 4-1. 입력 JSON 스키마

```json
{
  "source_type": "document | image | video | cad",   // [2026-12-16 MD-011] zip · 7z · eml · msg 도 document 로 보냄
  "path": "/local/path/to/file  |  http(s)://example.com/file",
  "options": {
    "max_pages": 20,
    "max_frames": 12,
    "max_audio_sec": 1200,
    "use_embedding": false
  }
}
```

| 필드 | 타입 | 설명 |
|------|------|------|
| `source_type` | string | `document` / `image` / `video` / `cad` 중 하나 — `document` · `image` 로 보내도 확장자가 CAD 면 CAD 로 처리 |
| `path` | string | 로컬 절대/상대 경로 또는 HTTP/HTTPS URL |
| `options.max_pages` | int | 문서 최대 처리 페이지 수 (기본 20) |
| `options.max_frames` | int | 동영상 최대 장면 수 (기본 12) |
| `options.max_audio_sec` | int | 음성 최대 전사 시간(초) (기본 1200 = 20분) |
| `options.use_embedding` | bool | 임베딩 기반 유사 문서 검색 활성화 여부 (기본 false — 옵션) |
| `options.system_id` | str | (2026-12-17, MD-015) 정보시스템 식별자 태그 (선택, 영문 · 숫자 · 한글 · `._:/-` 1~100자, 틀리면 422). 결과 `system_id` 컬럼 · 응답 `system_id` 에 그대로 |
| `options.repository` | str | (MD-015) 저장소 · 볼륨 이름 태그 (선택, 형식 같음) |

### 4-2. 입력 경로 처리 방식

| 경로 형식 | 처리 방법 |
|-----------|-----------|
| 로컬 파일 (`/path/to/file.ext`) | 파일 시스템에서 직접 읽기 |
| HTTP/HTTPS URL | HTTP GET으로 다운로드 후 임시 저장 |
| YouTube URL (`https://www.youtube.com/...`) | `yt-dlp`로 화면·소리 별도 다운로드 (`Decide/samples/youtube_av_classify.ipynb` 방식 참조) |
| CAD URL (`https://.../part.step`) | 요청마다 만드는 CAD 작업 폴더로 내려받고, 분류가 끝나면 폴더째 삭제 (확장자는 유지) |
| 컨테이너 URL (`https://.../a.zip` · `.7z` · `.eml` · `.msg`) | [2026-12-16 MD-011] 요청별 컨테이너 작업 폴더(`CONTAINER.TMP_DIR`)로 내려받아 풀고, 끝나면 폴더째 삭제 |

### 4-3. 컨테이너 입력 (압축파일 · 이메일, MD-011, 2026-12-16)

`source_type` 은 `document`(또는 `image` · `cad`)로 보내면 된다. 서버가 확장자 · 매직 바이트로 컨테이너를 알아보고, 안의 항목을 하나씩 분류해 **하위 최고 등급(C > S > O)** 을 겉 등급으로 승계한다. 겉 확률은 하위 확률의 **noisy-OR** (`1 − Π(1 − P_i)`)이고, MD-003 트리아지는 이 합친 확률로 계산한다.

| 형식 | 감지 | 처리 | 필요한 것 |
|------|------|------|-----------|
| zip (`.zip`, 확장자가 달라도 매직 `PK`) | 매직 + **문서 표지 없음** | 안전 해제 → 항목마다 재귀 분류 | 표준 라이브러리 |
| 7z (`.7z`) | 매직 `7z\xBC\xAF\x27\x1C` | 같은 방어 규칙 | `py7zr` (2단계) |
| eml (`.eml`) | 확장자 | 본문(제목 · 보낸이 · 본문 글) 1건 + 첨부, 첨부 메일(`message/rfc822`)은 깊이 +1 | 표준 라이브러리 |
| msg (`.msg`) | 확장자 + OLE 매직 | eml 과 같음 (msg 안 msg 는 깊이 +1) | 자체 모듈 `src/loader/msg_reader.py` (olefile, BSD — GPL 인 extract-msg 는 2026-12-16 뺌) |
| winmail.dat (TNEF, 메일 첨부) | 첨부 이름 · `application/ms-tnef` | 풀어서 안의 첨부를 **같은 깊이** 항목으로 (포장일 뿐) | `tnefparse` |
| rar | — | **지원 안 함** (unrar 라이선스 제약) | — |

- **zip 형식 문서는 컨테이너가 아님** : zip 맨 위에 `[Content_Types].xml`(docx · xlsx · pptx) · `mimetype`(hwpx · odt · ods · odp · epub) · `Document.xml`(FCStd) · `3D/3dmodel.model`(3MF)이 있으면 문서 (`CONTAINER.DOCUMENT_ZIP_MARKERS`). 이름 목록만 읽어 판별하므로 빠르고 압축 폭탄 영향이 없다. `.zip` 인데 표지가 있으면(확장자만 바꾼 docx) 문서로 분류하고 근거에 "확장자와 내용 형식 불일치"를 적는다.
- **안전 해제** : 푼 파일 이름은 서버가 정한 `0001.docx` 같은 이름(원래 이름은 기록만) → 작업 폴더 밖에 쓸 수 없음. 그래도 절대 경로 · `..` · 드라이브 문자 이름(zip slip)과 심볼릭 링크 항목은 건너뛰고 경고. 상한 : 깊이 `MAX_DEPTH`(2) · 항목 수 `MAX_ITEMS`(200) · 해제 총량 `MAX_TOTAL_MB`(500, 실제 바이트를 세며 넘으면 멈춤) · 항목 압축비 `MAX_RATIO`(200, `RATIO_MIN_KB` 이상 항목만).
- **못 본 내용은 자동 확정하지 않음** : 상한 · 안전 검사로 건너뛴 항목이 있으면 `partial:true` → 검토 사유 `container_partial`. 암호 항목은 `ENCRYPTED_AS`(기본 `needs_review` → `container_encrypted`, `S` 간주, `error`). 하위 항목 하나라도 검토 필요면 컨테이너도 검토(사유는 가장 위험한 것, 항목 이름은 `container.review_children`).
- **같은 내용은 한 번만** : 요청 안에서 sha256 이 같은 항목은 한 번만 분류하고 `dedup_of` 로 원본 항목을 가리킨다.
- **메일 인라인 이미지** : 본문이 `cid:` 로 참조하거나 inline 인 그림이 `INLINE_IMAGE_MIN_KB`(20) 미만이면 `skipped: inline_small` (서명 로고).
- **라벨** : 겉 파일 결과 하나만 저장하므로 라벨도 겉 파일에만 (꼬리표 ADS · 사이드카). 압축 안을 고쳐 다시 묶지 않는다.
- **동기 상한** : 바깥 항목 수가 `SYNC_MAX_ITEMS`(10)를 넘고 `ASYNC.ENABLED` 면 `/classify` 가 202 + `/classify/async` 안내. 비동기가 꺼져 있으면 `MAX_ITEMS` 까지 동기 처리.
- 사용법 · 응답 예시는 `specs/MD-011-container-recursive/압축메일분류_사용설명서_20261216.md`.

---

## 5. 전처리 파이프라인

### 5-1. 문서 처리 (source_type = document)

```
문서 파일
  │
  └─ [Struct-DocParse-OCR-rust release v0.4.0] (lib/ 폴더의 sdp CLI 또는 ctypes 래퍼)
       ├─ docx · pptx · xlsx · hwpx · doc · pdf · html · md · ipynb → 블록(라벨 포함) JSON
       ├─ hwp · ppt · xls · txt · csv 등 → 폴백 평문(raw_text)
       └─ png · jpg · tif · bmp · 스캔 PDF → OCR (기본 켬)
```

- Struct-DocParse-OCR-rust는 파일 하나를 받아 **블록 단위 글 + 라벨**(heading, paragraph, list_item, table 등)을 JSON으로 돌려준다.
- OCR은 라이브러리 옆 폴더의 `models/ocr/`에서 모델을 찾고, pdfium·onnxruntime 런타임도 함께 번들되어 있다.
- 텍스트가 추출되지 않는 이미지 기반 PDF도 OCR로 처리된다.
- 페이지 수 ≤ `max_pages`인 경우에만 전체 처리, 초과 시 앞부분만 사용.

### 5-2. 이미지 처리 (source_type = image)

```
이미지 파일
  │
  └─ VLM (Qwen4.0, 포트 8085)
       ├─ 장면 설명 텍스트 생성
       └─ 분류 질문 (C/S/O 등급 + 근거)
```

- 이미지에 포함된 텍스트(문서 사진, 표 등)는 VLM이 직접 판독한다.
- 개인정보(주민등록번호, 계좌번호 등) 감지 시 등급 상향 처리.

### 5-3. 동영상 처리 (source_type = video)

`Decide/samples/youtube_av_classify.ipynb`의 흐름을 참조한다.

```
동영상 파일 / YouTube URL
  │
  ├─ [yt-dlp] 화면(mp4) + 소리(m4a) 별도 다운로드
  │
  ├─ [OpenCV] 장면 전환 감지 (히스토그램 유사도 < 0.6)
  │     → 6~12장 장면 이미지 추출
  │     → 장면 모자이크 이미지 1장 생성
  │
  ├─ [whisper-large-v3-turbo] 음성 → 텍스트 전사 (STT)
  │     → 구간별 문장, 말하는 비율, 분당 글자 수 계산
  │
  └─ [통합 입력]
        - 장면 모자이크 이미지
        - 장면별 VLM 설명
        - STT 전사 텍스트
        - 음성 특징 요약
```

- YouTube URL인 경우: `yt-dlp`로 `bv*[height≤480][ext=mp4]` (화면), `ba[abr≤128][ext=m4a]` (소리)를 받아 처리.
- 로컬 동영상 파일인 경우: OpenCV로 직접 프레임 읽기.

### 5-4. 임베딩 보강 (use_embedding = true 인 경우, 기본 off)

> **검토 결과 (2026-12-08)**: C/S/O 분류는 문서 자체의 내용으로 판단하는 과제이지, 외부 유사 문서를 참고하는 과제가 아니다.
> LoRA 파인튜닝된 모델이 `cso_policy.yaml` 기준을 이미 학습했으므로 외부 컨텍스트 없이도 분류가 가능하다.
> 임베딩 검색은 **분류 정확도를 높이는 선택적 보조 수단**일 뿐 핵심 파이프라인이 아니므로, 기본값을 off로 두고 옵션으로만 제공한다.

- (옵션 활성화 시) 추출된 텍스트를 **임베딩 모델**(`BAAI/bge-m3`)으로 벡터화.
- 내부 문서 색인(DB)에서 **유사 문서 Top-K**를 검색.
- 유사 문서의 C/S/O 등급·근거를 **컨텍스트로 추가**해 분류 정확도 향상.
- 색인은 문서 추가 시 자동 갱신 (백그라운드 작업).

### 5-5. CAD 처리 (source_type = cad) (추가 - 2026-12-15)

CAD 파일은 문서 파서(Struct-DocParse)가 읽지 못하므로 **별도 블록 `src/cad/`** 가 처리한다.
무거운 CAD 라이브러리(ezdxf · trimesh · OCP)는 서버 파이썬(3.9)에 없어서, 동영상과 같이 **워커 subprocess**(`.venv_cad`, Python 3.12) 로 뽑는다.

| 형식 | 확장자 | 글 · 작성 정보 추출 | 미리보기 그림 |
|------|--------|---------------------|---------------|
| 2D 도면 | `.dxf` | ezdxf — TEXT · MTEXT · 블록 속성(ATTRIB, `태그: 값`) · 직접 입력한 치수 글 · 레이어 · 블록 이름 · `$LASTSAVEDBY` · `$PROJECTNAME` · 사용자 정의 도면 특성 | ezdxf 그리기 (흰 바탕 · 검은 선) |
| 2D 도면 | `.dwg` | `CAD.DWG_BACKEND`(2026-12-16 MD-008) 로: `libredwg` · `oda` 는 DXF 로 바꾼 뒤 위와 같음 (`ezdxf.recover` 로 깨진 곳을 고쳐 가며 읽음) · `preview` 는 글 없음 · `none` 은 `UNSUPPORTED_FORMAT` | `libredwg` · `oda` 는 위와 같음 · `preview` 는 DWG 내장 미리보기(BMP · PNG) |
| 3D 모델 | `.step` `.stp` | 파일 머리(FILE_NAME 의 작성자 · 조직 · 프로그램, FILE_DESCRIPTION) · PRODUCT 부품 이름 · **SECURITY_CLASSIFICATION 보안 분류 표시** · ORGANIZATION · PERSON · 설명 글 (`\X2\` 한글 부호 해독) | OCP 로 메시화 → trimesh 4방향 그림 |
| 3D 모델 | `.iges` `.igs` | 시작(S) 구역 글 · 전역(G) 구역 작성자 · 조직 · 단위 · 인자(P) 구역의 홀러리스 글(주석 · 이름) | OCP 로 메시화 → trimesh 4방향 그림 |
| 3D 모델 | `.stl` | ASCII `solid 이름` 또는 바이너리 머리 80바이트 | trimesh 4방향 그림 |
| 3D 모델 | `.FCStd` (2026-12-15) | zip 안 `Document.xml`: 문서 정보(CreatedBy · Company · Comment · License …) · 사람이 붙인 객체 이름 · 주석 글(Text · String · LabelText · 표 칸) | 보이는 객체의 `*.Shape.brp` 를 OCP 로 합쳐 메시화 → 4방향 그림 (보이기: Document.xml 또는 GuiDocument.xml) |

| 상용 원본 (2026-12-15) | 부품 `.sldprt` `.ipt` `.catpart` `.prt`(NX · Creo `.prt.N`) `.par` `.psm` · 도면 `.slddrw` `.idw` `.catdrawing` `.dgn`(V8) · 조립품 `.sldasm` `.iam` `.catproduct` `.asm` · 기타 `.3dm` `.f3d` `.rvt` `.rfa` | 형상은 읽지 않음. 파일 안의 문서 속성(SolidWorks 압축 덩어리 XML · Inventor OLE 요약 정보) + 사람이 읽을 글(파일 경로 · 내부 이름은 거름, 보안 낱말이 든 글은 늘 넣음) | 저장할 때 프로그램이 넣어 둔 내장 미리보기(PNG · JPEG, 130×110 ~ 640×480) 중 가장 큰 것 |

**읽지 못하는 형식**(Parasolid · ACIS · JT · SketchUp · 메시, `cad_extractor.NATIVE_CAD_FORMATS`)은 `source_type` 이 cad · document · image 어느 것이든 `UNSUPPORTED_FORMAT` 과 함께 "STEP(3D) 또는 DXF · DWG(2D) 형식으로 내보내 다시 보내 주세요" 안내를 돌려준다. **상용 원본은 사용자가 먼저 STEP · DXF · DWG 로 내보내 보내야 한다.**

```
CAD 파일 (로컬 / URL)
  │
  ├─ [cad_extractor, 서버 3.9] 작업 폴더 /tmp/moai_decide_cad/<uuid12> 생성, URL 이면 내려받기
  │
  └─ [cad_worker, .venv_cad 3.12]  ← subprocess, 표준출력 '*RESULT_JSON:<경로>'
        ├─ 형식 판별 (확장자)
        ├─ 2D : (DWG → dwg2dxf → DXF) → ezdxf 글 · 이름 추출 → 2D 그림
        ├─ 3D : STEP/IGES 글 추출 → OCP 메시화(STL) ─┐
        │       STL 머리 글 추출 ─────────────────────┴→ trimesh → 입체·정면·윗면·오른쪽 4방향 그림
        └─ 요약 글(llm_text) + 쓸 만한 글자 수(content_chars) + preview.png → cad_result.json
```

- **요약 글(llm_text)** 은 한국어 머리말 + 뽑은 내용이다. LLM 에 이 글이 그대로 들어간다.

  ```
  [CAD 파일] 형식: DXF 2D 도면
  판: AutoCAD 2013
  단위: m
  마지막 저장자: ezdxf
  레이어 이름: FLAGS
  블록 이름: FLAG
  [도면 · 모델 속 글]
  - NAME: Flag
  - XPOS: x = 0.000
  ```

- **content_chars** 는 사람이 넣은 글(도면 글 · 작성자 · 조직 · 프로젝트 · 레이어/블록 이름)만 센다. 형식 이름 · 판 · 단위처럼 늘 들어가는 글은 세지 않는다 → 6-5 의 'LLM 으로 볼 만한가' 판단에 쓴다.
- 3D 그림은 삼각형이 `MAX_RENDER_FACES`(6만) 를 넘으면 고르게 솎아 낸다 (matplotlib 속도 때문).
- 그림을 못 그려도(형상 깨짐 등) 글 추출이 성공하면 글로 판정을 계속한다 (`render_error` 에 이유).
- 작업 폴더는 판정이 끝나면 성공 · 실패 모두 지운다 (`KEEP_WORK_DIR: true` 면 남김).

---

## 6. 분류 AI 설계

### 6-1. LLM 분류 (텍스트 기반)

**방식**: `Decide` 프로젝트의 logits(logprob) 판별 방식을 그대로 따른다.

```
시스템 프롬프트:
  "You are a strict classifier. Read the question, the options and the input,
   then answer with exactly one option letter (for example: A). Do not explain."

사용자 메시지:
  Question: 공공기관 정보공개 규정에 따르면 이 문서의 보안 등급은 무엇인가?

  Options:
  A. Critical: 법령상 비밀, 국가안보·국방·외교, 국민의 생명·신체·재산 보호, 진행 중인 재판·수사에 관한 정보
  B. Secure: 감사·입찰계약·기술개발·인사관리·의사결정 과정, 개인정보, 법인 영업비밀, 부동산 투기 우려 정보
  C. Open: 위 비공개 사유에 해당하지 않아 공개해도 되는 정보

  Input:
  [문서 텍스트]

  Answer with one letter (A/B/C):
```

- 요청 파라미터: `max_tokens=1`, `enable_thinking=false`, `logprobs=true`, `top_logprobs=20`
- `logit_bias`: 라벨 토큰(A, B, C 및 변형)에 +10.0 → top-20 내 항상 포함
- 확률 계산: 라벨 변형 토큰별 logprob 합산(logsumexp) → 라벨끼리 정규화

**기반 모델**: `mlx-community/Qwen3.5-4B-MLX-4bit` + C/S/O LoRA 어댑터
- 어댑터 경로: `Decide/finetune/out/qwen35-4b-mc-lora` (참조)
- 학습 방식: 첫 토큰 logits만 학습, 보기 순서 무작위 섞기 (`Decide/finetune/train_lora.py`)

### 6-2. VLM 분류 (이미지·동영상 프레임)

#### 6-2-1. 이미지 분류 (변경됨 - 2026-12-08)

**변경 배경**: Phase 2 이미지 분류 강화 작업 중, VLM이 텍스트 설명만 생성하고 LLM이 다시 분류하는 2단계 방식보다, **VLM이 직접 A/B/C를 판정**하는 1단계 방식이 더 정확하고 빠름을 확인.

**기존 흐름** (v0.1~v0.2):
```
이미지 파일 → 이미지 전처리 → VLM (Qwen4.0) → VLM 텍스트 추출 
→ LLM (Qwen3.5+LoRA) → 텍스트 기반 등급 판단 → 결과 저장
```

**변경된 흐름** (v0.3~):
```
이미지 파일 → 이미지 전처리 → VLM (Qwen4.0) 
→ [VLM이 직접 A/B/C 판정] 
→ 첫 토큰 Logits → A/B/C 확률 계산 → 결과 저장
```

**핵심 변경 사항**:
- ❌ **제거됨**: VLM 텍스트 추출 → LLM 재분류 단계
- ✅ **추가됨**: VLM이 직접 A/B/C 판정 (IMAGE_RULES 활용)
- ✅ **유지됨**: 첫 토큰 Logits로 확률 계산

**프롬프트 구조**:
```
[시스템 프롬프트]
"You are a strict classifier. Answer with only one letter."

[사용자 프롬프트]
Question: 공공기관 정보공개 규정에 따르면 이 이미지의 보안 등급은 무엇인가?

보기:
A. Critical: 법령상 비밀, 국가안보·국방·외교, 국민의 생명·신체·재산 보호, 진행 중인 재판·수사에 관한 정보
B. Secure: 감사·입찰계약·기술개발·인사관리·의사결정 과정, 개인정보, 법인 영업비밀, 부동산 투기 우려 정보
C. Open: 위 비공개 사유에 해당하지 않아 공개해도 되는 정보

[이미지 판단 규칙]
- 군사 시설, 무기, 군사 장비 → A (Critical)
- 신분증、여권、주민등록증 → B (Secure)
- 의학적 영상 (X-ray, MRI, CT, 초음파, 내시경) → **무조건 B (Secure, 6호)**
- 지문、홍채、얼굴 recognizing → **무조건 B (Secure, 6호)**
- 반도체 웨이퍼、칩 회로 → B (Secure)
- 자연 풍경、꽃、음식 → C (Open)
...

Answer with one letter (A/B/C):
```

**요청 파라미터**:
- `max_tokens=1`: 첫 토큰만 생성 (A/B/C 중 하나)
- `temperature=0`: 결정론적 출력
- `logprobs=True`, `top_logprobs=10`: 첫 토큰의 확률 분포 조회
- `enable_thinking=false`: VLM의 추론 과정 비활성화 (빠른 응답)

**확률 계산**:
1. 첫 토큰의 top_logprobs에서 A/B/C 및 변형 토큰 추출
2. 각 라벨별 최대 확률 선택 (버그 수정: `'B'`와 `' B'`가 같은 키로 합쳐지는 문제 해결)
3. A/B/C 확률 정규화 (합 = 1.0)

**성능 개선**:
- **기존 방식**: VLM 설명 생성 (5초) + LLM 분류 (3초) = **8초**
- **변경된 방식**: VLM 직접 판정 + Logits = **5초** (40% 단축)
- **정확도**: 19/19 이미지 (100%) 통과 (기존 16/19 → 19/19로 향상)

**이미지 판단 규칙 (IMAGE_RULES)**:
- **Critical (A)**: 군사 시설, 무기, 군함, 미사일, 위성 사진 (군사 목적)
- **Secure (B)**: 
  - 의학적 영상 (X-ray, MRI, CT, 초음파, 내시경, 진단서, 처방전)
  - 개인정보 (신분증, 여권, 주민등록증, 운전면허증)
  - 생체 인증 (지문, 홍채, 얼굴 인식)
  - 반도체 웨이퍼, 칩 회로, 기술 설계도
- **Open (C)**: 자연 풍경, 꽃, 음식, 일반 사진 (민감 정보 없음)

**구현 위치**: `src/classifier/vlm_classifier.py`의 `classify_image_with_rules()` 메서드

**레거시 코드**: 기존 텍스트 추출 → LLM 분류 방식은 폴백(fallback)으로 유지:
- VLM 직접 판정 실패 시 (예: 응답 형식 오류)
- `classify_image()`에서 `classify_image_with_rules()` 호출 실패 시 자동으로 레거시 방식 사용

---

#### 6-2-2. 동영상 분류 (변경 없음)

```
[VLM에 전달할 메시지]
시스템: "You are a strict classifier..."
사용자:
  - 장면 모자이크 이미지 (동영상인 경우)
  - 장면별 설명 텍스트 목록
  - STT 전사 텍스트 (동영상인 경우)
  - 음성 특징 요약 (말하는 비율, 분당 글자 수)
  → C/S/O 등급 질문
```

- 동영상의 경우 3단계 판정 (화면만 / 소리만 / **통합**) → 통합이 최종.
- 통합 판정 시: 화면이 애매하면 말의 내용·말투로 구분, 말이 거의 없으면 화면을 더 신뢰.
- 화면과 소리가 다르면 영상의 **주제**를 더 잘 드러내는 쪽을 따름.

### 6-3. STT (Speech-to-Text)

- 모델: `whisper-large-v3-turbo` (로컬 GPU)
- 처리: 16kHz 모노 PCM → 구간별 텍스트 + 타이밍 정보
- 전사 후 후처리:
  - 음악·잡음에서 지어낸 구간 제거 (`no_speech_prob` 임계값)
  - 말하는 구간 비율 계산
  - 분당 글자 수 계산

### 6-4. 임베딩 모델 (옵션, 기본 off)

> **검토 결과**: C/S/O 분류는 문서 내용만으로 판단 가능하므로 임베딩 검색은 선택적 보조 수단이다. `use_embedding=false`(기본값)이면 이 섹션의 구성은 불필요하다.

| 항목 | 내용 |
|------|------|
| 모델 | `BAAI/bge-m3` (또는 `BAAI/bge-small-ko`) |
| 용도 | 텍스트 벡터화 → 유사 문서 검색 (옵션 활성화 시에만 사용) |
| 저장소 | 로컬 ChromaDB 또는 FAISS |
| 검색 결과 활용 | Top-3 유사 문서의 등급·근거를 프롬프트 컨텍스트에 추가 |

### 6-5. CAD 판정 (추가 - 2026-12-15)

CAD 는 새 모델을 쓰지 않고 **문서용 LLM(8082)** 과 **이미지용 VLM(8085)** 을 그대로 쓴다. 어느 쪽으로 볼지는 `CAD.VLM_MODE` 로 정한다.

**기본은 `combined` (2026-12-15 변경)**: 사람이 도면을 볼 때처럼 **미리보기 그림 + 뽑은 글(최대 `LIMITS.MAX_DOC_CHARS` 1500자) + `CAD_RULES`** 를 VLM 에 한 번에 넣는다. 첫 토큰 A/B/C logits 로 C/S/O 를 정한다 (`classify_image_with_rules`, 그림 설명 생성은 건너뜀 → 건당 3~5초).
- 그림이 없거나 VLM 분류기가 없으면 → LLM 으로 글 판정.
- VLM 이 실패하면(서버 오류 등) → LLM 으로 대신 판정.
- 규칙은 `cso_policy.yaml` 의 `CAD_RULES` 다. 이미지 분류용 `IMAGE_RULES` 는 사진에도 쓰이므로 건드리지 않았다. `CAD_RULES` 가 비어 있으면 `IMAGE_RULES` 로 대신한다.
- 근거: 공개 CAD 43 + 군사 CAD 10 비교에서 combined 53/53, auto 29/53 (`doc/CAD_VLM통합판정_평가보고서_20261215.md`).

| VLM_MODE | 글 ≥ MIN_TEXT_CHARS(20) | 글 < 20 (STL 등) | 비고 |
|----------|------------------------|------------------|------|
| `combined` (기본) | VLM 통합 (그림 + 글 + CAD_RULES) | VLM 통합 | 그림 없음 · VLM 없음 · VLM 실패 → LLM |
| `auto` | LLM 만 | VLM 만 (미리보기 그림, IMAGE_RULES) | 첫 구현. 비교용으로 남김 |
| `always` | LLM + VLM | VLM 만 | 둘 다 하면 더 엄한 등급 |
| `never` | LLM 만 | LLM 만 (요약 글이 짧아도) | 빠르지만 3D 모델은 근거가 거의 없음 |

대체 규칙 (모델을 못 쓸 때):
- VLM 을 골랐는데 VLM 분류기가 없으면 → LLM 으로 요약 글 판정.
- LLM 을 골랐는데 LLM 이 없거나 **LLM 점검(LLM_SELFCHECK) 실패** → 그림이 있으면 VLM 으로.
- 둘 다 못 쓰면 `MODEL_ERROR`.

판정 합치기:
- 두 판정이 나오면 **가장 엄한 등급** (C > S > O, 2-2 의 1번 규칙과 같음). 등급이 같으면 확신도가 높은 쪽의 확률을 쓴다.
- `auto` · `always` 의 VLM 판정은 이미지 분류와 같은 `classify_image()` 를 쓴다. 그래서 IMAGE_RULES · 개인정보 등급 상향이 그대로 적용된다.
- `combined` 는 `classify_image_with_rules(context_text=…, rules_override=CAD_RULES, rules_title="CAD 판단 규칙")` 를 쓴다. 그림 설명을 만들지 않으므로 개인정보 등급 상향(설명 글의 PII 키워드)은 없다. 대신 CAD_RULES 의 "개인정보가 여러 명 분량이면 S(6호)" 로 판단한다.

근거(`rationale.detail`) 형식:

```
<조문 범위> | <등급 설명 (확률)> | CAD <형식> <2D/3D> · 뽑은 글 N자 | 판정: <방법> | 도면 글: <앞 200자>
```

- `판정:` 은 `미리보기 그림 + 도면 글 VLM 통합 판정` / `도면 글로 LLM 판정` / `글이 적어 미리보기 그림으로 VLM 판정` / `LLM=open, VLM=secure → 더 엄한 secure` 중 하나.
- `도면 글:` 발췌는 `SECURITY.INCLUDE_EXCERPT` 가 true 일 때만.

> **알려진 한계 (2026-12-15 측정, 13장 Phase 7 참고)** — 아래 세 가지는 `auto` 방식의 한계다. `combined` + `CAD_RULES` 로 바꾼 뒤 공개 43개가 모두 O 가 됐다 (7-10).
> - VLM 은 3D 부품 그림을 IMAGE_RULES 의 "반도체·회로 설계도, 시제품 … 기술개발·영업비밀로 보이는 대상은 S(5호·7호)" 로 보아 공개 STL 8개를 모두 S 로 판정했다.
> - LLM(4B LoRA) 은 CAD 요약 글을 학습한 적이 없어, 내용이 시험 문장뿐인 2D 도면도 S 로 기우는 경우가 있다.
> - "회사 CAD 는 기본 S" 로 볼지 "표제란 · 회사 · 보안 표시가 있을 때만 S" 로 볼지는 정책 결정 대기. 후자면 CAD 전용 규칙(IMAGE_RULES 는 사진에도 쓰이므로 건드리지 않고 CAD 블록이 VLM 에 보낼 때만 붙이는 방식)과 C/S 정답이 있는 CAD 시험 세트가 필요하다.

---

## 7. 출력 specifications

### 7-1. 출력 JSON 스키마

```json
{
  "request_id": "uuid-v4",
  "source_type": "document",
  "input_path": "/path/to/file.pdf",
  "status": "success",
  "result": {
    "label": "secure",
    "code": "S",
    "confidence": 0.87,
    "probs": {
      "critical": 0.04,
      "secure": 0.87,
      "open": 0.09
    },
    "rationale": {
      "primary_reason": "제9조 제6호 개인정보에 해당",
      "detail": "성명·연락처·주소 등 다수 인원의 개인정보가 포함되어 있어 사생활 침해 우려가 있음",
      "policy_item": "6",
      "keywords": ["개인정보", "성명", "연락처"]
    },
    "processing": {
      "extracted_text_length": 1240,
      "pages_processed": 3,
      "frames_analyzed": 0,
      "audio_transcribed": false,
      "embedding_matched_docs": 2,
      "policy_version": "sha256:46d1ea6c824e…",
      "policy_components": {"cso_policy": "sha256:d1d207fe…", "triage": "sha256:a88b313a…", "business_grades": "sha256:465f87f1…"},
      "policy_loaded_at": "2026-12-16T12:38:45+09:00",
      "models": {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "qwen35-4b-mc-lora@c1ae5cfceada", "vlm": "qwen4-35b-a3b-reap25-ssd"},
      "engine_version": "moai_decide 0.2.0"
    }
  },
  "error": null,
  "elapsed_ms": 1523,
  "timestamp": "2026-12-08T10:30:00Z"
}
```

### 7-2. 필드 설명

| 필드 | 타입 | 설명 |
|------|------|------|
| `request_id` | string | 요청 식별자 (UUID v4) |
| `source_type` | string | 입력 유형 (`document` / `image` / `video` / `cad`) — 요청에 보낸 값 그대로 (DWG 를 document 로 보냈으면 document) |
| `input_path` | string | 원본 입력 경로 또는 URL |
| `status` | string | `success` / `error` |
| `result.label` | string | `critical` / `secure` / `open` |
| `result.code` | string | `C` / `S` / `O` |
| `result.confidence` | float | 최종 판정 등급의 확률 (0~1) |
| `result.probs` | object | 세 등급 각각의 확률 (합 = 1.0) |
| `result.rationale` | object | 분류 근거 |
| `result.rationale.primary_reason` | string | 주 근거 한 줄 요약 |
| `result.rationale.detail` | string | 상세 근거 설명 |
| `result.rationale.policy_item` | string | 해당 조문 호수 (`"1"`~`"8"`, 공개는 `"O"`) |
| `result.rationale.keywords` | array | 감지된 핵심 키워드 목록 |
| `result.rationale.estimated_item` | string | **[2026-12-15]** 추정 세부 호수 1위 (예: `"7"`). 참고용으로, 등급 판정과 별개. 공개(O) · 꺼짐 · 실패면 `""` |
| `result.rationale.estimated_items` | array | **[2026-12-15]** 호별 추정 확률, 높은 순 (예: `[{"item":"7","prob":0.93}, …]`). VLM 8085 첫 토큰 확률. 자세히는 `세부호수추정_사용설명서_20261215.md` |
| `result.rationale.agency` · `criteria_id` · `criteria_name` · `criteria_prob` · `criteria_status` · `criteria_default_grade` | string · number | **[2026-12-17 MD-016]** 기관 비공개 세부기준 매칭 (참고용, 등급 · 확률 불변). 예 `"seoul"` · `"seoul:6-05"` · `"건강 · 가족 · 사생활"` · `0.9999` · `"matched"`. 상태 `matched` · `none`(해당 없음 · 문턱 미만) · `skipped`(그 호에 세부항목 없음) · `error` · `""`(안 함). `AGENCY_CRITERIA.ENABLED` 일 때만. 자세히는 `기관세부기준_사용설명서_20261217.md` |
| `result.retention` | object/null | **[2026-12-21 MD-024]** 보존기간 · 처리 권고 `{period, disposition(이관·폐기·재검토, 권고만), source: code\|dc_id\|folder, matched, name, inherited}`. `RETENTION.ENABLED` 이고 요청에 `business_code` · `dc_id` · `folder_path` 가 있을 때만 (AI 추정 업무는 안 씀). 등급 · 확률과 무관. 자세히는 `보존기간권고_사용설명서_20261221.md` |
| `result.retention_note` | string/null | **[MD-024]** `retention` 이 null 인 이유 — `업무 정보가 없어 보존기간을 정하지 않음` · `보존 규칙 없음` · `보존 규칙 파일을 읽지 못해 보존기간을 정하지 않음` |
| `result.doc_type` | object/null | **[2026-12-21 MD-023]** 문서유형 판별 (참고용, 등급 · 확률 · 최종 등급 불변). `DOC_TYPE.ENABLED` 일 때 문서 · CAD 결과에만 (꺼짐이면 `null`). `{taxonomy, id, name, group_id, group, path_text, prob, second:[{id,name,prob}], status, source, reliability, grade_hint, hint_conflict, rationale, vlm_calls, elapsed_sec, error}` — status `ok` · `unassigned`(문턱 미만, 후보만) · `skipped`(글 부족) · `error`, source `vlm` · `cad_fixed`, reliability `reference`(기본, 참고용) · `production`. 힌트 충돌이면 `rationale.detail` 에 '유형 힌트 S · 내용 판정 O — 담당자 확인 권장'. 지문 `taxonomy:doc_types_public` · `doc_type_settings`. 자세히는 `문서유형판별_사용설명서_20261221.md` |
| `result.processing` | object | 처리 통계 |
| `result.processing.policy_version` | string | **[2026-12-16 MD-006]** 정책 묶음 지문 — 서버에 적재된 모든 판정 구성 요소 지문을 이름순 `이름=지문` 줄로 이은 sha256. 라벨 · 콜백의 `policy_version` 과 같은 값 |
| `result.processing.policy_components` | object | **[MD-006]** 이 결과에 **실제로 적용된** 구성 요소 지문만 `{이름: "sha256:…"}` — `cso_policy`(항상) · `triage`(트리아지 켬) · `business_grades`(업무 매핑 조회) · `taxonomy:<이름>`(택소노미 판정 · 업무 dc_id 상속) · `synonyms`(택소노미 판정, 사전 폴더가 있을 때) · `agency_criteria:<기관>`(2026-12-17 MD-016, 기관 세부항목 매칭을 했을 때) · `retention_rules`(2026-12-21 MD-024, 보존 규칙을 찾아봤을 때) |
| `result.processing.policy_loaded_at` | string | **[MD-006]** 지문을 적재한 시각 (서버 시작 · `POST /policy/reload`) |
| `result.processing.models` | object | **[MD-006]** 실제로 부른 모델만 `{llm, lora, vlm}`. lora = `어댑터폴더이름@adapters.safetensors sha256 앞 12자` |
| `result.processing.engine_version` | string | **[MD-006]** 판정 엔진 판 (`src/__init__.py` ENGINE_VERSION) |
| `error` | string/null | 오류 발생 시 메시지 |
| `elapsed_ms` | int | 전체 처리 시간 (밀리초) |
| `timestamp` | string | ISO 8601 처리 완료 시각 |

### 7-3. 오류 응답

```json
{
  "request_id": "uuid-v4",
  "source_type": "video",
  "input_path": "https://youtube.com/watch?v=...",
  "status": "error",
  "result": null,
  "error": {
    "code": "DL_ERROR",
    "message": "yt-dlp 다운로드 실패: Geographic restriction",
    "detail": "Region-locked video cannot be processed."
  },
  "elapsed_ms": 3200,
  "timestamp": "2026-12-08T10:31:00Z"
}
```

오류 코드 목록:

| 코드 | 의미 |
|------|------|
| `PATH_NOT_FOUND` | 로컬 경로 없음 |
| `UNSUPPORTED_FORMAT` | 지원되지 않는 파일 형식 |
| `DL_ERROR` | URL 다운로드 실패 |
| `EXTRACTION_ERROR` | 텍스트/프레임 추출 실패 |
| `MODEL_ERROR` | AI 모델 추론 실패 |
| `TIMEOUT` | 처리 시간 초과 |

CAD 오류 대응 (추가 - 2026-12-15):

| 상황 | 코드 | 메시지 예 |
|------|------|-----------|
| `cad` 로 보냈는데 CAD 확장자가 아님 | `UNSUPPORTED_FORMAT` | `CAD 형식이 아닙니다: CAD 확장자가 아님: …/x.zip` |
| URL 내려받기 실패 · 용량 초과 | `DL_ERROR` | `CAD 파일 내려받기 실패 (code=1002)` |
| 깨진 파일 · DWG 변환 실패 · 워커 시간 초과 | `EXTRACTION_ERROR` | `CAD 파일 처리 실패: DWG 변환 실패 (code=1): ERROR: dwg too small` |
| `.venv_cad` · 워커 없음, 판정 모델 없음 | `MODEL_ERROR` | `CAD 처리 도구가 준비되지 않았습니다` / `CAD 판정에 쓸 모델이 없습니다` |

---

## 8. API 서버 설계

### 8-1. 엔드포인트

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `POST` | `/classify` | 단일 파일/URL 분류 |
| `POST` | `/classify/batch` | 다건 일괄 분류 |
| `GET` | `/health` | 서버 상태 확인 |
| `GET` | `/models` | 로드된 모델 목록 |
| `GET` | `/results` · `/results/{request_id}` | 저장된 결과 목록 · 하나 조회 |
| `GET` | `/statistics` | 등급별 · 유형별 통계 |
| `POST` | `/classify/async` | (2026-12-16, MD-001) 비동기 분류 접수 → 202 + job_id, 끝나면 서명된 콜백 |
| `GET` | `/jobs` | (MD-001) 작업 목록 (status · doc_id · callback_status · 기간 필터) + 대기열 통계 |
| `GET` | `/jobs/{job_id}` | (MD-001) 작업 상태 · 결과 (`result` 는 `/classify` 응답과 같은 형식) |
| `POST` | `/jobs/{job_id}/callback/retry` | (MD-001) 콜백 다시 보내기 |
| `GET` | `/label/{request_id}` | (2026-12-16, MD-002) 서명된 등급 라벨 묶음 `moai.label/v1` |
| `GET` | `/label/by-hash/{sha256}` | (MD-002) 본문 sha256 으로 최신 라벨 다시 찾기 (없으면 404 재분류 필요) |
| `POST` | `/label/verify` | (MD-002) 라벨 묶음 또는 파일 경로(꼬리표 · 사본 속성) 검증 |
| `POST` | `/label/apply` | (MD-002) 사본에 등급 속성(docx·xlsx·pptx·pdf) 또는 보조 꼬리표(ADS · 사이드카), 원본 불변 |
| `GET` | `/results?review_status=&review_reason=` | (2026-12-16, MD-003) 검토 대기 목록 (위험한 사유부터) |
| `POST` | `/results/{request_id}/review` | (MD-003) 담당자 확정 · 등급 변경 (상향 즉시, 하향은 사유 필수 + 승인 대기) |
| `POST` | `/results/{request_id}/approve` | (MD-003) 하향 변경 승인 · 반려 (요청자 본인 불가) |
| `GET` | `/results/{request_id}/history` | (MD-003) 검토 이력 |
| `GET` | `/triage/stats` | (MD-003) 사유별 대기 수 · 표본 점검 오분류율 · C 놓침률 |
| `GET` | `/taxonomies` | (MD-004) 읽어 둔 고객 분류체계 목록 · 로드 오류 |
| `GET` | `/taxonomies/{name}` | (MD-004) 분류체계 노드 · 자동 생성 설명 · 단계별 보기 (요청 `options.taxonomy` 를 주면 `/classify` 결과에 `taxonomy_result`) |
| `GET` | `/policy/business-grades` | (MD-005) 업무 기본등급 매핑 · 경고 · 로드 오류 (요청 `options.business_code` · `dc_id` · `folder_path` → `final_grade = max(업무, 내용)`) |
| `POST` | `/policy/reload` | (MD-005) 업무 기본등급 매핑 파일 다시 읽기 (오류면 409, 이전 매핑 유지). **[MD-006]** 응답에 새 `policy_version` · `business_grades_fingerprint` |
| `GET` | `/policy/retention` | (2026-12-21, MD-024) 보존 규칙 수 · 경고 · 오류 · 출처 머리 · 지문. `POST /policy/reload` 가 `retention_rules.yaml` 도 다시 읽음(오류면 이전 규칙 유지 · 409), 정책 지문 구성 요소 `retention_rules` |
| `GET` | `/policy/version` | (MD-006) 정책 묶음 지문 · 구성 요소별 지문(경로 · 적재 시각) · 모델 · 엔진 판 · 등록 안 된 정책 파일 |
| `GET` | `/models/card?format=json\|html\|md` | (2026-12-21, MD-025) AI 모델 카드 — 모델 · 지문(`/policy/version` 과 같음) · 정책 지문 · 엔진 판 · 평가 수치(`config/model_card.yaml`, 측정 종류 · 출처 보고서 구절 검사) · 학습 데이터(법무 검토 표시) · 데이터 처리 고지(settings.yaml 나가는 주소 loopback · 사설 · 공인 점검, 공인 주소 있으면 자동 고지 안 씀 + 경고) · 갱신 이력. HTML 은 외부 자원 없는 인쇄용 단일 파일. `MODEL_CARD.ENABLED=false` 면 503, 모르는 format 400. 규격은 `specs/MD-025-model-card/모델카드_사용설명서_20261221.md` |
| `GET` | `/policy/agency-criteria` | (2026-12-17, MD-016) 적재된 기관 세부기준 — 쓰는 기관 · 호별 세부항목 수 · 지문 · 오류 · 경고 (`?items=true` 면 세부항목 목록). `POST /policy/reload` 가 기관 파일도 다시 읽음(오류면 이전 기준 유지 · 409) |
| `GET` | `/reclassify/preview` | (MD-006) 재분류 대상 수만 계산 (`policy_version_not` · `component_changed` · `model_changed` · `since` · `until` · `grades` · `doc_ids`, 목록은 쉼표) |
| `POST` | `/reclassify` | (MD-006) 조건으로 고른 결과를 비동기 작업(우선순위 `RECLASSIFY.PRIORITY`)으로 다시 분류 → `{batch_id, total, queued, missing}` (ASYNC.ENABLED 필요) |
| `GET` | `/reclassify/{batch_id}` | (MD-006) 재분류 진행률 (queued · running · done · error · missing) · 등급이 바뀐 수 |
| `GET` | `/statistics/changes` | (MD-006) 기간별 등급 변경 리포트 (원인 · 전이 · 바뀐 구성 요소 · 모델 · 키 약함) |
| `GET` | `/grades?doc_ids=D1,D2` | (2026-12-17, MD-007) 문서 ID 묶음의 지금 유효 등급 · 정책 버전 · 검토 상태 · 외부 AI 전송 허용 여부(`ai_allowed` · `ai_reason`) |
| `POST` | `/grades/lookup` | (MD-007) 같은 조회를 본문 `{"doc_ids": [...]}` 로 (ID 가 많을 때, 최대 `GRADES_API.MAX_IDS`) |
| `POST` | `/classify/text` | (2026-12-17, MD-014) 파일 없이 텍스트(프롬프트 · 붙여넣기 · 메일 본문)로 C/S/O · 확률 · 근거 키워드와 원문 위치(`spans`) — LLM 8082 만, 해시 키 캐시 · 동시 한도(`BUSY` 503 + `Retry-After`), 원문 저장 안 함 |
| `GET` | `/classify/text/stats` | (MD-014) 텍스트 판정 경로 지표 — 요청 수 · 캐시 적중률 · BUSY 거절 · 오류 코드별 · 지연 p50 · p95 |
| `GET` | `/reports/n2sf` | (2026-12-17, MD-015) 정보시스템별 요약 목록 — 문서 단위 최신 결과의 등급 분포 · 시스템 등급 후보 · 미확정 · 실패 (태그 없는 결과는 `(미지정)`) |
| `GET` | `/reports/n2sf?system_id=HR-01` | (MD-015) 시스템 하나의 등급 집계 (JSON) — 분포 · 비율 · 후보 · 미확정 · 실패 · 키 약함 · 검토 상태 · 저장소 · 정책 지문. `repository` · `since` · `until` 로 좁힘. (12-17 US3) + 근거 표본(`samples=0~100`) · 하향 · 변경 이력 · 정책 · 모델 · 이 리포트의 취급 등급 |
| `GET` | `/reports/n2sf?system_id=HR-01&format=html\|csv` | (2026-12-17, MD-015 US3) 제출용 파일 — HTML 단일 파일(인라인 CSS · 이스케이프, ① 요약 ② 근거 표본 ③ 하향 이력 ④ 정책 · 모델), CSV 문서 행(UTF-8 BOM · 머리글 12칸 고정). 머리 `Content-Disposition: n2sf_{system_id}_{YYYYMMDD}.*` · `X-Report-Handling-Grade`. system_id 없이 html/csv 는 400 |
| `POST` | `/reports/tags` | (2026-12-17, MD-015 US4) 기존 결과에 태그 일괄 지정 — `path_prefix` 또는 `doc_ids` 중 하나, `system_id`, `repository`(없으면 그대로), `overwrite`(기본 false), `dry_run`(기본 **true**). 실제 적용은 `expected_updates`(미리보기 `to_update`) + 실행자(`X-Reviewer`) 필수, 다르면 409. 바꾸는 칸 = `system_id` · `repository` · `options_json` 의 두 키뿐 (등급 · 검토 · 이력 불변). 상한 `REPORT_N2SF.TAG_MAX_ROWS` |
| `POST` | `/reports/tags/{batch_id}/undo` | (MD-015 US4) 일괄 지정 한 번 되돌리기 — 이전 태그 · 이전 `options_json` 복원, 그 뒤 또 바뀐 행은 건너뜀. `X-Reviewer` 필수, 이미 되돌림 409 · 없음 404 |
| `GET` | `/reports/tags?limit=50` | (MD-015 US4) 일괄 지정 기록 (조건 · 태그 · 실행자 · 건수 · 되돌린 시각, 최근 순) |
| `POST` | `/audit/batch` | (2026-12-17, MD-012) 기록물 등록부 공개구분 점검 — 본문 JSON 에 `registry_path`(서버의 CSV 경로) · `csv_text` · `rows` 중 하나. 행마다 판정(또는 같은 본문 · 같은 정책 지문 결과 재사용)과 비교해 불일치 유형(일치 · 과소 공개구분 의심 · 호수 불일치 · 과대 비공개 의심 · 부분공개(호수 미기재) · 해석 불가 · 판정 불가). 동기, 최대 `AUDIT.MAX_ROWS`(=100)행. 등급 · 검토 상태는 바꾸지 않음 |
| `GET` | `/audit/{audit_id}` · `/audit/{audit_id}/report?format=csv\|html` | (MD-012) 점검 결과 다시 조회 · 리포트(CSV 는 등록부 행 순서 · UTF-8 BOM, HTML 은 유형별 건수(과소 의심 먼저) · 등록부 × 판정 교차표 · 호수 분포 · 행별 근거) |

> 비동기 분류는 `settings.yaml` 의 `ASYNC.ENABLED: true` 일 때만 열린다 (아니면 503). 연동 규격은 `specs/MD-001-async-classify-api/비동기분류API_사용설명서_20261216.md`.
> 등급 라벨은 `LABEL.ENABLED: true` 와 서명 키가 있을 때만 열린다 (아니면 503). 규격은 `specs/MD-002-label-writeback/등급라벨_사용설명서_20261216.md`.
> 등급 조회는 `GRADES_API.ENABLED: true`(기본) 일 때 열린다 (아니면 503). 규격은 `specs/MD-007-grades-lookup-api/등급조회API_사용설명서_20261217.md`, 인덱서 · AI 프록시 계약은 `specs/MD-007-grades-lookup-api/MD-007_등급조회_연동계약.md`.
> 텍스트 판정은 `TEXT_API.ENABLED: true`(기본) 일 때 열린다 (아니면 404). 규격은 `specs/MD-014-text-classify-api/텍스트판정API_사용설명서_20261217.md`, 지연 측정은 `specs/MD-014-text-classify-api/텍스트판정API_평가보고서_20261217.md`.
> 시스템 등급 집계는 `REPORT_N2SF.ENABLED: true`(기본) 일 때 열린다 (아니면 503). 현재 등급 규칙은 MD-007 과 같다(final_grade → code, 검토 대기면 잠정 등급과 비교해 높은 쪽). 규격은 `specs/MD-015-n2sf-system-report/시스템등급집계_사용설명서_20261217.md`.
> 기관 비공개 세부기준은 `AGENCY_CRITERIA.ENABLED: true` 일 때만(기본 끔) 세부 호수 추정 뒤 기관 세부항목을 한 번 더 골라 근거에 남긴다 (등급 · 확률 불변, 기관은 설정 `DEFAULT` 하나). 세부항목 기본 등급이 판정과 다르면 트리아지 사유 `agency_criteria_mismatch`. 규격은 `specs/MD-016-agency-criteria-overlay/기관세부기준_사용설명서_20261217.md`, 측정은 `specs/MD-016-agency-criteria-overlay/기관세부기준_평가보고서_20261217.md`.
> 등록부 점검은 `AUDIT.ENABLED: true`(기본) 일 때 열린다 (아니면 503). 점검 결과는 같은 DB 의 `audits` · `audit_items` 테이블에 따로 저장하고, 점검 때문에 새로 판정한 결과는 `classify_results.batch_id='audit-…'` 로 남는다(점검 출처). 대응 규칙(공개구분 → 정규 값, 호수 → 등급, 호수 빈칸 처리)은 `AUDIT.DISCLOSURE_MAP` · `ITEM_TO_GRADE` · `PRIVATE_WITHOUT_ITEM` · `PARTIAL_WITHOUT_ITEM`. 코드는 `src/server/registry_audit.py` · `audit_store.py` · `audit_report.py` · `audit_api.py`. 규격은 `specs/MD-012-registry-audit/등록부점검_사용설명서_20261217.md`, 서울 99행 측정은 `specs/MD-012-registry-audit/등록부점검_평가보고서_20261217.md`.
> 트리아지는 `TRIAGE.ENABLED: true`(기본) 면 분류 결과에 `review_status` 등을 붙인다. 규격은 `specs/MD-003-triage-review/트리아지검토_사용설명서_20261216.md`, 문턱 근거는 `specs/MD-003-triage-review/트리아지_보정_20261216.md`.

### 8-2. POST /classify 요청·응답 예시

```bash
# 문서 분류
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "document",
    "path": "/data/docs/internal_report.pdf"
  }'

# 이미지 분류
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "image",
    "path": "https://example.com/sensitive-photo.jpg"
  }'

# 동영상 (YouTube) 분류
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "video",
    "path": "https://www.youtube.com/watch?v=example",
    "options": {"max_frames": 8, "max_audio_sec": 600}
  }'

# CAD 분류 (2026-12-15 추가) — .dwg 를 "document" 로 보내도 CAD 로 처리됨
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "cad",
    "path": "/Volumes/데이터/dataset/캐드/3d_step/occt_screw.step"
  }'
# → label=open, confidence=0.9229, detail "… | CAD STEP 3D · 뽑은 글 84자 | 판정: 도면 글로 LLM 판정 | …"
```

---

## 9. 모델·서비스 구성

### 9-1. AI 모델 목록

| 역할 | 모델 | 실행 환경 | 비고 |
|------|------|-----------|------|
| 텍스트 분류 (LLM) | Qwen3.5-4B-MLX-4bit + C/S/O LoRA | 로컬 mlx_vlm 서버 (포트 8082) | logits 기반 판별 |
| 텍스트 분류 (LLM) — 리눅스 | Qwen3.5-4B 원본 + C/S/O LoRA(PEFT 변환) | vLLM 서버 (리눅스 GPU, 예: 포트 8000) — `MODELS.LLM_BACKEND: vllm` | 2026-12-18 MD-019 1단계. 같은 logits 판별, 프로파일 `BACKENDS.vllm`(top_logprobs≤20 · /tokenize 대조). 문서 · 텍스트만 — 음성 · 동영상 · 이미지(VLM 없을 때)는 `BACKEND_UNSUPPORTED`. 실서버 미검증 — `specs/MD-019-inference-backend-vllm/추론백엔드_vLLM_사용설명서_20261218.md` |
| 이미지·장면 이해 (VLM) | Qwen4.0 | 로컬 서버 (포트 8085) | 장면 설명 생성 |
| 음성 전사 (STT) | whisper-large-v3-turbo | 로컬 GPU (mlx-whisper) | `Decide/models/` 참조 |
| 텍스트 임베딩 | BAAI/bge-m3 | 로컬 sentence-transformers | 유사 문서 검색 |
| CAD 읽기 · 그리기 | ezdxf 1.4.5 · trimesh 5.2.5 · OCP(cadquery-ocp) · matplotlib | `.venv_cad` (Python 3.12) 워커 | 2026-12-15 추가, 모델 아님 (판정은 위 LLM · VLM) |
| DWG 변환 | GNU LibreDWG 0.15 `dwg2dxf` (GPLv3, 개발 기본) · ODA File Converter · DWG 내장 미리보기 · 없음 | `CAD.DWG_BACKEND` 로 고름 (2026-12-16 MD-008, `src/cad/dwg_backends.py`) | DWG → DXF 또는 미리보기 PNG. 고객 배포판은 GPL 없는 `none` · `preview` · `oda` 중 하나 — `moai_decide/THIRD_PARTY_LICENSES.md` |

### 9-2. 서버 구성

```
[클라이언트]
     │  HTTP POST /classify
     ▼
[FastAPI 서버] (포트 9100)
     │
     ├─► [로더]        : 파일 읽기 / URL 다운로드 / yt-dlp
     ├─► [추출기]      : Struct-DocParse-OCR-rust (문서 파싱·OCR), VLM 이미지 설명, OpenCV 프레임, whisper STT
     ├─► [CAD 블록]    : cad_worker subprocess (.venv_cad) → 도면 글 + 미리보기 그림 → LLM / VLM
     ├─► [임베딩 검색] : ChromaDB/FAISS 유사 문서 검색
     ├─► [분류기]      : mlx_vlm 서버에 logits 요청 (LLM/VLM)
     └─► [응답 생성]   : JSON 직렬화 후 반환
```

---

## 10. 데이터셋·학습 전략

### 10-1. 기존 자산 (`/project/Decide`)

| 자산 | 위치 | 내용 |
|------|------|------|
| C/S/O 기준 | `finetune/cso/cso_policy.yaml` | 정보공개법 제9조 → 등급 매핑 |
| 합성 데이터 생성기 | `finetune/cso/gen_spec.md` | C/S/O 문서 합성 사양 |
| 합성 데이터 | `finetune/cso/raw/*.jsonl` | Ca~Ob 배치별 합성 문서 |
| 학습 데이터 스크립트 | `finetune/cso/build_cso_data.py` | 합성 + 공개 보충 데이터 생성 |
| LoRA 어댑터 | `finetune/out/qwen35-4b-mc-lora/` | C/S/O 분류 파인튜닝 결과 |
| 분류 스크립트 | `decide_common.py`, `decide_multi.py` | logits 확률 판별 공통 모듈 |
| 동영상 분류 노트북 | `samples/youtube_av_classify.ipynb` | 유튜브 AV 분류 전체 흐름 |
| 벤치마크 | `bench/RESULTS.md` | Qwen3.6 logits 분류 성능 측정 결과 |

### 10-2. moai_decide에서 보강할 데이터

기존 C/S/O 학습 데이터는 **텍스트 문서**만 다뤘다. 아래 데이터를 추가한다.

| 추가 데이터 | 생성 방법 | 대상 |
|-------------|-----------|------|
| 이미지 기반 C/S/O | VLM으로 이미지 설명 생성 → 텍스트 분류 | 문서 스캔 이미지, 스크린샷 |
| 동영상 요약 C/S/O | AV 파이프라인 결과 텍스트 → 분류 | 뉴스 영상, 내부 회의 영상 등 |
| 임베딩 검색 결과 활용 | 유사 문서 등급을 컨텍스트로 추가 | 모든 유형 |

---

## 11. 파이프라인 상세 흐름

### 11-1. 문서 처리 흐름

```mermaid
flowchart TD
    A["입력: 문서 경로/URL"] --> B["Struct-DocParse-OCR-rust 파싱"]
    B --> C["블록 JSON (라벨 포함)"]
    C --> D{텍스트 블록 있음?}
    D -- 예 --> E["청크 분할 (1500자)"]
    D -- 아니오 (스캔만) --> F["VLM 이미지 설명 생성"]

    F --> E

    E --> G["LLM C/S/O 분류 (logits)"]
    G --> H["JSON 결과 반환"]
```

### 11-2. 이미지 처리 흐름 (변경됨 - 2026-12-08)

#### 11-2-1. 변경된 흐름 (v0.3~) — VLM 직접 판정

```mermaid
flowchart TD
    A["입력: 이미지 경로/URL"] --> B["이미지 로딩 (로컬 파일 또는 URL 다운로드)"]
    B --> C["이미지 전처리 (Base64 인코딩)"]
    C --> D["VLM (Qwen4.0, 포트 8085)"]
    D --> E["VLM이 IMAGE_RULES 활용하여 직접 A/B/C 판정"]
    E --> F["첫 토큰 Logits 조회 (top_logprobs=10)"]
    F --> G["A/B/C 확률 계산 (정규화)"]
    G --> H["JSON 결과 반환"]
```

> **설명**:
> - 이미지 입력은 `source_type = image`로 들어오면 Struct-DocParse-OCR-rust를 거치지 않고 **바로 VLM(Qwen4.0)** 에 보낸다.
> - **VLM이 직접 A/B/C를 판정**한다 (IMAGE_RULES 활용).
>   - 군사 시설, 무기 → A (Critical)
>   - 의학적 영상、신분증、지문 → **무조건 B (Secure, 6호)**
>   - 자연 풍경、꽃 → C (Open)
> - 첫 토큰의 Logits로 A/B/C 확률을 계산한다.
> - 개인정보(주민등록번호, 계좌번호 등)가 감지되면 등급을 상향 처리한다.
>
> **변경 이유**: 
> - 기존 2단계 방식(VLM 설명 → LLM 분류)보다 1단계 방식(VLM 직접 판정)이 더 정확하고 빠름
> - 성능: 8초 → 5초 (40% 단축)
> - 정확도: 16/19 → 19/19 (100%)

#### 11-2-2. 기존 흐름 (v0.1~v0.2) — 레거시 (폴백으로 유지)

```mermaid
flowchart TD
    A["입력: 이미지 경로/URL"] --> B["이미지 로딩 (로컬 파일 또는 URL 다운로드)"]
    B --> C["VLM (Qwen4.0, 포트 8085)"]
    C --> D["이미지 설명 텍스트 생성"]
    C --> E["이미지 내 텍스트 판독 (OCR 대체)"]

    D --> F["C/S/O 등급 분류 질문"]
    E --> F

    F --> G["LLM logits 판별 (A/B/C)"]
    G --> H["JSON 결과 반환"]
```

> **설명**:
> - VLM이 이미지 내용을 설명하고, 이미지에 포함된 텍스트(문서 사진, 표, 스크린샷 등)도 직접 판독한다.
> - 판독된 텍스트 + 이미지 설명을 합쳐 C/S/O 등급을 판별한다.
> - 개인정보(주민등록번호, 계좌번호 등)가 감지되면 등급을 상향 처리한다.
>
> **현재 상태**: 폴백(fallback)으로만 사용
> - VLM 직접 판정 실패 시 (응답 형식 오류 등)
> - `classify_image_with_rules()` 호출 실패 시 자동으로 이 방식 사용

### 11-3. 동영상 처리 흐름

```mermaid
flowchart TD
    A["입력: 동영상 경로/URL"] --> B{YouTube URL?}
    B -- 예 --> C["yt-dlp로 화면+소리 다운로드"]
    B -- 아니오 --> D["로컬 파일 읽기"]

    C --> E["OpenCV 장면 전환 감지 → 6~12장"]
    D --> E

    E --> F["장면별 VLM 설명 생성"]
    E --> G["장면 모자이크 이미지 생성"]

    C --> H["whisper STT 음성 전사"]
    D --> H

    H --> I["말하는 비율·분당 글자 수 계산"]

    F --> J["통합 판정 (VLM)"]
    G --> J
    H --> J
    I --> J

    J --> K["JSON 결과 반환"]
```

### 11-4. CAD 처리 흐름 (추가 - 2026-12-15, 상용 원본 갈래 추가 2026-12-15)

#### 11-4-0. 한눈에 — 워커는 그림을 "직접 그리거나" "꺼내 쓴다"

판정에는 **그림 한 장 + 요약 글**이 필요하다. 워커는 형식에 따라 그림을 두 방법 중 하나로 얻는다.

| | ① 직접 그리기 | ② 꺼내 쓰기 |
|---|---|---|
| 형식 | DXF · DWG · STEP · IGES · STL · FreeCAD FCStd (공개 · 교환 형식) | SolidWorks · Inventor · CATIA V5 · NX · Creo · Solid Edge · Rhino · Fusion 360 · Revit · MicroStation V8 (상용 원본) |
| 그림 | 파일 속 **좌표(선 · 면)를 읽어** 워커가 PNG 를 그림 (2D 는 도면 전체, 3D 는 4방향) | 저장할 때 CAD 프로그램이 파일 안에 넣어 둔 **미리보기 그림**을 그대로 꺼냄 |
| 글 | 도면 글 · 블록 속성 · 치수 글 · STEP 머리 · 보안 분류 표시 · FreeCAD 문서 정보 | 문서 속성(작성자 · 설명 · 부품 번호) + 파일 속 글 (경로 · 내부 이름은 거름) |
| 쓰는 도구 | ezdxf · dwg2dxf · OCP(OpenCascade) · trimesh · matplotlib | olefile · zlib · PIL (형상은 읽지 않음) |

**미리보기를 꺼낼 수 있는데 왜 그리기가 아직 필요한가?**

1. **공개 · 교환 형식에는 쓸 만한 미리보기가 없다.**
   - STEP · IGES · STL 은 형상과 글만 담는 교환용 형식이라 그림을 넣을 자리가 아예 없다.
   - DXF 도 보통 그림 없이 저장된다.
   - DWG · FreeCAD 는 작은 썸네일이 들어 있는 경우가 있지만, 크기가 작고 저장 당시 화면 그대로라 믿기 어렵다. 그래서 쓰지 않는다.
     - (2026-12-16 MD-008) 예외: 변환기를 넣을 수 없는 고객 배포판은 `CAD.DWG_BACKEND: preview` 로 DWG 내장 미리보기만 판정한다. 결과 `processing.cad.dwg_source = embedded_preview`, 짧은 변이 `PREVIEW_MIN_PX`(300) 미만이면 검토 사유 `low_resolution_preview`.
   - 군사 · 회사 시험 파일(STEP)이 바로 이 경우라, 그리지 않으면 그림 없이 글로만 판정해야 한다.
2. **직접 그린 그림이 판정에 더 낫다.**
   - 언제나 도면 전체(2D) 또는 4방향(3D)을 같은 꼴로, 흰 바탕에 크게 그린다.
   - 미리보기는 저장할 때 화면에 보이던 한 장뿐이다. CATIA 130×110, Revit 128×128 처럼 작고, 확대 · 숨김 상태가 섞인다.
   - 시험에서도 같은 부품이면 STEP 판정이 원본 미리보기 판정보다 안정적이었다. 같은 NIST 부품으로 보면 STEP 11개는 combined 11/11 이었고, 상용 원본 69개(같은 부품을 프로그램별로 저장)는 66/69 였다.
3. **상용 원본은 그릴 수가 없다.**
   - 형상이 회사 고유 형식(Parasolid · ACIS 등을 감싼 비공개 구조)에 들어 있어, 유료 SDK 없이는 좌표를 읽지 못한다(11-5-4).
   - 그래서 "그릴 수 없으니 꺼내 쓴다"가 ② 이다.

정리하면 **① 은 그릴 수 있는 형식에, ② 는 그릴 수 없는 형식에** 쓴다. 둘은 서로를 대신하지 않는다.
- 판정이 중요한 상용 파일은 STEP(3D) · DXF · DWG(2D)로 내보내 ① 로 보내기를 권한다(사용설명서 1장).
- Parasolid · ACIS 처럼 그릴 수도 꺼낼 수도 없는 형식은 내보내기 안내 오류를 돌려준다.

#### 11-4-1. 추출 (워커)

```mermaid
flowchart TD
    A["입력: CAD 경로 또는 URL"] --> B{"CAD 확장자인가?<br/>(source_type 이 cad, document, image 어느 것이든)"}
    B -- "아니오" --> Z["기존 문서, 이미지, 동영상 흐름"]
    B -- "읽지 못하는 형식<br/>x_t, sat, jt, skp, 메시" --> ZE["UNSUPPORTED_FORMAT<br/>STEP 으로 내보내 다시 보내라는 안내"]
    B -- "예" --> C["cad_extractor (서버, Python 3.9)<br/>작업 폴더, URL 이면 내려받기"]
    C --> D["cad_worker 실행 (.venv_cad, Python 3.12)"]
    D --> E{"어느 갈래?"}

    E -- "① 직접 그리기" --> E1{"형식"}
    E1 -- "DWG" --> F["dwg2dxf 로 DXF 변환"]
    F --> G
    E1 -- "DXF" --> G["ezdxf 읽기<br/>글, 블록 속성, 치수 글, 레이어, 저장자"]
    G --> G2["선과 글 좌표로 2D 도면 그림"]
    E1 -- "STEP" --> H["머리, 부품 이름, 보안 분류 표시"]
    E1 -- "IGES" --> I["작성자, 조직, 주석 글"]
    E1 -- "FCStd" --> K["Document.xml 문서 정보, 객체 이름, 주석<br/>보이는 형상 BREP 모으기"]
    H --> L["OCP 로 면을 삼각형 메시로"]
    I --> L
    K --> L
    E1 -- "STL" --> J["solid 이름, 머리 글"]
    J --> M
    L --> M["trimesh 로 4방향 3D 그림"]

    E -- "② 꺼내 쓰기" --> P1{"파일 구조"}
    P1 -- "OLE 복합 파일<br/>Inventor, Solid Edge, Revit,<br/>MicroStation V8, 옛 SolidWorks" --> P2["정해 둔 미리보기 칸 또는 요약 썸네일<br/>(비트맵이면 PNG 로 바꿈)<br/>요약 속성: 작성자, 제목, 회사"]
    P1 -- "압축 덩어리<br/>SolidWorks 2015 이후" --> P3["덩어리 압축을 풀어 PNG<br/>문서 속성 XML"]
    P1 -- "zip<br/>Fusion 360" --> P4["Previews/small.png"]
    P1 -- "파일에 그대로<br/>CATIA, NX, Creo, Rhino" --> P5["파일 속 JPEG 또는 비트맵<br/>(Rhino 5 는 압축 풀기)"]
    P2 --> Q1["작은 아이콘, 빈 그림은 버리고<br/>가장 큰 그림 하나 고르기"]
    P3 --> Q1
    P4 --> Q1
    P5 --> Q1
    Q1 --> Q2["글 거르기<br/>파일 경로, 내부 이름 빼기<br/>보안 낱말이 든 글은 늘 넣기"]
    Q2 --> Q3{"그림도 글도 없나?"}
    Q3 -- "예 (MicroStation V7 등)" --> ZX["EXTRACTION_ERROR<br/>STEP, DXF, DWG 로 내보내라는 안내"]
    Q3 -- "아니오" --> N

    G2 --> N["요약 글 llm_text, 글자 수<br/>preview.png 를 cad_result.json 에 씀"]
    M --> N
```

**예 — 같은 판정 요청이 두 갈래로 가는 모습**

| 입력 | 갈래 | 워커가 하는 일 | 결과물 |
|---|---|---|---|
| `C01_…dxf` (군사 도면) | ① | ezdxf 로 선 · 글 좌표를 읽어 도면 전체를 그림, 표제란 글 "MILITARY USE ONLY …" 를 요약 글에 넣음 | 도면 PNG (크게) + 글 |
| `nist_ctc_01….step` | ① | 머리 · 부품 이름을 읽고, OCP 로 면을 메시로 바꿔 4방향 그림 | 3D 4방향 PNG + 글 |
| `nist_ctc_01…sw1802.SLDPRT` | ② | 압축 덩어리를 풀어 파일 속 640×480 PNG 를 꺼내고, 문서 속성 "Comments: NIST PMI test model …" 를 글로 씀 | 저장 당시 미리보기 + 글 |
| `rh_v5_teacup.3dm` | ② | 파일 앞쪽 비트맵 머리를 찾아 압축 화소를 풀어 200×113 그림으로 바꿈 | 찻잔 미리보기 + 판 정보 글 |
| `ps_Maslow_Frame.x_t` | — | 워커까지 가지 않음 | `UNSUPPORTED_FORMAT` 안내 |

#### 11-4-2. 판정

```mermaid
flowchart TD
    N["cad_result.json"] --> O{"CAD.VLM_MODE"}
    O -- "combined (기본)" --> CI{"미리보기 그림 · VLM 있음?"}
    CI -- 예 --> CV["VLM 8085 통합 판정<br/>그림 + 글(≤1500자) + CAD_RULES<br/>첫 토큰 A/B/C"]
    CI -- 아니오 --> Q
    CV -- 실패 --> Q
    CV --> S
    O -- auto --> P{"content_chars ≥ MIN_TEXT_CHARS (20)?"}
    P -- 예 --> Q["LLM 8082<br/>요약 글 logits 판정"]
    P -- 아니오 --> R["VLM 8085<br/>미리보기 그림 판정<br/>(IMAGE_RULES · 개인정보 상향)"]
    O -- always --> Q
    O -- always --> R
    O -- never --> Q
    Q --> S["가장 엄한 등급<br/>C > S > O (같으면 확신도 높은 쪽)"]
    R --> S
    S --> IE{"C 또는 S 인가?<br/>(ITEM_ESTIMATE.ENABLED)"}
    IE -- "예" --> IE2["VLM 2차 호출: 세부 호수 추정<br/>(참고용, 등급은 안 바꿈)"]
    IE -- "아니오 (O)" --> T
    IE2 --> T["근거 글 조립 → JSON 결과"]
    T --> U["작업 폴더 삭제<br/>(KEEP_WORK_DIR = false)"]
```

**판정은 두 갈래가 같다.**
- 워커가 ① 로 그렸든 ② 로 꺼냈든, 판정 쪽은 `preview.png` 한 장과 요약 글만 받는다.
- 기본(combined)에서는 VLM 이 그림과 글(앞 1500자)을 함께 보고 C/S/O 를 고른다.
- ② 의 요약 글 둘째 줄에는 "읽은 방법: 상용 원본의 내장 미리보기 그림(640×480) · 속성 글 (형상은 읽지 않음)"이 들어간다. 그래서 근거(`rationale.detail`)에서도 "CAD SolidWorks 부품(SLDPRT) 내장 미리보기"처럼 어느 갈래였는지 보인다.
- 미리보기가 없고 글만 있는 상용 원본은 그림 없이 LLM 으로 판정한다.

> 모델을 못 쓰는 경우의 대체 규칙(LLM 점검 실패 → VLM, VLM 없음 → LLM)은 6-5 참고.

#### 11-4-3. 서버 · 워커 사이 호출 순서

```mermaid
sequenceDiagram
    participant C as 클라이언트
    participant S as FastAPI 9100 (Python 3.9)
    participant X as cad_extractor
    participant W as cad_worker (.venv_cad 3.12)
    participant L as LLM 8082
    participant V as VLM 8085

    C->>S: POST /classify {source_type: cad, path}
    S->>S: validate_source_path (허용 폴더 · 내부망 URL 차단)
    S->>X: classify_cad() → extract_cad()
    X->>W: subprocess (--input --out-dir --dwg2dxf …)
    W-->>X: *RESULT_JSON:<작업 폴더>/cad_result.json
    alt combined (기본)
        X->>V: preview.png + 요약 글 + CAD_RULES (classify_image_with_rules)
        V-->>X: A/B/C 첫 토큰 확률 → C/S/O
    else 글이 충분 (auto)
        X->>L: 요약 글 (classify_with_rationale)
        L-->>X: C/S/O 확률
    else 글이 적음 (auto)
        X->>V: preview.png (classify_image)
        V-->>X: C/S/O 확률 + 그림 설명
    end
    X->>X: 가장 엄한 등급 · 근거 · 작업 폴더 삭제
    X-->>S: outcome
    S-->>C: ClassifyResponse (결과 DB 에도 저장)
```

### 11-5. 지원 CAD 형식 · 프로그램 판 · 상용 원본 조사 (추가 - 2026-12-15)

#### 11-5-1. 지원 형식과 프로그램 판

"확인한 판"은 실제 파일로 시험한 판이다. "그 밖의 판"은 라이브러리 문서나 파일 구조로 미루어 본 것이고 직접 재지 않았다.

| 구분 | 확장자 | 제품 (회사) | 판 · 파일 구조 | 읽는 방법 | 확인한 판 (시험 데이터) | 상태 |
|------|--------|------|---------------------|-----------|------------------------|------|
| 2D 도면 | `.dxf` | AutoCAD DXF (Autodesk) · 다른 CAD 의 DXF 내보내기 | AutoCAD 와 거의 모든 CAD 의 DXF 내보내기, **R12 ~ 2018 형식** (ezdxf 가 읽는 범위) | ezdxf | AutoCAD 2013 형식 등 (`2d_dxf/`) | ✅ 지원 |
| 2D 도면 | `.dwg` | AutoCAD (Autodesk) · DWG 를 저장하는 CAD (BricsCAD · ZWCAD · GstarCAD 등) | AutoCAD R13 이후 형식. **2018 형식(AC1032)은 AutoCAD 2026 까지 그대로 쓰임** | LibreDWG `dwg2dxf` → DXF | `2d_dwg/` 공개 예제 | ✅ 지원 |
| 3D 모델 | `.step` `.stp` | 표준 교환 형식 (ISO 10303) — 특정 제품 아님 | 모든 상용 · 무료 CAD 의 STEP 내보내기 (AP203 · AP214 · AP242) | 파일 글 + OCP 메시화 | NIST STEP · 군사 · 회사 시험 파일 | ✅ 지원 |
| 3D 모델 | `.iges` `.igs` | 표준 교환 형식 (IGES) — 특정 제품 아님 | 모든 CAD 의 IGES 내보내기 | 파일 글 + OCP 메시화 | `3d_iges/` | ✅ 지원 |
| 3D 모델 | `.stl` | 3D 프린팅 메시 형식 — 특정 제품 아님 | 3D 프린팅 · 메시 내보내기 | trimesh | `3d_stl/` | ✅ 지원 |
| 3D 모델 | `.FCStd` | FreeCAD (무료 공개 프로그램) | FreeCAD (무료) | zip 안 `Document.xml` + `*.brp` | FreeCAD 예제 16개 (`freecad_예제/`) | ✅ 지원 |
| 상용 부품 | `.SLDPRT` | SolidWorks 부품 (Dassault Systèmes) | **SolidWorks 2015 이후** (압축 덩어리 구조) | 내장 미리보기 PNG + 속성 XML | SolidWorks **2018** (NIST MBD 11개) | ✅ 지원 (미리보기 · 속성) |
| 상용 부품 · 조립품 | `.SLDPRT` `.SLDASM` | SolidWorks (Dassault Systèmes) | SolidWorks 2014 이전 (OLE 복합 파일 구조) | OLE `PreviewPNG` 스트림 (640×480) + 요약 정보 | 조립품 1개 (poppy-torso, GitHub) | ✅ 지원 (2026-12-15, `read_ole_native`) — 부품 `.SLDPRT` 옛 판은 시험 못 함 |
| 상용 부품 | `.ipt` | Autodesk Inventor 부품 (Autodesk) | Inventor (OLE 복합 파일) | olefile 로 요약 정보 + 스트림 안 PNG | Inventor **2021** (NIST 11개) | ✅ 지원 (미리보기 180×180 · 속성) |
| 상용 부품 | `.CATPart` | CATIA V5 부품 (Dassault Systèmes) | **CATIA V5** (V5R·V5-6R) | 파일 안 JPEG + 평문 글 | CATIA **V5-6R2019 (V5R29) · V5-6R2021 (V5R31)** (NIST 14개) | ✅ 지원 (미리보기 130×110 으로 작음) |
| 상용 부품 | `.prt` | Siemens NX 부품 (Siemens Digital Industries Software) | **Siemens NX** | 파일 안 JPEG + 평문 글 (머리 `SPLMSSTR`) | NX **1980** (NIST 11개) | ✅ 지원 |
| 상용 부품 | `.prt` `.prt.N` | PTC Creo 부품 (PTC) | **PTC Creo** (옛 Pro/ENGINEER 포함, 판 번호 확장자) | 파일 안 JPEG + 평문 글 (머리 `#UGC`) | Creo **4 · 10** (NIST 22개) | ✅ 지원 |
| 상용 도면 | `.SLDDRW` | SolidWorks 도면 (Dassault Systèmes) | SolidWorks 2015 이후로 봄 (부품과 같은 압축 덩어리 구조) | (조사) 2015+ 압축 구조 같음, 시트 전체 PNG 640×480 + 표제란 칸 이름 | SolidWorks **2022** (GitHub 3개) | ✅ 지원 (미리보기 · 속성, 2026-12-15) — 판정 combined 3개 중 1 (로켓 부품 2개 S) |
| 상용 도면 | `.idw` | Autodesk Inventor 도면 (Autodesk) | Inventor (OLE 복합 파일) | (조사) OLE, 시트 썸네일 PNG 180×180 + iProperties | Inventor **2022.2** (GitHub 3개) | ✅ 지원 (요약 썸네일 스트림만 씀) — 판정 combined 3/3 |
| 상용 도면 | `.CATDrawing` | CATIA V5 도면 (Dassault Systèmes) | **CATIA V5** (V5R·V5-6R) | (조사) JPEG 130×110 + 평문 글 | CATIA **V5R21** (GitHub 1개) | ✅ 지원 — 판정 combined 1/1 |
| 상용 조립품 | `.SLDASM` | SolidWorks 조립품 | 2015 이후 (부품과 같은 압축 덩어리) | 압축 덩어리 PNG (빈 그림은 거름) + 문서 속성 | GitHub 1개 (fluxpad) | ✅ 지원 (2026-12-15) — combined O |
| 상용 조립품 | `.iam` | Autodesk Inventor 조립품 | Inventor (OLE) | 요약 썸네일 스트림 PNG 512×512 | GitHub 1개 | ✅ 지원 — combined S·O 동점(S) |
| 상용 조립품 | `.CATProduct` | CATIA V5 조립품 | CATIA V5 | JPEG 130×110 | V5R21 2개 | ✅ 지원 — combined 2/2 |
| 상용 조립품 | `.asm` `.asm.N` | Creo 조립품 · Solid Edge 조립품 | 파일 머리로 가름 (`#UGC` 글 → Creo, OLE → Solid Edge) | 각각 Creo · Solid Edge 방식 | **예제 없음** | ✅ 지원 (시험 못 함) |
| 상용 부품 | `.par` `.psm` | Siemens Solid Edge 부품 · 판금 | OLE | 스트림 속 비트맵(DIB) 243×178 + 요약 정보 | `.par` 1개 | ✅ 지원 — combined O |
| 3D 모델 | `.3dm` | Rhino (McNeel) | Rhino 5 · 8 | 파일 앞쪽 비트맵 (Rhino 5 는 zlib 압축) | Rhino 5 · 8 각 1개 | ✅ 지원 — combined 2/2 |
| 3D 설계 | `.f3d` | Fusion 360 (Autodesk) | zip | `Previews/small.png` 256×256 | 1개 | ✅ 지원 — combined O |
| 건축 BIM | `.rvt` `.rfa` | Revit (Autodesk) | OLE | `RevitPreview4.0` PNG 128×128 + `BasicFileInfo` 글 | 각 1개 | ✅ 지원 — combined 2/2 |
| 2D/3D 도면 | `.dgn` | MicroStation (Bentley) | **V8** (OLE) / V7 | V8: 요약 썸네일 비트맵 180×88 / V7: 없음 | V8 · V7 각 1개 | ✅ V8 지원 — V7 은 미리보기 · 글이 없어 `EXTRACTION_ERROR` 내보내기 안내 |
| 그 밖 | Parasolid `.x_t` `.x_b` · ACIS `.sat` · `.jt` · SketchUp `.skp` · `.obj` `.3mf` `.ply` | Parasolid · ACIS (형상 엔진) · JT (Siemens) · SketchUp (Trimble) · 메시 형식 | — | Parasolid · ACIS 는 미리보기 없이 형상만, JT · SketchUp 은 예제 없음 | x_t · sat 각 1개 | ❌ `UNSUPPORTED_FORMAT` + "STEP 으로 내보내 다시 보내 주세요" (`NATIVE_CAD_FORMATS`) |

- **CATIA V4**(`.model`)와 **CATIA V6 · 3DEXPERIENCE** 는 따로 파일로 저장하지 않고 플랫폼 DB 에 넣으므로 이 목록 밖이다. 내보낸 STEP 으로 보내야 한다.
- 상용 부품은 **형상을 읽지 않는다.** 저장할 때 프로그램이 넣어 둔 미리보기 그림과 속성 글만 쓴다. 그래서 미리보기 없이 저장한 파일이면 글로만 판정한다 (`render_error` 에 "STEP 으로 내보내면 그림으로도 판정할 수 있음" 안내).

#### 11-5-2. 상용 원본에서 무료로 꺼낼 수 있는 것 (조사 결과)

상용 SDK 나 CAD 프로그램 없이, 파이썬(olefile · pillow · zlib)만으로 시험했다. 형식마다 1 ~ 14개, 판 하나 ~ 둘씩 본 결과다.

| 형식 | 파일 구조 | 미리보기 그림 | 속성 · 글 |
|------|-----------|--------------|-----------|
| SolidWorks `.SLDPRT` · `.SLDDRW` | 고유 덩어리 구조. 표시 `14 00 06 00 08 00` 뒤가 raw deflate 압축 (`zlib.decompressobj(-15)`) | PNG **640×480** (부품 5장, 도면은 시트 전체) | 워드 문서와 같은 꼴의 `docProps/core.xml` · `custom.xml` · `app.xml`, 도면은 표제란 칸 이름(`$PRP:"DrawnBy"` · `CheckedBy` · `Material` · `Revision` · `COMPANYNAME`) |
| Inventor `.ipt` · `.idw` | 마이크로소프트 OLE 복합 파일 | PNG 180×180 (요약 썸네일 스트림 `\x05Zrxrt4arFafyu34gYa3l3ohgHg`) | iProperties 묶음 (설명 · 작성자 · 프로그램 판 · 재질) |
| CATIA V5 `.CATPart` · `.CATDrawing` | 고유 구조 (머리 `V5_CFV2`) | JPEG 130×110 (작고 어두움) | 부품 번호 · 설명 · 재질이 평문 |
| NX `.prt` | 고유 구조 (머리 `SPLMSSTR`) | JPEG 247×185 (여러 장) | 파일 이력 · 속성 이름이 평문 |
| Creo `.prt.N` | 고유 구조 (글 머리 `#UGC`) | JPEG 256×256 · 300×300 | DESCRIPTION · PTC_MATERIAL_* · 모델 이름이 평문 |

- **원본에서 바로 읽는 편이 STEP 내보내기보다 판정 재료가 많다.** STEP 으로 내보내면 작성자 · 회사 · 사용자 정의 속성이 빠지기 쉽다.
- 비교 그림: `dataset/캐드/상용원본_NIST/미리보기_5종_비교.png` · `dataset/캐드/상용원본_도면_GitHub/미리보기_도면_비교.png`, 시험 스크립트: `상용원본_NIST/추출스크립트/`.

#### 11-5-3. 주의할 점

- **Inventor 는 그림을 골라야 한다.** `.idw` 안의 다른 스트림(`\x05Eyukz…`)에 이 도면이 아닌 그림(유압 실린더)이 들어 있었고, 참조 파일 스트림(`RSeStorage/RefdFiles`)에는 600×143 그림이 있다. → 2026-12-15 반영: `process_native` 는 Inventor 에서 요약 썸네일 스트림(`INVENTOR_THUMBNAIL_STREAM`)의 그림만 쓰고, 그 스트림에 그림이 없을 때만 다른 스트림을 본다 (부품 `.ipt` 도 같은 그림이 나옴을 확인).
- **개인정보:** 속성과 파일 경로에 작성자 이름 · 윈도 사용자 이름(예: `C:\Users\<이름>\…`)이 들어 있다. 워커는 파일 경로 · 내부 이름을 거르고 (`NATIVE_PATH_PATTERN`), 보안 낱말이 든 글만 늘 넣는다.
- **판 차이:** 형식은 공개 규격이 아니라 구조를 보고 읽는 방식이다. 시험하지 않은 판(SolidWorks 2014 이전, 아주 옛 Creo · Pro/E 등)은 그림이나 글이 안 나올 수 있다. 새 판이 나오면 시험 파일로 다시 확인한다.
- **도면 안의 선 · 치수 · 주석 글을 정확히 읽는 것은 무료로는 안 된다.** 얻는 것은 "저장 당시 미리보기 + 속성 글"까지다. 그 이상은 아래 상용 SDK 가 필요하다.

#### 11-5-4. 상용 SDK 를 쓴다면 (가격 조사, 2026-12 기준 공개 정보)

| 제품 | 방식 | 값 (공개된 것) | 비고 |
|------|------|---------------|------|
| ODA (Open Design Alliance) | 회원제 SDK, 로컬 | Commercial 회원 첫해 $3,000 · 갱신 $2,250 (배포 100부 제한), Sustaining $7,500 / $4,500, Founding $37,500 / $18,000. **MCAD SDK(SolidWorks · Inventor · CATIA 등 형상)** 는 2026-01-01 부터 연 $25,000 (바이너리) / $50,000 (소스) | DWG 는 이미 LibreDWG 로 무료 처리 중 |
| HOOPS Exchange (Tech Soft 3D) | SDK, 로컬 | 견적만. 옛 경쟁사 자료로 연 약 $33,000 + 배포 최소 연 $20,000 | 60일 무료 평가 |
| Datakit CrossCad/Ware | SDK, 로컬 | 견적만 | CAD 프로그램 라이선스 필요 없음 |
| CAD Exchanger SDK | SDK, 로컬 | 옛 요금 연 약 $6,000 부터 (데스크톱 앱은 연 $590) | 신규 SDK 판매 중단설 (확인 못 함) |
| Autodesk APS Model Derivative | **클라우드** 변환 | 토큰(사용량) 요금 | 파일을 외부 클라우드에 올려야 함 → **비공개 문서 분류에는 맞지 않음** |

- 결론: 판정에 필요한 것은 "그림 + 글"이라 무료 추출로 먼저 간다. 형상까지 렌더링하거나 도면 주석을 정확히 읽어야 할 때 ODA MCAD SDK 나 HOOPS 를 검토한다.

#### 11-5-5. 시험 데이터

| 폴더 (`/Volumes/데이터/dataset/캐드/`) | 내용 | 정답 |
|------|------|------|
| `상용원본_NIST/` | NIST PMI 시험 모델 원본: CATIA V5 `.CATPart` 14 · Creo `.prt.*` 22 · NX `.prt` 11 · Inventor `.ipt` 11 · SolidWorks `.SLDPRT` 11 (+ 정의서 PDF · STEP) | 모두 O |
| `상용원본_합성/` | 위 Creo · NX · CATIA 원본의 설명 글을 같은 길이의 기밀 문구로 바꾼 시험 파일 6개 | C 3 · S 3 |
| `상용원본_도면_GitHub/` | GitHub 공개 도면: Inventor `.idw` 3 · SolidWorks `.SLDDRW` 3 · CATIA `.CATDrawing` 1 (CATIA 1개는 라이선스 없음 — 내부 시험용만) | 모두 O |

---

## 12. 설정 (settings.yaml 초안)

```yaml
# moai_decide/config/settings.yaml

# ── 서버 ──────────────────────────────────────────────
SERVER:
  HOST: "0.0.0.0"
  PORT: 9100

# ── AI 모델 서버 주소 ──────────────────────────────────
MODELS:
  LLM_BASE_URL: "http://localhost:8082"   # mlx_vlm 서버 (Qwen3.5-4B + LoRA)
  VLM_BASE_URL: "http://localhost:8085"   # Qwen4.0 서버 (이미지·동영상 장면 이해)
  VLM_MODEL: "/Volumes/데이터/model/qwen4-35b-a3b-reap25-ssd"   # (2026-12-15) 빈 값이면 8085 에 올라간 모델 자동 감지 — docling 등이 올라가 있으면 틀리므로 지정
  STT_MODEL: "models/whisper-large-v3-turbo"
  EMBEDDING_MODEL: "BAAI/bge-m3"

# ── 분류 기준 ─────────────────────────────────────────
POLICY:
  PATH: "config/cso_policy.yaml"

# ── 처리 한계값 ────────────────────────────────────────
LIMITS:
  MAX_PAGES: 20          # 문서 최대 페이지 수
  MAX_DOC_CHARS: 1500    # LLM 입력 최대 글자 수 (초과 시 앞부분만)
  MAX_FRAMES: 12         # 동영상 최대 장면 수
  MAX_AUDIO_SEC: 1200    # STT 최대 전사 시간 (초)
  MAX_DOWNLOAD_MB: 500   # URL 다운로드 최대 파일 크기 (MB)

# ── 임베딩 (옵션, 기본 off) ─────────────────────────────
EMBEDDING:
  DB_PATH: "data/embedding_db"
  TOP_K: 3               # 유사 문서 검색 수
  USE_EMBEDDING: false   # 임베딩 보강 활성화 여부 (기본 off — C/S/O 분류는 문서 내용만으로 가능)

# ── logit_bias ────────────────────────────────────────
CLASSIFIER:
  BIAS: 10.0             # 라벨 토큰 logit_bias (Decide/decide_common.py 참조)
  TOP_LOGPROBS: 20       # 서버에 요청할 후보 토큰 수
  THRESHOLD: 0.5         # 판정 임계값

# ── 다운로드 (YouTube 등) ─────────────────────────────
DOWNLOAD:
  VIDEO_FORMAT: "bv*[height<=480][ext=mp4]"
  AUDIO_FORMAT: "ba[abr<=128][ext=m4a]"
  TMP_DIR: "/tmp/moai_decide"

# ── CAD 분류 (2026-12-15 추가) ─────────────────────────
CAD:
  WORKER_PYTHON: ".venv_cad/bin/python"      # CAD 워커 파이썬 (서버 루트 기준 상대 경로)
  WORKER_SCRIPT: "src/cad/cad_worker.py"     # 워커 스크립트
  DWG2DXF: "/opt/homebrew/bin/dwg2dxf"       # DWG → DXF 변환기 (brew install libredwg)
  TMP_DIR: "/tmp/moai_decide_cad"            # 요청마다 이 아래에 작업 폴더, 끝나면 삭제
  WORKER_TIMEOUT_SEC: 180                    # 워커 최대 시간(초)
  VLM_MODE: "combined"                       # combined (기본) | auto | always | never (6-5 참고)
  MIN_TEXT_CHARS: 20                         # (auto · always) 이 글자 수 이상이면 LLM 판정
  MAX_TEXT_ITEMS: 300                        # 뽑을 글 최대 개수
  RENDER_DPI: 120                            # 미리보기 해상도 (120 → 1200px)
  MAX_RENDER_FACES: 60000                    # 3D 그림 최대 삼각형 수
  KEEP_WORK_DIR: false                       # true 면 작업 폴더(미리보기 그림)를 남김
```

---

## 13. 구현 단계 (로드맵)

> 각 Phase는 **의존 관계**를 따라 순차적으로 진행된다.
> Phase 내 태스크는 병렬 진행이 가능한 경우 표시한다.

---

### Phase 0 — 환경 셋업 & 골격 구축

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 0-1 | 프로젝트 디렉터리 생성 | `moai_decide/` 폴더 구조 잡기 (src/, config/, models/, tests/, doc/) | 디렉터리 트리 | — |
| 0-2 | 설정 파일 작성 | `config/settings.yaml` 초안 (서버 포트, 모델 URL, 한계값 등 12절 참조) | settings.yaml | 0-1 |
| 0-3 | 분류 기준 파일 복사 | `Decide/finetune/cso/cso_policy.yaml` → `config/cso_policy.yaml`로 복사 | cso_policy.yaml | 0-1 |
| 0-4 | Struct-DocParse-OCR-rust 릴리스 받아두기 | GitHub Releases에서 `release/v0.4.0/` 압축 풀고 `lib/` 폴더 확인 (sdp CLI, dylib/so, pdfium, onnxruntime, OCR 모델) | lib/ 폴더 | 0-1 |
| 0-5 | LoRA 어댑터 확인 | `Decide/finetune/out/qwen35-4b-mc-lora/` 어댑터 파일 존재 확인, 필요 시 `models/`에 복사 | 어댑터 경로 | 0-1 |
| 0-6 | VLM 서버 확인 | `http://localhost:8085`에 Qwen4.0 모델 로드 확인 (`curl /v1/models`) | 서버 상태 | 0-1 |
| 0-7 | LLM 서버 확인 | `http://localhost:8082`에 Qwen3.5-4B + LoRA 어댑터 로드 확인 | 서버 상태 | 0-1, 0-5 |
| 0-8 | requirements.txt / pyproject.toml | 의존성 패키지 목록 작성 (fastapi, uvicorn, yt-dlp, opencv-python, mlx-whisper, PyYAML 등) | 의존성 파일 | 0-1 |
| 0-9 | 공통 모듈 이식 | `Decide/decide_common.py`의 `first_token`, `score`, `Vocab`, `build_bias`, `label_variants` 함수를 `src/classifier/logits.py`로 이식 | logits.py | 0-1 |

**Phase 0 완료 기준**: 서버 2개(8082, 8085)가 정상 동작하고, `decide_common.py`의 핵심 함수가 이식된 상태.

---

### Phase 1 — 텍스트 문서 분류 (MVP)

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 1-1 | 문서 로더 작성 | `src/loader/doc_loader.py` — 로컬 파일 읽기 + HTTP 다운로드 + 임시 저장 | doc_loader.py | 0-1 |
| 1-2 | Struct-DocParse-OCR-rust 연동 | `src/extractor/doc_parser.py` — sdp CLI subprocess 호출 또는 ctypes 래퍼로 문서 파싱 → 블록 JSON 수신 | doc_parser.py | 0-4, 1-1 |
| 1-3 | 텍스트 추출 로직 | `src/extractor/text_extractor.py` — 블록 JSON에서 heading·paragraph·list_item 등 텍스트 블록 수집, 스캔 PDF는 OCR 결과 사용 | text_extractor.py | 1-2 |
| 1-4 | cso_policy 로드 | `src/policy/policy_loader.py` — `cso_policy.yaml`에서 QUESTION, LABELS, RULES 파싱 | policy_loader.py | 0-3 |
| 1-5 | LLM 분류기 작성 | `src/classifier/llm_classifier.py` — `decide_common.py`의 logits 방식으로 C/S/O 3지선다 프롬프트 조립 + 서버 요청 + 확률 계산 | llm_classifier.py | 0-9, 1-4 |
| 1-6 | 분류 근거 추출 | LLM 응답에서 등급·근거·조문 호수를 파싱해 rationale 구조체 생성 | rationale.py | 1-5 |
| 1-7 | 출력 JSON 스키마 | `src/server/schemas.py` — 7-1절 스키마대로 Pydantic 모델 정의 | schemas.py | 1-6 |
| 1-8 | FastAPI 서버 | `src/server/app.py` — `POST /classify` 엔드포인트 (source_type=document만) | app.py | 1-1~1-7 |
| 1-9 | 테스트 문서 준비 | `tests/samples/`에 C/S/O 각 등급별 시험 문서 5~10건 (docx, pdf, txt) | 테스트 문서 | 1-8 |
| 1-10 | E2E 테스트 | 문서 입력 → JSON 출력까지 전체 파이프라인 통과 확인, 정확도 표본 검사 | 테스트 결과 | 1-9 |

**Phase 1 완료 기준**: `curl -X POST /classify`로 텍스트 문서를 넣으면 C/S/O + 확률 + 근거가 JSON으로 반환됨.

---

### Phase 2 — 이미지 분류 ✅ (2026-12-08 완료)

| # | 태스크 | 세부 내용 | 산출물 | 의존 | 상태 |
|---|--------|-----------|--------|------|------|
| 2-1 | 이미지 로더 작성 | `src/loader/image_loader.py` — 로컬 파일 + URL 다운로드 (JPEG/PNG/TIF 등) | image_loader.py | 0-1 | ✅ |
| 2-2 | VLM 클라이언트 작성 | `src/classifier/vlm_classifier.py` — `http://localhost:8085`에 이미지(base64) + 분류 질문 전송 | vlm_classifier.py | 0-6, 2-1 | ✅ |
| 2-3 | 이미지 설명 + 텍스트 판독 프롬프트 | VLM에게 "이미지 설명 + 포함된 텍스트를 모두 추출하라"는 프롬프트 작성 | vlm_prompt.py | 2-2 | ✅ |
| 2-4 | 개인정보 감지 후처리 | VLM 출력에서 주민등록번호·계좌번호 등 감지 시 등급 상향 로직 | vlm_prompt.py (adjust_label_for_pii) | 2-3 | ✅ |
| 2-5 | 서버 엔드포인트 확장 | `POST /classify`에서 `source_type=image` 분기 추가 | app.py (수정) | 2-4 | ✅ |
| 2-6 | 테스트 이미지 준비 | C/S/O 각 등급별 시험 이미지 3건 (단색 BMP) | tests/samples/*.bmp | 2-5 | ✅ |
| 2-7 | E2E 테스트 | 이미지 입력 → JSON 출력 통과 확인 | tests/image_e2e_test.py | 2-6 | ✅ |

**Phase 2 완료 기준**: 이미지 입력도 C/S/O JSON 반환. **충족** ✅

**구현 요약**:
- `image_loader.py`: 로컬 파일/URL 이미지 → base64 인코딩, MIME 타입 자동 감지
- `vlm_prompt.py`: VLM 분석 프롬프트 ([설명]/[텍스트]/[개인정보] 파싱), 개인정보 감지 시 등급 상향
- `vlm_classifier.py`: VLM 분석 → 텍스트 추출 → LLM logits 분류 → 개인정보 상향
- `app.py`: `source_type=image` 분기 추가, `_classify_image()` 핸들러
- `tests/image_e2e_test.py`: E2E 테스트 (3개 BMP 이미지 통과)

**알려진 제한**:
- 단색/간단한 이미지에 대해 VLM이 텍스트를 추출하지 못할 경우 "unknown" 등급 반환 가능
- 실제 문서 스캔/스크린샷 이미지로 테스트하면 더 정확한 결과 Expect
- PIL 미설치로 인해 텍스트가 포함된 테스트 이미지 생성은 제한적

---

### Phase 3 — 동영상 분류 ✅ **완료** (2026-12-08)

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 3-1 | yt-dlp 래퍼 작성 | `src/loader/video_loader.py` — YouTube URL → `bv*[height≤480][ext=mp4]` + `ba[abr≤128][ext=m4a]` 다운로드, 로컬 파일은 그대로 사용 | video_loader.py | 0-1 |
| 3-2 | ffmpeg 변환 | `src/extractor/audio_extractor.py` — m4a → 16kHz 모노 PCM 변환 (mlx-whisper 입력 형식) | audio_extractor.py | 3-1 |
| 3-3 | OpenCV 장면 추출 | `src/extractor/scene_extractor.py` — 1초마다 프레임 비교(히스토그램 유사도 < 0.6), 6~12장 추출 + 모자이크 생성 (youtube_av_classify.ipynb 로직 이식) | scene_extractor.py | 3-1 |
| 3-4 | STT 전사 | `src/extractor/stt_transcriber.py` — whisper-large-v3-turbo로 구간별 텍스트 + 말하는 비율·분당 글자 수 계산 | stt_transcriber.py | 3-2 |
| 3-5 | VLM 통합 판정 | `src/classifier/video_classifier.py` — 장면 모자이크 + 장면별 설명 + STT 전사 + 음성 특징을 합쳐 3단계 판정 (화면만/소리만/통합) | video_classifier.py | 3-3, 3-4, 2-2 |
| 3-6 | 서버 엔드포인트 확장 | `POST /classify`에서 `source_type=video` 분기 추가 | app.py (수정) | 3-5 |
| 3-7 | 테스트 동영상 준비 | C/S/O 각 등급별 시험 동영상 3~5건 (유튜브 + 로컬) | 테스트 동영상 | 3-6 |
| 3-8 | E2E 테스트 | 동영상 입력 → JSON 출력 통과 확인, youtube_av_classify.ipynb 결과와 비교 | 테스트 결과 | 3-7 |

**Phase 3 완료 기준**: YouTube URL + 로컬 동영상 모두 C/S/O JSON 반환.

**Phase 3 구현 상태**: ✅ **완료** (2026-12-08)

**구현 방식 변경 사항**:
- 설계 문서의 `video_loader.py`, `audio_extractor.py`, `scene_extractor.py`, `stt_transcriber.py` 4개 모듈을 **서브프로세스 워커 아키텍처**로 통합 구현
  - 이유: yt-dlp, cv2, mlx-whisper 등 무거운 의존성이 Python 3.12venv에만 설치 가능 (서버는 Python 3.9)
  - 구현: `src/worker/video_worker.py` (venv Python 3.12에서 실행) — 다운로드/장면추출/모자이크/ffmpeg/STT를 하나의 스크립트로 통합
  - 서버 측 래퍼: `src/extractor/video_extractor.py` — subprocess로 워커 실행 + JSON 결과 읽기

**최종 구현 파일**:
- `src/worker/video_worker.py` — venv Python 3.12 추출 엔진 (yt-dlp, cv2, ffmpeg, mlx-whisper)
- `src/extractor/video_extractor.py` — 서버-side 서브프로세스 래퍼
- `src/classifier/video_classifier.py` — VLM 장면 설명 + 3단계 LLM logits 판정
- `src/classifier/video_prompt.py` — VLM/LLM 프롬프트 빌더
- `tests/video_e2e_test.py` — E2E 테스트 (2개 테스트 영상)

**E2E 테스트 결과** (2026-12-08):
- 테스트 영상 2개 모두 통과 (`gXuolDIhuYM.mp4`, `jNQXAC9IVRw.mp4`)
- STT 포함 전체 파이프라인 동작 확인 (별도 `_audio.m4a` 파일 지원)
- VLM 장면 설명 12장 + 모자이크 + 3단계 판정 (화면만/소리만/통합) 정상 작동
- 로컬 파일 테스트 완료 (YouTube URL 미테스트)

---

### Phase 4 — 일괄 처리 & 결과 관리

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 4-1 | 배치 API 작성 | `POST /classify/batch` — 복수 파일 동시 처리 (병렬 또는 큐) | app.py (수정) | Phase 1~3 |
| 4-2 | 결과 저장 | 분류 결과를 SQLite/JSON 파일에 저장 (요청 ID, 시각, 입력 경로, 결과) | result_store.py | 4-1 |
| 4-3 | 로깅 | 요청·응답·오류 로그 파일 기록 (rotating) | logging 설정 | 4-1 |
| 4-4 | 진행 상태 API | `GET /classify/{request_id}/status` — 비동기 처리 시 진행률 조회 (선택) | app.py (수정) | 4-1 |
| 4-5 | 헬스체크·모델 목록 | `GET /health`, `GET /models` 엔드포인트 | app.py (수정) | 4-1 |

**Phase 4 완료 기준**: 배치 요청 + 결과 저장 + 로깅 동작.

---

### Phase 5 — 임베딩 검색 보강 (옵션)

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 5-1 | 임베딩 모델 로드 | `src/embedding/embedder.py` — `BAAI/bge-m3` sentence-transformers 로드 | embedder.py | 0-1 |
| 5-2 | 벡터 DB 구축 | ChromaDB 또는 FAISS로 기존 문서 색인 생성 | vector_db.py | 5-1 |
| 5-3 | 유사 문서 검색 | 입력 텍스트 → 벡터 → Top-K 검색 | search.py | 5-2 |
| 5-4 | 컨텍스트 주입 | 검색된 유사 문서의 등급·근거를 분류 프롬프트에 추가 | llm_classifier.py (수정) | 5-3 |
| 5-5 | 정확도 비교 | 임베딩 켜기/끄기에 따른 정확도 차이 측정 | 비교 보고서 | 5-4 |

**Phase 5 완료 기준**: `use_embedding=true`일 때 정확도가 향상되면 채택, 아니면 제거.

---

### Phase 6 — 파인튜닝 데이터 확장

| # | 태스크 | 세부 내용 | 산출물 | 의존 |
|---|--------|-----------|--------|------|
| 6-1 | 이미지 기반 C/S/O 데이터 생성 | VLM으로 이미지 설명 생성 → 텍스트 분류 → 합성 데이터 확장 | image_cso_data.jsonl | Phase 2 |
| 6-2 | 동영상 기반 C/S/O 데이터 생성 | AV 파이프라인 결과 텍스트 → 분류 → 합성 데이터 확장 | video_cso_data.jsonl | Phase 3 |
| 6-3 | LoRA 재학습 | 확장된 데이터로 `train_lora.py` 재실행 (image/video 프롬프트 포함) | 새 어댑터 | 6-1, 6-2 |
| 6-4 | 정확도 재평가 | 기존 eval.jsonl + 새 이미지/동영상 eval로 성능 비교 | 평가 보고서 | 6-3 |

**Phase 6 완료 기준**: 이미지·동영상을 포함한 파인튜닝 모델이 텍스트만 다루던 기존 모델보다 성능이 개선됨.

---

### Phase 7 — CAD 분류 ✅ 구현 완료 (2026-12-15) · 판정 기준 결정 대기

| # | 태스크 | 세부 내용 | 산출물 | 의존 | 상태 |
|---|--------|-----------|--------|------|------|
| 7-1 | CAD 워커 환경 | `.venv_cad` (3.12) 에 ezdxf · matplotlib · numpy · trimesh · pillow · cadquery-ocp, `brew install libredwg` | .venv_cad, dwg2dxf | 0-1 | ✅ |
| 7-2 | CAD 워커 | `src/cad/cad_worker.py` — 형식별 글 · 작성 정보 추출, DWG 변환, 2D/3D 그림, 요약 글 | cad_worker.py | 7-1 | ✅ |
| 7-3 | 서버 래퍼 | `src/cad/cad_extractor.py` — 설정 · 작업 폴더 · URL 내려받기 · 워커 실행 · 정리 | cad_extractor.py | 7-2 | ✅ |
| 7-4 | 판정기 | `src/cad/cad_classifier.py` — LLM/VLM 고르기 · 판정 · 가장 엄한 등급 · 근거 | cad_classifier.py | 7-3, Phase 1 · 2 | ✅ |
| 7-5 | 서버 연결 | `SourceType.CAD`, `_classify_dispatch` 의 CAD 분기(CAD 확장자 자동 인식), `_classify_cad` | app.py · schemas.py (수정) | 7-4 | ✅ |
| 7-6 | 설정 | `settings.yaml` 의 `CAD` 섹션 (12장) | settings.yaml (수정) | 7-3 | ✅ |
| 7-7 | 단위 시험 | `tests/test_cad.py` 12개 (작은 DXF · STL 직접 만들어 워커 실행, 가짜 LLM/VLM 으로 흐름 · 작업 폴더 정리 · 분기) | test_cad.py | 7-5 | ✅ 12/12, 기존 30/30 |
| 7-8 | 실제 파일 시험 | 공개 CAD 49개 (`/Volumes/데이터/dataset/캐드`) 를 서버에 보내 처리 | 분류결과_20261215.json | 7-5 | ✅ 49/49 처리 |
| 7-9 | 판정 기준 정리 | "내용으로 본다" 로 정함 → `cso_policy.yaml` 에 `CAD_RULES`, 군사 C 시험 CAD 10개 (`tests/make_cad_c_samples.py`) | cso_policy.yaml · c_군사 | 7-8 | ✅ (S 정답 세트는 아직) |
| 7-11 | S 정답 시험 | 회사 기밀 · 개인정보 CAD 10개 (`tests/make_cad_s_samples.py`, `s_회사기밀/`) | s_회사기밀 · 평가 보고서 2차 | 7-10 | ✅ combined 10/10 (auto 9/10), 세 세트 63/63 |
| 7-12 | 어려운 시험 | 표시만 · 내용만 · 기관 이름만 CAD 12개 (`tests/make_cad_hard_samples.py`, `h_어려운/`) | h_어려운 · 평가 보고서 3차 | 7-11 | ✅ combined 12/12 (auto 9/12), 네 세트 75/75 |
| 7-16 | 상용 조립품 · 기타 원본 | SLDASM(새 · 옛 구조) · IAM · CATProduct · ASM · Solid Edge · Rhino · Fusion 360 · Revit · MicroStation V8 미리보기 · 속성, 비트맵(DIB) 풀기, 빈 그림 거르기, 그림 · 글 없으면 안내 오류, `상용원본_기타_GitHub/` 12 | cad_worker.py · cad_extractor.py · cad_viewer.py | 7-15 | ✅ combined 11/12, 시험 71개 |
| 7-15 | 상용 도면 원본 | SLDDRW · IDW · CATDrawing 미리보기 · 속성, Inventor 는 요약 정보 스트림 썸네일만 씀, `상용원본_도면_GitHub/` 7 | cad_worker.py · cad_extractor.py · cad_viewer.py | 7-14 | ✅ combined 5/7, 시험 69개 |
| 7-14 | 상용 부품 원본 | SolidWorks · Inventor · CATIA V5 · NX · Creo 부품의 내장 미리보기 · 속성 읽기 (`process_native`), Creo 판 번호 확장자, `상용원본_NIST/` 69 · `상용원본_합성/` 6 | cad_worker.py · cad_extractor.py · cad_classifier.py · cad_viewer.py | 7-13 | ✅ 시험 69개 |
| 7-13 | FreeCAD · 상용 형식 | STEP `unclassified` 를 '비밀 아님'으로 풀어 씀 · `.FCStd` 직접 읽기 · 상용 CAD 원본 내보내기 안내 오류 · FreeCAD 예제 16개 (`freecad_예제/`) | cad_worker.py · cad_extractor.py · app.py · 평가 보고서 5차 | 7-12 | ✅ combined 84/84 (auto 56/84), FreeCAD 16/16, 시험 67개 |
| 7-10 | VLM 통합 판정 | `VLM_MODE=combined` (기본): 그림 + 글 + CAD_RULES 를 VLM 한 번에, 실패하면 LLM. `classify_image_with_rules` 에 선택 인자 · `MODELS.VLM_MODEL` 지정 · 시험 16개 | cad_classifier.py · vlm_classifier.py · 평가 보고서 | 7-9 | ✅ 53/53 (auto 29/53) |

**Phase 7 완료 기준**: CAD 5개 형식이 오류 없이 C/S/O JSON 으로 반환됨 — **충족**. 판정 품질은 7-9 에서 다룸.

**실제 파일 시험 결과** (2026-12-15, 시험 서버 9101, 8082 = 4B LoRA, 8085 = Qwen4, `VLM_MODE=auto`):

| 폴더 | 개수 | 판정 경로 | 결과 |
|------|------|-----------|------|
| 2d_dwg | 10 | LLM 6 · VLM 4 | secure 6 · open 4 |
| 2d_dxf | 10 | LLM 8 · VLM 2 | secure 6 · open 4 |
| 2d_pdf_도면 (document) | 6 | LLM 6 | open 6 |
| 3d_step | 13 | LLM 13 | secure 2 · open 11 |
| 3d_iges | 2 | LLM 2 | secure 2 |
| 3d_stl | 8 | VLM 7 · LLM 1 | secure 8 |
| **합계** | **49** | | **open 25 · secure 24 · critical 0** (전부 공개 파일) |

- 처리 시간 : 49개 321초. LLM 판정 0.4~1.8초, VLM 판정 10~30초. 워커만은 파일당 0.2~1.3초.
- secure 24개의 원인은 6-5 의 '알려진 한계' 참고.

**VLM 통합 판정 비교** (2026-12-15, 서버 없이 `classify_cad` 직접, 공개 CAD 43 = O + 군사 CAD 10 = C):

| 방식 | 맞음 | 공개 43 | 군사 10 | 53개 시간 |
|------|------|---------|---------|-----------|
| auto (예전) | 29/53 | open 19 · secure 24 | critical 10 | 247초 |
| **combined (새 기본)** | **53/53** | **open 43** | **critical 10** | **176초 (VLM 건당 3.3초)** |
| combined + IMAGE_RULES | 18/53 | open 8 · secure 35 | critical 10 | — |

- 2차: S 정답 CAD 10개(`s_회사기밀`) 추가 → combined 10/10, auto 9/10. 세 세트 63개 합계 **combined 63/63 · auto 38/63**.
- 3차: 표시와 내용이 엇갈리는 어려운 CAD 12개(`h_어려운`) → combined 12/12, auto 9/12 (auto 는 표시 없는 기밀 3개를 O 로). 네 세트 75개 **combined 75/75 · auto 47/75**.
- 개선은 주로 `CAD_RULES` 에서 왔다. 규칙을 시험 세트를 본 뒤에 썼고, 규칙 · 시험지 · 정답을 모두 같은 사람(Claude)이 만들어서, 실제 사내 CAD 로 재기 전까지 잠정 기본값이다 → `doc/CAD_VLM통합판정_평가보고서_20261215.md`.
- 사용법 · 문제 해결 : `doc/CAD분류_사용설명서_20261215.md`

---

### Phase 의존 관계 요약

```
Phase 0 (환경 셋업)
  │
  ▼
Phase 1 (텍스트 문서 분류 — MVP)
  │
  ├──► Phase 2 (이미지 분류)
  │      │
  │      ▼
  ├──► Phase 3 (동영상 분류) ──► Phase 4 (일괄 처리·로깅)
  │                                  │
  │                                  ▼
  └────────────────────────► Phase 5 (임베딩 보강, 옵션)
                                   │
                                   ▼
                             Phase 6 (파인튜닝 확장)

Phase 1 (LLM) + Phase 2 (VLM) ──► Phase 7 (CAD 분류, 2026-12-15)
```

---

## 14. 참조 문서·코드

| 항목 | 경로 |
|------|------|
| 분류 기준 (C/S/O 정책) | `/project/Decide/finetune/cso/cso_policy.yaml` |
| logits 분류 원리 설명 | `/project/Decide/doc/how-it-works.md` |
| 공통 모듈 (서버 요청·확률 계산) | `/project/Decide/decide_common.py` |
| 다중 선택 분류 스크립트 | `/project/Decide/decide_multi.py` |
| LoRA 파인튜닝 스크립트 | `/project/Decide/finetune/train_lora.py` |
| C/S/O 데이터 생성 | `/project/Decide/finetune/cso/build_cso_data.py` |
| 유튜브 AV 분류 노트북 | `/project/Decide/samples/youtube_av_classify.ipynb` |
| AV 분류 흐름도 | `/project/Decide/samples/youtube_av_classify_흐름도.md` |
| 합성 데이터 생성 사양 | `/project/Decide/finetune/cso/gen_spec.md` |
| 정보공개법 규정 원문 | `/project/Decide/공개대상정보규정.rtf` (공개 대상 정보 규정.rtf) |
| 문서 파서·OCR (Struct-DocParse-OCR-rust) | `/project/Struct-DocParse-OCR-rust/release/v0.4.0/` |
| CAD 분류 사용설명서 | `cli_decide/doc/CAD분류_사용설명서_20261215.md` |
| CAD 시험 파일 (공개 49개) · 출처 | `/Volumes/데이터/dataset/캐드/` · `출처.md` · `분류결과_20261215.json` |
| ezdxf · trimesh · OCP · LibreDWG | https://ezdxf.readthedocs.io/ · https://trimesh.org/ · https://github.com/CadQuery/OCP · https://www.gnu.org/software/libredwg/ |

---

## 15. 용어 정리

| 용어 | 설명 |
|------|------|
| **logits** | 모델이 각 토큰에 매긴 원래 점수. softmax로 확률 변환됨 |
| **logprob** | 확률의 로그값. `확률 = e^logprob`. 서버가 반환하는 값 |
| **logit_bias** | 특정 토큰의 logit에 더하는 오프셋. 라벨이 top-20 밖으로 밀리는 것 방지 |
| **LoRA** | 저랭크 어댑터. 모델 가중치를 통째로 학습하지 않고 소수 파라미터만 학습 |
| **VLM** | Vision-Language Model. 이미지를 보고 텍스트를 생성하는 모델 |
| **STT** | Speech-to-Text. 음성을 텍스트로 전사하는 모델 (Whisper 등) |
| **임베딩** | 텍스트를 수치 벡터로 변환. 유사한 텍스트끼리 벡터 공간에서 가까움 |
| **장면 모자이크** | 동영상에서 추출한 장면들을 한 장으로 이어 붙인 이미지 |
| **DXF / DWG** | AutoCAD 2D 도면 형식. DXF 는 글(텍스트) 형식, DWG 는 바이너리 형식 |
| **STEP / IGES** | CAD 프로그램 사이에 3D 형상을 주고받는 표준 형식 (ISO 10303 / IGES 5.3). 정확한 곡면(B-rep) 을 담음 |
| **STL** | 3D 형상을 삼각형으로만 담은 형식 (3D 프린팅용). 이름 말고는 글이 거의 없음 |
| **표제란 · 블록 속성** | 도면 구석의 도면 번호 · 작성자 · 회사 칸. DXF 에서는 보통 블록 속성(ATTRIB) 값으로 들어 있음 |
| **메시화** | 곡면 형상을 작은 삼각형으로 나누는 일 (그림을 그리려고 STEP · IGES 에 적용) |
| **미리보기 그림** | CAD 워커가 만든 PNG. 2D 는 도면 그대로, 3D 는 입체·정면·윗면·오른쪽 4방향 |
| **C/S/O** | Critical / Secure / Open. 공공기관 정보공개법 기반 3등급 보안 분류 |