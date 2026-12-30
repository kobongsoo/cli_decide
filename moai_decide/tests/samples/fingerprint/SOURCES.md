# MD-027 원본 지문 평가셋 출처

- 모든 글은 `tests/make_fingerprint_samples.py` 가 난수 씨앗으로 만든 **지어낸 글**이다. 기관 · 사업 · 금액 · 사람은 모두 가짜이고, 외부 문서를 옮기지 않았다.
- 글 자체는 커밋하지 않는다(`generated/` 는 .gitignore). 아래 명령으로 언제나 같은 글이 나온다.

```bash
cd moai_decide && .venv/bin/python tests/make_fingerprint_samples.py
```

| 묶음 | 쓰임 | 구성 | 글 전체 sha256 (NUL 로 이어 붙임) |
|---|---|---|---|
| tune | 조각 크기 · 문턱 정하기, 단위 시험 | 원본 10 · 파생 40 · 무관 100(양식 공유 30) | `fd450155161a93f7819d9970cab17c9b8b6c7450fa0e8dd420ba0b164b7aed40` |
| eval | 보고서 측정에만 | 같음 | `72a1ea5aee5eba60f476210cbd807bf65eaf39b07ae202641a22614ed2080c9f` |

- 두 묶음은 낱말 · 문장 틀 · 양식 문구 · 난수 씨앗이 다르다. 글을 만드는 프로그램은 같으므로 완전히 독립된 자료는 아니다.
- `measure_eval_20261222.json` : 보고서 `specs/MD-027-source-fingerprint/원본지문_평가보고서_20261222.md` 의 원자료 (문서 이름과 숫자만).
