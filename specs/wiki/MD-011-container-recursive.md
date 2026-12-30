---
type: Spec
title: "MD-011 압축파일 · 이메일 안까지 분류"
description: zip · 7z · eml · msg 를 안전하게 풀어 안의 파일과 메일 본문 · 첨부를 하나씩 분류하고, 가장 높은 등급을 겉 파일의 등급으로 정함.
resource: ../MD-011-container-recursive/spec.md
sources:
- id: s1
  resource: ../MD-011-container-recursive/spec.md
  title: MD-011-container-recursive spec.md
tags:
- 압축파일
- zip
- 7z
- 이메일
- 메일 첨부
- eml
- msg
- Outlook
- winmail.dat
- 컨테이너
- container
- 재귀 분류
- 압축 폭탄
- zip slip
---

# 언제 읽나

* 압축파일이나 메일의 등급이 어떻게 정해지는지 볼 때
* 일부만 검사됨(`partial`)이나 암호 압축의 처리를 볼 때
* 항목이 많은 압축파일이 202 로 돌아올 때
* docx · hwpx 같은 zip 형식 문서를 압축파일과 어떻게 구분하는지 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /classify` | API. 별도 경로 없이 확장자 · 내용으로 컨테이너를 알아봄 | `moai_decide/src/server/app.py` |
| `_classify_container` | 풀기 → 하위 분류 → 합치기 | 같은 파일 |
| `detect_container` · `ContainerExpander` | 컨테이너 감지 · 안전하게 풀기 | `moai_decide/src/loader/container_loader.py` |
| `open_msg` | Outlook .msg 읽기 | `moai_decide/src/loader/msg_reader.py` |
| `combine_noisy_or` · `pick_deciding_child` | 겉 확률 합치기 · 등급을 정한 항목 고르기 | `moai_decide/src/server/container_merge.py` |
| `container_partial` · `container_encrypted` | 검토 사유 | `moai_decide/src/server/triage.py` |
| `CONTAINER` | 설정 절 (깊이 · 개수 · 총량 · 압축비 · 암호 처리) | `moai_decide/config/settings.yaml` |
| `children` · `partial` · `probs_combined` | 결과 칸 | `moai_decide/src/server/schemas.py` |

# 핵심 결정

* 겉 등급은 하위 최고 등급(C > S > O)이다. 겉 확률은 '하나라도 해당할 확률'(noisy-OR)로 합쳐, 낮은 위험이 여럿 모인 경우도 검토에 걸리게 한다.
* 못 본 내용이 있으면 O 로 자동 확정하지 않는다. 상한에 걸린 것(`partial`)과 암호 항목(`ENCRYPTED_AS` 기본 `needs_review`)은 검토로 간다.
* 압축 폭탄 · zip slip 을 막는다. 기본 상한은 깊이 2, 항목 200개, 총 500MB, 압축비 200배다.
* zip 안에 문서 표지(`[Content_Types].xml` · `mimetype` 등)가 있으면 문서로 본다. 확장자보다 내용을 믿는다.
* 동기 요청은 항목 10개까지다. 넘으면 비동기 경로를 안내한다(비동기가 켜져 있을 때).
* 같은 내용의 항목은 요청 안에서 한 번만 분류한다. 등급 라벨은 겉 파일에만 붙인다.
* rar 는 unrar 라이선스 때문에 뺐다. .msg 도 GPL 패키지 대신 자체 모듈로 읽는다.

# 문서

* [spec](<../MD-011-container-recursive/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-011-container-recursive/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-011-container-recursive/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [압축메일분류 사용설명서](<../MD-011-container-recursive/압축메일분류_사용설명서_20261216.md>) - 설정과 결과 보는 법
* [압축메일분류 평가보고서](<../MD-011-container-recursive/압축메일분류_평가보고서_20261216.md>) - 안전 시험과 측정

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 항목이 많을 때의 경로
* [MD-002 등급 라벨 기록](<MD-002-label-writeback.md>) - 겉 파일에만 쓰는 라벨
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 하위 항목의 검토 사유 올리기
* [MD-017 음성 분류](<MD-017-audio-classify.md>) - 압축 안 음성의 받아쓰기 상한
