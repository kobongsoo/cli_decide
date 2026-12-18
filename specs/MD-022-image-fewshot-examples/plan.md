# Implementation Plan: MD-022 고객 이미지 유형 few-shot 등록 (1단계 — 사진)

- **Feature ID**: MD-022 · **Spec**: `specs/MD-022-image-fewshot-examples/spec.md`
- **작성일**: 2026-12-18 · **기준 커밋**: `9cbfe52`

## Summary

`src/classifier/image_fewshot.py` 가 `config/image_examples/` 를 읽어 이미지 임베딩(기본 DINOv2-B/14, 비교 후보 SigLIP2-B/16 이미지 인코더 — transformers 로 로컬 적재)을 미리 계산 · 캐시하고, 이미지 분류 때 유형별 유사도를 구해 기준을 넘으면 `classify_image_with_rules()` 의 규칙 목록 끝에 힌트 한 줄을 붙인다(기존 `rules_override` 경로 활용). 결과는 `Rationale.fewshot` 에 남기고, 설정으로만 등급 상향. 예시 폴더는 MD-006 정책 지문 구성 요소. 백로그 5~6 MD 유지 + 모델 반입 · 라이선스 확인(선행, T001 → research.md, 12-18 모델 · 라이브러리 변경 사용자 승인).

## Technical Context

- **언어 · 버전**: Python 3.12 (`.venv`)
- **의존성(선택 설치)**: `torch`(맥 MPS/CPU, 리눅스는 **CPU 전용 휠**) · `transformers` · `safetensors` — `requirements-fewshot.txt` 로 분리(판 고정), 기능 끔이면 import 안 함. open_clip 은 쓰지 않는다
- **모델 가중치**: `models/dinov2-base/`(기본) · `models/siglip2-base-patch16-224-vision/`(비교 후보, 이미지 인코더만 추출) 로컬 경로. 각 폴더에 `config.json` · `preprocessor_config.json` · `model.safetensors` · `SHA256SUMS` · `LICENSE` 사본
- **저장소**: 예시 폴더(고객 내부), 캐시 `data/image_examples_cache.npz`(유형 · sha256 · 벡터)
- **테스트**: pytest — 임베딩 함수는 가짜(작은 결정적 벡터)로 바꿔 규칙 · 프롬프트 · 근거 검사, 실모델 시험은 표시해 선택 실행
- **대상 환경**: 기존 분류 서버(맥), MD-019 이후 리눅스도 같은 코드
- **성능 목표**: 측정 기록(SC-002), 캐시로 예시 재계산 없음
- **제약**: 판정은 VLM 첫 토큰 확률 그대로, 내용 우선(상향만), 기능 끔 = 기존과 동일

## Constitution Check

| 원칙 | 이 기능 | 결과 |
|---|---|---|
| settings.yaml 설정 주도 | `FEWSHOT: {ENABLED: false, DIR, MODEL: dinov2, MODEL_PATH, TOP_K: 3, SIM_THRESHOLD, NEG_MARGIN, MIN_POSITIVE: 20, RAISE_GRADE: false}` | ✅ |
| cso_policy.yaml | IMAGE_RULES 원문 불변, 힌트는 요청 때만 덧붙임 | ✅ |
| security.py 검사 | 새 외부 입력 없음(예시는 설정 폴더). 점검 도구는 로컬 실행 | ✅ |
| logits 확률 유지 | VLM A/B/C 첫 토큰 확률 판정 그대로 | ✅ |
| 정책 버전(MD-006) | `image_examples` 폴더 지문 + 임베딩 모델 이름 등록 | ✅ |
| [bong][날짜] 주석 | 바뀌는 줄마다 `# [bong][2026-12-xx] MD-022 …` | ✅ |

## Project Structure

```
moai_decide/
├── config/
│   ├── settings.yaml                     # (수정) FEWSHOT 섹션
│   └── image_examples/                   # (신규, 고객이 채움) <유형>/positive/ · negative/ · meta.yaml
│       └── README.md                     # (신규) 폴더 규칙
├── requirements-fewshot.txt              # (신규) torch · transformers · safetensors (판 고정, 리눅스는 CPU 휠 인덱스)
├── models/dinov2-base/ · models/siglip2-…-vision/   # (반입, 저장소 밖 · git 제외) 가중치 · SHA256SUMS · LICENSE
├── src/classifier/
│   ├── image_fewshot.py                  # (신규) load_examples · build_cache · embed_image · match · hint_line
│   └── vlm_classifier.py                 # (수정) classify_image_with_rules 에서 match → rules_override 로 힌트, 근거 반환
├── src/server/
│   ├── schemas.py                        # (수정) Rationale.fewshot(dict, 기본 빈 값)
│   └── app.py                            # (수정) 시작 때 FewshotIndex 준비(켬일 때만), RAISE_GRADE 합치기, 정책 구성 요소 등록
├── tools/fewshot_check.py                # (신규) 예시 점검 보고
└── tests/
    ├── test_image_fewshot.py             # (신규)
    └── samples/image_examples/           # (신규) 합성 시험 이미지
../doc/이미지유형예시_사용설명서_2026MMDD.md   # (신규)
```

## Phase 0 — Research (결정 · 근거 · 대안)

1. **임베딩 모델 = DINOv2-B/14 기본, SigLIP2-B/16(이미지 인코더만) A/B 비교 후보 — 둘 다 transformers 로 읽음** (12-18 사용자 승인, 근거 research.md) — 근거: 기관 고유 장비 · 시설은 개념 유사보다 같은 물체 찾기(instance-level)에 가까워 자기지도 DINOv2 가 유리, 양식(서식 문서)은 글자 · 배치를 보는 SigLIP2 가 나을 수 있어 T014 · T015 에서 같은 표본으로 비교해 확정. 라이선스: 둘 다 가중치 · 코드 Apache-2.0, torch BSD-3, transformers Apache-2.0 → THIRD_PARTY_LICENSES 갱신(T019). 제외: DINOv3(군사 · ITAR 금지 조항), Apple DFN · MobileCLIP(연구 전용), LAION 계열 OpenCLIP 은 비권장. 남은 선행: MPS · CPU 속도 실측(T001, GPU 사용 가능해지면). 대안: (a) VLM 에 예시 사진을 같이 보여 주기 — 추가 모델 없지만 요청마다 이미지 여러 장 → 느림 · 문맥 길이, (b) PE-Core-B16(Apache-2.0) — 두 후보 모두 안 될 때만.
1-1. **오프라인 반입** (research.md 4절) — 인터넷 PC 에서 HF 커밋 해시를 고정해 받고, safetensors 만 남김(`.bin` 반입 안 함), SigLIP2 는 이미지 인코더만 추출(약 350MB), `SHA256SUMS` · LICENSE · 모델 카드 사본 동봉. 실행 때 `HF_HUB_OFFLINE=1` · `TRANSFORMERS_OFFLINE=1` · `from_pretrained(경로, local_files_only=True)`, `torch.hub` 금지. 켬일 때 서버 시작 시 SHA256 대조, 불일치면 오류 로그 + 기능 자동 끔.
2. **비교 규칙** — 양성 top-k(기본 3) 코사인 평균 `sim` ≥ `SIM_THRESHOLD` 이고 `sim − neg_sim ≥ NEG_MARGIN` 일 때만 적용. 근거: 음성 예시로 고객이 오탐을 보정(백로그). 문턱 값은 시험 표본으로 정함(T014 · T015). 유사도 분포가 모델마다 다르므로 **문턱은 모델별로 따로** 정하고, 캐시는 모델 이름이 바뀌면 다시 계산한다.
3. **반영 방식 = 규칙 목록에 힌트 한 줄** — `classify_image_with_rules(rules_override=IMAGE_RULES + [hint])`. 근거: 이미 있는 확장 지점, 판정 방식 불변. 대안: logit_bias 로 등급 직접 가중(설명 어려움 · 판정 왜곡).
4. **등급 상향 = 설정(RAISE_GRADE, 기본 false)** — MD-005 · MD-021 과 같은 max 규칙, 하향 없음.
5. **캐시** — 파일 sha256 단위로 증분 계산, 폴더 지문이 정책 버전에 반영.

## Phase 1 — Design

### data-model

`meta.yaml`:
```yaml
NAME: 레이더장비
DEFAULT_GRADE: S
DESCRIPTION: "기관 보유 레이더 장비 외관 · 내부 사진"
```
`Rationale.fewshot`: `{"type":"레이더장비","sim":0.83,"neg_sim":0.41,"applied":true,"raised":false,"model":"dinov2-base"}` (값은 형식 예시)

힌트 문장(규칙 끝): `"이 사진은 기관이 등록한 예시 유형 '레이더장비'(기관 기본 등급 S)와 매우 비슷하다. 그 유형이 맞는지 사진으로 확인해 판단한다."`

### 설정 계약

```yaml
FEWSHOT:
  ENABLED: false
  DIR: "config/image_examples"
  MODEL: "dinov2"       # dinov2 | siglip2 — A/B 결과(T015)로 기본값 확정
  MODEL_PATH: "models/dinov2-base"
  DEVICE: "auto"        # auto(mps → cpu) | mps | cpu
  TOP_K: 3
  SIM_THRESHOLD: 0.0     # T015 시험 후 모델별로 정함
  NEG_MARGIN: 0.0        # T015 시험 후 모델별로 정함
  MIN_POSITIVE: 20
  RAISE_GRADE: false
```

### 도구 계약

```bash
pip install -r requirements-fewshot.txt
python tools/fewshot_check.py --dir config/image_examples   # 유형별 장수 · 내부 유사도 · 음성 분리도 · 혼동 · 경고
python tools/fewshot_check.py --dir <시험표본> --compare dinov2,siglip2   # 두 모델 A/B: 분리도 · 적중 · 장당 시간 비교, 모델별 문턱 제안
```

### quickstart (검증 절차)

1. `pytest tests/test_image_fewshot.py` (가짜 임베딩).
2. 시험 예시 폴더 + `FEWSHOT.ENABLED: true` → 서버 재시작 → 비슷한 사진 `/classify` → `rationale.fewshot.applied`.
3. 끔 상태로 `tests/image_e2e_test.py` → 기존과 같음.

## Complexity Tracking

| 항목 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 별도 임베딩 모델 | 예시 수십 장과 빠른 비교 | VLM 에 예시 동봉 — 요청마다 느림 |
| 음성 예시 · 차이 기준 | 고객이 오탐 보정 | 양성만 — 흔한 사진에 과적용 |

## 위험과 대책

- **반입 · 라이선스** → T001 조사로 DINOv2 · SigLIP2 모두 Apache-2.0 확인(research.md). 반입 파일은 커밋 해시 · SHA256 고정, DINOv2 저장소의 비상업 부속물(XRay-DINO · Cell-DINO)은 반입하지 않음.
- **속도 미측정** → MPS · CPU 실측 전까지 실서버에서 켜지 않음(T001 남은 항목).
- **오탐 증가** → 기본 '힌트만', 음성 예시 · 점검 도구, 무관 사진 표본 회귀(SC-001).
- **얼굴 등 개인정보 예시** → 고객 내부 보관 원칙, 캐시에 원본 미저장(벡터만), 설명서 주의.
- **torch 의존성 무게** → 선택 설치 분리, 끔이면 import 안 함, 리눅스는 CPU 휠(CUDA 휠의 NVIDIA 라이브러리 · 크기 회피). 더 줄여야 하면 ONNX + onnxruntime 검토.
