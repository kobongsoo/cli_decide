---
type: Spec
title: "MD-028 영업비밀 정책 팩 (PoC)"
description: 공공 정보공개 기준 대신 민간 회사용 극비 · 대외비 · 일반 기준으로 판정하게 하는 정책 프로파일. 문서와 짧은 글만 받고 공공 전용 기능은 막음. 기본은 공공 기준.
resource: ../MD-028-trade-secret-pack/spec.md
sources:
- id: s1
  resource: ../MD-028-trade-secret-pack/spec.md
  title: MD-028-trade-secret-pack spec.md
tags:
- 영업비밀
- 민간 기업
- 극비
- 대외비
- 일반
- 정책 프로파일
- 기술정보
- 경영정보
- trade secret
- trade_secret
- policy profile
- PROFILE_UNSUPPORTED
---

# 언제 읽나

* 민간 고객에게 정보공개법 대신 회사 등급으로 판정해 줄 때
* 새 정책 프로파일을 만들거나 기준 글을 고칠 때
* `PROFILE_UNSUPPORTED` 오류나 "공공 기준 전용" 409 가 나올 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POLICY` 의 `PROFILE` · `PROFILES` | 설정. 쓸 정책 이름과 파일 | `moai_decide/config/settings.yaml` |
| `trade_secret` | 영업비밀 기준 글 · 표시 이름 · 근거 문장 | `moai_decide/config/policies/trade_secret.yaml` |
| `select_policy_path` · `check_profile` · `active_profile` | 정책 고르기 · 빠진 칸 검사 · 지금 정책 | `moai_decide/src/policy/policy_loader.py` |
| `display_of` | 응답 `display` 칸 (표시 이름 · 안내 글) | 같은 파일의 `CsoPolicy` |
| `PUBLIC_ONLY_SECTIONS` · `PUBLIC_ONLY_PATHS` | 이 정책에서 끄는 기능 · 막는 API | `moai_decide/src/server/app.py` |
| `use_profile_db` | 결과 DB 를 정책별로 나눔 | `moai_decide/src/server/result_store.py` |
| `policy_profile_eval.py` | 두 모델 견주기 | `moai_decide/tools/policy_profile_eval.py` |

# 핵심 결정

* 기본은 공공 기준이다(`PROFILE` 빈 값). 이때 질문 글과 응답은 한 글자도 바뀌지 않는다. 공공용 문구는 모델이 학습한 문구라 바꾸면 안 된다.
* 내부 코드 · 확률 · 저장 모양은 C/S/O 그대로다. 극비 = C · 대외비 = S · 일반 = O 로 표시 이름만 더한다.
* 모르는 정책 이름이나 빠진 칸이 있으면 서버가 시작하지 않는다. 조용히 공공 기준으로 판정하지 않게 하려는 것이다.
* 문서와 짧은 글만 받는다. 이미지 · CAD · 음성 · 동영상 · 압축 · 메일은 거부한다. 공공용 규칙이나 근거가 섞이지 않게 하려는 것이다.
* 공공 전용 기능(호수 추정 · N2SF 리포트 · 등록부 점검 · 보존기간 · 모델 카드 등)은 끄고, 결과 DB 도 따로 쓴다.
* 공공용 LoRA 를 붙이지 않은 모델을 권한다. LoRA 모델은 힌트 문장이 없는 극비 글을 일반으로 놓친 일이 있다.
* 기준 글은 우리가 쓴 초안이고 법률 자문이 아니다. 지어낸 짧은 글로만 쟀으므로 고객에게 정확도를 약속하지 않는다.

# 문서

* [spec](<../MD-028-trade-secret-pack/spec.md>) - 요구사항 · 성공 기준 · 구현하며 정한 것
* [plan](<../MD-028-trade-secret-pack/plan.md>) - 정책 파일 모양 · 응답 · 조사 결과
* [tasks](<../MD-028-trade-secret-pack/tasks.md>) - 작업 목록
* [사용설명서](<../MD-028-trade-secret-pack/영업비밀정책팩_사용설명서_20261224.md>) · [PoC 평가보고서](<../MD-028-trade-secret-pack/영업비밀정책팩_PoC평가보고서_20261224.md>)

# 관련 스펙

* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 정책을 바꾸면 달라지는 정책 지문
* [MD-016 기관 세부기준](<MD-016-agency-criteria-overlay.md>) - 공공 기준 위에 얹는 기관별 기준
* [MD-014 텍스트 판정 API](<MD-014-text-classify-api.md>) - 짧은 글 판정
* [MD-015 시스템 등급 리포트](<MD-015-n2sf-system-report.md>) - 이 정책에서 막는 공공 전용 기능
