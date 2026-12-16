# Implementation Plan: MD-010 CAD 표시 신호 구조화

- **Spec**: `specs/MD-010-cad-markings/spec.md` · **기준 커밋**: `ea75986`

## Summary
워커에 다음 두 함수를 추가한다.
- `extract_markings(meta, texts, keywords)`: 흩어진 신호를 모은다.
- `extract_xrefs(doc)`: xref 경로를 뽑는다.

키워드(등급·review 포함)와 부정어는 서버가 정책에서 읽어 워커 인자(JSON 파일 경로)로 넘긴다. `build_llm_text()`는 `[표시 신호]` → `[표제란 영역 글]`(MD-009) → `[도면 글]` 순서와 절별 몫으로 판정 글을 조립하고, 분류기는 근거에 요약을 붙이며 marking_grade > 최종 등급이면 MD-003에 검토 사유를 넘긴다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad`(ezdxf), 서버는 Python 3.9
- **Primary Dependencies**: ezdxf(`doc.blocks`의 `block.block.is_xref`, `xref_path`)
- **Testing**: unittest. ezdxf로 시험 DXF를 만들어 markings를 검증하고, 기존 `tests/test_cad.py`로 회귀를 확인한다.

## Constitution Check
- [x] 정책 주도: `CAD_MARKING_KEYWORDS`(word·grade·review), `CAD_MARKING_NEGATIONS`, `CAD_MARKING_NEGATION_WINDOW`를 cso_policy.yaml에, 글 몫은 settings `CAD.TEXT_BUDGET`에 둔다.
- [x] CAD_RULES의 "표시만으로 정하지 않음" 규칙을 유지한다.
- [x] 주석 관례를 따른다.

## Project Structure
```
moai_decide/config/cso_policy.yaml        # CAD_MARKING_KEYWORDS
moai_decide/src/policy/policy_loader.py   # cad_marking_keywords 속성
moai_decide/src/cad/cad_worker.py         # extract_xrefs(), extract_markings(), build_llm_text에 [표시 신호], --marking-keywords 인자
moai_decide/src/cad/cad_extractor.py      # 키워드 임시 JSON 전달
moai_decide/src/cad/cad_classifier.py     # rationale에 markings 요약, marking_grade 전달
moai_decide/src/server/triage.py          # (MD-003) marking_not_supported 사유
moai_decide/tests/test_cad_markings.py    # (신규)
```

## Phase 0: Research
- **결정 1**: 키워드 일치 방식
  - 영문: 정규식 `\b` 경계
  - 한국어: 공백·기호 경계로 통일
- **결정 2**: markings는 판정 입력 글에 넣되, "표시 신호는 참고하고 내용으로 판단" 안내를 함께 붙인다.
- **결정 3 (2차)**: "표시만으로 올리지 않음"은 유지하되, 그 결과 표시 등급보다 낮게 판정되면 **사람 검토**로 보낸다(`marking_not_supported`). **근거**: 템플릿 표시인지 진짜 대외비인지 AI가 가리기 어렵고, 틀리면 과소 분류(유출) 쪽이다. **대안**: 표시면 무조건 상향 → 템플릿 표시로 과잉 분류 폭증(기각), 근거 문구만 → 위험한 문서가 그냥 지나감(기각).
- **결정 4 (2차)**: 판정 글 조립 순서 = 표시 신호(300자) → 표제란 영역 글(600자) → 도면 글(나머지). **근거**: 표시 신호는 짧고 판정 영향이 가장 크다, 표제란은 그다음. 남은 몫을 넘겨 짧은 도면에서는 낭비가 없다. MD-009 US0과 같은 함수에서 조립해 두 스펙이 따로 앞자리를 다투지 않게 한다.
- **결정 5 (2차)**: 부정어는 키워드 앞 6자·뒤 12자 창에서 찾는다("대외비 아님", "비밀 해제", "NOT CLASSIFIED"). 영문 접두 부정(UNCLASSIFIED)은 단어 경계로 이미 걸리지 않는다. 긍정·부정이 함께 있으면 긍정을 남긴다(보수적).

## Phase 1: Design
- **llm_text 조립 예시**
```
[표시 신호] (참고용 — 표시만으로 등급을 정하지 않음)
- 레이어: ITAR_CONTROLLED (C)
- 블록 속성: SECURITY=대외비 (C)
- 외부 참조: \\server\defense\missile_assy.dwg
- (부정) 대외비 아님 — 메모
[표제란 영역 글]
DWG_NO: C-09 · 작성: ○○설계팀 · 대외비
[도면 글]
벙커 단면 A-A · 철근 D19 @200 · …
```
- **정책 예시**
```yaml
CAD_MARKING_KEYWORDS:
  - {word: 대외비, grade: C}
  - {word: ITAR, grade: C}
  - {word: 내부용, grade: S}
  - {word: CONFIDENTIAL, grade: S, review: false}   # 회사 템플릿에 늘 붙는 표시면 검토 연동 끔
CAD_MARKING_NEGATIONS: [아님, 아니, 해제, 해지, 공개 가능, 공개가능, 제외, 비해당, NOT, DECLASSIFIED, NON-, NO]
CAD_MARKING_NEGATION_WINDOW: {before: 6, after: 12}
```
- **quickstart**: 시험 DXF 생성 → 분류 → 응답 detail과 `cad_viewer`로 확인

## Complexity Tracking
해당 없음.

## 위험과 대책
- 입력 글이 길어져 `MAX_DOC_CHARS`(1500)에서 잘릴 수 있다 → 절별 몫(표시 300·표제란 600)과 순서로 조립(결정 4).
- 템플릿 표시가 모든 도면에 붙어 검토 폭증 → 키워드별 `review: false`, statistics에서 `marking_not_supported` 건수 감시.
- 부정어 창이 넓으면 다른 문장의 부정어를 잘못 잡음 → 창은 같은 글(엔터티) 안으로 한정, 시험 글 40개로 확인(SC-003).
