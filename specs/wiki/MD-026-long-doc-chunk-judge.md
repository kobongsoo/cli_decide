---
type: Spec
title: "MD-026 긴 문서 구간 판정"
description: 문서를 작은 구간으로 나눠 모두 판정하고 가장 높은 등급을 쓰는 기능. 앞 1,500자만 봐서 뒤쪽이나 섞인 민감 내용을 놓치는 문제를 다룸. 공개 문서 오탐 때문에 기본은 꺼짐.
resource: ../MD-026-long-doc-chunk-judge/spec.md
sources:
- id: s1
  resource: ../MD-026-long-doc-chunk-judge/spec.md
  title: MD-026-long-doc-chunk-judge spec.md
tags:
- 긴 문서
- 구간 판정
- 문서 나누기
- 1500자
- 부록
- 희석
- 과소분류
- 공개 문서 오탐
- 결재란
- chunk
- long document
- DOC_CHUNK
- noisy-OR
---

# 언제 읽나

* 문서 뒤쪽이나 부록의 민감 내용을 왜 놓치는지 볼 때
* 구간 판정을 켜도 되는지, 구간 크기 · 문턱을 바꿔도 되는지 정할 때
* 응답 `document` 칸이나 검토 사유 `doc_chunks_truncated` 의 뜻을 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `DOC_CHUNK` | 설정 (`CHUNK_CHARS` · `RAISE_MIN_P` · `MAX_CHUNKS` · `SPLIT_SHORT_DOCS` · `SKIP_FORM_CHUNKS`) | `moai_decide/config/settings.yaml` |
| `judge_document` · `build_doc_chunks` · `classify_doc_chunks` | 전체 흐름 · 나누기 · 구간마다 판정 | `moai_decide/src/classifier/text_chunk_judge.py` |
| `is_form_only` | 결재란 · 빈 서식 구간 빼기 | `moai_decide/src/classifier/form_chunk_filter.py` |
| `pick_deciding_chunk` | 등급을 정한 구간 고르기. 음성과 함께 씀 | `moai_decide/src/classifier/chunk_common.py` |
| `extract_text` | `keep_spans=True` 면 블록 위치도 줌 | `moai_decide/src/extractor/text_extractor.py` |
| `doc_chunk_settings` | 정책 지문 이름. 켰을 때만 등록 | `moai_decide/src/classifier/text_chunk_judge.py` |
| `measure_doc_chunks.py` | 크기별 적중 · 오탐 · 시간 재기 | `moai_decide/tools/measure_doc_chunks.py` |

# 핵심 결정

* 기본은 꺼짐. 실제 공개 문서, 특히 긴 문서를 S · C 로 올리는 오탐이 목표(5%)보다 많기 때문이다. 꺼져 있으면 앞 1,500자만 판정한다.
* 구간은 150자다. 모델은 공개 글에 섞인 민감 문단을 놓치므로 구간이 클수록 못 찾는다. 1,500자 이하 문서도 나눈다.
* 앞 1,500자를 한 번에 보는 판정을 늘 함께 한다. 그래서 켰다고 등급이 낮아지지 않는다.
* 구간의 민감 확률(1 − 공개 확률)이 0.9998 이상일 때만 등급을 올린다. 작은 조각만 보면 공개 규정도 민감해 보이기 때문이다.
* 최종 등급은 가장 높은 구간을 따르고 확률은 합친다. C 가 나오면 멈춘다. 구간 하나라도 오류면 문서 전체가 실패다.
* 구간은 320개까지. 넘으면 앞에서부터 보고 검토로 보낸다(C 는 제외). 긴 문서는 1분을 넘을 수 있어 비동기 API 를 권한다.
* 구간 글은 DB 에 남기지 않는다. 위치 · 등급 · 확률만 남긴다.

# 문서

* [spec](<../MD-026-long-doc-chunk-judge/spec.md>) - 요구사항 · 성공 기준 · 바뀐 결정
* [plan](<../MD-026-long-doc-chunk-judge/plan.md>) - 설계와 구현하며 정한 것(끝부분이 앞 예시보다 맞음)
* [tasks](<../MD-026-long-doc-chunk-judge/tasks.md>) - 작업 목록
* [사용설명서](<../MD-026-long-doc-chunk-judge/긴문서구간판정_사용설명서_20261222.md>) · [평가보고서](<../MD-026-long-doc-chunk-judge/긴문서구간판정_평가보고서_20261222.md>)
* [학습 자료 설명서](<../MD-026-long-doc-chunk-judge/긴문서구간판정_학습자료설명서_20261222.md>) · [짧은 글 재학습 평가보고서](<../MD-026-long-doc-chunk-judge/짧은글재학습_평가보고서_20261223.md>)

# 관련 스펙

* [MD-017 음성 판정](<MD-017-audio-classify.md>) - 먼저 만든 구간 판정
* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 켤 때 권하는 길
* [MD-027 원본 지문](<MD-027-source-fingerprint.md>) - 같은 전체 글 추출을 씀
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 다 못 본 문서를 보내는 곳
