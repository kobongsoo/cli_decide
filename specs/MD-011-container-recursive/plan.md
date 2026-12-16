# Implementation Plan: MD-011 압축파일·이메일 재귀 분류

- **Spec**: `specs/MD-011-container-recursive/spec.md` · **기준 커밋**: `ea75986`

## Summary
`src/loader/container_loader.py`를 새로 만든다. 이 모듈은 안전하게 풀어서 하위 항목 목록을 만든다. `app.py`의 `_classify_dispatch` 앞단에 컨테이너 분기 `_classify_container()`를 추가하고, 하위 항목마다 `ClassifyRequest`를 만들어 재귀 호출한다. 감지 때 zip 형식 문서(OOXML·ODF·hwpx·FCStd·3MF)는 문서 표지로 걸러 기존 경로로 보낸다. 결과는 최고 등급 + noisy-OR 확률로 합치고, 하위 검토·partial·암호는 MD-003 검토로 올린다. 같은 sha256 항목은 한 번만 분류한다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**
  - 1단계: zipfile·email(표준), extract-msg(msg), tnefparse(winmail.dat)
  - 2단계: py7zr(7z)
- **Testing**: unittest
  - 합성 zip, eml, msg 픽스처를 쓴다.
  - 악성 시험 파일(압축 폭탄 축소판, zip slip, 암호 zip)을 만든다.

## Constitution Check
- [x] 설정 주도: `CONTAINER` 섹션(ENABLED, MAX_DEPTH, MAX_ITEMS, SYNC_MAX_ITEMS, MAX_TOTAL_MB, MAX_RATIO, ENCRYPTED_AS, INLINE_IMAGE_MIN_KB, DOCUMENT_ZIP_MARKERS, TMP_DIR)
- [x] security.py: 입력 경로 검사 재사용. 하위 항목은 서버 작업 폴더 안 경로라 `ALLOWED_LOCAL_DIRS`에 작업 폴더를 내부 허용한다.
- [x] logits 확률 유지: 하위 결과는 그대로 두고, 겉 확률은 하위 확률을 noisy-OR로 합친다(새로 판정하지 않음).
- [x] 과소 분류 위험 원칙(MD-003): 못 본 내용(partial·암호)이 있으면 자동 확정하지 않는다.

## Project Structure
```
moai_decide/src/loader/container_loader.py   # (신규) detect_container(), safe_extract_zip(), parse_eml(), parse_msg()
moai_decide/src/server/app.py                # _classify_container(), 재귀 깊이 인자, 최고 등급 승계
moai_decide/src/server/schemas.py            # SourceType 감지 보조, ClassifyResult.children/partial
moai_decide/src/server/security.py           # 컨테이너 작업 폴더 내부 경로 허용
moai_decide/src/server/triage.py             # (MD-003) container_partial · container_encrypted, 하위 검토 올리기
moai_decide/src/label/writer.py              # (MD-002) 컨테이너는 겉 파일만, 내부 항목 기록 안 함
moai_decide/config/settings.yaml             # CONTAINER
moai_decide/requirements.txt                 # extract-msg (py7zr는 2단계)
moai_decide/tests/test_container.py          # (신규)
```

## Phase 0: Research
- **결정 1**: zip slip 방어
  - 각 항목 경로를 정규화한 뒤 작업 폴더 접두인지 확인한다.
  - 절대 경로와 `..`가 들어간 경로는 거부한다.
- **결정 2**: 압축 폭탄 방어. 풀기 전에 선언 크기 합계와 압축비를 검사하고, 푸는 중에도 실제 바이트를 센다.
- **결정 3**: rar는 unrar 라이선스 제약으로 제외한다(문서화).
- **결정 4 (2차)**: zip 형식 문서 판별 = zip 중앙 디렉터리 이름 목록만 읽어(풀지 않음) 표지 검사. 순서 ① `[Content_Types].xml` → OOXML ② `mimetype` 항목(내용 `application/vnd.oasis…`·`application/hwp+zip`) → ODF·hwpx ③ `Document.xml` + `GuiDocument.xml` → FCStd ④ `3D/3dmodel.model` → 3MF. 하나라도 맞으면 문서. **근거**: 매직 바이트는 모두 `PK`라 구분 불가, 이름 목록 읽기는 빠르고 안전(압축 폭탄 영향 없음). 확장자와 표지가 다르면 표지를 믿고 근거에 불일치를 적는다.
- **결정 5 (2차)**: 겉 확률 = noisy-OR. P(C)=1−Π(1−P_i(C)), P(S 이상)=1−Π(1−(P_i(S)+P_i(C))). **근거**: 항목들이 독립일 때 "하나라도 해당"할 확률이며, 항목이 많을수록 위험이 커지는 직관과 맞다. **대안**: 최대값 — 낮은 확률이 여러 개 모인 위험을 놓침(기각), 평균 — 위험을 희석(기각). 항목 수가 아주 많으면 확률이 1에 가까워져 검토가 늘 수 있음 → 검토 폭증 시 `COMBINE_MIN_P`(기본 0.02, 이 미만 항목은 합치기에서 뺌)로 조정.
- **결정 6 (2차)**: 중복 제거는 요청 안에서만(sha256 → 결과 캐시). 요청 사이 캐시는 MD-006 정책 지문과 엮여야 하므로 이번 범위 밖.
- **결정 7 (2차)**: 인라인 이미지는 `Content-ID`로 본문에서 참조되고 크기 < 20KB면 건너뜀(서명 로고·아이콘). 본문에 붙인 캡처는 대개 20KB 이상이라 분류된다. TNEF는 tnefparse(순수 파이썬)로 연다.

## Phase 1: Design
- **응답 예시**
```json
"result": {"code":"C","label":"critical","confidence":0.88,
  "rationale":{"primary_reason":"하위 항목 photo.jpg 가 C(2호) — 컨테이너 최고 등급 승계"},
  "probs_combined":{"C":0.91,"S":0.97},
  "children":[{"name":"a.hwpx","code":"O"},{"name":"b.docx","code":"S"},{"name":"photo.jpg","code":"C"},
              {"name":"photo_copy.jpg","code":"C","dedup_of":"photo.jpg"}],
  "partial":false, "review_status":"auto_confirmed"}
```
- **quickstart**
  1. 시험 zip을 만든다.
  2. curl로 분류한다.
  3. children과 등급 승계를 확인한다.
  4. 악성 시험 파일 3종을 돌린다.

## Complexity Tracking
| 추가 복잡도 | 이유 | 대안을 버린 이유 |
|---|---|---|
| 재귀 분류 | 컨테이너 안에 다양한 형식이 섞임 | 컨테이너 전체를 한 글로 합치면 이미지·CAD 판정 불가 |

## 위험과 대책
- 대형 메일 첨부가 많으면 처리 시간이 늘어난다. MD-001 비동기 경로를 권장하고, 동기 요청은 `SYNC_MAX_ITEMS`(기본 10)를 넘으면 비동기 안내.
- zip 형식 문서 오인 → 결정 4 표지 검사 + SC-003 회귀 시험(문서 평가셋 그대로).
- noisy-OR로 항목 많은 컨테이너의 검토 폭증 → `COMBINE_MIN_P`, statistics에서 `underclass_risk_c` 중 컨테이너 비율 감시.
- TNEF·첨부 메일 등 메일 변종 → 실제 사내 메일 샘플(Outlook·웹메일 각 5건)로 확인.
