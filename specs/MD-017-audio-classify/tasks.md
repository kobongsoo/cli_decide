# Tasks: MD-017 음성 파일 단독 등급 판정

- **기준 커밋**: cli_decide `94ef8f1` · **작성일**: 2026-12-17
- **진행 기록(12-18)**: 구현 8efad22 · e2e 고침 3bfa8b5 · 설명서 9cbfe52 기준으로 체크 갱신 — 25/30 끝, 남은 것 T025~T028(실녹음 평가 · 리눅스 디코딩 · 통화 녹음) · T030 일부
- **MVP**: Phase 1~3(US1) — 음성 입력 · 형식 판별 · 음성 워커 · 구간 판정 · 근거 시각. US1만으로 독립 검증 가능(SC-001 · SC-002 · SC-008).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.
- 경로는 모두 `moai_decide/` 기준.

## Phase 1: Setup
- [x] T001 `AUDIO` 절 추가(ENABLED · EXTENSIONS 10개 · WORKER_SCRIPT · WORKER_TIMEOUT_SEC 3600 · PROBE_TIMEOUT_SEC · MAX_AUDIO_SEC 7200 · SYNC_MAX_SEC 600 · CHUNK_CHARS · CHUNK_OVERLAP_SEGMENTS · COMBINE_MIN_P · MIN_SPEECH_RATIO · MIN_TRANSCRIPT_CHARS · REPEAT_COLLAPSE), `CONTAINER.MAX_AUDIO_SEC_TOTAL`, `TRIAGE.REVIEW_NO_SPEECH` · `REVIEW_AUDIO_TRUNCATED` — config/settings.yaml
- [x] T002 [P] 시험 파일 생성 스크립트: 형식별 14개(spec '지원 형식' 1) 표 — 코덱 변형 포함) + 소리만 든 `.mp4 · .3gp · .webm` + `.vox`(거부 시험용) + 무음 30초 · 음악만 · 1초 미만 + TTS 대사 녹음(C · S · O 각 1, 끝부분 민감 발언 30분 1) — tests/make_audio_samples.py → tests/samples/audio/ (TTS 는 Qwen3-TTS 8086, 없으면 건너뜀 표시) — **12-18 기록**: Qwen3-TTS 대신 macOS `say`(Yuna) 로 65건, 저장소 밖 `/Volumes/데이터/dataset/음성/e2e` (커밋 3bfa8b5)

## Phase 2: Foundational (모든 스토리 선행)
- [x] T003 시험 먼저: 형식 판별 — 확장자 10개(대문자 포함) · 맨 앞 표지(ID3 · RIFF/WAVE · ftyp · ADTS · fLaC · OggS/OpusHead · ASF GUID · #!AMR) · 확장자 지운 파일 · `.gsm` 은 확장자로만 · `.vox` 는 미지원 · 문서 표지(PDF · OOXML)는 음성 아님 — tests/test_audio.py
- [x] T004 `audio_detect.py` 구현(`detect_audio_format(path, extensions) -> {is_audio, format, by, needs_stream_check}`) — src/loader/audio_detect.py
- [x] T005 시험 먼저 → 구현: 음성 워커 `--probe`(스트림 · 길이 · 코덱, `ffmpeg -i` 의 Stream 줄 파싱)와 받아쓰기 모드(`video_worker` 의 load_audio · transcribe_audio · compute_speech_features import, 장면 추출 없음, `--max-audio-sec` 넘으면 truncated) — src/worker/audio_worker.py, tests/test_audio.py(파싱 함수 단위 시험)
- [x] T006 워커 실행기(`build_audio_worker_config` · `probe_audio` · `extract_audio`, 작업 폴더 고유 이름 · 시간 초과 · 결과 JSON 읽기 · 끝나면 폴더 삭제) — src/extractor/audio_extractor.py
- [x] T007 [P] `SourceType.AUDIO`, `ProcessingInfo.audio`(dict), `ClassifyOptions.max_audio_sec` 기본 None(동영상은 `LIMITS.MAX_AUDIO_SEC`, 음성은 `AUDIO.MAX_AUDIO_SEC`) — src/server/schemas.py
- [x] T008 시험 먼저: `max_audio_sec` 기본 None 이어도 동영상 워커에 1200 이 전달됨(회귀) — tests/test_audio.py

## Phase 3: User Story 1 — 음성 파일 하나를 판정 (P1) 🎯 MVP
- [x] T009 [US1] 시험 먼저: 구간 묶기(전사 구간 경계 · 상한 글자 · 앞 구간 1개 겹침 · 구간 하나가 상한보다 길면 그 구간만 자름), 구간 판정 합치기(최고 등급 · 결정 구간 · noisy-OR · COMBINE_MIN_P), 음성 특징 문구가 LLM 글에 들어가지 않음 — tests/test_audio.py(LLM 가짜)
- [x] T010 [US1] `audio_classifier.py` 구현(`build_chunks` · `classify_audio`, 구간마다 `LlmClassifier.classify_with_rationale`, MD-011 `combine_noisy_or` · `combined_to_probs` 재사용) — src/classifier/audio_classifier.py
- [x] T011 [US1] `_classify_audio` 핸들러: LLM 점검(`_check_llm_ready`) → 경로 검사 → 워커 받아쓰기 → 분류기 → 근거(결정 구간 `mm:ss~mm:ss`, 발췌는 INCLUDE_EXCERPT) → 세부 호수 추정(`kind="음성"`, 결정 구간 글) → 응답 `processing.audio` · `audio_transcribed=true` — src/server/app.py
- [x] T012 [US1] 시험 먼저 → 구현: 분기 — `source_type=audio`, `document` · `video` 로 온 음성 확장자 · 표지, 소리만 든 `.mp4 · .3gp · .webm`(로컬 파일만 probe, URL 은 지금처럼 동영상), 목록 밖 음성(`.vox`)은 `UNSUPPORTED_FORMAT` + 지원 목록, 확장자 · 내용 불일치 문구 — src/server/app.py `_classify_dispatch`, tests/test_audio.py
- [x] T013 [US1] 정책 지문: 판정에 영향 주는 `AUDIO` 값(CHUNK_CHARS · CHUNK_OVERLAP_SEGMENTS · COMBINE_MIN_P · MIN_SPEECH_RATIO · MIN_TRANSCRIPT_CHARS · REPEAT_COLLAPSE)을 구성 요소 `audio_settings` 로 등록, 음성 결과의 `policy_components` 에 포함 — src/server/app.py(`_register_triage_component` 와 같은 방식)
- [x] T014 [US1] 리눅스(받아쓰기 모델 없음)면 `MODEL_ERROR` "음성 받아쓰기 모델 없음" — src/server/app.py, tests/test_audio.py
- [x] T015 [US1] e2e: 형식별 14개 + 소리만 든 영상 3개가 성공 판정(SC-008 macOS), TTS C · S · O 녹음이 기대 등급, 같은 대사 글 파일 판정과 등급 일치(SC-002) — tests/audio_e2e_test.py — **결과(3bfa8b5)**: 형식 27/27 · 소리만 든 영상 3/3 · 대사 11/12(c3 대량 주민번호 → 글도 S) · 음성=글 12/12

## Phase 4: User Story 2 — 긴 녹음 (P1)
- [x] T016 [US2] 시험 먼저: 길이 > MAX_AUDIO_SEC → `partial=true` · 근거 "앞 N분만 들었음" · 트리아지 `audio_truncated`(잠정 등급 판정 그대로), 길이 > SYNC_MAX_SEC 이고 ASYNC 켬 → 202 + `/classify/async` 안내, 비동기 작업에서는 그대로 처리 — tests/test_audio.py
- [x] T017 [US2] 구현: 동기 길이 검사(probe 길이) · partial 표시 · 트리아지 사유 `audio_truncated`(규칙 위치: marking 다음, 과소 분류 위험 앞) — src/server/app.py, src/server/triage.py
- [x] T018 [US2] e2e: 끝부분 민감 발언 30분 녹음 → 최종 S 이상 · 결정 구간 시각 ±30초(SC-003), 처리 시간 1분당 초 기록(SC-005) — tests/audio_e2e_test.py — **결과(3bfa8b5)**: 문장 단위 150자 구간으로 고친 뒤 끝부분 10/10 · 결정 구간 ±30초 10/10, 1분당 2.5~5초

## Phase 5: User Story 3 — 압축 · 메일 안의 음성 (P2)
- [x] T019 [US3] 시험 먼저: `.eml` 에 `.wav` 첨부 · zip 안 `.mp3` 2개 → 하위 `source_type=audio`, 겉 등급 승계, `partial=false`; 총 STT 길이가 `MAX_AUDIO_SEC_TOTAL` 을 넘으면 그 뒤 음성 항목 미검사(partial, 사유 `audio_budget`) — tests/test_container.py(새 시험 함수) 또는 tests/test_audio.py
- [x] T020 [US3] 구현: `source_type_for()` 에 "audio"(AUDIO.EXTENSIONS), 컨테이너 순회에서 음성 총 길이 예산 차감 — src/loader/container_loader.py, src/server/app.py `_classify_container`
- [x] T021 [US3] e2e: O 본문 + S 녹음 메일 → 겉 S, 결정 항목 = 첨부(SC-006) — tests/audio_e2e_test.py — **결과(3bfa8b5)**: 메일 · zip 2/2

## Phase 6: User Story 4 — 말소리 없음 · 환각 (P2)
- [x] T022 [US4] 시험 먼저: 말하는 비율 < 0.05 또는 전사 < 20자 → `code=O` · `review_reason=no_speech` · 등급 조회(MD-007)에서 `ai_allowed=false`(검토 대기); 같은 문구 3번 이상 연속 → 1번만 남김 — tests/test_audio.py, tests/test_triage.py(새 시험 함수)
- [x] T023 [US4] 구현: no_speech 판단(분류기) · 반복 거르기(워커) · 트리아지 사유 `no_speech`(규칙 위치: 저해상도 다음) — src/classifier/audio_classifier.py, src/worker/audio_worker.py, src/server/triage.py
- [x] T024 [US4] e2e: 무음 · 음악만 · 1초 미만 파일 10건 모두 `no_speech` 검토, 자동 확정 O 0건(SC-004) — tests/audio_e2e_test.py — **결과(3bfa8b5)**: no_speech 10/10

## Phase 7: 평가 · 마무리
- [ ] T025 음성 평가셋 60건 이상(C · S · O 각 20+, 회의 · 통화 · 안내 방송 · 외국어 · 숫자 구술 · 끝부분 민감 발언 · 전화 음질 `.gsm`/`.amr`/μ-law) 구성 — 시험 데이터는 저장소 밖 `/Volumes/데이터/dataset/음성/`, 정답은 사람 확인(Claude 가 만든 정답이면 보고서에 '잠정' 표시) — **미실시(12-18)**: 합성 녹음 65건만 있음, 사람 정답 실녹음 평가셋 없음
- [ ] T026 평가: 정확도 · C 재현율(SC-001) · 유형별 정확도 · 검토 비율 · 1분당 처리 시간 → doc/음성분류_평가보고서_2026MMDD.md (project-docs 규칙) — **미실시**: T025 뒤
- [ ] T027 [P] 리눅스 워커 ffmpeg 디코딩 확인: Docker 리눅스(arm64 · amd64)에서 imageio-ffmpeg 로 형식별 14개 + 소리만 든 영상 디코딩(SC-008 리눅스 부분) — 결과를 spec '지원 형식' 4)에 적음 — **미실시**: macOS ffmpeg 로만 확인
- [ ] T028 [P] 실제 통화 녹음 `gsm_ms` WAV 확보 시 디코딩 · STT 확인(spec '지원 형식' 4) — 못 구하면 보고서에 미확인으로 — **미실시**
- [x] T029 [P] 문서: doc/design.md 에 음성 절, doc/음성분류_사용설명서_2026MMDD.md(지원 형식 표 · 설정 · 검토 사유 · 제한) — doc/ — **결과**: doc/음성분류_사용설명서_20261218.md (9cbfe52)
- [ ] T030 전체 회귀 `pytest tests -q` + `video_e2e_test.py`(SC-007) + quickstart 1~6, 전사 원문이 DB · 로그 · 작업 폴더에 남지 않음 확인(FR-012) — **부분(12-18)**: 단위 회귀는 통과(main 756 OK), `video_e2e_test.py` · quickstart · FR-012 확인 기록은 없음

## 의존 관계
- T001 → T003 · T004 → T005 → T006 → Phase 3
- T007 · T008 은 T006 과 병렬, T011 전에 끝
- T009 → T010 → T011 → T012 → T013 · T014 → T015
- US2(Phase 4) 는 T011 뒤. US3(Phase 5) · US4(Phase 6) 는 Phase 3 뒤 서로 독립
- T025 는 아무 때나 시작 가능(데이터 준비), T026 은 Phase 3~6 뒤
- 총 30개 작업 (Setup 2 · Foundational 6 · US1 7 · US2 3 · US3 3 · US4 3 · 평가 · 마무리 6)
