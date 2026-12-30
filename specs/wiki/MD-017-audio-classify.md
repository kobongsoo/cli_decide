---
type: Spec
title: "MD-017 음성 파일 단독 등급 판정"
description: 회의 · 통화 녹음 같은 음성 파일을 받아쓴 뒤, 대사를 짧은 구간으로 나눠 문서와 같은 모델로 모두 판정하고 가장 높은 등급을 준다.
resource: ../MD-017-audio-classify/spec.md
sources:
- id: s1
  resource: ../MD-017-audio-classify/spec.md
  title: MD-017-audio-classify spec.md
tags:
- 음성
- 녹음
- 회의 녹음
- 통화 녹음
- 받아쓰기
- STT
- Whisper
- mp3
- wav
- 구간 판정
- 말소리 없음
- audio classify
---

# 언제 읽나

* 음성 파일이나 소리만 든 영상이 어떻게 판정되는지 볼 때
* 긴 녹음의 일부만 들었거나 `no_speech` 로 검토에 간 까닭을 볼 때
* 받는 음성 형식 · 길이 상한 · 구간 크기를 바꿀 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `source_type=audio` | `POST /classify` 입력 종류 | `moai_decide/src/server/schemas.py` |
| `AUDIO` · `CONTAINER.MAX_AUDIO_SEC_TOTAL` | 설정 | `moai_decide/config/settings.yaml` |
| `detect_audio_format` | 확장자와 파일 앞 표지로 형식 판별 | `moai_decide/src/loader/audio_detect.py` |
| `probe_audio` · `extract_audio` | 음성 워커 실행 | `moai_decide/src/extractor/audio_extractor.py` |
| `run_transcribe` · `collapse_repeats` | 받아쓰기 · 반복 문구 거르기 | `moai_decide/src/worker/audio_worker.py` |
| `build_chunks` · `classify_audio` | 구간 나누기 · 판정 합치기 | `moai_decide/src/classifier/audio_classifier.py` |

# 핵심 결정

* 구간은 문장 단위 150자다(`CHUNK_CHARS`). 길게 묶으면 민감한 한마디가 앞뒤 공개 안내에 묻혀 O 로 나온다.
* 최종 등급은 구간 중 최고 등급, 확률은 noisy-OR 로 합친다. 근거에 결정 구간의 시각을 적는다.
* 음성은 120분까지 듣는다. 넘으면 앞부분만 판정하고 `partial` + 검토(`audio_truncated`). 동기 요청은 10분까지고 더 길면 비동기로 안내한다.
* 말소리가 없으면 오류가 아니라 O + 검토(`no_speech`)다. 자동 확정하지 않는다.
* 목소리 자체는 생체정보로 보아 올리지 않고 대사 내용으로만 판정한다. 전사 원문은 결과에 남기지 않고, `INCLUDE_EXCERPT` 가 켜져 있으면 결정 구간의 짧은 발췌만 근거에 적는다.
* 기본 형식은 10개. `.vox` 는 표본율을 알 수 없어 뺐다. 받아쓰기는 맥 전용이라 리눅스에서는 음성을 거부한다.

# 문서

* [spec](<../MD-017-audio-classify/spec.md>) - 요구사항 · 지원 형식 표 · 사용자 결정 4건
* [plan](<../MD-017-audio-classify/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-017-audio-classify/tasks.md>) - 작업 목록과 구현 중 정한 것
* [음성분류 사용설명서](<../MD-017-audio-classify/음성분류_사용설명서_20261218.md>) - 설정 · 검토 사유 · 제한

# 관련 스펙

* [MD-011 압축 · 메일 재귀 분류](<MD-011-container-recursive.md>) - 압축 · 메일 안의 음성, 확률 합치기
* [MD-026 긴 문서 구간 판정](<MD-026-long-doc-chunk-judge.md>) - 긴 문서에 쓰는 같은 구간 방식
* [MD-003 트리아지 · 사람 검토](<MD-003-triage-review.md>) - 검토 사유를 받는 곳
* [MD-019 추론 백엔드(vLLM)](<MD-019-inference-backend-vllm.md>) - 리눅스에서 음성을 막는 까닭
