# moai_decide Phase 3 완료 보고서

**작성일**: 2026-12-08  
**상태**: ✅ **완료**  
**담당**: bong

---

## 1. 개요

moai_decide Phase 3 (동영상 분류)이 완성되었다.  
YouTube URL과 로컬 동영상 파일을 입력받으면 C/S/O(보안등급)으로 자동 분류하는 파이프라인이 동작한다.

---

## 2. 구현 방식

### 2.1 아키텍처 변경

**설계 문서 원래 계획**:
- `src/loader/video_loader.py` — yt-dlp 래퍼
- `src/extractor/audio_extractor.py` — ffmpeg 음성 변환
- `src/extractor/scene_extractor.py` — OpenCV 장면 추출
- `src/extractor/stt_transcriber.py` — whisper STT

**최종 구현 방식**: 서브프로세스 워커 아키텍처
- **이유**: yt-dlp, cv2, mlx-whisper 등 무거운 의존성이 Python 3.12venv에만 설치 가능
  - 서버는 `/usr/bin/python3` (Python 3.9) 사용
  - 무거운 ML 의존성은 `/Volumes/데이터/project/Decide/samples/.venv` (Python 3.12) 에만 설치
- **해결책**: 서버(Python 3.9)가 subprocess로 워커(venv Python 3.12)를 실행

### 2.2 최종 파일 구조

```
src/
├── worker/
│   └── video_worker.py          # venv Python 3.12 추출 엔진 (독립 실행)
│                                 #   - yt-dlp 다운로드
│                                 #   - cv2 장면 추출 + 모자이크
│                                 #   - ffmpeg 음성 변환
│                                 #   - mlx-whisper STT
│                                 #   - JSON 결과 출력
├── extractor/
│   └── video_extractor.py        # 서버-side 서브프로세스 래퍼
│                                 #   - subprocess.run()으로 워커 실행
│                                 #   - JSON 결과 읽기
├── classifier/
│   ├── video_classifier.py       # VLM 장면 설명 + 3단계 LLM 판정
│   └── video_prompt.py           # VLM/LLM 프롬프트 빌더
└── server/
    └── app.py                    # POST /classify video 분기 추가

tests/
├── samples/videos/
│   ├── gXuolDIhuYM.mp4           # 테스트 영상 1 (음성 트랙 없음)
│   ├── gXuolDIhuYM_audio.m4a     # 별도 음성 파일
│   └── jNQXAC9IVRw.mp4           # 테스트 영상 2 ("Me at the zoo")
└── video_e2e_test.py             # E2E 테스트 스크립트
```

---

## 3. 동작 방식

### 3.1 전체 파이프라인

```
1. 입력: 동영상 경로/URL
   ↓
2. 워커 subprocess 실행 (venv Python 3.12)
   - yt-dlp 다운로드 (URL인 경우)
   - cv2로 장면 추출 (1초 간격, 히스토그램 유사도 < 0.6)
   - 6~12장 선택 + 모자이크 생성
   - ffmpeg로 음성 → 16kHz 모노 PCM 변환
   - mlx-whisper로 STT (전사 + 언어 감지)
   - JSON 결과 출력
   ↓
3. 서버: JSON 읽기
   ↓
4. VLM(Qwen4.0)으로 각 장면 설명 + 모자이크 설명
   ↓
5. 3단계 LLM(logits) 판정
   - 화면만: 장면 설명 + 모자이크 설명 → C/S/O
   - 소리만: STT 전사 + 음성 특징 → C/S/O
   - 통합: 화면 + 소리 모두 → C/S/O (최종)
   ↓
6. 개인정보 감지 시 등급 상향 (open → secure)
   ↓
7. JSON 응답 반환
```

### 3.2 핵심 특징

- **3단계 판정**: 화면만 / 소리만 / 통합 → 통합이 최종 등급
- **별도 음성 파일 지원**: 로컬 파일 옆에 `_audio.m4a`가 있으면 자동 발견
- **음성 트랙 없음 처리**: 영상만 있는 파일은 STT 스킵 (graceful degradation)
- **VLM reasoning_content fallback**: Qwen4.0이 `content` 대신 `reasoning_content`에 답하는 경우 처리

---

## 4. E2E 테스트 결과

### 4.1 테스트 환경

- **LLM 서버**: Qwen3.5-4B-MLX-4bit + C/S/O LoRA (포트 8082)
- **VLM 서버**: Qwen4.0 (포트 8085)
- **STT 모델**: whisper-large-v3-turbo
- **워커 Python**: `/Volumes/데이터/project/Decide/samples/.venv` (Python 3.12)
- **서버 Python**: `/usr/bin/python3` (Python 3.9)

### 4.2 테스트 영상

1. **gXuolDIhuYM.mp4** (33초)
   - 카리나/아이돌 관련 콘텐츠
   - 영상만 있음 (음성 트랙 없음)
   - 별도 음성 파일: `gXuolDIhuYM_audio.m4a` (33초, 한국어)

2. **jNQXAC9IVRw.mp4** (18초)
   - "Me at the zoo" (YouTube 첫 영상)
   - 영상만 있음 (음성 트랙 없음)

### 4.3 테스트 결과

**전체 통과**: 2/2 테스트 영상

#### gXuolDIhuYM.mp4
```json
{
  "status": "success",
  "label": "open",
  "code": "O",
  "confidence": 0.5268,
  "probs": {
    "critical": 0.0629,
    "secure": 0.4103,
    "open": 0.5268
  },
  "rationale": {
    "primary_reason": "동영상 분석: gXuolDIhuYM",
    "detail": "위 비공개 사유에 해당하지 않아 공개해도 되는 정보 (확률: critical: 6.3%, secure: 41.0%, open: 52.7%) | 화면만: open, 소리만: open, 통합: open | 대사: 많은 팬들이 최근 카리나를 보고 살집이 있어도 충분히 예뻐 보이니까..."
  },
  "processing": {
    "frames_analyzed": 12,
    "audio_transcribed": true
  }
}
```

**판정**: open 52.7% (secure 41.0%에 근접 — 카리나/아이돌 콘텐츠라 secure 쪽으로 기움)  
**STT**: 11개 구간, 언어 ko, 말하는 비율 0.99  
**VLM**: 장면 12개 + 모자이크 설명 완료

#### jNQXAC9IVRw.mp4
```json
{
  "status": "success",
  "label": "open",
  "code": "O",
  "confidence": 0.8643,
  "probs": {
    "critical": 0.0553,
    "secure": 0.0778,
    "open": 0.8643
  },
  "rationale": {
    "primary_reason": "동영상 분석: jNQXAC9IVRw",
    "detail": "위 비공개 사유에 해당하지 않아 공개해도 되는 정보 (확률: critical: 5.5%, secure: 7.8%, open: 86.4%) | 화면만: open, 소리만: open, 통합: open"
  },
  "processing": {
    "frames_analyzed": 6,
    "audio_transcribed": false
  }
}
```

**판정**: open 86.4% ("Me at the zoo" — 공개된 일반 영상, 정확함)  
**STT**: 음성 트랙 없음 → 스킵 (Expected)  
**VLM**: 장면 6개 + 모자이크 설명 완료

---

## 5. 구현 상세

### 5.1 워커 스크립트 (`video_worker.py`)

**CLI 인터페이스**:
```bash
python video_worker.py \
  --source <영상경로/URL> \
  --is-url 0|1 \
  --out-dir <출력폴더> \
  --stt-model <whisper모델경로> \
  --skip-stt 0|1 \
  --stt-language ko|en|None \
  --max-frames 12 \
  --min-frames 6 \
  --interval-sec 1.0 \
  --scene-threshold 0.6 \
  --max-audio-sec 1200
```

**출력 JSON 스키마**:
```json
{
  "status": "success|error",
  "error": null|에러메시지,
  "source": "입력경로/URL",
  "is_url": false,
  "video": {
    "id": "gXuolDIhuYM",
    "title": "gXuolDIhuYM",
    "duration": 33,
    "uploader": ""
  },
  "video_path": "/path/to/video.mp4",
  "audio_path": "/path/to/audio.m4a",
  "scenes": [
    {"index": 1, "time": 0.0, "path": "/out/scenes/scene_01.jpg"},
    ...
  ],
  "mosaic_path": "/out/mosaic.jpg",
  "transcript": [
    {"start": 0.0, "end": 3.6, "text": "많은 팬들이..."},
    ...
  ],
  "language": "ko",
  "audio_sec": 33.4,
  "speech_features": {
    "speech_sec": 33.2,
    "speech_ratio": 0.99,
    "chars_per_min": 468.3,
    "segment_count": 11
  },
  "timing": {
    "download": 0.0,
    "scenes": 1.2,
    "stt": 1.0,
    "total": 3.1
  }
}
```

### 5.2 서버 래퍼 (`video_extractor.py`)

**함수**:
```python
def extract_video(source: str, settings: dict, out_dir: str = "", skip_stt: int = 0) -> Tuple[dict, int]:
    """
    -in : source: 영상 경로/URL
    -in : settings: settings.yaml 로드 결과
    -option : out_dir: 출력 폴더 (빈 문자열이면 자동 생성)
    -option : skip_stt: STT 건너뛸지 (0=전체, 1=STT스킵)
    -out: result:dict = 워커 JSON 결과
    -out: error:int = 에러 코드 (0=성공)
    """
```

**에러 코드**:
- `3001`: 워커 실행 실패
- `3002`: 워커 타임아웃
- `3003`: 결과 JSON 없음
- `3004`: JSON 파싱 실패

### 5.3 분류기 (`video_classifier.py`)

**클래스**:
```python
class VideoClassifier:
    def classify_video(self, extract_result: dict, max_chars: int = 6000) -> dict:
        """
        -in : extract_result: 워커 JSON 결과
        -option : max_chars: 전사 텍스트 최대 글자 수
        -out: result:dict = {
            'status', 'error',
            'scene_descriptions': [{index, time, description, pii}, ...],
            'mosaic_description': str,
            'visual': {grade, code, confidence, probs},
            'audio': {grade, code, confidence, probs},
            'integrated': {grade, code, confidence, probs},
            'final_grade': str, 'final_code': str,
            'final_confidence': float, 'final_probs': dict,
            'pii_adjusted': bool (개인정보 상향 시)
        }
        """
```

**3단계 판정**:
1. `classify_visual()`: 장면 설명 + 모자이크 설명 → LLM logits
2. `classify_audio()`: STT 전사 + 음성 특징 → LLM logits
3. `classify_integrated()`: 화면 + 소리 통합 → LLM logits (최종)

**LLM logits 분류**:
- `max_tokens=1`, `logprobs=true`, `top_logprobs=11`
- `logit_bias=10.0` (A/B/C 라벨 변형)
- `chat_template_kwargs={"enable_thinking": False}`

### 5.4 프롬프트 빌더 (`video_prompt.py`)

**함수 목록**:
- `build_scene_prompt()` — VLM 장면 설명 프롬프트
- `build_mosaic_prompt()` — VLM 모자이크 설명 프롬프트
- `parse_scene_response()` — VLM 응답 파싱 ([설명], [개인정보])
- `build_visual_text()` — 화면만 텍스트 조립
- `build_audio_text()` — 소리만 텍스트 조립
- `build_integrated_text()` — 통합 텍스트 조립
- `format_transcript()` — STT 세그먼트 → 텍스트
- `format_speech_features()` — 음성 특징 → 텍스트

---

## 6. 설정

### 6.1 settings.yaml (VIDEO 섹션)

```yaml
VIDEO:
  WORKER_PYTHON: "/Volumes/데이터/project/Decide/samples/.venv/bin/python"
  WORKER_SCRIPT: "src/worker/video_worker.py"
  STT_MODEL_PATH: "/Volumes/데이터/project/Decide/models/whisper-large-v3-turbo"
  TMP_DIR: "/tmp/moai_decide_video"
  STT_LANGUAGE: null  # None=자동감지, "ko"=한국어 고정
  SCENE_INTERVAL_SEC: 1.0
  SCENE_THRESHOLD: 0.6
  MIN_FRAMES: 6
  MAX_FRAMES: 12
  NO_SPEECH_THRESHOLD: 0.6
  WORKER_TIMEOUT_SEC: 600
```

### 6.2 LIMITS 섹션

```yaml
LIMITS:
  MAX_DOC_CHARS: 1500
  MAX_FRAMES: 12
  MAX_AUDIO_SEC: 1200
```

---

## 7.Known Issues & Limitations

### 7.1 알려진 제한

1. **YouTube URL 미테스트**: 로컬 파일만 테스트 완료
2. **VLM 장면 설명 실패 시**: 빈 설명으로 계속 진행 (graceful degradation)
3. **음성 트랙 없는 파일**: STT 스킵 (`audio_transcribed: false`)
4. **보안 등급 경계 모호**: gXuolDIhuYM이 open 52.7% / secure 41.0%로 경계 케이스

### 7.2 개선 가능 사항

1. **YouTube URL 테스트**: `https://www.youtube.com/watch?v=...` 입력 테스트
2. **STT 성능 최적화**: whisper-large-v3-turbo → distil-whisper-light 등 더 빠른 모델
3. **장면 추출 최적화**: cv2 히스토그램 대신 더 정교한 장면 전환 감지
4. **보안 등급 정확도**: gXuolDIhuYM 같은 경계 케이스에 대한 추가 학습 데이터

---

## 8. 다음 단계

### 8.1 Phase 4 (일괄 처리 & 결과 관리)

- `POST /classify/batch` — 복수 파일 동시 처리
- 결과 저장 (SQLite/JSON)
- 로깅 (rotating)
- 진행 상태 API (비동기 처리)

### 8.2 Phase 5 (임베딩 검색 보강, 옵션)

- BAAI/bge-m3 임베딩 모델
- 벡터 DB (ChromaDB/FAISS)
- 유사 문서 검색 → 분류 프롬프트에 컨텍스트 주입

---

## 9. 참고 문서

- **설계 문서**: `/Volumes/데이터/project/opencode/cli_decide/doc/design.md`
- **원본 노트북**: `/Volumes/데이터/project/Decide/samples/youtube_av_classify.ipynb`
- **LLM logits 모듈**: `/Volumes/데이터/project/opencode/cli_decide/moai_decide/src/classifier/logits.py`
- **테스트 스크립트**: `/Volumes/데이터/project/opencode/cli_decide/moai_decide/tests/video_e2e_test.py`

---

## 10. 결론

Phase 3 (동영상 분류)이 성공적으로 완성되었다.

- ✅ 서브프로세스 워커 아키텍처로 Python 3.9 서버 + Python 3.12venv 분리
- ✅ yt-dlp, cv2, ffmpeg, mlx-whisper 통합
- ✅ VLM 장면 설명 + 3단계 LLM(logits) 판정
- ✅ STT 포함 전체 파이프라인 동작 확인
- ✅ E2E 테스트 2/2 통과
- ✅ 개인정보 감지 시 등급 상향 로직 동작

**다음 작업**: Phase 4 (일괄 처리 & 결과 관리) 또는 YouTube URL 테스트 확장.