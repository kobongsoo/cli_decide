---
type: Spec
title: "MD-025 AI 모델 카드 · 데이터 처리 고지"
description: 지금 서버의 모델 · 지문 · 평가 수치 · 학습 데이터 출처 · 외부 전송 여부를 한 문서(JSON · HTML · Markdown)로 내는 GET /models/card. 설정의 주소를 보고 고지 문구를 정함.
resource: ../MD-025-model-card/spec-v2.md
sources:
- id: s1
  resource: ../MD-025-model-card/spec-v2.md
  title: MD-025-model-card spec-v2.md
tags:
- 모델 카드
- 데이터 처리 고지
- 외부 전송
- 보안성검토
- 조달 서류
- AI기본법
- 학습 데이터 출처
- 평가 수치
- 법무 검토
- model card
- AI governance
- outbound
---

# 언제 읽나

* 보안성검토 · 조달 서류에 넣을 모델 정보를 뽑을 때
* 카드에 "외부 주소 있음" · "법무 검토 전" · 수치 경고가 왜 나오는지 볼 때
* 새 평가 수치나 학습 데이터 설명을 카드에 더할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `GET /models/card` | API. `format=json` · `html` · `md` | `moai_decide/src/server/model_card.py` |
| `MODEL_CARD` | 설정 (`FILE` · `DOC_DIR` · `FORMATS` · `PRIVATE_HOST_SUFFIXES`) | `moai_decide/config/settings.yaml` |
| `EVALUATIONS` · `TRAINING_DATA` · `DATA_HANDLING` · `LEGAL_REVIEWED` | 사람이 쓰는 카드 원본 | `moai_decide/config/model_card.yaml` |
| `build_card` · `render_html` · `render_md` | 카드 만들기 · 출력 | `moai_decide/src/server/model_card.py` |
| `scan_outbound` · `classify_host` | 설정의 주소 모으기 · 이 컴퓨터 / 사설망 / 공인망 구분 | 같은 파일 |
| `make_data_handling` | 고지 문구 고르기 | 같은 파일 |
| `check_evidence` | 수치의 원문 구절이 보고서에 있는지 확인 | 같은 파일 |
| `get_model_history` | 모델이 바뀐 이력 | `moai_decide/src/server/result_store.py` |

# 핵심 결정

* 기본은 켜짐. 읽기만 하고 모델을 부르지 않는다. 공공 기준이 아닌 정책(MD-028)에서는 막힌다.
* 모델 지문은 새로 계산하지 않고 `/policy/version` 과 같은 값을 쓴다.
* 공인망 주소가 하나라도 설정돼 있으면 "외부 전송 없음" 문구를 쓰지 않고 경고한다. 사설망이면 "내부망 서버로만 보냄"으로 바꾼다. 설정과 다른 문구가 나가지 않게 하려는 것이다.
* 평가 수치는 사람이 골라 보고서 이름 · 원문 구절과 함께 적는다. 보고서에서 숫자를 자동으로 뽑지 않는다(실측 · 모의 · 합성셋 구분을 잃음).
* 고객 데이터를 학습에 쓰는지는 사람이 적은 선언이다. 시스템이 확인한 값이 아니다.
* `LEGAL_REVIEWED` 가 false 면 학습 데이터 · 고지 문구에 "법무 검토 전"이 붙는다.
* 카드 원본은 판정 기준이 아니라서 정책 지문에 넣지 않는다. 주소의 계정 정보와 쿼리는 카드에서 뺀다.

# 문서

* [spec-v2](<../MD-025-model-card/spec-v2.md>) - 최신판: 요구사항 · 성공 기준 · 확정한 답
* [plan-v2](<../MD-025-model-card/plan-v2.md>) - 카드 구성 · 주소 찾는 규칙 · 응답 모양
* [tasks](<../MD-025-model-card/tasks.md>) - 작업 목록
* [spec](<../MD-025-model-card/spec.md>) · [plan](<../MD-025-model-card/plan.md>) - 앞 판
* [사용설명서](<../MD-025-model-card/모델카드_사용설명서_20261221.md>)

# 관련 스펙

* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 모델 · 정책 지문의 출처
* [MD-015 시스템 등급 리포트](<MD-015-n2sf-system-report.md>) - 같은 방식의 단일 HTML 문서
* [MD-019 추론 백엔드](<MD-019-inference-backend-vllm.md>) - 카드에 적히는 백엔드
* [MD-028 영업비밀 정책 팩](<MD-028-trade-secret-pack.md>) - 카드가 막히는 정책
