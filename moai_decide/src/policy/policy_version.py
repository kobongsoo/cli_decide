#----------------------------------------------------------------------
# 판정 기준 구성 요소 지문 · 정책 묶음 지문 (MD-006 1단계)
# - 설치 : 없음 (표준 라이브러리)
# - 실행 : from src.policy.policy_version import PolicyRegistry
# - 출처 : cli_decide/specs/MD-006-policy-version-reclassify (FR-001 · FR-001a, plan 결정 1 · 3 · 5 · 6)
#----------------------------------------------------------------------
# 왜 필요한가 :
#   => 판정 결과를 바꾸는 기준이 cso_policy.yaml 하나가 아니다. 트리아지 문턱(TRIAGE), 업무 기본등급 매핑,
#      택소노미(분류체계 JSON + 설명 YAML), 유의어 사전도 결과를 바꾼다.
#   => 그래서 구성 요소마다 지문(sha256)을 내고, 그것들을 묶은 '정책 묶음 지문'(policy_version)을 만든다.
#      어느 구성 요소가 바뀌었는지로 재분류 대상을 고를 수 있다 (예 : 업무 매핑만 바뀐 결과).
#
# 지문 계산 (plan 결정 1 · 5) :
#   file     : 파일 바이트 sha256 (주석 · 공백만 고쳐도 바뀜)
#   files    : 여러 파일 바이트를 순서대로 이어 sha256 (예 : 분류체계 JSON + 설명 YAML)
#   settings : 설정 절 dict 를 키 정렬 JSON 으로 만든 sha256 (settings.yaml 전체는 안 씀 — 포트 · 경로 같은 판정 무관 값이 섞임)
#   dir      : 폴더 안 파일들을 이름순으로 '이름\0바이트' 이어 sha256
#   묶음     : sha256( 이름순 '이름=지문' 줄들 )   (plan 결정 6)
#----------------------------------------------------------------------
# 호출 예시
# registry = PolicyRegistry()
# registry.register_file(name="cso_policy", path="config/cso_policy.yaml")
# registry.register_settings(name="triage", values={"C_RISK_THRESHOLD": 0.1, …})
# registry.version                          # 'sha256:9e1f…' (묶음 지문)
# registry.components_for(["cso_policy"])   # {'cso_policy': 'sha256:ab12…'} (결과에 넣을 '적용된' 구성 요소만)
#----------------------------------------------------------------------

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from typing import List, Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
KIND_FILE = "file"
KIND_FILES = "files"
KIND_SETTINGS = "settings"
KIND_DIR = "dir"
HASH_PREFIX = "sha256:"
READ_CHUNK_SIZE = 1024 * 1024   # 큰 파일(LoRA 어댑터 등)을 1MB 씩 읽음


#------------------------------------------------------------------
# 지금 시각 (서버 지역 시간대 포함 ISO)
#------------------------------------------------------------------
def now_local_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


#------------------------------------------------------------------
# 파일들의 바이트를 순서대로 이어 sha256
# -in : paths:list = ['/a.json', '/a.descriptions.yaml'] (없는 파일은 건너뜀)
# -out: digest:str = 'sha256:…' (읽은 파일이 하나도 없으면 '')
#------------------------------------------------------------------
def files_sha256(paths:List[str]) -> str:
    hasher = hashlib.sha256()
    read_count:int = 0
    for path in paths:
        if not path or not os.path.isfile(path):
            continue
        with open(path, "rb") as source_file:
            while True:
                chunk = source_file.read(READ_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
        read_count += 1
    if read_count == 0:
        return ""
    return HASH_PREFIX + hasher.hexdigest()


#------------------------------------------------------------------
# 설정 절 지문 : 키 정렬 JSON 의 sha256 (같은 값이면 키 순서 · 공백과 상관없이 같은 지문)
#------------------------------------------------------------------
def settings_sha256(values:dict) -> str:
    canonical_text = json.dumps(values or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return HASH_PREFIX + hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


#------------------------------------------------------------------
# 폴더 지문 : 파일 이름순으로 '상대이름\0바이트\0' 을 이어 sha256 (이름이 바뀌어도 지문이 바뀜)
#   => 숨김 파일('.' 으로 시작)은 뺌 (.DS_Store 같은 것 때문에 지문이 흔들리지 않게)
#------------------------------------------------------------------
def dir_sha256(folder:str) -> str:
    if not folder or not os.path.isdir(folder):
        return ""
    relative_paths:list = []
    for root, _dirs, files in os.walk(folder):
        for file_name in files:
            if file_name.startswith("."):
                continue
            full_path = os.path.join(root, file_name)
            relative_paths.append(os.path.relpath(full_path, folder))
    relative_paths.sort()

    hasher = hashlib.sha256()
    for relative_path in relative_paths:
        hasher.update(relative_path.encode("utf-8") + b"\0")
        with open(os.path.join(folder, relative_path), "rb") as source_file:
            while True:
                chunk = source_file.read(READ_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
        hasher.update(b"\0")
    return HASH_PREFIX + hasher.hexdigest()


#------------------------------------------------------------------
# 묶음 지문 : 이름순 '이름=지문' 줄들의 sha256
# -in : components:dict = {이름: 'sha256:…'}
# -out: version:str = 'sha256:…' (구성 요소가 없으면 '')
#------------------------------------------------------------------
def bundle_version(components:dict) -> str:
    if not components:
        return ""
    lines:list = []
    for name in sorted(components):
        lines.append(f"{name}={components[name]}")
    joined_text = "\n".join(lines)
    return HASH_PREFIX + hashlib.sha256(joined_text.encode("utf-8")).hexdigest()


#######################################################################################################
# 구성 요소 등록부
#   => 서버 시작 · POST /policy/reload 때 각 로더가 자기 구성 요소를 등록(다시 등록하면 덮어씀)한다.
#   => 새 판정 기준 파일이 생기면 register_* 한 줄로 추가한다 (FR-001).
#######################################################################################################
class PolicyRegistry:

    def __init__(self):
        self.lock = threading.Lock()     # 분류 요청 스레드와 reload 가 동시에 읽고 쓰므로
        self.components:dict = {}        # {이름: {name, kind, source, sha256, loaded_at}}
        self.loaded_at:str = ""          # 마지막으로 지문을 (다시) 계산한 시각

    #------------------------------------------------------------------
    # 구성 요소 하나를 등록한다. (지문이 비면 등록하지 않음 — 파일이 없으면 기록할 것도 없음)
    # -out: sha256:str = 등록한 지문 ('' 이면 등록 안 함)
    #------------------------------------------------------------------
    def _register(self, name:str, kind:str, source, sha256:str) -> str:
        assert name, f'name is empty'
        with self.lock:
            if not sha256:
                self.components.pop(name, None)
                return ""
            loaded_at = now_local_iso()
            self.components[name] = {"name": name, "kind": kind, "source": source, "sha256": sha256, "loaded_at": loaded_at}
            self.loaded_at = loaded_at
            return sha256

    def register_file(self, name:str, path:str) -> str:
        return self._register(name=name, kind=KIND_FILE, source=path, sha256=files_sha256([path]))

    def register_files(self, name:str, paths:List[str]) -> str:
        existing_paths = [path for path in paths if path and os.path.isfile(path)]   # 실제로 읽은 파일만 출처로
        return self._register(name=name, kind=KIND_FILES, source=existing_paths, sha256=files_sha256(existing_paths))

    def register_settings(self, name:str, values:dict, section:str="") -> str:
        return self._register(name=name, kind=KIND_SETTINGS, source=section or name, sha256=settings_sha256(values))

    def register_dir(self, name:str, folder:str) -> str:
        return self._register(name=name, kind=KIND_DIR, source=folder, sha256=dir_sha256(folder))

    def unregister(self, name:str):
        with self.lock:
            self.components.pop(name, None)

    def unregister_prefix(self, prefix:str):
        # 'taxonomy:' 로 시작하는 것 모두 (택소노미를 다시 읽을 때 옛 이름이 남지 않게)
        with self.lock:
            for name in list(self.components):
                if name.startswith(prefix):
                    self.components.pop(name, None)

    #------------------------------------------------------------------
    # [bong][2026-12-18] MD-021 : 이름이 prefixes 중 하나로 시작하는 구성 요소를 복사해 둔다 (다시 읽기 실패 때 되돌리기용)
    # -in : prefixes:list = ['taxonomy:', 'synonyms']
    # -out: saved:dict = {이름: 구성 요소 dict 복사본}
    #------------------------------------------------------------------
    def save_prefixes(self, prefixes:List[str]) -> dict:
        saved:dict = {}
        with self.lock:
            for name, component in self.components.items():
                for prefix in prefixes:
                    if name.startswith(prefix):
                        saved[name] = dict(component)
                        break
        return saved

    #------------------------------------------------------------------
    # [bong][2026-12-18] MD-021 : save_prefixes 로 복사해 둔 상태로 되돌린다
    #   => 같은 prefixes 로 시작하는 지금 구성 요소를 모두 지우고 복사본을 다시 넣음 (loaded_at 은 바꾸지 않음)
    #------------------------------------------------------------------
    def restore_prefixes(self, prefixes:List[str], saved:dict):
        with self.lock:
            for name in list(self.components):
                for prefix in prefixes:
                    if name.startswith(prefix):
                        self.components.pop(name, None)
                        break
            for name, component in saved.items():
                self.components[name] = dict(component)

    #------------------------------------------------------------------
    # 지금 등록된 구성 요소 지문 {이름: 지문}
    #------------------------------------------------------------------
    def fingerprints(self) -> dict:
        with self.lock:
            result:dict = {}
            for name, component in self.components.items():
                result[name] = component["sha256"]
            return result

    @property
    def version(self) -> str:
        return bundle_version(self.fingerprints())

    #------------------------------------------------------------------
    # 결과에 넣을 '적용된' 구성 요소 지문만 고른다. (등록 안 된 이름은 뺌, FR-001a)
    # -in : used_names:list = ['cso_policy', 'triage']
    # -out: components:dict = {'cso_policy': 'sha256:…', 'triage': 'sha256:…'}
    #------------------------------------------------------------------
    def components_for(self, used_names:List[str]) -> dict:
        all_fingerprints = self.fingerprints()
        selected:dict = {}
        for name in sorted(set(used_names)):
            if name in all_fingerprints:
                selected[name] = all_fingerprints[name]
        return selected

    #------------------------------------------------------------------
    # GET /policy/version 응답용
    #------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self.lock:
            components = [dict(component) for _name, component in sorted(self.components.items())]
            loaded_at = self.loaded_at
        fingerprint_map = {component["name"]: component["sha256"] for component in components}   # 이름 → 지문
        return {"policy_version": bundle_version(fingerprint_map), "policy_loaded_at": loaded_at,
                "components": components}


#------------------------------------------------------------------
# LoRA 어댑터 이름 · 지문 (plan 결정 2) : '<폴더 이름>@<adapters.safetensors sha256 앞 12자>'
#   => 같은 이름으로 다시 학습해도 지문으로 구분된다.
# -in : adapter_path:str = '/…/qwen35-4b-mc-lora' (폴더 또는 .safetensors 파일)
# -out: label:str ('' 이면 어댑터 없음 · 못 읽음)
# [bong][2026-12-18] MD-019 : PEFT 폴더(vLLM 용, adapter_model.safetensors)도 지문을 만든다 (MLX 파일이 있으면 그것 먼저 — 예전과 같음)
#------------------------------------------------------------------
def lora_label(adapter_path:str) -> str:
    if not adapter_path:
        return ""
    adapter_path = adapter_path.rstrip("/")
    if os.path.isdir(adapter_path):
        weights_path = os.path.join(adapter_path, "adapters.safetensors")
        # [bong][2026-12-18] MD-019 : MLX 어댑터 파일이 없고 PEFT 파일이 있으면 그 파일로 지문
        peft_weights_path = os.path.join(adapter_path, "adapter_model.safetensors")
        if not os.path.exists(weights_path) and os.path.exists(peft_weights_path):
            weights_path = peft_weights_path
        adapter_name = os.path.basename(adapter_path)
    else:
        weights_path = adapter_path
        adapter_name = os.path.basename(os.path.dirname(adapter_path)) or os.path.basename(adapter_path)
    digest = files_sha256([weights_path])
    if not digest:
        return ""
    return f"{adapter_name}@{digest[len(HASH_PREFIX):len(HASH_PREFIX) + 12]}"


#------------------------------------------------------------------
# 모델 경로 · 이름을 짧은 이름으로 ('/Volumes/…/Qwen3.5-4B-MLX-4bit' → 'Qwen3.5-4B-MLX-4bit')
#------------------------------------------------------------------
def short_model_name(model:Optional[str]) -> str:
    if not model:
        return ""
    return os.path.basename(str(model).rstrip("/")) or str(model)


#######################################################################################################
# 모델 호출 기록 (요청 하나 안에서 실제로 부른 모델 서버 · 모델 이름, FR-002)
#   => 분류 경로마다 어떤 모델을 부르는지 따로 적지 않고, 모델 서버로 보내는 POST 세 곳(logits._post ·
#      VlmClassifier._post_json · VideoClassifier._post_json)이 note_model_call() 을 부르게 했다.
#   => 스레드마다 따로 기록 (분류 한 건은 한 스레드에서 끝나고, 일괄 분류는 건마다 다른 스레드)
#######################################################################################################
_g_call_trace = threading.local()


def start_call_trace():
    _g_call_trace.calls = []   # [(url, model), …] — 분류 한 건 시작 때 비움


#------------------------------------------------------------------
# 모델 서버 호출 한 번을 기록한다. (기록 중이 아니면 아무것도 안 함 — 서버 시작 점검 등)
# -in : url:str = 'http://localhost:8082/v1/chat/completions', model:str = 요청 본문의 model
#------------------------------------------------------------------
def note_model_call(url:str, model):
    calls = getattr(_g_call_trace, "calls", None)
    if calls is None:
        return
    calls.append((str(url or ""), str(model or "")))


def finish_call_trace() -> list:
    calls = getattr(_g_call_trace, "calls", None) or []
    _g_call_trace.calls = None
    return list(calls)


#------------------------------------------------------------------
# 기록한 호출 → 결과의 models {llm, lora, vlm}
#   => 주소가 LLM 서버로 시작하면 llm (+ 그 서버에 붙인 LoRA), VLM 서버로 시작하면 vlm
# -in : calls:list = finish_call_trace() 결과
# -in : llm_base_url · vlm_base_url:str = settings MODELS 의 서버 주소
# -in : lora:str = lora_label() 결과 ('' 이면 어댑터 없음)
# -option : llm_backend:str = [bong][2026-12-18] MD-019 텍스트 LLM 백엔드 'mlx' | 'vllm' (LLM 을 불렀을 때만 남김, ''=안 남김)
# -out: models:dict = {'llm': 'Qwen3.5-4B-MLX-4bit', 'lora': '…', 'llm_backend': 'vllm', 'vlm': '…'} (부른 것만, mlx 기본은 llm_backend 를 안 넘겨 기록 안 함)
#------------------------------------------------------------------
def models_from_calls(calls:list, llm_base_url:str, vlm_base_url:str, lora:str = "", llm_backend:str = "") -> dict:
    models:dict = {}
    llm_prefix = (llm_base_url or "").rstrip("/")
    vlm_prefix = (vlm_base_url or "").rstrip("/")
    for url, model in calls:
        is_llm_call = bool(llm_prefix) and url.startswith(llm_prefix)
        is_vlm_call = bool(vlm_prefix) and url.startswith(vlm_prefix)
        if is_llm_call:
            models["llm"] = short_model_name(model) or "auto"
            if lora:
                models["lora"] = lora
            if llm_backend:
                models["llm_backend"] = llm_backend   # [bong][2026-12-18] MD-019 (FR-004)
        elif is_vlm_call:
            models["vlm"] = short_model_name(model) or "auto"
    return models
