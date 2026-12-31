---
type: Spec
title: "MD-040 사용자 PC 문서 수집 · 분류 에이전트"
description: 직원 PC 의 지정 폴더에서 바뀐 파일만 골라 sha256 으로 서버에 등급을 묻고, 처음 보는 본문만 올려 판정을 맡긴 뒤 PC 목록 화면에 보임. 파일 이름 · 경로는 보내지 않음. 기본 꺼짐.
resource: ../MD-040-pc-endpoint-agent/spec-v2.md
sources:
- id: s1
  resource: ../MD-040-pc-endpoint-agent/spec-v2.md
  title: MD-040-pc-endpoint-agent spec-v2.md
tags:
- PC 에이전트
- 엔드포인트
- 사용자 PC
- 바탕화면 문서
- 내 문서
- PC 문서 판정
- 변경분
- 해시 조회
- 업로드 판정
- endpoint agent
- desktop scan
- sha256 lookup
- PC_AGENT
---

# 언제 읽나

* 직원 PC 의 문서를 판정 범위에 넣는 방법을 볼 때
* 해시로 등급 묻기 · 업로드 판정 API 를 볼 때
* PC 등록 · 최소 권한 · 배포 방법을 볼 때

# 핵심 결정

* PC 에이전트는 (경로, 수정시각, 크기) 스냅샷이 바뀐 파일만 해시를 계산한다(MD-031 스냅샷 로직 이식).
* 서버에 해시로 등급 묻는 API 와 PC 업로드 판정 API 를 새로 둔다. 업로드 파일은 판정 뒤 지운다.
* 같은 본문은 한 번만 올리고, 이미 판정된 본문은 올리지 않는다.
* 파일 이름 · 경로는 서버로 보내지 않는다. 서버 문서 ID 는 PC 별 무작위 값.
* PC 등록은 MD-048 출입증 방식, 출입증은 해시 조회 · 업로드 · 자기 결과 조회 · 목록 알리기만. 워드 애드인 출입증과 서로 바꿔 쓸 수 없음.
* 1단계는 윈도우, 파이썬 단일 실행 파일 + 작업 스케줄러. 파일 라벨 쓰기는 2단계.
* 배포는 MD-049 MSI 의 선택 구성 요소(v2 확정). 설치할 때 `ADDLOCAL=PcAgent` 로 고름. PowerShell 설치는 만들지 않음.
* 결과는 직원 PC 목록 화면과 관리자 리포트 둘 다(v2 확정). PC 가 스캔마다 목록 요약을 알리고, 리포트에 파일 이름은 REPORT_FILE_NAMES 일 때만, 경로는 보내지 않음.
* API : `/agent/enroll` · `session` · `grades/by-hash` · `upload` · `jobs/{id}` · `inventory`(PC 출입증), `/agent/report` · 화면 `/ui/agents`(관리자 키). 설정은 `PC_AGENT`.
* 직원 화면은 포트를 열지 않는 HTML 파일 한 장. 출입증은 윈도우 DPAPI 로 암호화해 보관.

# 문서

* [spec-v2](<../MD-040-pc-endpoint-agent/spec-v2.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준, 지금 상태(머리말) — 새 판
* [spec](<../MD-040-pc-endpoint-agent/spec.md>) - 1판
* [plan-v2](<../MD-040-pc-endpoint-agent/plan-v2.md>) - 결정과 고치는 곳
* [tasks-v2](<../MD-040-pc-endpoint-agent/tasks-v2.md>) - 작업 목록
* [사용설명서](<../MD-040-pc-endpoint-agent/PC에이전트_사용설명서_20261231.md>) - 서버 켜기 · 설치 명령 · 화면 보는 법
* [평가보고서](<../MD-040-pc-endpoint-agent/PC에이전트_평가보고서_20261231.md>) - 측정값, 스펙과 다르게 한 것, 남은 일

# 관련 스펙

* [MD-031 저장소 변경분 스캔](<MD-031-repo-incremental-scan.md>) - 스냅샷 로직
* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 판정 작업 큐
* [MD-048 워드 애드인 접속 키 없애기](<MD-048-addin-keyless-auth.md>) - PC 출입증
* [MD-049 망분리용 워드 설치 프로그램](<MD-049-addin-offline-installer.md>) - 설치 파일 묶기 후보
* [MD-002 등급 라벨](<MD-002-label-writeback.md>) - 2단계 라벨 쓰기
