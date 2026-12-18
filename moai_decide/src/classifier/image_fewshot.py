#----------------------------------------------------------------------
# 고객 이미지 유형 few-shot 예시 → VLM 사진 판정 힌트 (MD-022 1단계 — 사진만)
# - 설치 : 기본 기능(끔 · 시험용 thumb8 임베더)은 추가 설치 없음 (Pillow · PyYAML 은 requirements.txt 에 이미 있음)
#          실모델(dinov2 · siglip2)은 pip install -r requirements-fewshot.txt  (torch · transformers · safetensors)
# - 실행 : from src.classifier.image_fewshot import prepare_fewshot, hint_line
# - 출처 : cli_decide/specs/MD-022-image-fewshot-examples (spec · plan · research.md)
#          DINOv2 https://huggingface.co/facebook/dinov2-base (Apache-2.0)
#          SigLIP2 https://huggingface.co/google/siglip2-base-patch16-224 (Apache-2.0)
#----------------------------------------------------------------------
# 동작 방식 :
#   1) 예시 폴더(config/image_examples/<유형>/positive · negative · meta.yaml)를 읽는다       → load_examples()
#   2) 예시 사진마다 임베딩(벡터)을 계산해 캐시 파일에 둔다 (파일 sha256 단위로 증분 계산)     → build_index()
#      => 캐시 키 = 모델 이름(model_id) + 파일 sha256 : 모델이 바뀌면 전부 다시 계산
#   3) 새 사진이 오면 임베딩을 구해 유형별로
#        sim     = 양성 예시와의 코사인 유사도 상위 TOP_K 개 평균
#        neg_sim = 음성 예시와의 코사인 유사도 최댓값 (음성이 없으면 None)
#      을 계산하고, sim ≥ SIM_THRESHOLD 이고 sim − neg_sim ≥ NEG_MARGIN 일 때만 '적용'  → FewshotIndex.match()
#   4) 적용이면 IMAGE_RULES 끝에 힌트 한 줄을 붙여 VLM 이 판정한다                         → hint_line()
#      => 판정 방식(첫 토큰 A/B/C 확률)은 바꾸지 않는다. 등급 상향은 서버(app.py)가 RAISE_GRADE 일 때만.
#
# 주의 :
#   => 기능 끔(FEWSHOT.ENABLED=false, 기본)이면 이 모듈은 torch · transformers 를 import 하지 않고 모델도 읽지 않는다 (FR-008).
#      torch 는 TransformersEmbedder.load() 안에서만 import 한다 (늦은 import).
#   => 실모델 가중치는 오프라인 반입본만 쓴다 : SHA256SUMS 대조 → 맞지 않거나 없으면 오류 + 기능 자동 끔 (판정은 계속).
#   => 캐시에는 벡터만 둔다 (원본 사진 · 썸네일은 저장하지 않음 — 얼굴 등 개인정보 사진 주의, 사용설명서 참고).
#----------------------------------------------------------------------
# 호출 예시
# from src.classifier.image_fewshot import prepare_fewshot, hint_line, open_image_bytes
# index, status = prepare_fewshot(section=settings.get("FEWSHOT"), base_dir="/…/moai_decide")
# if index is not None:
#     fewshot = index.match_image(image=open_image_bytes(image_bytes))
#     if fewshot.get("applied"):
#         extra_rule = hint_line(match=fewshot)
#----------------------------------------------------------------------

import hashlib
import io
import json
import math
import os
import threading
import time
from typing import Callable, List, Optional, Tuple

import yaml      # pip install PyYAML
from PIL import Image   # pip install pillow

# [bong][2026-12-18] MD-022 : 예시 폴더 지문은 MD-006 정책 지문과 같은 계산(dir_sha256)을 씀 → 정책 버전 구성 요소와 값이 같다
from src.policy.policy_version import dir_sha256


# 전역 변수들 선언
#----------------------------------------------------------------------
# 설정이 빠졌을 때 쓰는 기본값 (settings.yaml FEWSHOT 과 같게)
DEFAULT_FEWSHOT_SETTINGS = {
    "ENABLED": False,                         # 기본 끔 : 모델 적재 · 임베딩 계산 안 함
    "DIR": "config/image_examples",           # 예시 폴더 (상대 경로는 moai_decide 기준)
    "MODEL": "dinov2",                        # dinov2 | siglip2 (실모델) | thumb8 (시험 전용 가짜, 모델 파일 불필요)
    "MODEL_PATH": "models/dinov2-base",       # 반입한 가중치 폴더 (상대 경로는 moai_decide 기준)
    "DEVICE": "auto",                         # auto(mps → cpu) | mps | cpu
    "CACHE_PATH": "data/image_examples_cache.json",   # 예시 임베딩 캐시 (벡터만 저장)
    "TOP_K": 3,                               # 양성 유사도 상위 몇 개를 평균할지
    "SIM_THRESHOLD": 0.0,                     # 숫자 하나 또는 모델별 {dinov2: 0.6, siglip2: 0.7} — T015 시험 후 정함
    "NEG_MARGIN": 0.0,                        # 숫자 하나 또는 모델별 dict — sim − neg_sim 최소 차이
    "MIN_POSITIVE": 20,                       # 유형당 권장 최소 양성 장수 (모자라면 경고만, 판정은 함)
    "RAISE_GRADE": False,                     # true 면 유형 기본 등급으로 최종 등급 상향(상향만). false = 힌트만
}

# 지원하는 모델 종류 (MODEL 값)
MODEL_DINOV2 = "dinov2"
MODEL_SIGLIP2 = "siglip2"
MODEL_THUMB8 = "thumb8"                       # 시험 전용 : 8x8 흑백 썸네일 벡터 (torch 없이 결정적으로 같은 값)
REAL_MODELS = [MODEL_DINOV2, MODEL_SIGLIP2]
ALL_MODELS = REAL_MODELS + [MODEL_THUMB8]

# --compare 등에서 모델 경로를 따로 안 줬을 때 쓰는 기본 경로 (research.md 4절 반입 폴더 이름)
DEFAULT_MODEL_PATHS = {
    MODEL_DINOV2: "models/dinov2-base",
    MODEL_SIGLIP2: "models/siglip2-base-patch16-224-vision",
}

# 예시 폴더 규칙
POSITIVE_DIR = "positive"
NEGATIVE_DIR = "negative"
META_FILE = "meta.yaml"
IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"]   # Pillow 가 기본으로 여는 형식
GRADE_CODES = ["C", "S", "O"]
GRADE_RANK = {"O": 0, "S": 1, "C": 2}
SOURCE_FEWSHOT = "fewshot"                    # 최종 등급 출처 : 유형 기본 등급이 최종 등급을 올림 (result.grade_source, RAISE_GRADE)

# 반입 가중치 폴더에 꼭 있어야 하는 파일 (research.md 4절 — .bin(pickle)은 반입하지 않음)
REQUIRED_MODEL_FILES = ["config.json", "preprocessor_config.json", "model.safetensors"]
SHA256SUMS_FILE = "SHA256SUMS"
FORBIDDEN_MODEL_FILES = ["pytorch_model.bin"]   # pickle 가중치 — 임의 코드 실행 위험이 있어 받지 않음

# 경고 코드 (예시 폴더 읽기 · 점검 도구가 같이 씀)
WARN_NO_META = "NO_META"                       # meta.yaml 없음 → 폴더 이름을 유형 이름으로, 기본 등급 없음
WARN_BAD_META = "BAD_META"                     # meta.yaml 을 못 읽거나 DEFAULT_GRADE 가 C/S/O 가 아님
WARN_NO_POSITIVE = "NO_POSITIVE"               # positive/ 에 쓸 사진이 없음 → 그 유형은 판정에 안 씀
WARN_NO_NEGATIVE = "NO_NEGATIVE"               # negative/ 가 비었음 → 음성 차이 기준을 못 씀 (권장)
WARN_TOO_FEW_POSITIVE = "TOO_FEW_POSITIVE"     # 양성이 MIN_POSITIVE 미만
WARN_UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT" # HEIC 등 지원 안 하는 확장자 → 그 파일만 건너뜀
WARN_UNREADABLE_FILE = "UNREADABLE_FILE"       # 확장자는 맞지만 열기 · 임베딩 실패 → 그 파일만 건너뜀
WARN_CONFUSED = "CONFUSED"                     # 두 유형 예시가 너무 비슷함 (점검 도구)
WARN_DUPLICATE = "DUPLICATE_ACROSS_TYPES"      # 같은 사진(같은 sha256)이 두 유형 양성에 모두 있음
WARN_THRESHOLD_UNSET = "THRESHOLD_UNSET"       # SIM_THRESHOLD 가 0 이하 — 문턱을 아직 정하지 않음

CACHE_FORMAT_VERSION = 1
VECTOR_DECIMALS = 6                            # 캐시에 저장할 소수 자리 (파일 크기 줄이기, 코사인 값 영향 없음)
HINT_TEXT_MAX_CHARS = 120                      # 힌트에 넣을 유형 설명 최대 글자 수
THUMB_SIZE = 8                                 # thumb8 가짜 임베더 썸네일 한 변 (8x8 = 64차원)


#------------------------------------------------------------------
# FEWSHOT 설정 dict 에 빠진 키를 기본값으로 채운 새 dict
# -in : section:dict = settings.yaml 의 FEWSHOT (None 이어도 됨)
# -out: merged:dict = 기본값 + 설정값
#------------------------------------------------------------------
def merge_fewshot_settings(section:Optional[dict]) -> dict:
    merged = dict(DEFAULT_FEWSHOT_SETTINGS)
    if section:
        for key, value in section.items():
            merged[key] = value
    merged["MODEL"] = str(merged.get("MODEL") or MODEL_DINOV2).strip().lower()
    return merged


#------------------------------------------------------------------
# 문턱 값 하나를 고른다 : 숫자면 그대로, 모델별 dict 면 그 모델 값 (없으면 0.0)
#   => 유사도 분포가 모델마다 달라서 문턱을 모델별로 따로 둘 수 있게 함 (plan Phase 0 2번)
# -in : value = 0.62 또는 {"dinov2": 0.62, "siglip2": 0.71}
# -in : model_kind:str = 'dinov2'
# -out: threshold:float
#------------------------------------------------------------------
def threshold_for(value, model_kind:str) -> float:
    if isinstance(value, dict):
        chosen = value.get(model_kind, 0.0)
        if chosen is None:
            return 0.0
        return float(chosen)
    if value is None:
        return 0.0
    return float(value)


#------------------------------------------------------------------
# 상대 경로를 moai_decide 기준 절대 경로로
# -in : path:str = 'config/image_examples'
# -in : base_dir:str = '/…/moai_decide'
#------------------------------------------------------------------
def resolve_path(path:str, base_dir:str) -> str:
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(base_dir, path))


#------------------------------------------------------------------
# 파일 바이트 sha256 (16진수 64자)
#------------------------------------------------------------------
def file_sha256(path:str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as source_file:
        while True:
            chunk = source_file.read(1024 * 1024)   # 1MB 씩 읽음 (가중치 파일은 수백 MB)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


#------------------------------------------------------------------
# 경고 한 건 dict 를 만든다
# -out: {"code": 'NO_META', "type": '레이더장비', "file": 'positive/a.heic', "message": '…'}
#------------------------------------------------------------------
def make_warning(code:str, type_key:str, message:str, file:str="") -> dict:
    return {"code": code, "type": type_key, "file": file, "message": message}


#------------------------------------------------------------------
# 프롬프트에 넣을 글을 한 줄로 정리 (고객이 쓴 meta.yaml 글에 줄바꿈이 있어도 규칙 목록 형식이 깨지지 않게)
#------------------------------------------------------------------
def one_line(text:str, max_chars:int=HINT_TEXT_MAX_CHARS) -> str:
    cleaned = " ".join(str(text or "").split())   # 줄바꿈 · 탭 · 연속 공백 → 공백 하나
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "…"
    return cleaned


#######################################################################################################
# 이미지 유형 (예시 묶음 하나)
#######################################################################################################
class ExampleType:

    def __init__(self, key:str, folder:str):
        assert key, f'key is empty'
        self.key = key                      # 폴더 이름 (예: '레이더장비') — 유형을 가리키는 열쇠
        self.folder = folder                # 유형 폴더 절대 경로
        self.name = key                     # 표시 이름 (meta.yaml NAME, 없으면 폴더 이름)
        self.default_grade = ""             # 기관 기본 등급 C/S/O (meta.yaml DEFAULT_GRADE, 없으면 '')
        self.description = ""               # 유형 설명 (meta.yaml DESCRIPTION)
        self.positive_paths:List[str] = []  # 양성 사진 절대 경로 (이름순)
        self.negative_paths:List[str] = []  # 음성 사진 절대 경로 (이름순)

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "default_grade": self.default_grade,
                "description": self.description, "positive": len(self.positive_paths),
                "negative": len(self.negative_paths)}


#------------------------------------------------------------------
# 폴더 하나(positive/ 또는 negative/)에서 사진 경로를 고른다
#   => 숨김 파일 건너뜀, 지원 안 하는 확장자는 경고 후 건너뜀 (그 파일만, spec Edge Cases)
# -in : folder:str = '/…/레이더장비/positive'
# -out: paths:list = 사진 절대 경로 (이름순), warnings:list = 경고 dict
#------------------------------------------------------------------
def list_image_files(folder:str, type_key:str) -> Tuple[List[str], List[dict]]:
    paths:List[str] = []
    warnings:List[dict] = []
    if not os.path.isdir(folder):
        return paths, warnings

    for file_name in sorted(os.listdir(folder)):
        if file_name.startswith("."):
            continue   # .DS_Store 등
        full_path = os.path.join(folder, file_name)
        if not os.path.isfile(full_path):
            continue   # 하위 폴더는 보지 않음 (한 단계만)
        relative_name = os.path.join(os.path.basename(folder), file_name)   # 'positive/a.jpg'
        extension = os.path.splitext(file_name)[1].lower()
        if extension not in IMAGE_EXTENSIONS:
            warnings.append(make_warning(code=WARN_UNSUPPORTED_FORMAT, type_key=type_key, file=relative_name,
                                         message=f"지원하지 않는 형식이라 건너뜀 ({extension or '확장자 없음'}) — JPG · PNG 로 바꿔 넣으세요"))
            continue
        paths.append(full_path)
    return paths, warnings


#------------------------------------------------------------------
# meta.yaml 을 읽어 유형에 이름 · 기본 등급 · 설명을 채운다
# -in : example_type:ExampleType
# -out: warnings:list
#------------------------------------------------------------------
def read_meta(example_type:ExampleType) -> List[dict]:
    warnings:List[dict] = []
    meta_path = os.path.join(example_type.folder, META_FILE)

    # 1) meta.yaml 이 없으면 폴더 이름 · 기본 등급 없음으로 (힌트만 가능, 상향 안 함)
    if not os.path.isfile(meta_path):
        warnings.append(make_warning(code=WARN_NO_META, type_key=example_type.key, file=META_FILE,
                                     message="meta.yaml 이 없어 폴더 이름을 유형 이름으로 쓰고 기본 등급은 비워 둠"))
        return warnings

    # 2) 읽기
    try:
        with open(meta_path, "r", encoding="utf-8") as meta_file:
            meta = yaml.safe_load(meta_file) or {}
    except Exception as e:
        warnings.append(make_warning(code=WARN_BAD_META, type_key=example_type.key, file=META_FILE,
                                     message=f"meta.yaml 을 읽지 못함: {e}"))
        return warnings
    if not isinstance(meta, dict):
        warnings.append(make_warning(code=WARN_BAD_META, type_key=example_type.key, file=META_FILE,
                                     message="meta.yaml 최상위가 키: 값 형식이 아님"))
        return warnings

    # 3) 값 채우기
    name_value = one_line(meta.get("NAME") or "", max_chars=60)
    if name_value:
        example_type.name = name_value
    example_type.description = one_line(meta.get("DESCRIPTION") or "")

    grade_value = str(meta.get("DEFAULT_GRADE") or "").strip().upper()
    if grade_value in GRADE_CODES:
        example_type.default_grade = grade_value
    elif grade_value:
        warnings.append(make_warning(code=WARN_BAD_META, type_key=example_type.key, file=META_FILE,
                                     message=f"DEFAULT_GRADE 는 C · S · O 중 하나여야 함 (지금 '{grade_value}') → 기본 등급 없음으로 둠"))
    return warnings


#------------------------------------------------------------------
# 예시 폴더 전체를 읽는다 (FR-001)
#   => 바로 아래 폴더 하나 = 유형 하나. 파일(README.md 등) · 숨김 폴더는 건너뜀
#   => 양성 사진이 하나도 없는 유형은 판정에 쓰지 않음 (경고)
# -in : folder:str = '/…/config/image_examples'
# -option : min_positive:int = 양성 권장 최소 장수 (default=20) — 모자라면 TOO_FEW_POSITIVE 경고
# -out: types:dict = {유형 키: ExampleType} (양성 있는 유형만), warnings:list = 경고 dict
#------------------------------------------------------------------
def load_examples(folder:str, min_positive:int=20) -> Tuple[dict, List[dict]]:
    assert folder, f'folder is empty'
    types:dict = {}
    warnings:List[dict] = []
    if not os.path.isdir(folder):
        return types, warnings

    for type_key in sorted(os.listdir(folder)):
        type_folder = os.path.join(folder, type_key)
        if type_key.startswith(".") or not os.path.isdir(type_folder):
            continue

        # 1) 유형 · meta
        example_type = ExampleType(key=type_key, folder=type_folder)
        warnings.extend(read_meta(example_type))

        # 2) 양성 · 음성 사진 목록
        positive_paths, positive_warnings = list_image_files(folder=os.path.join(type_folder, POSITIVE_DIR), type_key=type_key)
        negative_paths, negative_warnings = list_image_files(folder=os.path.join(type_folder, NEGATIVE_DIR), type_key=type_key)
        warnings.extend(positive_warnings)
        warnings.extend(negative_warnings)
        example_type.positive_paths = positive_paths
        example_type.negative_paths = negative_paths

        # 3) 장수 점검
        if not positive_paths:
            warnings.append(make_warning(code=WARN_NO_POSITIVE, type_key=type_key,
                                         message="positive/ 에 쓸 사진이 없어 이 유형은 판정에 쓰지 않음"))
            continue
        if len(positive_paths) < min_positive:
            warnings.append(make_warning(code=WARN_TOO_FEW_POSITIVE, type_key=type_key,
                                         message=f"양성 {len(positive_paths)}장 — 권장 {min_positive}장 이상"))
        if not negative_paths:
            warnings.append(make_warning(code=WARN_NO_NEGATIVE, type_key=type_key,
                                         message="negative/ 가 비어 음성 차이 기준(NEG_MARGIN)을 쓰지 못함 — 헷갈리는 사진 몇 장을 권장"))
        types[type_key] = example_type
    return types, warnings


#------------------------------------------------------------------
# 예시 폴더 지문 (정책 버전 구성 요소 · 캐시에 씀) — MD-006 dir_sha256 과 같은 계산
#------------------------------------------------------------------
def folder_fingerprint(folder:str) -> str:
    return dir_sha256(folder)


#######################################################################################################
# 벡터 계산 도우미 (numpy 없이 — 기본 .venv 에 numpy 가 없고, 예시 수십 장 × 768차원이라 순수 파이썬으로 충분)
#######################################################################################################

#------------------------------------------------------------------
# 길이 1 로 정규화한 새 리스트 (영벡터면 그대로 0)
#------------------------------------------------------------------
def normalize(vector:List[float]) -> List[float]:
    squared_sum = 0.0
    for value in vector:
        squared_sum += value * value
    length = math.sqrt(squared_sum)
    if length == 0.0:
        return [0.0] * len(vector)
    normalized:List[float] = []
    for value in vector:
        normalized.append(value / length)
    return normalized


#------------------------------------------------------------------
# 코사인 유사도 (둘 다 정규화된 벡터라고 보고 내적만 함 — 임베더가 늘 정규화해서 돌려줌)
#------------------------------------------------------------------
def cosine(vector_a:List[float], vector_b:List[float]) -> float:
    assert len(vector_a) == len(vector_b), f'vector length differs: {len(vector_a)} != {len(vector_b)}'
    dot_sum = 0.0
    for value_a, value_b in zip(vector_a, vector_b):
        dot_sum += value_a * value_b
    return dot_sum


#------------------------------------------------------------------
# 값 목록에서 큰 것 top_k 개의 평균 (목록이 top_k 보다 짧으면 있는 것만)
#------------------------------------------------------------------
def top_k_mean(values:List[float], top_k:int) -> float:
    assert top_k > 0, f'top_k is wrong'
    if not values:
        return 0.0
    sorted_values = sorted(values, reverse=True)   # 큰 값부터
    chosen = sorted_values[:top_k]
    return sum(chosen) / len(chosen)


#------------------------------------------------------------------
# 사진 바이트 → RGB PIL 이미지 (분류 요청 때 base64 를 풀어 넣음)
#------------------------------------------------------------------
def open_image_bytes(image_bytes:bytes) -> Image.Image:
    assert image_bytes, f'image_bytes is empty'
    image = Image.open(io.BytesIO(image_bytes))
    return image.convert("RGB")


#------------------------------------------------------------------
# 사진 파일 → RGB PIL 이미지
#------------------------------------------------------------------
def open_image_path(path:str) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")   # convert 가 새 이미지를 만들므로 파일은 닫아도 됨


#######################################################################################################
# 임베더 — 공통 모양 : name(캐시 키에 쓰는 모델 id), kind, display_name, embed_image(PIL) → 정규화 벡터
#######################################################################################################

#######################################################################################################
# 시험 전용 가짜 임베더 thumb8 : 사진을 8x8 흑백으로 줄여 평균을 뺀 64차원 벡터
#   => torch 없이 결정적으로 같은 값이 나와 단위 시험 · 점검 도구 시험 · 실서버 없는 흐름 확인에 씀
#   => 실제 판정 품질은 없다 (모양 · 밝기 배치만 봄). 운영 설정에 쓰지 않는다.
#######################################################################################################
class ThumbnailEmbedder:

    def __init__(self, size:int=THUMB_SIZE):
        assert size > 1, f'size is wrong'
        self.size = size
        self.kind = MODEL_THUMB8
        self.display_name = f"thumb{size}"
        self.name = f"{MODEL_THUMB8}:thumb{size}"   # 캐시 키 (가중치가 없으므로 고정 이름)
        self.device = "cpu"

    #------------------------------------------------------------------
    # 사진 한 장 → 정규화 벡터
    # -in : image:PIL.Image
    # -out: vector:list = 길이 size*size
    #------------------------------------------------------------------
    def embed_image(self, image:Image.Image) -> List[float]:
        gray_image = image.convert("L").resize((self.size, self.size), Image.BILINEAR)
        pixel_values = list(gray_image.tobytes())   # 0~255 밝기 size*size 개 (흑백 'L' 은 픽셀당 1바이트, getdata 는 Pillow 14 에서 없어짐)
        mean_value = sum(pixel_values) / len(pixel_values)
        centered:List[float] = []
        for pixel_value in pixel_values:
            centered.append((pixel_value - mean_value) / 255.0)   # 평균을 빼서 '밝기 배치'만 남김
        return normalize(centered)


#------------------------------------------------------------------
# 반입한 가중치 폴더를 검사한다 (모델을 읽기 전에 — torch 없이)
#   => 필수 파일 있음 · .bin(pickle) 없음 · SHA256SUMS 의 모든 파일 sha256 일치 · model.safetensors 가 목록에 있음
# -in : model_path:str = '/…/models/dinov2-base'
# -out: ok:bool, message:str = 실패 이유 (성공이면 model.safetensors sha256)
#------------------------------------------------------------------
def verify_model_dir(model_path:str) -> Tuple[bool, str]:
    # 1) 폴더 · 필수 파일
    if not model_path or not os.path.isdir(model_path):
        return False, f"모델 폴더가 없음 (반입 전?): {model_path}"
    for required_name in REQUIRED_MODEL_FILES:
        if not os.path.isfile(os.path.join(model_path, required_name)):
            return False, f"모델 파일 없음: {required_name} ({model_path})"
    for forbidden_name in FORBIDDEN_MODEL_FILES:
        if os.path.exists(os.path.join(model_path, forbidden_name)):
            return False, f"pickle 가중치({forbidden_name})는 받지 않음 — safetensors 만 반입하세요 ({model_path})"

    # 2) SHA256SUMS 읽기 ('<64자 16진수>  <파일 이름>' 줄 — shasum -a 256 출력 형식)
    sums_path = os.path.join(model_path, SHA256SUMS_FILE)
    if not os.path.isfile(sums_path):
        return False, f"{SHA256SUMS_FILE} 없음 — 반입 절차(research.md 4절)대로 해시 목록을 같이 넣으세요 ({model_path})"
    expected:dict = {}
    with open(sums_path, "r", encoding="utf-8") as sums_file:
        for raw_line in sums_file:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < 2 or len(parts[0]) != 64:
                return False, f"{SHA256SUMS_FILE} 형식 오류: '{line[:80]}'"
            file_name = parts[-1].lstrip("*")   # 'shasum -b' 의 '*파일' 표기도 받음
            expected[file_name] = parts[0].lower()
    if "model.safetensors" not in expected:
        return False, f"{SHA256SUMS_FILE} 에 model.safetensors 가 없음"

    # 3) 대조
    for file_name, expected_hash in expected.items():
        file_path = os.path.join(model_path, file_name)
        if not os.path.isfile(file_path):
            return False, f"{SHA256SUMS_FILE} 에 적힌 파일이 없음: {file_name}"
        actual_hash = file_sha256(file_path)
        if actual_hash != expected_hash:
            return False, f"sha256 불일치: {file_name} (기대 {expected_hash[:12]}…, 실제 {actual_hash[:12]}…)"
    return True, expected["model.safetensors"]


#######################################################################################################
# 실모델 임베더 (DINOv2-B/14 · SigLIP2-B/16 영상부) — transformers 로 로컬 폴더에서만 읽음
#   => [미검증] 실모델 적재 · 출력은 GPU 사용 가능해지면 확인 (tasks T002a · T001). 코드 경로만 준비.
#   => torch · transformers 는 load() 안에서만 import (기능 끔이면 import 자체가 없음, FR-008)
#   => 오프라인 : HF_HUB_OFFLINE=1 · TRANSFORMERS_OFFLINE=1 · local_files_only=True (torch.hub 는 쓰지 않음)
#######################################################################################################
class TransformersEmbedder:

    def __init__(self, kind:str, model_path:str, device:str="auto", weights_sha256:str=""):
        assert kind in REAL_MODELS, f'kind is wrong: {kind}'
        assert model_path, f'model_path is empty'
        self.kind = kind                                     # 'dinov2' | 'siglip2'
        self.model_path = model_path                         # 반입 가중치 폴더
        self.requested_device = device                       # 설정 DEVICE (auto | mps | cpu)
        self.device = ""                                     # 실제로 쓴 장치 (load 뒤 채움)
        self.display_name = os.path.basename(os.path.normpath(model_path))   # 'dinov2-base'
        # 캐시 키 : 종류 + 폴더 이름 + 가중치 sha256 앞 12자 (가중치 판이 바뀌면 캐시 전부 다시 계산)
        self.name = f"{kind}:{self.display_name}@{weights_sha256[:12]}"
        self.lock = threading.Lock()                         # 분류 요청 스레드가 동시에 부르므로 한 번에 하나씩
        self.processor = None
        self.model = None
        self.torch = None

    #------------------------------------------------------------------
    # 모델을 읽는다 (서버 시작 · 점검 도구에서 한 번)
    # -out: error:str = '' 이면 성공, 아니면 이유 (패키지 없음 · 적재 실패)
    #------------------------------------------------------------------
    def load(self) -> str:
        # 1) 오프라인 환경변수 (transformers import 전에)
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

        # 2) 늦은 import — 기능을 켰을 때만 여기까지 옴
        try:
            import torch                                          # pip install -r requirements-fewshot.txt
            from transformers import AutoImageProcessor, AutoModel
        except ImportError as e:
            return f"torch · transformers 가 설치되지 않음 (pip install -r requirements-fewshot.txt): {e}"

        # 3) 장치 고르기 : auto 면 맥 MPS → 없으면 CPU (리눅스는 CPU 휠이라 늘 CPU)
        device = str(self.requested_device or "auto").lower()
        if device == "auto":
            mps_ready = hasattr(torch.backends, "mps") and torch.backends.mps.is_available()
            if mps_ready:
                device = "mps"
            else:
                device = "cpu"

        # 4) 적재 (로컬 파일만, safetensors 만)
        try:
            processor = AutoImageProcessor.from_pretrained(self.model_path, local_files_only=True)
            model = AutoModel.from_pretrained(self.model_path, local_files_only=True, use_safetensors=True)
            model.eval()
            model.to(device)
        except Exception as e:
            return f"모델 적재 실패 ({self.model_path}, device={device}): {e}"

        self.torch = torch
        self.processor = processor
        self.model = model
        self.device = device
        return ""

    #------------------------------------------------------------------
    # 사진 한 장 → 정규화 벡터 (DINOv2 = CLS 풀링 출력, SigLIP2 영상부 = MAP 헤드 풀링 출력)
    #------------------------------------------------------------------
    def embed_image(self, image:Image.Image) -> List[float]:
        assert self.model is not None, f'model is not loaded'
        torch = self.torch
        with self.lock:
            with torch.inference_mode():
                inputs = self.processor(images=image.convert("RGB"), return_tensors="pt")
                pixel_values = inputs["pixel_values"].to(self.device)

                # SigLIP 전체 모델(글자부 포함)을 반입했으면 영상 특징만 뽑음 (영상부만 추출해 반입하는 것이 권장)
                has_image_features = hasattr(self.model, "get_image_features")
                if self.kind == MODEL_SIGLIP2 and has_image_features:
                    vector_tensor = self.model.get_image_features(pixel_values=pixel_values)[0]
                else:
                    outputs = self.model(pixel_values=pixel_values)
                    pooled = getattr(outputs, "pooler_output", None)
                    if pooled is not None:
                        vector_tensor = pooled[0]
                    else:
                        vector_tensor = outputs.last_hidden_state[0, 0]   # 풀링 출력이 없으면 CLS 토큰

                vector_tensor = torch.nn.functional.normalize(vector_tensor.float(), dim=0)
                return vector_tensor.cpu().tolist()


#------------------------------------------------------------------
# 설정으로 임베더를 만든다 (실모델이면 가중치 검사 → 적재까지)
#   => 실패하면 (None, 이유) — 부르는 쪽(서버)이 오류 로그 + 기능 자동 끔
# -in : settings:dict = merge_fewshot_settings() 결과
# -in : base_dir:str = moai_decide 폴더 (상대 경로 기준)
# -option : model_kind:str = 설정 MODEL 대신 쓸 종류 (점검 도구 --compare 용, default='' → 설정값)
# -option : model_path:str = 설정 MODEL_PATH 대신 쓸 경로 (default='' → 설정값, 종류를 바꿨으면 DEFAULT_MODEL_PATHS)
# -out: embedder | None, error:str
#------------------------------------------------------------------
def make_embedder(settings:dict, base_dir:str, model_kind:str="", model_path:str=""):
    # 1) 종류 · 경로 정하기
    kind = str(model_kind or settings.get("MODEL") or MODEL_DINOV2).strip().lower()
    if kind not in ALL_MODELS:
        return None, f"모르는 FEWSHOT.MODEL '{kind}' — {ALL_MODELS} 중 하나"
    if kind == MODEL_THUMB8:
        return ThumbnailEmbedder(), ""

    chosen_path = model_path
    if not chosen_path:
        same_kind_as_settings = kind == str(settings.get("MODEL") or "").strip().lower()
        if same_kind_as_settings:
            chosen_path = str(settings.get("MODEL_PATH") or "")
        else:
            chosen_path = DEFAULT_MODEL_PATHS.get(kind, "")
    absolute_path = resolve_path(chosen_path, base_dir)

    # 2) 가중치 검사 (torch 없이 — 반입 전이면 여기서 끝남)
    ok, verify_message = verify_model_dir(absolute_path)
    if not ok:
        return None, verify_message

    # 3) 적재
    embedder = TransformersEmbedder(kind=kind, model_path=absolute_path, device=str(settings.get("DEVICE") or "auto"),
                                    weights_sha256=verify_message)
    load_error = embedder.load()
    if load_error:
        return None, load_error
    return embedder, ""


#######################################################################################################
# 예시 임베딩 캐시 (FR-002)
#   파일 형식(JSON) : {"format": 1, "model": model_id, "folder_fingerprint": 'sha256:…', "vectors": {파일 sha256: [벡터]}}
#   => 모델 id 가 다르면 통째로 버림 · 같으면 파일 sha256 단위로 재사용(증분) · 안 쓰는 벡터는 지움
#   => 원본 사진 · 파일 이름 · 썸네일은 넣지 않는다 (벡터만)
#######################################################################################################

#------------------------------------------------------------------
# 캐시 파일 읽기 (없거나 깨졌으면 빈 캐시)
#------------------------------------------------------------------
def read_cache(cache_path:str) -> dict:
    empty_cache = {"format": CACHE_FORMAT_VERSION, "model": "", "folder_fingerprint": "", "vectors": {}}
    if not cache_path or not os.path.isfile(cache_path):
        return empty_cache
    try:
        with open(cache_path, "r", encoding="utf-8") as cache_file:
            loaded = json.load(cache_file)
    except Exception as e:
        print(f"[warn]read_cache=>캐시를 읽지 못해 새로 계산: {e}")
        return empty_cache
    if not isinstance(loaded, dict) or loaded.get("format") != CACHE_FORMAT_VERSION:
        return empty_cache
    if not isinstance(loaded.get("vectors"), dict):
        loaded["vectors"] = {}
    return loaded


#------------------------------------------------------------------
# 캐시 파일 쓰기 (임시 파일에 쓰고 바꿔치기 — 쓰다 죽어도 옛 캐시가 남음)
#------------------------------------------------------------------
def write_cache(cache_path:str, cache:dict):
    if not cache_path:
        return
    folder = os.path.dirname(cache_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    temp_path = cache_path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as cache_file:
        json.dump(cache, cache_file, ensure_ascii=False)
    os.replace(temp_path, cache_path)


#######################################################################################################
# 유사도 색인 — 유형별 양성 · 음성 벡터를 들고 새 사진과 비교한다 (FR-003)
#######################################################################################################
class FewshotIndex:

    def __init__(self, embedder, settings:dict, folder:str, fingerprint:str):
        self.embedder = embedder                   # 같은 임베더로 새 사진도 벡터화 (모델이 다르면 비교 의미 없음)
        self.settings = settings                   # merge_fewshot_settings 결과
        self.folder = folder                       # 예시 폴더 절대 경로
        self.fingerprint = fingerprint             # 예시 폴더 지문 'sha256:…'
        self.types:dict = {}                       # {유형 키: ExampleType}
        self.positive_vectors:dict = {}            # {유형 키: [벡터, …]}
        self.negative_vectors:dict = {}            # {유형 키: [벡터, …]}
        self.positive_hashes:dict = {}             # {유형 키: [파일 sha256, …]} — 점검 도구의 중복 확인용
        self.warnings:List[dict] = []              # 폴더 읽기 · 임베딩 경고
        self.stats:dict = {"computed": 0, "reused": 0, "skipped": 0}   # 캐시 통계

        # 판정 기준 (모델별 문턱이면 이 모델 값)
        model_kind = getattr(embedder, "kind", "")
        self.top_k = int(settings.get("TOP_K") or 3)
        self.sim_threshold = threshold_for(settings.get("SIM_THRESHOLD"), model_kind)
        self.neg_margin = threshold_for(settings.get("NEG_MARGIN"), model_kind)

    #------------------------------------------------------------------
    # 정책 버전 구성 요소 값 (예시 폴더 지문 + 모델 id + 판정 기준) — 하나라도 바뀌면 지문이 바뀜 (FR-007)
    #------------------------------------------------------------------
    def component_values(self) -> dict:
        return {"folder_fingerprint": self.fingerprint, "model": self.embedder.name,
                "TOP_K": self.top_k, "SIM_THRESHOLD": self.sim_threshold, "NEG_MARGIN": self.neg_margin,
                "RAISE_GRADE": bool(self.settings.get("RAISE_GRADE"))}

    #------------------------------------------------------------------
    # 유형 하나에 대한 점수
    # -in : vector:list = 새 사진 벡터, type_key:str
    # -out: (sim:float, neg_sim:float|None)
    #------------------------------------------------------------------
    def score_type(self, vector:List[float], type_key:str) -> Tuple[float, Optional[float]]:
        positive_sims:List[float] = []
        for positive_vector in self.positive_vectors.get(type_key, []):
            positive_sims.append(cosine(vector, positive_vector))
        sim = top_k_mean(values=positive_sims, top_k=self.top_k)

        neg_sim = None
        for negative_vector in self.negative_vectors.get(type_key, []):
            negative_value = cosine(vector, negative_vector)
            if neg_sim is None or negative_value > neg_sim:
                neg_sim = negative_value
        return sim, neg_sim

    #------------------------------------------------------------------
    # 문턱 · 음성 차이 기준을 모두 넘는지
    #   => 음성 예시가 없으면 차이 기준은 통과로 봄 (NO_NEGATIVE 경고로 알림)
    #------------------------------------------------------------------
    def passes(self, sim:float, neg_sim:Optional[float]) -> bool:
        above_threshold = sim >= self.sim_threshold
        if neg_sim is None:
            return above_threshold
        enough_margin = (sim - neg_sim) >= self.neg_margin
        return above_threshold and enough_margin

    #------------------------------------------------------------------
    # 새 사진 벡터와 모든 유형을 비교해 근거 dict 를 만든다
    #   => 기준을 넘는 유형이 여럿이면 sim 이 가장 높은 하나만 적용 (spec Edge Cases — 두 유형에 같은 사진)
    #   => 넘는 유형이 없으면 sim 이 가장 높은 유형을 applied=false 로 남김 (근거 · 문턱 조정용)
    # -in : vector:list
    # -out: fewshot:dict = {type, key, default_grade, sim, neg_sim, applied, raised, model} (유형이 없으면 {})
    #------------------------------------------------------------------
    def match(self, vector:List[float]) -> dict:
        best_applied = None      # (sim, neg_sim, 유형 키) — 기준 통과 중 최고
        best_any = None          # 통과 여부와 상관없이 최고
        for type_key in sorted(self.positive_vectors):
            sim, neg_sim = self.score_type(vector=vector, type_key=type_key)
            candidate = (sim, neg_sim, type_key)
            if best_any is None or sim > best_any[0]:
                best_any = candidate
            if self.passes(sim=sim, neg_sim=neg_sim):
                if best_applied is None or sim > best_applied[0]:
                    best_applied = candidate

        if best_any is None:
            return {}
        applied = best_applied is not None
        chosen = best_any
        if applied:
            chosen = best_applied

        sim, neg_sim, type_key = chosen
        example_type = self.types[type_key]
        rounded_neg_sim = None
        if neg_sim is not None:
            rounded_neg_sim = round(neg_sim, 4)
        return {
            "type": example_type.name,                     # 표시 이름 (meta NAME)
            "key": type_key,                               # 폴더 이름
            "default_grade": example_type.default_grade,   # 기관 기본 등급 (없으면 '')
            "description": example_type.description,       # 힌트에 넣을 설명
            "sim": round(sim, 4),                          # 양성 top-k 평균 코사인
            "neg_sim": rounded_neg_sim,                    # 음성 최대 코사인 (음성 없으면 None)
            "applied": applied,                            # 힌트를 넣었는지
            "raised": False,                               # 등급을 올렸는지 (서버가 RAISE_GRADE 일 때 채움)
            "model": self.embedder.display_name,           # 'dinov2-base'
        }

    #------------------------------------------------------------------
    # 사진 한 장 → 임베딩 → match (걸린 시간 ms 포함, SC-002 기록용)
    # -in : image:PIL.Image
    # -out: fewshot:dict (+ 'ms')
    #------------------------------------------------------------------
    def match_image(self, image:Image.Image) -> dict:
        start_time = time.time()
        vector = self.embedder.embed_image(image)
        fewshot = self.match(vector=vector)
        if fewshot:
            fewshot["ms"] = int((time.time() - start_time) * 1000)
        return fewshot

    #------------------------------------------------------------------
    # 상태 요약 (시작 로그 · reload 응답)
    #------------------------------------------------------------------
    def summary(self) -> dict:
        type_list:list = []
        for type_key in sorted(self.types):
            type_list.append(self.types[type_key].to_dict())
        return {"model": self.embedder.name, "device": getattr(self.embedder, "device", ""),
                "folder": self.folder, "folder_fingerprint": self.fingerprint, "types": type_list,
                "sim_threshold": self.sim_threshold, "neg_margin": self.neg_margin, "top_k": self.top_k,
                "cache": dict(self.stats)}


#------------------------------------------------------------------
# 사진 한 장의 벡터를 캐시에서 찾거나 새로 계산한다
# -out: (vector|None, sha256:str, computed:bool, warning:dict|None)
#------------------------------------------------------------------
def embed_with_cache(path:str, embedder, cached_vectors:dict, type_key:str, folder:str):
    relative_name = os.path.relpath(path, folder)
    try:
        sha256 = file_sha256(path)
    except Exception as e:
        return None, "", False, make_warning(code=WARN_UNREADABLE_FILE, type_key=type_key, file=relative_name,
                                             message=f"파일을 읽지 못해 건너뜀: {e}")
    if sha256 in cached_vectors:
        return cached_vectors[sha256], sha256, False, None
    try:
        vector = embedder.embed_image(open_image_path(path))
    except Exception as e:
        return None, sha256, False, make_warning(code=WARN_UNREADABLE_FILE, type_key=type_key, file=relative_name,
                                                 message=f"사진을 열거나 임베딩하지 못해 건너뜀: {e}")
    return vector, sha256, True, None


#------------------------------------------------------------------
# 예시 폴더 → 색인 (캐시 증분 사용)
# -in : folder:str = 예시 폴더 절대 경로
# -in : embedder = ThumbnailEmbedder | TransformersEmbedder
# -in : settings:dict = merge_fewshot_settings 결과
# -option : cache_path:str = 캐시 파일 절대 경로 (default='' → 캐시 안 씀 · 점검 도구)
# -out: index:FewshotIndex
#------------------------------------------------------------------
def build_index(folder:str, embedder, settings:dict, cache_path:str="") -> FewshotIndex:
    assert folder, f'folder is empty'
    assert embedder is not None, f'embedder is None'

    # 1) 폴더 읽기 · 지문
    types, warnings = load_examples(folder=folder, min_positive=int(settings.get("MIN_POSITIVE") or 20))
    index = FewshotIndex(embedder=embedder, settings=settings, folder=folder, fingerprint=folder_fingerprint(folder))
    index.warnings = list(warnings)

    # 2) 캐시 읽기 — 모델 id 가 다르면 통째로 버림 (다른 모델 벡터끼리는 비교 의미 없음)
    cache = read_cache(cache_path)
    cached_vectors:dict = {}
    if cache.get("model") == embedder.name:
        cached_vectors = cache.get("vectors") or {}

    # 3) 유형별 양성 · 음성 벡터 (캐시에 있으면 재사용, 없으면 계산)
    used_vectors:dict = {}       # 이번에 쓴 벡터만 새 캐시에 남김 (지운 사진의 벡터는 버림)
    for type_key, example_type in types.items():
        for path_list_name in ["positive", "negative"]:
            paths = example_type.positive_paths
            if path_list_name == "negative":
                paths = example_type.negative_paths
            vectors:list = []
            hashes:list = []
            for path in paths:
                vector, sha256, computed, warning = embed_with_cache(path=path, embedder=embedder, cached_vectors=cached_vectors,
                                                                     type_key=type_key, folder=os.path.join(folder, type_key))
                if warning is not None:
                    index.warnings.append(warning)
                    index.stats["skipped"] += 1
                    continue
                if computed:
                    index.stats["computed"] += 1
                else:
                    index.stats["reused"] += 1
                vectors.append(vector)
                hashes.append(sha256)
                used_vectors[sha256] = vector
            if path_list_name == "positive":
                index.positive_vectors[type_key] = vectors
                index.positive_hashes[type_key] = hashes
            else:
                index.negative_vectors[type_key] = vectors

        # 양성이 모두 못 열린 유형은 판정에서 뺌
        if not index.positive_vectors.get(type_key):
            index.positive_vectors.pop(type_key, None)
            index.warnings.append(make_warning(code=WARN_NO_POSITIVE, type_key=type_key,
                                               message="양성 사진을 하나도 임베딩하지 못해 이 유형은 판정에 쓰지 않음"))
            continue
        index.types[type_key] = example_type

    # 4) 캐시 쓰기 (바뀐 것이 있을 때만 — 매번 같은 파일을 다시 쓰지 않게)
    if cache_path:
        cache_changed = (cache.get("model") != embedder.name or cache.get("folder_fingerprint") != index.fingerprint
                         or index.stats["computed"] > 0 or set(cached_vectors) != set(used_vectors))
        if cache_changed:
            rounded_vectors:dict = {}
            for sha256, vector in used_vectors.items():
                rounded_list:list = []
                for value in vector:
                    rounded_list.append(round(float(value), VECTOR_DECIMALS))
                rounded_vectors[sha256] = rounded_list
            write_cache(cache_path=cache_path, cache={"format": CACHE_FORMAT_VERSION, "model": embedder.name,
                                                      "folder_fingerprint": index.fingerprint, "vectors": rounded_vectors})
    return index


#------------------------------------------------------------------
# 서버 시작 · 다시 읽기 때 부르는 준비 함수 (기능 끔이면 아무것도 읽지 않음, FR-008)
# -in : section:dict = settings.yaml 의 FEWSHOT (None 이어도 됨)
# -in : base_dir:str = moai_decide 폴더
# -option : embedder_factory = (settings, base_dir) → (embedder|None, error) (default=None → make_embedder)
#           => 다시 읽기 때 이미 읽은 모델을 그대로 쓰거나, 시험에서 가짜를 넣을 때
# -out: index:FewshotIndex|None, status:dict = {enabled, active, error, warnings, …}
#       => active=false 면 기능이 꺼진 것과 같게 동작 (판정은 계속, spec Edge Cases)
#------------------------------------------------------------------
def prepare_fewshot(section:Optional[dict], base_dir:str,
                    embedder_factory:Optional[Callable] = None):
    settings = merge_fewshot_settings(section)
    status:dict = {"enabled": bool(settings.get("ENABLED")), "active": False, "error": "", "warnings": [],
                   "model": settings.get("MODEL"), "raise_grade": bool(settings.get("RAISE_GRADE"))}

    # 1) 꺼져 있으면 여기서 끝 (모델 · torch · 폴더 아무것도 안 건드림)
    if not settings.get("ENABLED"):
        return None, status

    # 2) 예시 폴더
    folder = resolve_path(str(settings.get("DIR") or ""), base_dir)
    status["folder"] = folder
    if not os.path.isdir(folder):
        status["error"] = f"예시 폴더가 없음: {folder}"
        return None, status

    # 3) 임베더 (실모델이면 가중치 SHA256 검사 + 적재 — 실패면 기능 자동 끔)
    factory = embedder_factory
    if factory is None:
        factory = make_embedder
    embedder, embedder_error = factory(settings, base_dir)
    if embedder is None:
        status["error"] = embedder_error or "임베더를 만들지 못함"
        return None, status

    # 4) 색인 (캐시 증분)
    cache_path = resolve_path(str(settings.get("CACHE_PATH") or ""), base_dir)
    try:
        index = build_index(folder=folder, embedder=embedder, settings=settings, cache_path=cache_path)
    except Exception as e:
        status["error"] = f"예시 색인을 만들지 못함: {e}"
        return None, status

    # 5) 상태 · 경고
    status["active"] = bool(index.types)
    status["warnings"] = list(index.warnings)
    status.update(index.summary())
    if not index.types:
        status["error"] = "판정에 쓸 유형이 없음 (양성 사진이 있는 유형 폴더가 하나도 없음)"
        return None, status
    if index.sim_threshold <= 0.0:
        status["warnings"].append(make_warning(code=WARN_THRESHOLD_UNSET, type_key="",
                                               message=f"SIM_THRESHOLD 가 {index.sim_threshold} — 문턱을 정하지 않아 거의 모든 사진에 힌트가 붙음 "
                                                       f"(tools/fewshot_check.py 제안값으로 정하세요)"))
    return index, status


#------------------------------------------------------------------
# VLM 규칙 끝에 붙일 힌트 한 줄 (FR-004)
#   => 판정은 VLM 이 사진을 보고 한다 : '그 유형이 맞는지 확인해 판단' 으로 써서 힌트만으로 등급이 정해지지 않게
# -in : match:dict = FewshotIndex.match() 결과 (applied=true)
# -out: hint:str
#------------------------------------------------------------------
def hint_line(match:dict) -> str:
    assert match, f'match is empty'
    type_name = one_line(match.get("type") or match.get("key") or "", max_chars=60)
    grade = str(match.get("default_grade") or "")
    grade_text = ""
    if grade:
        grade_text = f"(기관 기본 등급 {grade})"
    hint = (f"이 사진은 기관이 등록한 예시 유형 '{type_name}'{grade_text}와 매우 비슷하다. "
            f"그 유형이 맞는지 사진으로 확인해 판단한다.")
    description = one_line(match.get("description") or "")
    if description:
        hint += f" 유형 설명: {description}"
    return hint


#------------------------------------------------------------------
# 응답 rationale.fewshot 에 넣을 dict (설명 · 내부 키는 빼고 spec 근거 필드만)
#   => {type, sim, neg_sim, applied, raised, model, default_grade, ms}
#------------------------------------------------------------------
def rationale_fields(match:dict) -> dict:
    if not match:
        return {}
    fields:dict = {}
    for key in ["type", "default_grade", "sim", "neg_sim", "applied", "raised", "model", "ms", "error"]:
        if key in match:
            fields[key] = match[key]
    return fields
