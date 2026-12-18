# Research: MD-022 이미지 임베딩 모델 고르기 (T001)

- **작성일**: 2026-12-18 · **대상 작업**: T001 (plan Phase 0 의 1번 결정)
- **방법**: 웹 조사만 했다(모델 카드 · LICENSE 원문 · 논문 초록). **모델을 내려받거나 돌리지 않았다**(맥북 GPU 학습 중).
- **아직 안 한 것**: 맥 MPS · 리눅스 CPU 속도 실측 → **GPU 사용 가능해지면 측정** (아래 6절 절차).
- 이 문서는 법률 자문이 아니다. 국방 고객 납품 전 라이선스 문구는 법무 확인을 권한다(특히 3.3).

---

## 1. 결론 (요약)

| 순위 | 모델 | 라이선스(가중치 / 코드) | 판정 |
|---|---|---|---|
| **1순위** | **DINOv2 ViT-B/14** (`facebook/dinov2-base`, 86.6M) — 작은 판 ViT-S/14(22.1M)도 후보 | Apache-2.0 / Apache-2.0 | ✅ 상용 · 국방 납품 가능, 게이트 없음 |
| **대안(같이 비교)** | **SigLIP 2 ViT-B/16** (`google/siglip2-base-patch16-224`, 영상부 86M) | Apache-2.0 / Apache-2.0(big_vision) | ✅ 상용 · 국방 납품 가능, 게이트 없음 |
| 예비 | Meta Perception Encoder `PE-Core-B16-224` | Apache-2.0 | ✅ 라이선스는 됨, 로더 · 도구 성숙도 확인 필요 |
| 비권장 | OpenCLIP LAION-2B · DataComp 가중치 | MIT(가중치) / MIT(open_clip) | ⚠️ 라이선스는 허용하나 모델 카드가 "배포 용도는 범위 밖"이라 명시 + 학습 데이터 논란 |
| **제외** | **DINOv3** | DINOv3 License(메타 자체) | ❌ **군사 · 전쟁 목적, ITAR 대상 활동 사용 금지 조항** + HF 게이트 |
| **제외** | Apple DFN-CLIP · MobileCLIP / MobileCLIP2 | Apple ML Research Model License | ❌ 연구 목적 전용, 상용 제품 사용 금지 |

**권장**: 1단계는 **DINOv2-B/14 를 기본**으로 하고, **SigLIP2-B/16 을 같은 시험 표본에서 A/B 비교**한 뒤(T014 · T015) 최종 확정한다. 임베딩 함수를 주입하는 구조(T006)이므로 두 모델을 다 지원해도 코드 비용이 작다.

이유:
1. 이 기능의 핵심은 "**기관 고유의 특정 장비 · 시설 · 양식**과 닮았나" — 의미(semantic) 유사보다 **개체 수준(instance-level) 유사**에 가깝다. DINOv2 같은 자기지도 학습 특징은 텍스트 정렬이 없는 대신 같은 물체 · 같은 장면 찾기에 강하다(DINOv2 논문 arXiv 2304.07193 의 instance recognition 평가). CLIP/SigLIP 계열은 "레이더 장비"라는 **개념**으로 묶어 버려 남의 레이더도 높게 나올 수 있다 → 음성 예시와의 차이 기준(NEG_MARGIN)이 덜 벌어질 위험.
2. 반대로 **양식(서식 문서 사진)** 은 글자 · 배치가 중요하고, SigLIP 계열은 이미지 속 글자를 어느 정도 읽는 특징을 가진다. SigLIP 2 는 초록에서 "위치 · 조밀 예측(localization and dense prediction)"이 크게 좋아졌다고 밝힌다. 그래서 양식 유형에서는 SigLIP2 가 나을 수 있다 → **둘 다 시험**이 맞다.
3. 둘 다 Apache-2.0, 게이트 없음, 금지 용도 조항 없음 → 국방 · 공공 납품 관점의 라이선스 위험이 가장 낮다.

**plan 수정(12-18 사용자 승인, 반영 끝)**: plan 은 "SigLIP(open_clip)"을 전제로 했다. DINOv2 는 open_clip 에 없으므로 로더를 **transformers(Apache-2.0)** 로 통일하는 것을 권한다(두 모델 모두 `AutoModel` / `SiglipVisionModel` 로 로컬 폴더에서 읽힘). 그러면 `requirements-fewshot.txt` = `torch` + `transformers` (+ `safetensors`), open_clip 은 불필요. → T002 내용 바꿀 것.

---

## 2. 후보 비교표

| 항목 | DINOv2-S/14 | DINOv2-B/14 | SigLIP2-B/16 (224) | SigLIP-B/16 (1세대) | SigLIP2-So400m/14 (384) | PE-Core-B16-224 | OpenCLIP B/32 LAION-2B | DINOv3 S/16 · B/16 | MobileCLIP2-S2 |
|---|---|---|---|---|---|---|---|---|---|
| 가중치 라이선스 | Apache-2.0 | Apache-2.0 | Apache-2.0 | Apache-2.0 | Apache-2.0 | Apache-2.0 | MIT | DINOv3 License | apple-amlr(연구 전용) |
| HF 게이트 | 없음 | 없음 | 없음 | 없음 | 없음 | 없음 | 없음 | **있음**(약관 동의 · 정보 제공) | 없음 |
| 상용 · 국방 납품 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ⚠️(카드: 배포 범위 밖) | ❌(군사 금지) | ❌(상용 금지) |
| 파라미터(영상부) | 22.1M | 86.6M | 약 86M (전체 체크포인트 0.4B, 대부분 다국어 글자부) | 약 86M (전체 0.2B) | 약 400M (전체 1B) | 0.09B (글자부 0.31B 별도) | 약 88M (전체 0.2B 표기) | 21.6M · 85.7M | 35.7M |
| 가중치 파일(F32) | 약 88MB(파라미터×4 추정) | 약 346MB(추정) | `model.safetensors` 1.5GB (글자부 포함) | 813MB | 4.54GB | 미확인 | 미확인 | — | — |
| 입력 해상도 · 토큰 | 224 → 256 패치 | 224 → 256 패치 | 224 → 196 패치 | 224 → 196 패치 | 384 → 729 패치 | 224 → 196 패치 | 224 → 49 패치 | | |
| 학습 방식 | 자기지도(LVD-142M) | 자기지도(LVD-142M) | 이미지-글 대조(WebLI) | 이미지-글 대조(WebLI, 영어) | 같음 | 이미지-글 대조(메타 자체) | 이미지-글 대조(LAION-2B) | 자기지도 | 대조 |
| 성격 | 개체 · 모양 유사 강함 | 같음, 더 정확 | 의미 유사 + 글자 · 위치 개선 | 의미 유사 | 의미 유사, 무거움 | 의미 유사 | 의미 유사 | 개체 유사 최고 수준 | 의미 |
| 로더 | transformers / timm | 같음 | transformers / open_clip(≥2.31) · timm(≥1.0.15) | transformers / open_clip | 같음 | 메타 perception_models 코드(확인 필요) | open_clip | | |

- 파일 크기 · 파라미터 · 게이트는 각 HF 모델 카드 · `tree/main` 화면(2026-12-18 확인) 기준. "추정"은 F32 파라미터 수 × 4바이트로 계산한 값.
- SigLIP2 체크포인트 1.5GB 의 대부분은 **글자부(다국어 256k 어휘)** 다. 이 기능은 이미지끼리만 비교하므로 영상부만 쓴다 → 반입 때 영상부만 뽑아 따로 저장하면 약 350MB 로 줄일 수 있다(Apache-2.0 이라 변형 · 재배포 허용, NOTICE 유지).

---

## 3. 라이선스 판정 (후보별)

### 3.1 DINOv2 — ✅ 사용 가능
- 코드 · 가중치 모두 Apache-2.0. LICENSE: <https://github.com/facebookresearch/dinov2/blob/main/LICENSE>, README 의 License 절: 코드와 모델 가중치가 Apache 2.0 으로 공개됐다고 명시 <https://github.com/facebookresearch/dinov2/blob/main/README.md>
- HF: <https://huggingface.co/facebook/dinov2-small>, <https://huggingface.co/facebook/dinov2-base> — `license: apache-2.0`, 게이트 없음.
- **주의**: 같은 저장소의 **XRay-DINO 가중치 · Cell-DINO(코드 · 가중치)** 는 FAIR 비상업 라이선스 / CC BY-NC 다. **일반 DINOv2 백본만** 반입하고 이 둘은 섞지 말 것.
- (참고) 처음 공개 때는 비상업 라이선스였다가 Apache-2.0 으로 바뀌었다고 알려져 있으나, 이번에 읽은 페이지에서 변경 날짜 문구는 찾지 못했다. 현재 판(main)이 Apache-2.0 인 것은 확인.

### 3.2 SigLIP / SigLIP 2 — ✅ 사용 가능
- HF 모델 카드 `license: apache-2.0`, 게이트 · 용도 제한 문구 없음:
  <https://huggingface.co/google/siglip2-base-patch16-224>, <https://huggingface.co/google/siglip-base-patch16-224>, <https://huggingface.co/google/siglip2-so400m-patch14-384>, open_clip 판 <https://huggingface.co/timm/ViT-B-16-SigLIP2>
- 원 코드 big_vision: Apache-2.0 <https://github.com/google-research/big_vision/blob/main/LICENSE>
- 학습 데이터 WebLI 는 구글 내부 데이터셋(배포 안 됨) → 데이터셋 라이선스가 가중치 사용에 따로 걸리는 구조가 아니다.
- 논문: <https://arxiv.org/abs/2502.14786> (B 86M · L 303M · So400m 400M · g 1B).

### 3.3 DINOv3 — ❌ 제외 (국방 고객 때문에)
- 메타 자체 "DINOv3 License"(2025-08-19 판): <https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md>
- 1.b.v 절에서 **ITAR 대상 활동, "military or warfare purposes", 핵, 첩보, 총기 · 불법 무기** 용도 사용을 금지한다. 국방 기관의 문서 · 사진 보안 등급 판정은 군사 목적으로 해석될 여지가 크다.
- 그 밖에: 재배포 때 같은 약관 동봉 의무, 역공학 금지, 메타 면책(배상) 의무, 메타가 약관을 바꿀 수 있고 계속 쓰면 동의로 간주, 캘리포니아 법 · 법원. HF 다운로드는 게이트(<https://huggingface.co/facebook/dinov3-vitb16-pretrain-lvd1689m>).
- 성능은 최상위권이지만, 공공 고객에게만 쓰는 판을 따로 두는 것도 관리 부담 대비 이득이 작다 → 제외.

### 3.4 OpenCLIP(LAION · DataComp 가중치) — ⚠️ 비권장
- 코드 open_clip: MIT <https://github.com/mlfoundations/open_clip/blob/main/LICENSE>
- 가중치 `license: mit` — <https://huggingface.co/laion/CLIP-ViT-B-32-laion2B-s34B-b79K>, <https://huggingface.co/laion/CLIP-ViT-B-16-DataComp.XL-s13B-b90K>
- 하지만 두 모델 카드 모두 **상용 · 비상용 가릴 것 없이 "배포된 용도(deployed use)"는 범위 밖**이라 쓰고, 데이터셋은 연구용이지 바로 쓰는 산업 제품용이 아니라고 적는다. 법적 금지(라이선스 조건)는 아니지만 **공공 · 국방 조달 심사에서 설명하기 나쁘다**.
- LAION-5B 는 아동 성착취물 의심 링크 문제로 내려졌다가 정리판 Re-LAION-5B 로 다시 나왔다(LAION 블로그 목록 <https://laion.ai/blog/> 의 2024-08-30 글). 그 이전 데이터로 학습한 가중치를 납품하면 평판 · 감사 위험.
- 위 SigLIP2 가 같은 역할을 Apache-2.0 으로 하므로 굳이 쓸 이유가 없다.

### 3.5 Apple DFN-CLIP · MobileCLIP — ❌ 제외
- `apple-amlr` (Apple Machine Learning Research Model License): 연구 목적으로만 사용, 상용 제품 · 서비스 사용 · 제품 개발 제외. <https://huggingface.co/apple/DFN2B-CLIP-ViT-B-16/blob/main/LICENSE>, <https://huggingface.co/apple/MobileCLIP2-S2/blob/main/LICENSE>

### 3.6 Meta Perception Encoder (PE-Core) — ✅ 예비
- `license: apache-2.0`, 게이트 없음 <https://huggingface.co/facebook/PE-Core-B16-224>. 영상부 0.09B.
- 다만 로더가 메타 자체 코드 위주라 transformers · open_clip 지원 상태 · 오프라인 적재 방법을 따로 확인해야 함 → 1 · 2순위가 둘 다 실패할 때만 검토.

### 3.7 실행 코드 · 런타임 라이선스
| 구성요소 | 라이선스 | 출처 | 비고 |
|---|---|---|---|
| torch | BSD-3-Clause | <https://github.com/pytorch/pytorch/blob/main/LICENSE> | 리눅스는 **CPU 전용 휠**을 쓸 것 — CUDA 휠은 NVIDIA 라이브러리(별도 약관)를 같이 깐다 |
| transformers | Apache-2.0 | <https://github.com/huggingface/transformers/blob/main/LICENSE> | 권장 로더 |
| timm | Apache-2.0 | <https://github.com/huggingface/pytorch-image-models/blob/main/LICENSE> | open_clip 쓸 때 의존 |
| open_clip | MIT | <https://github.com/mlfoundations/open_clip/blob/main/LICENSE> | transformers 로 통일하면 불필요 |

→ 모두 허용형(permissive). GPL 없음. THIRD_PARTY_LICENSES.md(T019)에 추가하고 Apache-2.0 NOTICE 를 남기면 된다.

---

## 4. 오프라인 반입

공통 절차(인터넷 되는 PC 에서 한 번):
1. `huggingface-cli download facebook/dinov2-base --revision <커밋 해시> --local-dir models/dinov2-base` (SigLIP2 도 같은 방식). **revision 을 커밋 해시로 고정**해 판이 바뀌지 않게 한다.
2. 필요한 파일만 남긴다: `config.json`, `preprocessor_config.json`, `model.safetensors` (SigLIP2 는 영상부만 뽑아 저장 권장). `.bin`(pickle) 은 반입하지 않는다 — safetensors 만.
3. `shasum -a 256 model.safetensors` 값을 HF 파일 화면에 표시되는 LFS SHA256 과 대조하고, `models/<이름>/SHA256SUMS` 로 같이 반입. 서버 시작 때(켬일 때만) 대조하면 좋다.
4. 실행 때: `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `from_pretrained(<로컬 경로>, local_files_only=True)` — 네트워크 접근 없음.
   - `torch.hub.load('facebookresearch/dinov2', …)` 방식은 실행 때 GitHub 를 부르므로 **쓰지 않는다**.

| 모델 | 반입 파일 | 크기(F32) | fp16 저장 시 |
|---|---|---|---|
| DINOv2-S/14 | config · preprocessor · safetensors | 약 88MB | 약 44MB |
| DINOv2-B/14 | 같음 | 약 346MB | 약 173MB |
| SigLIP2-B/16 영상부 | 같음(영상부 추출) | 약 350MB (원본 전체 1.5GB) | 약 175MB |

추가 패키지(휠도 오프라인 반입): `torch`(맥 arm64 · 리눅스 x86_64 CPU), `transformers`, `safetensors`, `tokenizers`(transformers 의존, 글자부 안 써도 설치됨). torch 휠이 가장 크다(수백 MB).

---

## 5. MPS · CPU 실행 가능성과 예상 속도

- **실행 가능성**: 세 후보 모두 표준 ViT(어텐션 · MLP · LayerNorm)만 쓴다. PyTorch MPS · CPU 에서 특별한 연산 없이 돈다고 본다. 다만
  - DINOv2 원 저장소 코드는 xFormers 를 쓰는 경로가 있지만 transformers 판은 필요 없다.
  - SigLIP2 의 **NaFlex(가변 해상도) 판은 피하고 고정 해상도 판(patch16-224)** 을 쓴다 — 전처리가 단순하고 MPS 호환 위험이 작다.
  - 실제 동작은 **실측 전 미확인**.
- **계산량(참고, 이론값)**: ViT-B/16@224(196 토큰) 약 17.6 GFLOPs, ViT-B/14@224(256 토큰) 약 23 GFLOPs, ViT-S/14@224 약 6 GFLOPs. DINOv2-B 는 SigLIP2-B 보다 30% 쯤 무겁고 S 는 약 1/4.
- **예상 지연(추정, 실측 전)**: 이미지 1장 · 배치 1 기준 Apple Silicon MPS 에서 B 급 수십 ms 이하, 리눅스 서버 CPU 에서 B 급 약 0.1~0.3초, S 급은 그 1/3~1/4 수준으로 예상한다. **공개된 신뢰할 만한 실측 출처는 찾지 못했다** → 6절에서 직접 잰다. VLM 판정(초 단위)에 비하면 작을 것으로 보여 SC-002 위험은 낮다.
- **MLX 경로(참고)**: 맥 운영은 mlx_vlm 위에 있어 torch 없이 MLX 로 돌리는 방법도 있지만, 리눅스 납품(MD-019)과 코드를 하나로 두려면 torch 가 단순하다. 의존성이 문제가 되면 ONNX 로 내보내 onnxruntime(MIT) CPU 로 돌리는 것이 다음 선택지.

---

## 6. 남은 측정 (T001 미완료 항목) — GPU 사용 가능해지면 측정

| 측정 | 방법 | 기록할 값 |
|---|---|---|
| 맥 MPS 속도 | DINOv2-S · B, SigLIP2-B 영상부, 224 입력, 예열 5회 뒤 100장 · 배치 1 | 장당 평균 · p95 ms, 적재 시간, 메모리 |
| 맥 CPU 속도 | 같은 절차 `device=cpu` | 같음 (리눅스 CPU 의 하한 참고) |
| 리눅스 CPU | MD-019 리눅스 환경이 생기면 같은 스크립트 | 같음 |
| 오프라인 적재 확인 | 네트워크 끈 상태에서 로컬 경로 적재 | 성공 여부 · SHA256 일치 |
| 품질 A/B | T014 · T015 시험 표본에서 DINOv2-B vs SigLIP2-B | 양성 내부 유사도 · 음성 분리도 · 적중 |

주의: VLM 서빙(8082 등)과 GPU 를 같이 쓰므로 측정은 학습이 끝난 뒤, VLM 서버와 동시 부하일 때 · 단독일 때 둘 다 잰다.

---

## 7. 위험

| 위험 | 영향 | 대책 |
|---|---|---|
| DINOv2 가 양식(서식 문서) 유형에서 약함 | 양식 힌트 누락 | SigLIP2 A/B, 유형별로 모델을 고르는 것까지는 1단계에서 하지 않고 결과 보고 결정 |
| SigLIP 계열이 개념으로 묶어 남의 장비도 비슷하게 봄 | 오탐 | NEG_MARGIN · 음성 예시, 기본 '힌트만' |
| torch 의존성 무게(휠 수백 MB) | 설치본 커짐 | 선택 설치(requirements-fewshot.txt), 끔이면 import 안 함, 나중에 ONNX 검토 |
| 리눅스에서 CUDA torch 휠이 들어옴 | NVIDIA 약관 · 크기 | CPU 인덱스 휠로 고정 |
| DINOv2 저장소의 비상업 부속물(XRay/Cell-DINO) 혼입 | 라이선스 위반 | 반입 목록을 파일 단위로 고정, SHA256 |
| 메타 · 구글이 HF 카드 라이선스를 나중에 바꿈 | 판단 근거 흔들림 | 커밋 해시 고정 + 반입 당시 LICENSE 사본 · 카드 사본을 `models/<이름>/` 에 동봉 |
| 속도 미측정 | SC-002 미지수 | 6절 측정 전까지 실서버 켬 금지 |

---

## 8. 사용자 확인이 필요한 질문

1. ~~**plan 변경 승인**~~ → **사용자 승인(12-18)**: 1순위 DINOv2-B/14(transformers), SigLIP2-B/16 비교 후보. plan · tasks · spec 반영 끝(T002 = torch + transformers, T002a 반입, T015 A/B).
2. ~~**국방 고객 범위**~~ → **사용자 결정(12-18)**: **군사 · 전쟁 목적 또는 ITAR 대상 활동을 금지하는 조항이 있는 모델은 Decide 전 제품군(LLM · VLM · STT · 임베딩)에서 쓰지 않는다.** 국방 고객 납품이 조항 하나로 막힐 수 있기 때문. 새 모델을 들일 때 약관의 용도 제한 조항을 먼저 확인한다(예: DINOv3 제외).
3. ~~**LAION 계열**~~ → **사용자 결정(12-18)**: **LAION 데이터로 학습한 모델(OpenCLIP LAION-2B 등)은 완전 배제.** 라이선스(MIT)상 허용이어도 모델 카드가 실제 배포를 범위 밖으로 두고 데이터 논란이 있어 공공 조달 심사에서 설명하기 어렵고, DINOv2 · SigLIP2 로 대체 가능하기 때문.
4. ~~**모델 크기**~~ → **사용자 결정(12-18)**: 맥 · 리눅스 모두 **DINOv2-B/14 로 통일**. S 와 B 는 임베딩이 호환되지 않아 판을 나누면 문턱 · 예시 캐시를 따로 맞춰야 하고 같은 사진이 플랫폼마다 달리 판정될 수 있기 때문. 리눅스 CPU 속도를 실측(6절)해 지나치게 느릴 때만 S/14 로 바꾸는 것을 다시 검토한다(설정 `MODEL` 로 고를 수 있게 두면 됨).
5. **반입 경로** → **보류(12-18 사용자)**: **첫 고객 적용 때 확인.** 그때까지는 4절 절차(커밋 해시 고정 · safetensors 만 · SHA256SUMS · LICENSE 사본 · 실행 때 오프라인)를 기본으로 하고, 기관별 SW 반입 신청서 · 보안성 검토 서식이 있으면 그 서식에 이 정보를 옮겨 적는다.

---

## 9. 출처 (2026-12-18 확인)

- DINOv2 LICENSE <https://github.com/facebookresearch/dinov2/blob/main/LICENSE> · README <https://github.com/facebookresearch/dinov2/blob/main/README.md> · HF <https://huggingface.co/facebook/dinov2-small> · <https://huggingface.co/facebook/dinov2-base> · 논문 <https://arxiv.org/abs/2304.07193>
- DINOv3 LICENSE <https://github.com/facebookresearch/dinov3/blob/main/LICENSE.md> · HF <https://huggingface.co/facebook/dinov3-vits16-pretrain-lvd1689m> · <https://huggingface.co/facebook/dinov3-vitb16-pretrain-lvd1689m>
- SigLIP2 HF <https://huggingface.co/google/siglip2-base-patch16-224> · <https://huggingface.co/google/siglip2-so400m-patch14-384> · <https://huggingface.co/timm/ViT-B-16-SigLIP2> · 논문 <https://arxiv.org/abs/2502.14786>
- SigLIP HF <https://huggingface.co/google/siglip-base-patch16-224> · big_vision LICENSE <https://github.com/google-research/big_vision/blob/main/LICENSE>
- OpenCLIP LICENSE <https://github.com/mlfoundations/open_clip/blob/main/LICENSE> · LAION 가중치 <https://huggingface.co/laion/CLIP-ViT-B-32-laion2B-s34B-b79K> · <https://huggingface.co/laion/CLIP-ViT-B-16-DataComp.XL-s13B-b90K> · LAION 블로그 <https://laion.ai/blog/>
- Apple <https://huggingface.co/apple/DFN2B-CLIP-ViT-B-16/blob/main/LICENSE> · <https://huggingface.co/apple/MobileCLIP2-S2/blob/main/LICENSE>
- PE-Core <https://huggingface.co/facebook/PE-Core-B16-224>
- torch <https://github.com/pytorch/pytorch/blob/main/LICENSE> · transformers <https://github.com/huggingface/transformers/blob/main/LICENSE> · timm <https://github.com/huggingface/pytorch-image-models/blob/main/LICENSE>
