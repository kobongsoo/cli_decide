# Implementation Plan: MD-017 음성 파일 단독 등급 판정

- **기준 커밋**: cli_decide `94ef8f1` · **작성일**: 2026-12-17 · **스펙**: `spec.md` (Clarified — 결정 4건 · 지원 형식 확정)

## Summary
음성 파일을 `source_type=audio` 로 받아 **워커에서 받아쓰고(STT) → 전사를 구간으로 묶어 문서와 같은 LLM 8082 로 모두 판정 → 최고 등급 · noisy-OR 확률로 합친다.**
- 받아쓰기 함수(`load_audio` · `transcribe_audio` · `compute_speech_features`)는 동영상 워커에 이미 있다. 새 **음성 워커**가 이 함수들을 가져다 쓰고 장면 추출은 하지 않는다. 동영상 경로는 건드리지 않는다(SC-007).
- 판정은 문서 경로의 `LlmClassifier.classify_with_rationale()` 를 구간마다 부른다. 구간 합치기는 MD-011 의 `combine_noisy_or` · `combined_to_probs` 를 다시 쓴다.
- **US1(MVP)**: 입력 종류 · 형식 판별 · 음성 워커 · 구간 판정 · 근거 시각
- **US2**: 120분 상한 · partial · 비동기 안내
- **US3**: 압축 · 메일 안의 음성 항목
- **US4**: 말소리 없음 검토 · 환각 거르기
- 공수: US1 3MD, US2 1MD, US3 1MD, US4 1MD, 평가셋 · 측정 1.5MD → **약 7.5MD**

## Technical Context
- **언어 · 버전**: 서버 Python 3.12(`moai_decide/.venv`), 음성 워커는 동영상 워커와 같은 `VIDEO.WORKER_PYTHON`(`Decide/samples/.venv`, Python 3.12 — mlx-whisper · imageio-ffmpeg 있음)
- **의존성**: 새 패키지 없음. STT `whisper-large-v3-turbo`(mlx-whisper), 디코더는 imageio-ffmpeg 9.0 내장 ffmpeg
- **저장소**: SQLite `data/moai_decide_results.db` — 새 컬럼 없음(음성 정보는 응답 JSON `processing.audio` 에, 결과 JSON 저장 그대로)
- **테스트**: pytest `tests/test_audio.py`(새, 워커 · LLM 은 가짜), `tests/audio_e2e_test.py`(새, 실서버), 기존 `video_e2e_test.py` · `test_container.py` · `test_triage.py` 회귀
- **대상 환경**: macOS(mlx) 개발. **리눅스 설치형은 mlx-whisper 가 없다** → 리눅스 STT 백엔드는 이 기능 범위 밖. 단 디코딩(ffmpeg) 형식 확인은 리눅스 imageio-ffmpeg 로 한다(SC-008).
- **성능 목표**: 녹음 1분당 처리 시간 측정 · 기록(SC-005). LLM 은 구간마다 1회(약 0.25초) — 2시간 회의(전사 약 4~6만 자) ≈ 30~40회 ≈ 10초. 시간 대부분은 STT
- **제약**: 전사 원문은 DB · 로그에 남기지 않음(근거 발췌는 `INCLUDE_EXCERPT` 따름), 작업 폴더는 처리 뒤 지움

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml 설정 주도 | ✅ 새 `AUDIO` 절(확장자 · 상한 · 구간 크기 · 문턱 · 워커 시간). 코드에 상수 하드코딩 없음 |
| security.py 검사 | ✅ 경로 검사(`validate_source_path`) · URL 내부망 차단 · `MAX_DOWNLOAD_MB` 그대로. 워커에는 경로를 인자 목록으로만 넘김(셸 안 씀) |
| logits 확률 유지 | ✅ 구간 판정은 문서와 같은 `run_cso_logits`. 음성 특징 문구는 LLM 글에 넣지 않음(문서 판정과 같은 입력 → SC-002) |
| 정책 지문(MD-006) | ✅ 판정에 영향 주는 `AUDIO` 값(구간 크기 · 겹침 · 말소리 문턱 · 합치기 문턱)을 구성 요소 `audio_settings` 로 등록(트리아지 지문과 같은 방식) |
| [bong][날짜] 주석 관례 | ✅ 모든 수정 지점에 `# [bong][2026-12-xx] MD-017 …` |
| 한글 상세 주석 · 풀어 쓰기 | ✅ bong-coding-style |

## Project Structure
```
moai_decide/
├── config/settings.yaml                    # 수정: AUDIO 절 추가
├── src/
│   ├── worker/
│   │   └── audio_worker.py                 # 새: --probe(스트림 · 길이) / 받아쓰기 모드, video_worker 의 함수 재사용
│   ├── extractor/
│   │   └── audio_extractor.py              # 새: 워커 설정 · 실행 · 결과 JSON 읽기 (video_extractor 와 같은 꼴)
│   ├── loader/
│   │   ├── audio_detect.py                 # 새: 확장자 · 맨 앞 표지로 음성 형식 판별
│   │   └── container_loader.py             # 수정: source_type_for() 에 "audio"
│   ├── classifier/
│   │   └── audio_classifier.py             # 새: 전사 → 구간 묶기 → 구간별 LLM 판정 → 합치기
│   └── server/
│       ├── schemas.py                      # 수정: SourceType.AUDIO, ProcessingInfo.audio, ClassifyOptions.max_audio_sec 기본 None
│       ├── app.py                          # 수정: 분기 · _classify_audio · 소리만 든 영상 경로 바꾸기 · 비동기 안내 · 지문 등록
│       ├── triage.py                       # 수정: 사유 no_speech · audio_truncated
│       └── container_merge.py              # (수정 없음, 함수 재사용)
└── tests/
    ├── make_audio_samples.py               # 새: 형식별 시험 파일 + TTS 대사 녹음
    ├── test_audio.py                       # 새
    └── audio_e2e_test.py                   # 새
```

## Phase 0: Research
| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 1. **음성 워커를 따로 둔다**(`audio_worker.py`), 받아쓰기 함수는 `video_worker` 에서 import | 동영상 워커는 장면 추출이 앞에 있어 소리만 든 파일에서 1001 로 끝난다. 동영상 경로를 고치면 SC-007 회귀 위험 | 동영상 워커에 `--audio-only` 깃발 → 한 파일이 두 일을 해 읽기 어려움 |
| 2. **구간 판정 + 최고 등급 + noisy-OR** | 1,500자 상한 때문에 앞부분만 보면 끝부분 민감 발언을 놓침(US2). MD-011 과 같은 합치기 규칙이라 트리아지 해석이 같다 | 요약 후 판정 → 요약이 민감 문장을 빠뜨릴 수 있음, LLM 생성 호출이 더 느림 |
| 3. 구간은 **전사 구간(segment) 경계로 자르고 앞 구간 1개를 겹친다** | 문장 중간에서 잘리면 "대외비인데 … 주민번호" 같은 맥락이 끊김 | 글자 수로 기계적 자르기 |
| 4. **음성 특징 문구는 LLM 글에 넣지 않는다** | 같은 대사를 글 파일로 판정한 결과와 같아야 한다(SC-002). 특징은 `processing.audio` 에만 | 동영상처럼 "음성 특징: …" 머리를 붙임 → LoRA 가 본 적 없는 입력 |
| 5. **형식 판별 = 확장자 + 맨 앞 표지 + (모호하면) 스트림 정보** | 시험 결과(spec '지원 형식'): mp4 · asf 계열은 같은 표지로 영상도 담음 → 스트림 확인 필요. `.gsm` 은 표지가 없어 확장자로만 | ffprobe → imageio-ffmpeg 에 없음, `ffmpeg -i` 의 `Stream … Video` 줄로 대신 |
| 6. 음성 상한은 **`AUDIO.MAX_AUDIO_SEC` 7200** 으로 따로 둔다. `ClassifyOptions.max_audio_sec` 기본값을 None 으로 바꿔 종류별 기본을 쓰게 함 | 결정 1(120분). 지금 기본 1200 이 요청마다 들어가 음성에도 20분이 걸림 | LIMITS 값을 7200 으로 → 동영상 처리 시간도 늘어남 |
| 7. 말소리 없음 · 잘림은 **트리아지 사유**로 보낸다(등급은 O · 판정 그대로) | 결정 2. 등급 조회에서 검토 대기 → AI 전송 차단이 이미 있음 | NO_CONTENT 오류 → 등록부에서 미분류로 남음 |
| 8. 환각 거르기 = **같은 문구 3번 이상 연속이면 1번만 남김** + Whisper `no_speech_prob` 거르기(지금 값 0.6) | 음악 · 잡음 구간의 대표 환각 유형. 단순하고 설명 가능 | 별도 VAD 모델 → 새 패키지 |
| 9. 리눅스 STT 는 범위 밖 | mlx-whisper 는 애플 실리콘 전용. 리눅스에서는 동영상의 STT 도 같은 상황 | faster-whisper 추가 → 별도 과제 |

## Phase 1: Design

### settings.yaml
```yaml
# [bong][2026-12-xx] MD-017 음성 파일 단독 판정 (src/worker/audio_worker.py · src/classifier/audio_classifier.py)
AUDIO:
  ENABLED: true
  EXTENSIONS: [".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".amr", ".gsm"]   # spec '지원 형식' 1)
  WORKER_SCRIPT: "src/worker/audio_worker.py"   # 파이썬 · STT 모델 경로는 VIDEO 절 값을 같이 씀
  WORKER_TIMEOUT_SEC: 3600       # 120분 녹음 STT 를 담을 만큼
  PROBE_TIMEOUT_SEC: 20          # 스트림 확인(ffmpeg -i) 최대 시간
  MAX_AUDIO_SEC: 7200            # 음성 단독 STT 상한 (결정 1) — 넘으면 partial + audio_truncated
  SYNC_MAX_SEC: 600              # 동기 /classify 로 바로 받을 최대 길이(초). 넘고 ASYNC.ENABLED 면 202 + /classify/async 안내
  CHUNK_CHARS: 0                 # 구간 한 개 최대 글자 (0 = LIMITS.MAX_DOC_CHARS 1500)
  CHUNK_OVERLAP_SEGMENTS: 1      # 앞 구간과 겹칠 전사 구간 수
  COMBINE_MIN_P: 0.02            # noisy-OR 에서 이 확률 미만 구간은 뺌 (구간이 많을 때 검토 폭증 방지)
  MIN_SPEECH_RATIO: 0.05         # 말하는 비율이 이 미만이면 no_speech
  MIN_TRANSCRIPT_CHARS: 20       # 전사 글자가 이 미만이면 no_speech
  REPEAT_COLLAPSE: 3             # 같은 문구가 이 횟수 이상 연속이면 1번만 남김 (환각 거르기)
CONTAINER:
  MAX_AUDIO_SEC_TOTAL: 3600      # (추가) 요청 하나에서 받아쓸 음성 총 길이. 넘는 음성 항목은 미검사(partial)
TRIAGE:
  REVIEW_NO_SPEECH: true         # (추가) 말소리 없음 → 검토
  REVIEW_AUDIO_TRUNCATED: true   # (추가) 상한으로 잘림 → 검토
```

### 워커 계약 — `audio_worker.py`
- `--probe 1 --source <경로>` → `probe.json` `{status, has_video, has_audio, duration_sec, format_name, audio_codec, sample_rate}`
- `--source <경로|URL> --is-url 0|1 --out-dir … --stt-model … --max-audio-sec … --no-speech-threshold … --repeat-collapse … --max-download-mb …`
  → `extract_result.json` `{status, error, duration_sec, transcribed_sec, truncated, language, transcript:[{start,end,text}], speech_features, format, codec}`
- 오류 코드: `AUDIO_DECODE_FAILED`(ffmpeg 실패) · `STT_FAILED` · `WORKER_TIMEOUT` → 서버는 문서와 같은 오류 응답

### 분류기 — `audio_classifier.py`
```
build_chunks(transcript, max_chars, overlap) -> [{start, end, text}]     # 전사 구간 경계로 묶기
classify_audio(extract_result, llm_classifier, settings) -> dict
  1) no_speech 검사 → {code:"O", probs:{open:1.0…}, review_hint:"no_speech"}
  2) 구간마다 llm_classifier.classify_with_rationale(chunk.text)
  3) deciding = 등급 높은 구간 중 그 등급 확률 최대
  4) combined = combine_noisy_or([구간 probs], min_p) → combined_to_probs
  5) code = deciding 등급 (= max 등급), probs = combined, keywords = 구간 키워드 합집합
  -> {code, label, probs, confidence, deciding_chunk, chunks:[{start,end,code,probs}], keywords, review_hint}
```

### 응답 · 계약
- 요청: `source_type: "audio"` 추가. `document` · `video` 로 보낸 음성도 자동으로 음성 경로(FR-002)
- `result.processing.audio_transcribed = true`, `result.processing.audio = {format, codec, duration_sec, transcribed_sec, truncated, language, speech_ratio, chunk_count, deciding_chunk:{start, end, code}}`
- `result.rationale.primary_reason` 예: `"03:12~03:25 구간 대사 — 개인정보(주민등록번호) 다수 언급"`, `excerpt` 는 결정 구간 글(INCLUDE_EXCERPT 일 때만)
- `result.partial = true` (잘림), `review_reason` 새 값: `no_speech` · `audio_truncated`
- 목록 밖 음성 형식(`.vox` 등): `UNSUPPORTED_FORMAT` + 지원 목록 안내(FR-014)
- 동기 상한 초과: MD-011 과 같은 202 + `/classify/async` 안내

### 트리아지 규칙 위치
`always_review` → `marking_not_supported` → **`audio_truncated`(새)** → 과소 분류 위험 → 저해상도 → **`no_speech`(새)** → AI 추정 업무 → 기관 세부항목 → 확신 · 여유 → 표본
- 잘림은 들은 부분이 낮게 나와도 뒤를 모르므로 과소 분류 위험보다 먼저 본다.

### quickstart 검증 절차
1. `python tests/make_audio_samples.py` → `tests/samples/audio/` 에 형식별 시험 파일 · TTS 대사 녹음 생성
2. 서버 재시작 → 시작 로그에 `*음성 판정: 확장자 10개 · 상한 7200초`
3. `curl -X POST :9100/classify -d '{"source_type":"audio","path":".../c_meeting.mp3"}'` → `code=C`, `processing.audio.deciding_chunk`
4. 같은 파일을 `"source_type":"document"` 로 → 같은 결과(자동 경로 바꾸기)
5. 무음 파일 → `code=O`, `review_reason=no_speech`
6. `pytest tests/test_audio.py -q`, `python tests/audio_e2e_test.py`

## Complexity Tracking
| 추가 복잡도 | 이유 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 워커 하나 더(음성) | 동영상 경로를 건드리지 않으려고 | 동영상 워커 분기 → 회귀 위험 |
| 구간 판정(LLM 여러 번) | 긴 녹음 끝부분 놓침 방지(US2) | 앞부분만 → 과소 분류 |
| 소리만 든 영상의 스트림 확인(서브프로세스 1회 추가) | `.mp4` 음성 녹음이 흔함(폰 녹음 · 회의 앱) | 동영상 워커 실패 뒤 다시 시도 → 실패 원인이 섞임 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 구간이 많으면 noisy-OR 로 P(C) 가 부풀어 검토 폭증 | `COMBINE_MIN_P` 문턱, 평가셋에서 검토 비율 측정 · 보고 |
| STT 오류(전화 음질 · 사투리 · 숫자 구술)로 과소 분류 | SC-001 평가셋에 해당 문항 포함, 결과 보고서에 유형별 정확도 |
| 120분 녹음의 처리 시간 · 워커 시간 초과 | 동기 600초 상한 + 비동기 안내, `WORKER_TIMEOUT_SEC` 3600, 1분당 처리 시간 측정(SC-005) |
| 환각 문구가 민감 단어를 만들어 냄(과잉 분류) | 반복 거르기 + `no_speech_prob` 거르기, 음악 · 잡음 파일 10건 시험(SC-004) |
| 리눅스 설치형에서 STT 불가 | 범위 밖으로 명시, 리눅스에서는 `MODEL_ERROR`("음성 받아쓰기 모델 없음")로 분명히 거부 |
| 전사 원문 유출 | 작업 폴더 삭제 시험, DB · 로그 grep 시험(FR-012) |
