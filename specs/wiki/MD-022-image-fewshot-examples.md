---
type: Spec
title: "MD-022 고객 이미지 유형 예시 등록"
description: 기관 고유 장비 · 시설 사진을 예시 폴더로 등록해 두고, 새 사진이 비슷하면 이미지 판정 프롬프트에 힌트를 붙인다.
resource: ../MD-022-image-fewshot-examples/spec.md
sources:
- id: s1
  resource: ../MD-022-image-fewshot-examples/spec.md
  title: MD-022-image-fewshot-examples spec.md
tags:
- 이미지 예시
- few-shot
- 사진 분류
- 장비 사진
- 시설 사진
- 유사도
- 임베딩
- DINOv2
- SigLIP2
- FEWSHOT
- image_examples
---

# 언제 읽나

* 고정 이미지 규칙이 못 잡는 기관 고유 사진을 보강할 때
* 예시 폴더를 만들고 점검할 때
* 이미지 임베딩 모델의 라이선스나 반입 방법을 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `FEWSHOT` | 설정 (모델 · 문턱 · `RAISE_GRADE`) | `moai_decide/config/settings.yaml` |
| `positive` · `negative` · `meta.yaml` | 유형마다 두는 예시 폴더 · 설명 파일 | `moai_decide/config/image_examples/` |
| `prepare_fewshot` · `FewshotIndex.match` · `hint_line` | 준비 · 비교 · 힌트 문장 | `moai_decide/src/classifier/image_fewshot.py` |
| `classify_image_with_rules` | 힌트를 넣는 이미지 판정 | `moai_decide/src/classifier/vlm_classifier.py` |
| `fewshot_check.py` | 예시 점검 · 모델 비교 도구 | `moai_decide/tools/fewshot_check.py` |
| `rationale.fewshot` | 결과 근거 (유형 · 유사도 · 적용 여부) | `moai_decide/src/server/schemas.py` |

# 핵심 결정

* 기본 꺼짐. 꺼져 있으면 모델을 읽지 않는다. 가중치가 없거나 SHA256 이 다르면 이 기능만 끄고 판정은 계속한다.
* 예시는 힌트 한 줄로만 쓴다. 판정은 그대로 VLM 첫 토큰 확률로 한다. 등급 올리기(`RAISE_GRADE`)는 기본 꺼짐이고 켜도 올리기만 한다.
* 양성 예시와 비슷하고 음성 예시와는 차이가 날 때만 힌트를 붙인다. 문턱 기본값 0 은 미정이라는 뜻이니 켜기 전에 모델별로 정한다.
* 모델은 DINOv2-B 가 기본, SigLIP2-B 가 비교 후보다(둘 다 Apache-2.0). DINOv3 는 군사 목적 금지 조항 때문에 뺐다.
* 모델은 로컬 폴더에서만 읽고 `safetensors` 만 받는다. torch 등은 `requirements-fewshot.txt` 로 따로 설치한다.
* 범위는 사진 파일이다. 동영상 장면 · CAD 미리보기는 넣지 않는다. 예시는 유형마다 양성 20장을 권한다.

# 문서

* [spec](<../MD-022-image-fewshot-examples/spec.md>) - 요구사항 · 성공 기준
* [plan](<../MD-022-image-fewshot-examples/plan.md>) - 설계와 설정 · 검증 절차
* [tasks](<../MD-022-image-fewshot-examples/tasks.md>) - 작업 목록과 구현 중 정한 것
* [research](<../MD-022-image-fewshot-examples/research.md>) - 임베딩 모델 비교 · 라이선스 · 반입 절차
* [이미지유형예시 사용설명서](<../MD-022-image-fewshot-examples/이미지유형예시_사용설명서_20261218.md>) - 폴더 만들기 · 점검 · 켜기

# 관련 스펙

* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 예시 폴더 지문과 재분류
* [MD-003 트리아지 · 사람 검토](<MD-003-triage-review.md>) - `fewshot_raise` 검토 사유
* [MD-023 문서유형 팩](<MD-023-doc-type-pack.md>) - 문서 양식 유형 판별
