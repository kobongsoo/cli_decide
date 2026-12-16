# Implementation Plan: MD-010 CAD 표시 신호 구조화

- **Spec**: `specs/MD-010-cad-markings/spec.md` · **기준 커밋**: `ea75986`

## Summary
워커에 다음 두 함수를 추가한다.
- `extract_markings(meta, texts, keywords)`: 흩어진 신호를 모은다.
- `extract_xrefs(doc)`: xref 경로를 뽑는다.

키워드는 서버가 정책에서 읽어 워커 인자(JSON 파일 경로)로 넘긴다. `build_llm_text()`에 표시 신호 절을 넣고, 분류기 근거에 요약을 붙인다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad`(ezdxf), 서버는 Python 3.9
- **Primary Dependencies**: ezdxf(`doc.blocks`의 `block.block.is_xref`, `xref_path`)
- **Testing**: unittest. ezdxf로 시험 DXF를 만들어 markings를 검증하고, 기존 `tests/test_cad.py`로 회귀를 확인한다.

## Constitution Check
- [x] 정책 주도: `CAD_MARKING_KEYWORDS`를 cso_policy.yaml에 둔다.
- [x] CAD_RULES의 "표시만으로 정하지 않음" 규칙을 유지한다.
- [x] 주석 관례를 따른다.

## Project Structure
```
moai_decide/config/cso_policy.yaml        # CAD_MARKING_KEYWORDS
moai_decide/src/policy/policy_loader.py   # cad_marking_keywords 속성
moai_decide/src/cad/cad_worker.py         # extract_xrefs(), extract_markings(), build_llm_text에 [표시 신호], --marking-keywords 인자
moai_decide/src/cad/cad_extractor.py      # 키워드 임시 JSON 전달
moai_decide/src/cad/cad_classifier.py     # rationale에 markings 요약
moai_decide/tests/test_cad_markings.py    # (신규)
```

## Phase 0: Research
- **결정 1**: 키워드 일치 방식
  - 영문: 정규식 `\b` 경계
  - 한국어: 공백·기호 경계로 통일
- **결정 2**: markings는 판정 입력 글에 넣되, "표시 신호는 참고하고 내용으로 판단" 안내를 함께 붙인다.

## Phase 1: Design
- **llm_text 절 예시**
```
[표시 신호] (참고용 — 표시만으로 등급을 정하지 않음)
- 레이어: ITAR_CONTROLLED
- 블록 속성: SECURITY=대외비
- 외부 참조: \\server\defense\missile_assy.dwg
```
- **quickstart**: 시험 DXF 생성 → 분류 → 응답 detail과 `cad_viewer`로 확인

## Complexity Tracking
해당 없음.

## 위험과 대책
- 입력 글이 길어져 `MAX_DOC_CHARS`(1500)에서 잘릴 수 있다. 표시 신호 절을 앞쪽에 두고 최대 10줄로 제한한다.
