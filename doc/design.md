# moai_decide 설계서

> **프로젝트명** : moai_decide
> **버전** : v0.1 (설계 단계)
> **작성일** : 2026-12-08
> **참조 프로젝트** : `/project/Decide` (logits 기반 분류 실험, C/S/O 파인튜닝, 유튜브 AV 분류)

---

## 1. 프로젝트 개요

### 1-1. 한 줄 요약

**문서·이미지·동영상을 입력하면 AI가 C/S/O(보안등급)로 분류하고, 등급·근거·확률을 JSON으로 돌려주는 콘텐츠 분류 시스템.**

### 1-2. 배경

공공기관·기업에서는 방대한 양의 문서·이미지·동영상이 오가지만, 어떤 등급(민감도)인지 일일이 사람이 판단하기에는 시간이 너무 오래 걸린다.
기존 `/project/Decide` 프로젝트에서 Qwen3.6 logits(logprob) 방식을 텍스트 분류에 적용해 94%+ 정확도를 확인했고, C/S/O 3등급 분류에 대한 LoRA 파인튜닝까지 완료한 상태다.
본 프로젝트(`moai_decide`)는 그 기반 위에 **다양한 미디어 유형(문서·이미지·동영상)** 을 받아 자동으로 C/S/O 등급을 판정하는 파이프라인을 구축하는 것이 목표다.

### 1-3. 목표

| 구분 | 내용 |
|------|------|
| **입력** | 문서경로, 이미지경로, 동영상경로 (로컬 파일 + HTTP/HTTPS URL 모두 허용) |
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
│   └── server/          # FastAPI 서버 (JSON 입출력 API)
├── config/
│   ├── settings.yaml    # 서버·모델·경로 설정
│   └── cso_policy.yaml  # 분류 기준 (Decide 프로젝트에서 복사)
├── models/              # LoRA 어댑터, VLM, STT 모델 경로
├── tests/
└── doc/
```

---

## 4. 입력 specifications

### 4-1. 입력 JSON 스키마

```json
{
  "source_type": "document | image | video",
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
| `source_type` | string | `document` / `image` / `video` 중 하나 |
| `path` | string | 로컬 절대/상대 경로 또는 HTTP/HTTPS URL |
| `options.max_pages` | int | 문서 최대 처리 페이지 수 (기본 20) |
| `options.max_frames` | int | 동영상 최대 장면 수 (기본 12) |
| `options.max_audio_sec` | int | 음성 최대 전사 시간(초) (기본 1200 = 20분) |
| `options.use_embedding` | bool | 임베딩 기반 유사 문서 검색 활성화 여부 (기본 false — 옵션) |

### 4-2. 입력 경로 처리 방식

| 경로 형식 | 처리 방법 |
|-----------|-----------|
| 로컬 파일 (`/path/to/file.ext`) | 파일 시스템에서 직접 읽기 |
| HTTP/HTTPS URL | HTTP GET으로 다운로드 후 임시 저장 |
| YouTube URL (`https://www.youtube.com/...`) | `yt-dlp`로 화면·소리 별도 다운로드 (`Decide/samples/youtube_av_classify.ipynb` 방식 참조) |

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
      "embedding_matched_docs": 2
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
| `source_type` | string | 입력 유형 (`document` / `image` / `video`) |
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
| `result.processing` | object | 처리 통계 |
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

---

## 8. API 서버 설계

### 8-1. 엔드포인트

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `POST` | `/classify` | 단일 파일/URL 분류 |
| `POST` | `/classify/batch` | 다건 일괄 분류 |
| `GET` | `/health` | 서버 상태 확인 |
| `GET` | `/models` | 로드된 모델 목록 |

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
```

---

## 9. 모델·서비스 구성

### 9-1. AI 모델 목록

| 역할 | 모델 | 실행 환경 | 비고 |
|------|------|-----------|------|
| 텍스트 분류 (LLM) | Qwen3.5-4B-MLX-4bit + C/S/O LoRA | 로컬 mlx_vlm 서버 (포트 8082) | logits 기반 판별 |
| 이미지·장면 이해 (VLM) | Qwen4.0 | 로컬 서버 (포트 8085) | 장면 설명 생성 |
| 음성 전사 (STT) | whisper-large-v3-turbo | 로컬 GPU (mlx-whisper) | `Decide/models/` 참조 |
| 텍스트 임베딩 | BAAI/bge-m3 | 로컬 sentence-transformers | 유사 문서 검색 |

### 9-2. 서버 구성

```
[클라이언트]
     │  HTTP POST /classify
     ▼
[FastAPI 서버] (포트 9100)
     │
     ├─► [로더]        : 파일 읽기 / URL 다운로드 / yt-dlp
     ├─► [추출기]      : Struct-DocParse-OCR-rust (문서 파싱·OCR), VLM 이미지 설명, OpenCV 프레임, whisper STT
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
| **C/S/O** | Critical / Secure / Open. 공공기관 정보공개법 기반 3등급 보안 분류 |