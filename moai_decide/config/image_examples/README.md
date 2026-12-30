# 이미지 유형 예시 폴더 (MD-022)

기관 고유 장비 · 시설 · 양식 사진을 **유형별 예시 묶음**으로 넣어 두면, 새 사진이 그 유형과 충분히 비슷할 때
VLM 사진 판정 규칙(IMAGE_RULES) 끝에 힌트 한 줄이 붙습니다. 판정 방식(첫 토큰 A/B/C 확률)은 그대로입니다.

설정 : `config/settings.yaml` 의 `FEWSHOT` (기본 꺼짐). 자세한 사용법은 `specs/MD-022-image-fewshot-examples/이미지유형예시_사용설명서_*.md`.

## 폴더 규칙

```
config/image_examples/
├── README.md                 # 이 파일 (유형으로 읽지 않음)
└── 레이더장비/                # 폴더 하나 = 유형 하나 (폴더 이름이 유형 열쇠)
    ├── meta.yaml             # 이름 · 기본 등급 · 설명
    ├── positive/             # 이 유형이 맞는 사진 (권장 20장 이상)
    │   ├── 001.jpg
    │   └── …
    └── negative/             # 헷갈리지만 이 유형이 아닌 사진 (몇 장 권장)
        └── …
```

`meta.yaml` :

```yaml
NAME: 레이더장비              # 표시 이름 (없으면 폴더 이름)
DEFAULT_GRADE: S              # 기관 기본 등급 C · S · O (RAISE_GRADE 를 켰을 때만 최종 등급 상향에 씀)
DESCRIPTION: "기관 보유 레이더 장비 외관 · 내부 사진"   # 힌트 문장에 함께 들어감 (120자까지)
```

- 사진 형식 : JPG · PNG · BMP · GIF · WEBP · TIFF. HEIC 등은 건너뛰고 경고합니다 — JPG 로 바꿔 넣으세요.
- 숨김 파일(`.` 으로 시작)과 하위 폴더 안의 사진은 읽지 않습니다.
- 같은 사진을 두 유형 양성에 넣지 마세요 (`tools/fewshot_check.py` 가 `DUPLICATE_ACROSS_TYPES` · `CONFUSED` 로 알림).
- 사진을 바꾼 뒤 `POST /policy/reload` 하면 바뀐 사진만 다시 임베딩하고 정책 버전(`image_examples` 지문)이 바뀝니다.

## 개인정보 주의

- 예시 폴더는 **고객 내부에만** 둡니다. 서버는 임베딩 벡터만 캐시(`data/image_examples_cache.json`)하고 원본 · 썸네일은 저장 · 전송하지 않습니다.
- 얼굴 등 개인정보가 드러난 사진은 예시로 쓰지 않는 것을 권장합니다.
