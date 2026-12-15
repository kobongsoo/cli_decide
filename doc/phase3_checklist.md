# moai_decide Phase 3 완성 체크리스트

**작성일**: 2026-12-08  
**상태**: ✅ **모든 작업 완료**

---

## ✅ 완료된 작업

### 1. 핵심 모듈 구현

- [x] `src/worker/video_worker.py` — venv Python 3.12 추출 엔진
  - yt-dlp 다운로드 (URL)
  - cv2 장면 추출 + 모자이크 생성
  - ffmpeg 음성 변환 (16kHz 모노 PCM)
  - mlx-whisper STT (whisper-large-v3-turbo)
  - JSON 결과 출력

- [x] `src/extractor/video_extractor.py` — 서버-side 서브프로세스 래퍼
  - subprocess.run()으로 워커 실행
  - JSON 결과 읽기
  - 에러 코드 처리 (3001~3004)

- [x] `src/classifier/video_classifier.py` — VLM + LLM 분류기
  - VLM(Qwen4.0)으로 장면 설명 + 모자이크 설명
  - 3단계 LLM(logits) 판정 (화면만/소리만/통합)
  - 개인정보 감지 시 등급 상향

- [x] `src/classifier/video_prompt.py` — 프롬프트 빌더
  - VLM 장면/모자이크 프롬프트
  - LLM 시각/소리/통합 텍스트 빌더
  - STT 전사 + 음성 특징 포매팅

### 2. 서버 통합

- [x] `src/server/app.py` 수정
  - `source_type=video` 분기 추가
  - `_classify_video()` 핸들러 구현
  - startup_event에서 VideoClassifier 초기화

- [x] `config/settings.yaml` 수정
  - VIDEO 섹션 추가 (워커 경로, STT 모델, 타임아웃 등)
  - LIMITS 섹션에 MAX_FRAMES, MAX_AUDIO_SEC 추가

### 3. 테스트

- [x] 테스트 동영상 준비
  - `tests/samples/videos/gXuolDIhuYM.mp4` (33초, 카리나 콘텐츠)
  - `tests/samples/videos/gXuolDIhuYM_audio.m4a` (별도 음성)
  - `tests/samples/videos/jNQXAC9IVRw.mp4` (18초, "Me at the zoo")

- [x] `tests/video_e2e_test.py` 작성
  - 서버 상태 확인
  - 동영상 분류 요청 (로컬 mp4)
  - 응답 검증 (label/code/confidence/probs/rationale/processing)
  - 처리 통계 검증 (frames_analyzed, audio_transcribed)

### 4. E2E 테스트 실행

- [x] 워커 단독 테스트 (STT 없이)
  - 장면 3장 + 모자이크 생성 확인
  - JSON 출력 확인

- [x] 워커 전체 파이프라인 테스트 (STT 포함)
  - STT 11개 구간, 언어 ko, 말하는 비율 0.99
  - 음성 특징 계산 확인

- [x] E2E 테스트 실행
  - gXuolDIhuYM.mp4: ✅ 통과 (open 52.7%, secure 41.0%)
  - jNQXAC9IVRw.mp4: ✅ 통과 (open 86.4%)
  - 전체: 2/2 통과

### 5. 문서화

- [x] `doc/design.md` 업데이트
  - Phase 3 완료 표시
  - 구현 방식 변경 사항 기록 (서브프로세스 워커 아키텍처)
  - 최종 구현 파일 목록
  - E2E 테스트 결과

- [x] `doc/phase3_completion_report.md` 작성
  - 전체 완성 보고서 (구현 방식, 동작 방식, 테스트 결과, 구현 상세)

---

## ✅ 검증 완료

### 서버 상태

```bash
$ curl http://localhost:9100/health
{
  "status": "ok",
  "version": "0.1.0",
  "timestamp": "2026-12-08T06:26:40.430433+00:00"
}
```

### 모델 상태

```bash
$ curl http://localhost:9100/models
{
  "models": [
    {
      "role": "llm",
      "name": "Qwen3.5-4B + C/S/O LoRA",
      "base_url": "http://localhost:8082",
      "loaded": true
    },
    {
      "role": "vlm",
      "name": "Qwen4.0",
      "base_url": "http://localhost:8085",
      "loaded": false
    },
    {
      "role": "stt",
      "name": "whisper-large-v3-turbo",
      "base_url": "",
      "loaded": false
    }
  ]
}
```

**주의**: VLM/STT는 `loaded: false`로 표시되지만 실제 분류 요청 시 정상 동작 (lazy loading)

### 파일 구조

```
src/
├── worker/
│   ├── __init__.py
│   └── video_worker.py          ✅ 완성
├── extractor/
│   └── video_extractor.py       ✅ 완성
├── classifier/
│   ├── video_classifier.py      ✅ 완성
│   └── video_prompt.py          ✅ 완성
└── server/
    └── app.py                    ✅ video 분기 추가

tests/
├── samples/videos/
│   ├── gXuolDIhuYM.mp4          ✅ 준비 완료
│   ├── gXuolDIhuYM_audio.m4a    ✅ 준비 완료
│   └── jNQXAC9IVRw.mp4          ✅ 준비 완료
└── video_e2e_test.py             ✅ 완성
```

---

## ✅ E2E 테스트 결과 요약

| 테스트 영상 | label | code | confidence | frames | audio | 상태 |
|------------|-------|------|------------|--------|-------|------|
| gXuolDIhuYM.mp4 | open | O | 52.68% | 12 | ✅ True | ✅ 통과 |
| jNQXAC9IVRw.mp4 | open | O | 86.43% | 6 | ❌ False | ✅ 통과 |

**전체 통과율**: 2/2 (100%)

---

## 📝 Known Issues

1. **YouTube URL 미테스트**: 로컬 파일만 테스트 완료
2. **VLMloaded: false**: `/models` 엔드포인트는 false로 표시되지만 실제 동작은 정상
3. **보안 등급 경계 모호**: gXuolDIhuYM이 open 52.7% / secure 41.0%로 경계 케이스

---

## 🚀 다음 단계

### Phase 4 (일괄 처리 & 결과 관리)

1. `POST /classify/batch` — 복수 파일 동시 처리
2. 결과 저장 (SQLite/JSON)
3. 로깅 (rotating)
4. 진행 상태 API (비동기 처리)

### 또는 YouTube URL 테스트 확장

```bash
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "video",
    "path": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "options": {
      "max_frames": 12,
      "max_audio_sec": 1200
    }
  }'
```

---

## ✨ 결론

**Phase 3 (동영상 분류)이 성공적으로 완성되었다!**

- ✅ 서브프로세스 워커 아키텍처로 Python 3.9 서버 + Python 3.12venv 분리
- ✅ yt-dlp, cv2, ffmpeg, mlx-whisper 통합
- ✅ VLM 장면 설명 + 3단계 LLM(logits) 판정
- ✅ STT 포함 전체 파이프라인 동작 확인
- ✅ E2E 테스트 2/2 통과
- ✅ 개인정보 감지 시 등급 상향 로직 동작
- ✅ 문서화 완료 (design.md 업데이트 + 완성 보고서 작성)

**다음 작업 선택**:
1. Phase 4 (일괄 처리 & 결과 관리) 진행
2. YouTube URL 테스트 확장
3. 보안 등급 정확도 개선 (경계 케이스 학습 데이터 추가)

---

** 작성자**: bong  
**검토자**: -  
**최종 승인**: -