---
okf_version: '0.3'
title: cli_decide (moai_decide) 스펙 위키
description: cli_decide 스펙의 목록과 찾는 법. 먼저 이 파일을 읽고 필요한 스펙만 연다.
---

# 스펙

* [MD-001 비동기 분류 API (작업 큐 · 콜백)](<wiki/MD-001-async-classify-api.md>) - 문서 ID와 경로를 받아 바로 job_id를 돌려주고 뒤에서 분류. 결과는 작업 조회나 서명된 콜백으로 받음.
* [MD-002 등급 라벨 내보내기 · 사본 기록](<wiki/MD-002-label-writeback.md>) - 등급을 서명된 라벨로 내보내고, 원본은 그대로 둔 채 사본이나 보조 꼬리표에 남김.
* [MD-003 확률 기반 트리아지 · 사람 검토](<wiki/MD-003-triage-review.md>) - 확률로 자동 확정할 결과와 사람이 볼 결과를 나눔. 확인 · 상향 · 하향 승인을 기록하고 사람이 정한 등급을 지킴.
* [MD-004 고객 분류체계(택소노미) 자동 분류 PoC](<wiki/MD-004-taxonomy-classify-poc.md>) - 고객의 문서분류체계를 위에서 한 단계씩 물어 맞는 분류(dc_id)를 고름. 규칙 엔진을 돕는 보조 기능.
* [MD-005 업무 기본등급 상속](<wiki/MD-005-business-grade-inherit.md>) - 업무 코드 · 문서분류 · 폴더의 기본등급과 내용 등급 중 높은 쪽을 최종 등급으로 정함.
* [MD-006 정책 버전 기록 · 재분류 · 등급 이력](<wiki/MD-006-policy-version-reclassify.md>) - 결과마다 정책과 모델 지문을 남기고, 바뀐 기준에 해당하는 결과만 골라 다시 분류.
* [MD-007 문서 ID 등급 조회 · 외부 AI 전송 판단](<wiki/MD-007-grades-lookup-api.md>) - 문서 ID 여러 개의 지금 등급과 외부 AI로 보내도 되는지를 이유와 함께 한 번에 돌려줌.
* [MD-008 DWG 변환기 고르기와 라이선스 정리](<wiki/MD-008-dwg-backend-adapter.md>) - DWG 도면을 읽는 방법을 설정으로 고름. 고객 배포판에서 GPL 변환기를 빼는 기준을 정함.
* [MD-009 CAD 표제란 먼저 읽기와 확대 그림](<wiki/MD-009-cad-titleblock-crop.md>) - 2D 도면의 표제란 글을 판정 글 앞쪽에 두고, 글로 못 읽는 표제란만 크게 다시 그려 VLM에 넣음.
* [MD-010 CAD 도면의 보안 표시 신호 모으기](<wiki/MD-010-cad-markings.md>) - 도면에 흩어진 '대외비' · ITAR 같은 표시를 근거에 넣음. 표시만으로 등급을 올리지 않고, 표시보다 낮게 나오면 검토로 보냄.
* [MD-011 압축파일 · 이메일 안까지 분류](<wiki/MD-011-container-recursive.md>) - zip · 7z · eml · msg를 안전하게 풀어 하나씩 분류하고 최고 등급을 겉 파일에 줌.
* [MD-012 기록물 등록부 공개구분 점검](<wiki/MD-012-registry-audit.md>) - 등록부의 공개구분 · 비공개 호수와 판정을 행마다 견줘 불일치 목록과 CSV · HTML 리포트를 냄.
* [MD-013 유사 문서 묶기와 대표 등급 전파](<wiki/MD-013-similar-doc-clusters.md>) - 비슷한 문서를 묶고 대표 몇 건의 확정 등급을 나머지에 퍼뜨림. 올리기만 자동이고 되돌릴 수 있음. 기본 꺼짐.
* [MD-014 짧은 텍스트 실시간 등급 판정 API](<wiki/MD-014-text-classify-api.md>) - 파일 없이 프롬프트 · 붙여넣기 · 메일 본문을 받아 등급 · 확률 · 키워드 위치를 바로 돌려줌. 원문은 남기지 않음.
* [MD-015 정보시스템별 등급 집계와 N2SF 리포트](<wiki/MD-015-n2sf-system-report.md>) - 결과에 정보시스템 · 저장소 태그를 붙여 시스템별 등급 분포와 후보를 집계하고 보안성검토용 리포트를 만듦.
* [MD-016 기관별 비공개 세부기준 얹기](<wiki/MD-016-agency-criteria-overlay.md>) - 정보공개법 제9조 호 아래 기관 세부항목을 YAML로 얹어 근거에 항목 이름을 남김. 등급은 바꾸지 않음. 기본 꺼짐.
* [MD-017 음성 파일 단독 등급 판정](<wiki/MD-017-audio-classify.md>) - 녹음을 받아쓴 뒤 짧은 구간으로 나눠 모두 판정하고 가장 높은 등급을 줌. 말소리가 없거나 잘린 녹음은 검토로 보냄.
* [MD-019 추론 백엔드 고르기 (리눅스 vLLM)](<wiki/MD-019-inference-backend-vllm.md>) - 텍스트 판정 모델을 맥 MLX와 리눅스 GPU vLLM 중 설정으로 고름. LoRA 변환 · 백엔드 비교 도구 포함.
* [MD-020 경량 1차 판정기 (보류)](<wiki/MD-020-fast-cascade-shadow.md>) - 4B 앞에 가벼운 판정기를 두려던 안. 후보를 비교한 뒤 이득이 작아 보류했고 그림자 모드는 만들지 않음.
* [MD-021 사용자 정의 문서유형 탐지기](<wiki/MD-021-custom-detector-selfservice.md>) - 고객이 이름 · 설명 · 예시 문서로 새 문서유형을 등록하고 시험 · 승인해 씀. 기본은 표시만 하고 등급은 바꾸지 않음.
* [MD-022 고객 이미지 유형 예시 등록](<wiki/MD-022-image-fewshot-examples.md>) - 기관 고유 장비 · 시설 사진을 예시로 등록해 비슷한 사진이 오면 판정 프롬프트에 힌트를 붙임. 기본 꺼짐.
* [MD-023 문서유형 판별 (doc_type)](<wiki/MD-023-doc-type-pack.md>) - 등급과 별도로 기안문 · 계약서 · 회의록 같은 양식 유형을 판별. 유형의 등급 힌트는 근거에만 씀.
* [MD-024 보존기간 · 처리 권고](<wiki/MD-024-retention-policy-output.md>) - 업무 코드 · 문서분류 · 폴더로 보존기간과 처리(이관 · 폐기 · 재검토)를 권고하고 등록부의 불일치를 점검. 파일은 지우지 않음.
* [MD-025 AI 모델 카드 · 데이터 처리 고지](<wiki/MD-025-model-card.md>) - 서버의 모델 · 평가 수치 · 학습 데이터 · 외부 전송 여부를 한 문서로 내는 GET /models/card.
* [MD-026 긴 문서 구간 판정](<wiki/MD-026-long-doc-chunk-judge.md>) - 문서를 150자 구간으로 나눠 판정하고 가장 높은 등급을 씀. 공개 문서 오탐 때문에 기본 꺼짐(앞 1,500자만 판정).
* [MD-027 기밀 원본 지문](<wiki/MD-027-source-fingerprint.md>) - 승인된 기밀 원본의 해시만 보관하고, 새 문서가 많이 겹치면 최종 등급을 원본 등급까지 올림. 기본 꺼짐.
* [MD-028 영업비밀 정책 팩 (PoC)](<wiki/MD-028-trade-secret-pack.md>) - 공공 기준 대신 회사용 극비 · 대외비 · 일반으로 판정하는 정책 프로파일. 문서와 짧은 글만 받음.
* [MD-029 에이전트 등급 가드 (MCP 서버)](<wiki/MD-029-agent-grade-guard.md>) - AI 에이전트가 글을 밖으로 보내기 직전에 등급을 묻는 MCP 서버와 원문 없는 기록. 막지 않고 기록만 함.
* [MD-030 기관 세부기준 초안 자동 생성](<wiki/MD-030-criteria-draft.md>) - 기관 규정 문서를 읽어 호별 세부항목 초안 YAML과 검토표를 만드는 명령줄 도구. 승인 전에는 서버가 읽지 않음.
* [MD-031 공유폴더 변경분 증분 스캔](<wiki/MD-031-repo-incremental-scan.md>) - 파일서버 · NAS에서 새로 생기거나 바뀐 파일만 비동기 분류 큐에 넣는 /scans API. 기본 꺼짐.
* [MD-032 보존기간 규칙 초안 자동 생성](<wiki/MD-032-retention-draft.md>) - 기록관리기준표를 읽어 보존기간 규칙 초안과 검토표를 만들고 승인 · 판 비교까지 하는 명령줄 도구.
* [MD-033 정부 지침 ↔ 정책 파일 비교표](<wiki/MD-033-guideline-policy-diff.md>) - 정부 지침과 cso_policy.yaml의 문구 차이와, 바꾸면 다시 할 일을 표로 보여 주는 명령줄 도구. 정책은 고치지 않음.
* [MD-034 공개 자료 등록부 (O 제안)](<wiki/MD-034-public-registry.md>) - 이미 공표한 자료를 지문으로 등록해 두고, 많이 겹치는 S 문서에 O를 제안해 검토로 보냄. 등급은 바꾸지 않음. 기본 꺼짐.
* [MD-035 새 문서 범주 찾기](<wiki/MD-035-category-discovery.md>) - 분류체계 '해당 없음' 문서를 묶고 로컬 모델이 이름 초안을 지어 탐지기 초안으로 제안. 승인은 사람이. 기본 꺼짐.
* [MD-036 되돌릴 수 있는 가명화](<wiki/MD-036-reversible-pseudonym.md>) - 외부 AI로 보내기 전에 이름 · 번호를 토큰으로 바꾸고 답에서 되돌리는 안. 외부 LLM을 쓰려는 고객이 있을 때 착수.
* [MD-037 최소 웹 화면 (판정 · 검토)](<wiki/MD-037-minimal-web-ui.md>) - 브라우저에서 파일이나 주소를 넣어 등급을 보고 애매한 문서를 확정하는 /ui 화면. 기본 꺼짐.
* [MD-038 판정 근거 가림](<wiki/MD-038-evidence-redact.md>) - C 판정 근거 속 주민번호 · 이름 같은 값을 '유형 · 개수'로 바꿔 내보냄. 등급은 그대로. 기본 꺼짐.
* [MD-039 파일에 이미 붙은 라벨 읽기](<wiki/MD-039-existing-label-read.md>) - Office 파일의 Microsoft 보안 라벨을 읽어 판정과 다르면 검토로 보냄. 등급은 그대로. 기본 꺼짐.
* [MD-041 문서 표시 문구 검출 · 불일치 검토](<wiki/MD-041-doc-marking-detect.md>) - 문서에 찍힌 '대외비' · '비공개(n호)' 를 읽어 판정과 다르면 검토로 보냄. 등급은 그대로. 기본 켜짐.
* [MD-042 구간별 등급 · 부분공개 가림 사본](<wiki/MD-042-section-redacted-copy.md>) - 긴 문서의 구간별 등급 목록과, 민감한 구간만 가린 공개용 txt 사본(초안). 기본 꺼짐.
* [MD-043 망 등급 위반 경보](<wiki/MD-043-zone-violation-alert.md>) - 시스템 · 저장소마다 허용 등급을 두고 넘는 문서를 검토 · 위반 목록 · 웹훅으로 알림. 기본 꺼짐.
* [MD-044 비밀번호 · 암호키 탐지](<wiki/MD-044-secret-detector.md>) - 문서 · 짧은 글 속 비밀번호 · 개인키 · 접근키 · 토큰을 찾아 S 이상으로 올리고 값은 가림. 기본 켜짐.
* [MD-045 정책 · 모델 변경 영향 시뮬레이션](<wiki/MD-045-reclassify-simulate.md>) - 정책이나 모델을 바꾸기 전에 문서 일부를 저장 없이 다시 판정해 등급 이동 · 내려가는 문서를 리포트로 보여 줌. 기본 꺼짐.
* [MD-046 워드 작성 시점 등급 권고 애드인](<wiki/MD-046-office-grade-addin.md>) - Word 작업창에서 등급을 확인하고, 작성자가 확정한 등급을 서명과 함께 문서 속성에 남김. 기본 꺼짐.
* [MD-047 기준 관리 화면](<wiki/MD-047-criteria-admin-ui.md>) - 웹 화면에 세부기준 · 기준표 · 법/지침 문서를 넣어 초안을 만들고, 확인 · 승인 · 적용 · 되돌리기까지. 법/지침은 비교만.
* [MD-048 워드 애드인 접속 키 없애기](<wiki/MD-048-addin-keyless-auth.md>) - 직원이 키를 넣지 않게 PC 마다 출입증을 자동 발급하거나 윈도우 로그인으로 들어옴. 출입증은 애드인 기능만 엶.
* [MD-049 망분리용 워드 설치 프로그램](<wiki/MD-049-addin-offline-installer.md>) - 인터넷과 Microsoft 365 가 없는 기관의 Word 에 등급 확인을 까는 MSI. 화면과 판정은 MD-046 그대로.
* [MD-050 등급별 보호 조치 자동 연결](<wiki/MD-050-grade-protection-actions.md>) - 판정이 저장되면 규칙표대로 문서중앙화 · DRM 에 암호화 · 반출 금지를 요청하고, 켜기 전 사전 시험, 규칙이 바뀌면 바뀐 문서만 다시 적용. PoC 데모용 로컬 암호화 사본. 기본 꺼짐.
* [MD-040 사용자 PC 문서 수집 · 분류 에이전트](<wiki/MD-040-pc-endpoint-agent.md>) - 직원 PC 에서 바뀐 파일만 해시로 등급을 묻고 처음 보는 본문만 올려 판정, PC 목록 화면과 관리자 리포트에 보임. MD-049 설치 프로그램과 함께 배포. 기본 꺼짐.

# 하고 싶은 일로 찾기

| 알고 싶은 것 | 스펙 |
|---|---|
| 분류를 맡기고 나중에 결과 받기, 작업 큐, 콜백 | [MD-001](<wiki/MD-001-async-classify-api.md>) |
| 파일이나 다른 시스템에 등급 남기기, 라벨 서명 · 검증 | [MD-002](<wiki/MD-002-label-writeback.md>) |
| 왜 검토 대상인지, 사람이 등급을 바꾸고 승인하는 규칙 | [MD-003](<wiki/MD-003-triage-review.md>) |
| 고객의 업무분류 체계로 자동 분류 | [MD-004](<wiki/MD-004-taxonomy-classify-poc.md>) |
| 폴더 · 업무 코드마다 최소 등급 정하기 | [MD-005](<wiki/MD-005-business-grade-inherit.md>) |
| 정책 · 모델이 바뀐 뒤 다시 분류하기, 등급이 바뀐 이력 | [MD-006](<wiki/MD-006-policy-version-reclassify.md>) |
| 정책 · 모델을 바꾸기 전에 등급이 얼마나 바뀔지 미리 보기 | [MD-045](<wiki/MD-045-reclassify-simulate.md>) |
| 문서 ID로 지금 등급과 외부 AI 전송 가능 여부 보기 | [MD-007](<wiki/MD-007-grades-lookup-api.md>) |
| 짧은 글을 실시간으로 검사(프롬프트 · 붙여넣기 · DLP 연동) | [MD-014](<wiki/MD-014-text-classify-api.md>) |
| AI 에이전트가 밖으로 보내기 전에 등급 묻기, MCP | [MD-029](<wiki/MD-029-agent-grade-guard.md>) |
| 브라우저로 판정하고 검토하기, 주소(유튜브 등) 넣기 | [MD-037](<wiki/MD-037-minimal-web-ui.md>) |
| CAD 도면: DWG를 못 읽을 때, 변환기와 GPL 라이선스 | [MD-008](<wiki/MD-008-dwg-backend-adapter.md>) |
| CAD 도면: 표제란(도각) 읽기 | [MD-009](<wiki/MD-009-cad-titleblock-crop.md>) |
| CAD 도면: '대외비' · ITAR 표시 처리, 표시 단어 사전 | [MD-010](<wiki/MD-010-cad-markings.md>) |
| 압축파일 · 메일(첨부 포함)의 등급, 암호 압축 | [MD-011](<wiki/MD-011-container-recursive.md>) |
| 회의 · 통화 녹음 같은 음성 파일 | [MD-017](<wiki/MD-017-audio-classify.md>) |
| 기관 고유 장비 · 시설 사진 판정 보강 | [MD-022](<wiki/MD-022-image-fewshot-examples.md>) |
| 문서 뒤쪽 · 부록의 민감 내용을 놓치는 문제 | [MD-026](<wiki/MD-026-long-doc-chunk-judge.md>) |
| 기밀 문서를 고친 사본 · 발췌본 잡아내기 | [MD-027](<wiki/MD-027-source-fingerprint.md>) |
| 이미 공표한 자료가 S로 나온 것 바로잡기 | [MD-034](<wiki/MD-034-public-registry.md>) |
| 비슷한 문서를 묶어 검토 건수 줄이기 | [MD-013](<wiki/MD-013-similar-doc-clusters.md>) |
| 공유폴더(NAS)에서 바뀐 파일만 분류하기 | [MD-031](<wiki/MD-031-repo-incremental-scan.md>) |
| 문서가 기안문인지 계약서인지 유형 알아내기 | [MD-023](<wiki/MD-023-doc-type-pack.md>) |
| 고객이 새 문서유형을 직접 등록하기 | [MD-021](<wiki/MD-021-custom-detector-selfservice.md>) |
| '해당 없음'으로 쌓인 문서에서 새 유형 찾기 | [MD-035](<wiki/MD-035-category-discovery.md>) |
| 판정 근거에 개인정보 · 원문이 보이지 않게 하기 | [MD-038](<wiki/MD-038-evidence-redact.md>) |
| 외부 AI에 보낼 글의 이름 · 번호를 바꿨다가 되돌리기 | [MD-036](<wiki/MD-036-reversible-pseudonym.md>) |
| Word 에서 쓰는 중에 등급 확인하고 확정하기 | [MD-046](<wiki/MD-046-office-grade-addin.md>) |
| Microsoft 보안 라벨(Purview)과 판정 견주기 | [MD-039](<wiki/MD-039-existing-label-read.md>) |
| 문서에 찍힌 '대외비' 표시와 판정 견주기 | [MD-041](<wiki/MD-041-doc-marking-detect.md>) |
| 문서 어느 부분이 비공개인지 보기, 부분공개 사본 만들기 | [MD-042](<wiki/MD-042-section-redacted-copy.md>) |
| 인터넷망 · 공용 폴더에 높은 등급 문서가 있으면 알리기 | [MD-043](<wiki/MD-043-zone-violation-alert.md>) |
| 문서에 섞인 비밀번호 · API 키 찾기 | [MD-044](<wiki/MD-044-secret-detector.md>) |
| 기관 비공개 세부기준: 근거에 반영하기 | [MD-016](<wiki/MD-016-agency-criteria-overlay.md>), 초안 만들기는 [MD-030](<wiki/MD-030-criteria-draft.md>) |
| 보존기간 · 이관 · 폐기 권고 | [MD-024](<wiki/MD-024-retention-policy-output.md>), 규칙 초안 만들기는 [MD-032](<wiki/MD-032-retention-draft.md>) |
| 정부 지침이 바뀌었을 때 판정 기준의 어디가 다른지 보기 | [MD-033](<wiki/MD-033-guideline-policy-diff.md>) |
| 기준 문서를 화면에 넣어 확인 · 승인 · 적용 · 되돌리기 | [MD-047](<wiki/MD-047-criteria-admin-ui.md>) |
| 민간 회사 등급(극비 · 대외비 · 일반)으로 판정하기 | [MD-028](<wiki/MD-028-trade-secret-pack.md>) |
| 기록물 등록부의 공개 · 비공개 구분 점검 | [MD-012](<wiki/MD-012-registry-audit.md>) |
| 정보시스템 단위 등급 집계, N2SF, 보안성검토 리포트 | [MD-015](<wiki/MD-015-n2sf-system-report.md>) |
| Word 애드인을 전 직원에게 배포, 키 입력 없애기, 망분리 설치 | [MD-048](<wiki/MD-048-addin-keyless-auth.md>) · [MD-049](<wiki/MD-049-addin-offline-installer.md>) |
| 등급이 정해지면 암호화 · 반출 금지 같은 보호 조치 걸기, 규칙 사전 시험 | [MD-050](<wiki/MD-050-grade-protection-actions.md>) |
| 직원 PC 의 문서를 판정 범위에 넣기, PC별 결과 리포트 | [MD-040](<wiki/MD-040-pc-endpoint-agent.md>) |
| 보안성검토 · 조달 서류용 모델 정보와 외부 전송 고지 | [MD-025](<wiki/MD-025-model-card.md>) |
| 리눅스 GPU(vLLM) 서버에 설치, LoRA 변환 | [MD-019](<wiki/MD-019-inference-backend-vllm.md>) |
| 작은 모델을 앞에 둬 빠르게 하는 안을 왜 보류했나 | [MD-020](<wiki/MD-020-fast-cascade-shadow.md>) |

# 번호

* 다음 새 스펙은 **MD-052** 이다. 만들면 이 줄의 번호를 하나 올린다.
* MD-040 은 백로그에 잡아 둔 번호로 스펙을 만들었다(2026-12-31). MD-018 은 스펙 폴더가 없다.
* MD-050(등급별 보호 조치)은 백로그 시트에 처음에 MD-048 로 적혔던 것이다. 저장소의 MD-048(워드 애드인 키 없애기)과 겹쳐 2026-12-31 에 시트를 저장소 번호로 맞췄다. 그전에 쓴 스펙 문서의 '백로그 MD-048' 은 MD-050 을 뜻한다.
* MD-051 은 백로그에 잡아 둔 번호(폐쇄망 서버 설치 패키지, 시트의 옛 MD-049)로, 스펙이 아직 없다.

# 읽는 법 (에이전트용)

1. 위 목록에서 스펙을 고른다. 못 고르면 카드에서 낱말로 찾는다: `grep -ril "찾는 말" specs/wiki`
2. `wiki/` 카드에서 "언제 읽나"와 "핵심 결정"을 본다.
3. 자세한 내용은 카드에 이어진 `spec.md` → `plan.md` → `tasks.md` 순서로, 필요한 것만 연다. `spec-v2.md` 처럼 새 판이 있으면 카드가 가리키는 새 판을 먼저 본다.

카드는 요약이다. 내용이 다르면 원래 스펙이 맞다. 다만 파일 위치 · 이름 · 기본값은 카드를 쓸 때 코드에서 확인한 것이라, 구현 전에 쓴 `plan.md` 와 다를 수 있다. 그때는 코드를 본다. 진행 상태는 카드에 적지 않으니 원문에서 본다.

```bash
grep -m1 "상태\*\*" specs/MD-*/spec*.md
```

앞 번호 스펙은 구현이 끝났는데도 머리말이 `Draft` 로 남은 것이 있다. 그때는 `tasks.md` 의 체크를 본다.

# 새 스펙을 더할 때

1. `specs/MD-번호-이름/` 은 지금 구조 그대로 만든다.
2. 다른 카드를 본떠 `wiki/MD-번호-이름.md` 를 만든다. `tags` 에는 사람이 검색할 만한 말을 한글 · 영어로 넣는다.
3. 이 파일의 "스펙"에 한 줄, 필요하면 "하고 싶은 일로 찾기"에 한 줄을 더하고 "번호"의 다음 번호를 올린다.
4. 스펙의 목적이나 핵심 결정이 바뀌면 카드도 고친다.
