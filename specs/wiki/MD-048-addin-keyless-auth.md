---
type: Spec
title: "MD-048 워드 애드인 접속 키 없애기"
description: 직원이 접속 키를 넣지 않고 Word 애드인을 쓰게 함. 등록 코드가 든 배포 파일로 PC 마다 출입증을 자동 발급하고, 도메인이 있으면 윈도우 로그인으로 들어옴.
resource: ../MD-048-addin-keyless-auth/spec.md
sources:
- id: s1
  resource: ../MD-048-addin-keyless-auth/spec.md
  title: MD-048-addin-keyless-auth spec.md
tags:
- 워드 애드인
- 접속 키
- API 키
- 자동 등록
- 등록 코드
- 출입증
- 토큰
- 윈도우 로그인
- SSO
- enrollment
- device token
- Kerberos
- X-Moai-Device
- ADDIN.AUTH
---

# 언제 읽나

* 직원이 키를 넣지 않게 하는 방법을 볼 때
* PC 하나만 막거나 등록된 PC 를 관리하는 방법을 볼 때
* 확정한 사람을 윈도우 계정으로 확인하는 방법을 볼 때

# 주요 이름

| 이름 | 종류 | 있을 곳 |
|---|---|---|
| `/addin/enroll` · `/addin/session` · `/addin/devices` | API | `moai_decide/src/server/addin_api.py` |
| `AddinAuthStore` | 등록 코드 · 출입증 저장 | `moai_decide/src/server/addin_auth.py` |
| `make_addin_package.py` | 배포 묶음 도구 | `moai_decide/tools/` |
| `ADDIN.AUTH` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 공용 키를 배포 파일에 넣지 않는다. 배포 파일에는 기한 · 대수가 있는 등록 코드만 넣고, PC 마다 다른 출입증을 받는다.
* 출입증은 작업창 경로 네 개만 연다. 지금의 키는 서버의 모든 API 를 연다.
* 서버에는 지문만 저장한다. 누구나 받는 `manifest.xml` 에는 등록 코드를 넣지 않는다.
* 등록은 관리자 확인이 기본이고, 자동 승인은 허용 네트워크를 정했을 때만 된다.
* 윈도우 로그인은 앞단 서버가 확인하고 비밀값과 함께 넘긴다. Word 작업창에서 되는지는 문서에 없어 먼저 잰다.
* `METHODS` 가 비면 지금의 키 입력 그대로다.

# 문서

* [spec](<../MD-048-addin-keyless-auth/spec.md>) - 시나리오 · 요구사항 · 정해야 할 것
* [plan](<../MD-048-addin-keyless-auth/plan.md>) - 결정과 근거 · 설계
* [tasks](<../MD-048-addin-keyless-auth/tasks.md>) - 작업 순서
* [사용설명서](<../MD-048-addin-keyless-auth/접속키없애기_사용설명서_20261230.md>) · [평가보고서](<../MD-048-addin-keyless-auth/접속키없애기_평가보고서_20261230.md>)

# 관련 스펙

* [MD-046 워드 작성 시점 등급 권고 애드인](<MD-046-office-grade-addin.md>) - 바탕이 되는 애드인
* [MD-049 망분리용 설치 프로그램](<MD-049-addin-offline-installer.md>) - 같은 출입증을 씀
* [MD-047 기준 관리 화면](<MD-047-criteria-admin-ui.md>) - 키를 지문으로 저장하는 같은 방식
