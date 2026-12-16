# Implementation Plan: MD-002 등급 라벨 내보내기와 사본 기록

- **Spec**: `specs/MD-002-label-writeback/spec.md` · **기준 커밋**: `ea75986`

## Summary
`moai_decide/src/label/` 패키지를 신설한다. `bundle.py`가 결과 행으로 라벨 묶음을 만들고 서명하며, `writer.py`가 사본을, `tag.py`가 보조 꼬리표(NTFS ADS 우선, 사이드카 대체)를 만든다. API는 app.py에 4개를 추가한다(`/label/by-hash` 포함). 등급의 기준값은 DB(문서 ID·본문 해시)이고 파일 꼬리표는 힌트다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**: hmac/hashlib(표준), python-docx·openpyxl·python-pptx(사본 속성), pikepdf(PDF XMP) — 2단계만
- **Storage**: result_store 결과 행 재사용 + `content_sha256` 컬럼·색인 추가(기존 DB 자동 ALTER, 기존 행은 NULL), 서명 키는 settings `LABEL.KEYS`(id→secret)
- **Testing**: unittest — 묶음 스키마·서명·변조 검출, 사본 생성 후 원본 해시 비교, 형식별 속성 읽기, 해시 조회. ADS 시험은 윈도우에서만 돌고 그 밖에서는 skip(`@unittest.skipUnless(os.name == 'nt')`), 꼬리표 방식 선택 로직은 가짜 파일시스템 판정으로 모든 OS에서 시험. 실제 프로그램(한글·AutoCAD·Word·백신·문서중앙화) 생존 시험은 수동 시험표로 한다.

## Constitution Check
- [x] 설정 주도: `LABEL`(ENABLED, ACTIVE_KEY_ID, KEYS, OUTPUT_DIR, APPLY_FORMATS, TAG_MODE=auto|ads|sidecar|off, ADS_STREAM_NAME=moai.label)
- [x] security.py: 출력 폴더 허용 검사
- [x] logits 확률 유지: probs 그대로 묶음에

## Project Structure
```
moai_decide/src/label/__init__.py
moai_decide/src/label/bundle.py       # build_label_bundle(), sign(), verify()
moai_decide/src/label/writer.py       # write_copy_office(), write_copy_pdf()
moai_decide/src/label/tag.py          # choose_tag_mode(), write_ads(), read_ads(), write_sidecar(), read_tag()
moai_decide/src/server/app.py         # GET /label/{request_id}, GET /label/by-hash/{sha256}, POST /label/verify, POST /label/apply
moai_decide/src/server/result_store.py # content_sha256 컬럼·색인, find_by_hash()
moai_decide/src/server/schemas.py     # LabelBundle, ApplyRequest, ApplyResult
moai_decide/src/server/callback.py    # (MD-001) 콜백 본문에 라벨 포함
moai_decide/config/settings.yaml      # LABEL 섹션
moai_decide/tests/test_label.py       # (신규)
```

## Phase 0: Research
- **결정 1**: 서명은 정렬 JSON(canonical) 위 HMAC-SHA256. **대안**: 비대칭 서명 → 키 배포 복잡(2단계 검토).
- **결정 2**: Office 속성은 custom.xml 사용자 정의 속성. 기존 보안 라벨(MSIP_Label_*)은 건드리지 않는다.
- **결정 3**: HWPX 내부 기록은 범위 밖(한컴 뷰어 호환 미검증). HWP 5.0 `HwpSummaryInformation`, DWG `DWGPROPS` 사용자 정의 속성도 칸은 있지만 안전한 쓰기 라이브러리가 없어(DWG는 ODA SDK 유료·LibreDWG 쓰기 불안정) 범위 밖으로 둔다.
- **결정 4**: 속성을 넣을 수 없는 형식의 보조 꼬리표는 **NTFS ADS(`<파일>:moai.label`) 우선, 사이드카 대체**. 근거: 탐색기에 보이지 않아 실수로 지울 위험이 적고, 본문 바이트·해시가 그대로이며, NTFS끼리 복사·이동에 따라간다(선례: 윈도우 `Zone.Identifier`). **대안**: 사이드카만 → 보이는 별도 파일이라 쉽게 떨어짐. **한계**: 편집 후 저장, FAT/exFAT USB, 메일, zip, 웹 업로드, 문서중앙화 업로드에서 사라질 수 있고 백신이 경고할 수 있음 → 결정 5로 보완.
- **결정 5**: 라벨 묶음에 `content_sha256`(본문 해시)을 넣어 서명하고, result_store에 해시 색인을 둔다. 꼬리표가 사라져도 `GET /label/by-hash`로 복원하고, 다른 파일의 꼬리표를 옮겨 붙이면 해시 불일치로 잡는다. 꼬리표와 DB 값이 다르면 DB가 이긴다.
- **결정 6**: ADS 쓰기는 파이썬 `open(path + ':' + stream, 'wb')`(윈도우 전용). 쓰기 전후로 기본 스트림 sha256을 비교한다. 서버가 윈도우가 아니면 auto는 사이드카로 대신한다(윈도우 에이전트·SMB 경유 ADS 쓰기는 2단계 검토).

## Phase 1: Design
- **라벨 묶음 예시**
```json
{"schema":"moai.label/v1","doc_id":"DOC-123","content_sha256":"9f2c…","grade":"S","label":"secure","policy_item":"5~8",
 "estimated_item":"6","probs":{"critical":0.03,"secure":0.91,"open":0.06},
 "policy_version":"sha256:ab12…","engine_version":"moai_decide 0.4 / qwen35-4b-lora",
 "decided_at":"2026-12-17T09:00:00+09:00","key_id":"k1","signature":"…"}
```
- **quickstart**: 분류 → `GET /label/{request_id}` → `POST /label/verify` → (2단계) `POST /label/apply {request_id, copy:true}` → 꼬리표가 사라진 파일은 `GET /label/by-hash/{sha256}`
- **꼬리표 방식 선택(auto)**: 형식이 APPLY_FORMATS 안이고 DRM 아님 → 사본 기록 / 그 밖 → 윈도우·NTFS면 ADS → 실패 시 사이드카(fallback_reason 기록)
- **verify(경로)**: 꼬리표 읽기(ADS → 사이드카 순) → 서명 검사 → `content_sha256` 대 실제 본문 해시 → DB 최신 라벨과 비교(다르면 `stale`)

## Complexity Tracking
해당 없음.

## 위험과 대책
- Office 라이브러리 저장 시 서식 손실 → 속성만 바꾸는 저수준 zip 편집(custom.xml 교체)으로 구현 검토.
- ADS가 예상보다 자주 사라짐(일반 저장도 바꿔치기 저장) → 기준값은 DB, ADS는 힌트로만 쓰고 생존 시험표 결과를 연동 문서에 공개.
- 백신·EDR·DLP가 ADS를 의심 → `TAG_MODE=sidecar|off`로 끌 수 있게 하고, 스트림 이름·내용(JSON뿐)을 공개해 보안 점검에 대비.
- 같은 본문 해시를 여러 doc_id가 공유(복사본) → by-hash는 목록을 돌려주고 최신 판정을 맨 앞에 둔다.
