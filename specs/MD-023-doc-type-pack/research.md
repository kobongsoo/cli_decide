# Research: MD-023 문서유형 팩 — 유형 목록 · 묶음 설계 · 구현 결정

- **작성일**: 2026-12-21 · **기준**: spec-v2.md (Clarifications 2026-12-21 확정) · tasks-v2.md T002
- **결과 파일**: `moai_decide/config/taxonomies/doc_types_public.yaml` (VERSION `2026.12-draft`)

## 1. 유형 목록 · 묶음 (1단계)

범위: 공공 행정 유형 + 시험평가 보고서 (확정). 도면은 CAD 고정, 시방서 등 다른 방산 유형 · 이미지 예시 유형은 2단계.
한 단계 보기 상한 10개(최상위는 '해당 없음' 포함) → 묶음 7개 (+NONE = 8), 묶음당 3~6개, 사용 중인 유형 27개.

| 묶음 (ID) | 유형 (ID) | 등급 힌트 |
|---|---|---|
| 행정 · 공문 (grp_admin) | 기안문(draft_document) · 시행문 · 공문(official_letter) · 업무 보고서(work_report) · 회의록(meeting_minutes) · 계획서(plan_document) | — |
| 계약 · 조달 (grp_contract) | 입찰 공고 · RFP(bid_notice) · 입찰 제안서(bid_proposal) · 입찰 평가표(bid_evaluation) · 견적서(quotation) · 계약서(contract) · 검수 · 준공 확인서(inspection_report) | bid_notice O · bid_evaluation S |
| 인사 (grp_personnel) | 인사기록(personnel_record) · 인사평가(personnel_evaluation) · 징계 · 감찰(disciplinary_record) · 채용 서류(recruitment_document) | 모두 S |
| 예산 · 회계 (grp_finance) | 예산서(budget_document) · 지출 결의 · 정산(expense_document) · 결산 · 재무 보고(financial_statement) | — |
| 감사 · 법무 · 규정 (grp_audit) | 감사 결과 보고(audit_result) · 법률 검토(legal_opinion) · 규정 · 지침(regulation) | audit_result S · regulation O |
| 대외 · 홍보 (grp_external) | 보도자료(press_release) · 홍보 · 안내 자료(publicity_material) · 민원 · 질의 회신(civil_petition_reply) | press_release O · publicity_material O |
| 기술 · 시험 (grp_tech) | 시험평가 보고서(test_evaluation_report) · 기술 · 연구 보고서(technical_report) · 사용자 설명서(user_manual) · 도면(drawing, ACTIVE false) | test_evaluation_report S |

결정:
- **도면은 팩에 노드로 두되 `ACTIVE: false`** — VLM 보기에는 나오지 않고(문서 본문에 '도면' 이란 말이 있어도 고르지 않게), CAD 고정 결과의 이름 · 묶음을 팩에서 가져온다.
- **등급 힌트는 확실한 것만** — 개인 정보가 표로 모이는 인사 · 평가표 · 감사 결과 · 시험평가는 S, 공개 전제인 공고 · 보도 · 홍보 · 규정은 O. 나머지는 내용에 따라 달라 힌트 없음. 힌트는 근거 · 검토 표시에만 쓰고 등급은 바꾸지 않는다(FR-004).
- 업무 '주제'(예: 인사 문서 = 인사 묶음)가 아니라 **양식**으로 묶었다. 예: 채용 공고문은 인사가 아니라 대외 · 홍보(홍보 · 안내 자료) — 설명에 그렇게 적었다.

## 2. 노드 설명 원칙 (택소노미 PoC 6절: 설명 보강이 가장 큰 개선 수단)

1. "무슨 주제인가" 가 아니라 **"어떤 칸 · 표현이 있으면 이 유형인가"** 를 적는다 (예: 입찰 평가표 = '평가 항목 · 배점 · 업체별 점수 · 평가위원').
2. **헷갈리기 쉬운 이웃과의 차이를 한 줄** (기안문 ↔ 시행문, 업무 보고서 ↔ 계획서, 입찰 제안서 ↔ 평가표 ↔ 계약서, 인사평가 ↔ 입찰 평가표, 감사 결과 ↔ 징계, 시험평가 ↔ 기술 보고서).
3. 묶음 설명은 묶음 아래 유형을 나열하고 판단 신호(수신 · 결재란, 업체 · 금액, 개인 정보 표 …)를 적는다.
4. QUESTION 에 "주제가 아니라 형식 · 용도 · 칸 구성을 보고 고르라" 를 넣었다.
5. KEYWORDS 는 표시용이며 프롬프트에는 들어가지 않는다 (설명에 이미 녹여 씀).

측정 전 초안이다. T014 측정 뒤 혼동표의 상위 쌍부터 설명을 보강한다.

## 3. 구현 결정

| 질문 | 결정 | 이유 |
|---|---|---|
| 팩을 TAXONOMY.SETS 에 넣나? | **아니오 — `DOC_TYPE.FILE` 로 따로 읽어 같은 분류기 사전(`_g_taxonomy_classifiers`)에 넣음** | `TAXONOMY.ENABLED` 와 별개로 켜고 끌 수 있고, `GET /taxonomies` · 다시 읽기 되돌리기 · `taxonomy:<이름>` 지문을 그대로 공유. 섞기 끔 · 문턱을 문서유형 전용 값으로 줄 수 있음 |
| 정책 지문(FR-008)은 자동인가? (plan Phase 0-3) | SETS 자동 등록을 쓰지 않으므로 **직접 `register_files("taxonomy:doc_types_public", [팩, 고객 확장])` + `register_settings("doc_type_settings")`** | 고객 확장 파일을 바꾸면 지문이 바뀜(시험 있음) |
| 2단 YAML | `load_yaml` 을 `load_yaml_data` 로 나누고 `PARENT` · `ACTIVE` 칸, 머리 `HINT_ONLY` · `VERSION` 칸 | 단층 · 탐지기 파일은 결과 동일(회귀 시험) |
| 고객 확장 | `DOC_TYPE.EXTENSION_FILE` — 같은 ID 는 적힌 칸만 덮어쓰기, `ACTIVE: false` 끄기, 새 ID 더하기. `HINT_ONLY` 는 무시 | 기본 팩 파일을 고치지 않고 납품 맞춤 |
| 유형 단계 1위 < STOP_PROB | `status: unassigned` + 묶음만 + 유형 1 · 2위 후보 | '애매하면 단정하지 않음'(FR-006) |
| 힌트 충돌 비교 대상 | **최종 등급**(업무 상속 · 탐지기 · 예시 상향 뒤) | 사람이 보는 등급과 비교해야 의미 있음. 문장은 최종 = 내용이면 '내용 판정', 아니면 '최종 판정' |
| HINT_TO_REVIEW 위치 | 자동 확정 · low_confidence · low_margin · sample_audit 만 덮음 | 과소 분류 위험 같은 더 위험한 사유를 가리지 않게 |
| 저장(DB) | **응답에만 넣고 DB 컬럼은 만들지 않음** | result_store 스키마 변경 없이 1단계. 비동기 작업 결과 · `GET /results` 에는 안 보임 → 필요하면 2단계 |
| 요청별 끄기 옵션 | 만들지 않음 | 요청 스키마(공유 파일) 변경을 피함. 배치에서 끄려면 설정으로 |

## 4. 검증 표본 (T003 — 2026-12-21 합성 표본 304건)

- 폴더: `moai_decide/tests/samples/doc_types/<유형ID>/` · 합성 문서 파일 이름 `syn_` · 경계 쌍 `boundary_` (tools/eval_doc_type.py 규칙)
- 유형당 10건 이상, 공개 공공 문서 우선(행정안전부 서식 · 조달청 공고 · 기관 보도자료 등), 부족분 합성. 합성 비율을 보고서에 적는다.
- **2026-12-21 결과**: 오프라인이라 공개 문서를 모으지 못해 **합성 100%**(Claude 작성) — 27종 × 10건 + 경계 쌍 34건 = 304건 (`tests/samples/doc_types/SOURCES.md`). 측정 · 설명 보강 결과는 `doc/문서유형판별_평가보고서_20261221.md` (보강 전 90.8% → 뒤 94.7%, 잠정). 실제 공공 문서 표본은 아직 필요.
