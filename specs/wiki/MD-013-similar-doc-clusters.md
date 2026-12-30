---
type: Spec
title: "MD-013 유사 문서 묶기와 대표 등급 전파"
description: 분류 때 저장한 임베딩으로 비슷한 문서를 군집으로 묶고, 담당자가 대표 몇 건을 확정하면 그 등급을 나머지에 퍼뜨림. 올리기만 자동, 되돌리기 가능.
resource: ../MD-013-similar-doc-clusters/spec.md
sources:
- id: s1
  resource: ../MD-013-similar-doc-clusters/spec.md
  title: MD-013-similar-doc-clusters spec.md
tags:
- 유사 문서
- 군집
- 클러스터
- cluster
- 임베딩
- embedding
- bge-m3
- 대표 문서
- 등급 전파
- 검토 절감
- cluster_propagated
- 되돌리기
---

# 언제 읽나

* 비슷한 문서가 많아 검토 건수를 줄이고 싶을 때
* 대표 확정이 다른 문서 등급을 어떻게 바꾸는지 볼 때
* 유사도 문턱이나 임베딩 모델을 바꿀 때
* 퍼뜨린 등급을 되돌릴 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /clusters/build` | API. 결과 묶음으로 군집 만들기 | `moai_decide/src/server/cluster.py` |
| `GET /clusters` · `GET /clusters/{cluster_id}` | API. 목록 · 구성원 보기 | 같은 파일 |
| `POST /clusters/{cluster_id}/confirm` | API. 대표 확정과 전파 (`dry_run` 으로 미리 보기) | 같은 파일 |
| `POST /clusters/{cluster_id}/revert` | API. 전파 되돌리기 | 같은 파일 |
| `build_clusters` · `decide_member` · `ClusterService` | 묶기 · 구성원별 결정 · 서비스 | 같은 파일 |
| `ClusterStore` | 저장소 (`data/cluster.db`) | `moai_decide/src/server/cluster_store.py` |
| `TextEmbedder` | 임베딩 서버 클라이언트 | `moai_decide/src/classifier/text_embedder.py` |
| `CLUSTER` | 설정 절 (`EMBED_ENABLED` · `SIM_THRESHOLD` · `BLOCK_GRADES` 등) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본 꺼짐(`EMBED_ENABLED: false`). 켠 뒤에 분류한 문서만 묶을 수 있고, 원문은 저장하지 않고 벡터만 남긴다.
* 제안 등급은 max(확정 등급, 내용 판정)이다. 올리기만 바로 반영하고, 내려가는 것은 설정과 상관없이 승인 대기로 둔다.
* 사람이 이미 정한 문서는 건드리지 않는다. C 등급은 퍼뜨리지 않고 개별 검토한다(`BLOCK_GRADES`).
* 묶는 기준은 대표와의 유사도다. 줄줄이 이어 붙이면 다른 양식이 섞일 수 있어 피했다.
* 문턱 기본값은 0.70 이다. 0.65 로 낮추면 무관한 문서가 섞여 오류가 크게 는다. 임베딩 모델을 바꾸면 다시 재야 한다.
* 대표는 최소 3건 확인하고, 퍼뜨린 문서의 5%는 표본 점검으로 보낸다. 다시 확정하려면 먼저 되돌린다.
* 압축 · 메일 안 문서와 그림 · CAD · 음성 · 동영상은 묶지 않는다. 임베딩 서버는 이 컴퓨터나 사설망 주소만 받는다.

# 문서

* [spec](<../MD-013-similar-doc-clusters/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-013-similar-doc-clusters/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-013-similar-doc-clusters/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [유사문서군집 사용설명서](<../MD-013-similar-doc-clusters/유사문서군집_사용설명서_20261222.md>) - 켜는 법과 사용 순서
* [유사문서군집 평가보고서](<../MD-013-similar-doc-clusters/유사문서군집_평가보고서_20261222.md>) - 문턱별 절감과 오류

# 관련 스펙

* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 전파가 그대로 쓰는 검토 · 승인 규칙
* [MD-027 원본 지문](<MD-027-source-fingerprint.md>) - 의미가 아니라 글이 겹치는 문서 찾기
* [MD-022 이미지 유형 예시](<MD-022-image-fewshot-examples.md>) - 그림 쪽 임베딩 사용
