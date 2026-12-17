# 기관 비공개 세부기준 파일 (MD-016)

정보공개법 제9조 제1항 1~8호 아래에 기관이 정해 둔 **비공개 세부기준**(세부항목 · 예시)을 적는 폴더입니다.
서버는 시작할 때와 `POST /policy/reload` 때 이 폴더의 `*.yaml` 을 읽습니다 (하위 폴더 · 심볼릭 링크 · 숨김 파일은 읽지 않음).

- 켜고 끄기 : `config/settings.yaml` 의 `AGENCY_CRITERIA.ENABLED` (기본 `false`)
- 쓰는 기관 : `AGENCY_CRITERIA.DEFAULT` (파일 이름 = 기관 키, 예 `seoul` → `seoul.yaml`)
- 등급(C/S/O)과 확률은 세부기준 때문에 바뀌지 않습니다. 세부 호수 추정(`ITEM_ESTIMATE`) 뒤에 고른 호 안에서 세부항목을 하나 더 골라 근거에 남깁니다.
- 세부항목 매칭은 세부 호수 추정이 켜져 있어야(`ITEM_ESTIMATE.ENABLED: true`) 동작합니다.

## 형식

```yaml
AGENCY: seoul                       # 기관 키 (영소문자 · 숫자 · '_' , 파일 이름과 같아야 함)
NAME: "서울특별시"                   # 표시 이름 (근거 문장에 들어감)
SOURCE: "서울특별시 비공개 세부기준"  # 원문 제목
SOURCE_VERSION: "2026-06-25"        # 원문 판(기준일)
SOURCE_URL: "https://…"             # 원문 주소 (선택)
ITEMS:
  "6":                              # 호 번호 "1" ~ "8" (문자열)
    - ID: "6-03"                    # 세부항목 ID (파일 안에서 겹치면 안 됨, '호-…' 로 시작)
      NAME: "징계 · 범죄 기록"        # 이름 (필수)
      DESCRIPTION: "…"              # 설명 (선택)
      EXAMPLES: ["…", "…"]          # 예시 (선택, 보기에는 앞 3개만 씀)
      DEFAULT_GRADE: "S"            # 기관이 정한 기본 등급 C/S/O (선택) — 판정 등급과 다르면 검토 사유 agency_criteria_mismatch
```

## 검사 (어기면 그 파일만 적재하지 않음)

- `AGENCY` 가 파일 이름과 같고 영소문자 · 숫자 · `_` 만 씀
- 호 키는 `"1"` ~ `"8"`
- 세부항목 `ID` 가 파일 안에서 겹치지 않고 `호-` 로 시작 (예: 6호 아래는 `6-…`)
- `NAME` 이 비어 있지 않음
- `DEFAULT_GRADE` 는 `C` · `S` · `O` 중 하나
- 한 호의 세부항목이 `MAX_CHOICES - 1`(기본 9)개를 넘으면 파일은 적재하되 **그 호만 매칭을 건너뜀**(시작 로그에 경고)

## 결과에 남는 값

`result.rationale` 에 `agency` · `criteria_id`(예 `seoul:6-03`) · `criteria_name` · `criteria_prob` · `criteria_status`(matched / none / skipped / error) 가 들어가고,
`detail` 에 "서울특별시 세부기준 6-03 '징계 · 범죄 기록' (확률 72%, 참고용)" 같은 문장이 붙습니다.
세부기준을 쓴 결과의 `processing.policy_components` 에는 `agency_criteria:seoul` 지문이 들어갑니다.

## 저작권 · 공개 저장소

원문 PDF 는 이 폴더에 넣지 않습니다. `seoul.yaml` 은 원문 항목을 호별로 묶어 요약한 것이며 출처를 머리에 적었습니다.
2026-12-17 사용자 결정 : `seoul.yaml` 은 사내 저장소와 공개 저장소(GitHub) 모두에 올린다 (원문 PDF 는 어디에도 넣지 않음).
