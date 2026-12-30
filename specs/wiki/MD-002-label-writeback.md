---
type: Spec
title: "MD-002 등급 라벨 내보내기 · 사본 기록"
description: 분류 결과를 서명된 라벨 묶음(moai.label/v1)으로 내보내고, 원본은 그대로 둔 채 사본 속성이나 보조 꼬리표(ADS · 사이드카)로 등급을 남기며, 본문 해시로 라벨을 다시 찾는 기능.
resource: ../MD-002-label-writeback/spec.md
sources:
- id: s1
  resource: ../MD-002-label-writeback/spec.md
  title: MD-002-label-writeback spec.md
tags:
- 등급 라벨
- 라벨 서명
- 메타데이터 기록
- 사본
- 꼬리표
- 사이드카
- 해시 조회
- 반출
- label
- ADS
- sidecar
- content_sha256
- XMP
---

# 언제 읽나

* 다른 시스템에 등급을 서명과 함께 넘길 때
* 파일에 등급을 남기고 싶은데 원본을 고쳐도 되는지 볼 때
* 꼬리표가 사라진 파일의 등급을 다시 찾을 때
* 라벨 검증이 `content_mismatch` · `stale` 로 나온 이유를 볼 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `GET /label/{request_id}` | API. 서명된 라벨 묶음 | `moai_decide/src/server/app.py` |
| `GET /label/by-hash/{sha256}` | API. 본문 해시로 라벨 찾기 | `moai_decide/src/server/app.py` |
| `POST /label/verify` · `POST /label/apply` | API. 검증 · 사본이나 꼬리표 기록 | `moai_decide/src/server/app.py` |
| `build_label_bundle` · `sign_bundle` · `verify_bundle` | 묶음 만들기 · 서명 · 검사 | `moai_decide/src/label/bundle.py` |
| `write_copy` · `detect_protected` | 사본 속성 기록 · 암호나 DRM 확인 | `moai_decide/src/label/writer.py` |
| `choose_tag_mode` · `write_tag` · `read_tag` | 꼬리표 방식 고르기 · 쓰기 · 읽기 | `moai_decide/src/label/tag.py` |
| `find_by_hash` | 본문 해시로 결과 찾기 | `moai_decide/src/server/result_store.py` |
| `LABEL` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본은 꺼짐(`LABEL.ENABLED: false`)이다. 서명 키(`KEYS`)도 넣어야 열리고, 없으면 503 이다.
* 원본 본문은 절대 고치지 않는다. 서명 · DRM · 해시가 깨질 수 있어서다. docx · xlsx · pptx · pdf 는 출력 폴더의 사본에만 속성을 넣는다.
* 등급의 기준은 DB 다. 파일에 붙는 꼬리표는 저장 · 메일 · USB 이동으로 사라질 수 있는 참고용이고, 값이 다르면 DB 가 이긴다.
* 사본을 못 만드는 형식(hwp · dwg 등)과 보호된 파일은 꼬리표만 쓴다. `TAG_MODE: auto` 는 서버가 윈도우이고 NTFS 면 ADS, 아니면 사이드카 파일이다.
* 라벨에 본문 해시를 넣어 함께 서명한다. 다른 파일의 꼬리표를 옮겨 붙이면 `content_mismatch` 로 잡힌다.
* 내용이 한 바이트라도 바뀌면 해시 조회는 404(재분류 필요)다. 예전 등급을 새 내용에 쓰지 않기 위해서다.
* 서명은 HMAC-SHA256 이고 묶음에 키 id 를 넣는다. 키를 바꿔도 예전 키를 남겨 두면 예전 라벨이 검증된다.

# 문서

* [spec](<../MD-002-label-writeback/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-002-label-writeback/plan.md>) - 설계 결정과 라벨 묶음 예시
* [tasks](<../MD-002-label-writeback/tasks.md>) - 작업 목록, 윈도우 꼬리표 시험 항목
* [등급라벨 사용설명서](<../MD-002-label-writeback/등급라벨_사용설명서_20261216.md>) - 켜는 법, 필드 표, 서명 검증, 반출 안내

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 콜백 본문에 라벨을 실음
* [MD-003 트리아지 · 검토](<MD-003-triage-review.md>) - 사람이 정한 등급이 라벨에 들어감
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 라벨의 `policy_version`
* [MD-027 원본 지문](<MD-027-source-fingerprint.md>) - 내용이 조금 바뀐 파생본 찾기
