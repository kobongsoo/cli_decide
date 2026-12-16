# Implementation Plan: MD-011 압축파일·이메일 재귀 분류

- **Spec**: `specs/MD-011-container-recursive/spec.md` · **기준 커밋**: `ea75986`

## Summary
`src/loader/container_loader.py`를 새로 만든다. 이 모듈은 안전하게 풀어서 하위 항목 목록을 만든다. `app.py`의 `_classify_dispatch` 앞단에 컨테이너 분기 `_classify_container()`를 추가하고, 하위 항목마다 `ClassifyRequest`를 만들어 재귀 호출한다.

## Technical Context
- **Language/Version**: Python 3.9
- **Primary Dependencies**
  - 1단계: zipfile·email(표준), extract-msg(msg)
  - 2단계: py7zr(7z)
- **Testing**: unittest
  - 합성 zip, eml, msg 픽스처를 쓴다.
  - 악성 시험 파일(압축 폭탄 축소판, zip slip, 암호 zip)을 만든다.

## Constitution Check
- [x] 설정 주도: `CONTAINER` 섹션(ENABLED, MAX_DEPTH, MAX_ITEMS, MAX_TOTAL_MB, MAX_RATIO, ENCRYPTED_AS, TMP_DIR)
- [x] security.py: 입력 경로 검사 재사용. 하위 항목은 서버 작업 폴더 안 경로라 `ALLOWED_LOCAL_DIRS`에 작업 폴더를 내부 허용한다.
- [x] logits 확률 유지: 하위 결과는 그대로 둔다.

## Project Structure
```
moai_decide/src/loader/container_loader.py   # (신규) detect_container(), safe_extract_zip(), parse_eml(), parse_msg()
moai_decide/src/server/app.py                # _classify_container(), 재귀 깊이 인자, 최고 등급 승계
moai_decide/src/server/schemas.py            # SourceType 감지 보조, ClassifyResult.children/partial
moai_decide/src/server/security.py           # 컨테이너 작업 폴더 내부 경로 허용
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

## Phase 1: Design
- **응답 예시**
```json
"result": {"code":"C","label":"critical","confidence":0.88,
  "rationale":{"primary_reason":"하위 항목 photo.jpg 가 C(2호) — 컨테이너 최고 등급 승계"},
  "children":[{"name":"a.hwpx","code":"O"},{"name":"b.docx","code":"S"},{"name":"photo.jpg","code":"C"}],
  "partial":false}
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
- 대형 메일 첨부가 많으면 처리 시간이 늘어난다. MD-001 비동기 경로를 권장하고, 동기 요청은 `MAX_ITEMS`를 작게 둔다.
