#----------------------------------------------------------------------
# MLX LoRA 어댑터 → PEFT(vLLM --lora-modules) 형식 변환 도구 (MD-019 US3)
# - 설치 : 없음 (표준 라이브러리만 사용 — safetensors · numpy 패키지 없이 직접 읽고 씀)
# - 실행 : cd moai_decide && .venv/bin/python tools/convert_lora_mlx_to_peft.py \
#            --mlx /Volumes/데이터/project/Decide/finetune/out/qwen35-4b-mc-lora \
#            --base Qwen/Qwen3.5-4B --out out/qwen35-4b-mc-lora-peft
#          → 리눅스에서 : vllm serve /models/Qwen3.5-4B --enable-lora --lora-modules mc=/models/qwen35-4b-mc-lora-peft --max-logprobs 20
# - 출처 : safetensors 형식 https://github.com/huggingface/safetensors (8바이트 머리 길이 + JSON 머리 + 텐서 바이트)
#          PEFT LoRA 설정 https://huggingface.co/docs/peft/package_reference/lora
#          MLX 쪽 계산식 : mlx_vlm/trainer/peft/lora_layers.py LoRALinear (~/mlx/.venv)
# - 주의 : 실제 4B 어댑터 변환 · vLLM 기동은 리눅스 GPU 서버 확보 후 확인 (미검증). 이 파일은 작은 가짜 텐서로만 시험함.
#----------------------------------------------------------------------
# 두 형식의 계산식 (specs/MD-019-inference-backend-vllm/research.md T016)
#   MLX  (mlx_vlm LoRALinear) : y = W·x + scale · (x @ lora_a) @ lora_b
#          lora_a : (in, r)   lora_b : (r, out)   scale = adapter_config.json lora_parameters.scale (= alpha / r)
#   PEFT (vLLM 이 읽음)        : y = W·x + (lora_alpha / r) · B @ (A @ x)
#          lora_A.weight : (r, in)   lora_B.weight : (out, r)
#   => A = lora_aᵀ, B = lora_bᵀ, lora_alpha = scale × r 로 바꾸면 같은 값이 된다.
# 이름 바꾸기
#   MLX  : language_model.model.layers.3.self_attn.q_proj.lora_a
#   PEFT : base_model.model.<TARGET_PREFIX>layers.3.self_attn.q_proj.lora_A.weight
#   TARGET_PREFIX 기본 'model.language_model.' — HF Qwen3.5 (멀티모달 구조) 이름 기준. 원본 가중치 이름이 다르면 --target-prefix 로 바꿈
#   (원본 HF 모델의 model.safetensors.index.json 'weight_map' 키를 보고 'layers.0.' 앞부분을 그대로 쓰면 된다)
#----------------------------------------------------------------------

import argparse
import array
import hashlib
import json
import os
import struct
import sys
from typing import Dict, List, Tuple

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_SOURCE_PREFIX = "language_model.model."    # MLX(mlx_vlm) 어댑터 키 앞부분
DEFAULT_TARGET_PREFIX = "model.language_model."    # HF 원본 모델 안에서 같은 층의 앞부분 (PEFT 는 앞에 base_model.model. 을 더 붙임)
PEFT_ROOT = "base_model.model."                    # PEFT 가 저장하는 키 맨 앞
DTYPE_SIZES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1}
ARRAY_TYPECODE_BY_SIZE = {1: "B", 2: "H", 4: "I", 8: "Q"}   # 전치는 값을 계산하지 않고 '칸'만 옮기므로 같은 크기 정수형으로 다룸
MLX_WEIGHTS_NAME = "adapters.safetensors"
PEFT_WEIGHTS_NAME = "adapter_model.safetensors"


#----------------------------------------------------------------------
# 1. safetensors 읽기 · 쓰기 (패키지 없이)
#----------------------------------------------------------------------

#------------------------------------------------------------------
# safetensors 파일을 읽는다.
# -in : path = '/…/adapters.safetensors'
# -out: tensors:dict = {'이름': {'dtype': 'F32', 'shape': [2560, 16], 'data': bytes}, ...}
# -out: metadata:dict = 머리의 __metadata__ (없으면 {})
#------------------------------------------------------------------
def read_safetensors(path:str):
    assert path, f'path is empty'
    with open(path, "rb") as weights_file:
        raw = weights_file.read()

    # 1) 머리 길이(8바이트, little-endian) → JSON 머리
    header_length = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8:8 + header_length].decode("utf-8"))
    data_start = 8 + header_length

    # 2) 텐서마다 바이트 잘라 담기
    tensors:dict = {}
    metadata:dict = {}
    for name, info in header.items():
        if name == "__metadata__":
            metadata = dict(info or {})
            continue
        begin, end = info["data_offsets"]
        tensors[name] = {"dtype": info["dtype"], "shape": list(info["shape"]),
                         "data": raw[data_start + begin:data_start + end]}
    return tensors, metadata


#------------------------------------------------------------------
# safetensors 파일을 쓴다. (이름 순으로 붙여 씀, 머리는 8바이트 배수로 공백 채움)
# -in : path = '/…/adapter_model.safetensors'
# -in : tensors:dict = read_safetensors 와 같은 모양
# -option : metadata:dict = {'format': 'pt'} (default)
#------------------------------------------------------------------
def write_safetensors(path:str, tensors:dict, metadata:dict=None):
    assert path, f'path is empty'
    if metadata is None:
        metadata = {"format": "pt"}

    # 1) 머리 만들기 (텐서 이름 순서대로 데이터 위치)
    header:dict = {"__metadata__": {str(key): str(value) for key, value in metadata.items()}}
    offset = 0
    ordered_names = sorted(tensors.keys())
    for name in ordered_names:
        tensor = tensors[name]
        data_length = len(tensor["data"])
        header[name] = {"dtype": tensor["dtype"], "shape": list(tensor["shape"]), "data_offsets": [offset, offset + data_length]}
        offset = offset + data_length

    # 2) 머리 JSON 을 8바이트 배수로 맞춤 (형식 규칙)
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    padding = (8 - len(header_bytes) % 8) % 8
    header_bytes = header_bytes + b" " * padding

    # 3) 쓰기
    with open(path, "wb") as weights_file:
        weights_file.write(struct.pack("<Q", len(header_bytes)))
        weights_file.write(header_bytes)
        for name in ordered_names:
            weights_file.write(tensors[name]["data"])


#------------------------------------------------------------------
# 2차원 텐서 바이트를 전치한다. (값 계산 없이 칸만 옮김 — F32 · F16 · BF16 모두 같은 방법)
# -in : data:bytes = (rows, cols) 행 우선 바이트
# -in : rows:int, cols:int, item_size:int = 4 (F32)
# -out: transposed:bytes = (cols, rows) 행 우선 바이트
#------------------------------------------------------------------
def transpose_bytes(data:bytes, rows:int, cols:int, item_size:int) -> bytes:
    assert len(data) == rows * cols * item_size, f'data size is wrong'
    assert sys.byteorder == "little", f'little-endian 기계에서만 씀 (safetensors 는 little-endian)'
    typecode = ARRAY_TYPECODE_BY_SIZE[item_size]

    # 원본을 같은 크기 정수 배열로 봄
    source = array.array(typecode)
    source.frombytes(data)

    # 열 하나씩 뽑아 새 행으로 붙임 (source[col::cols] = 그 열의 값들, C 수준 슬라이스라 빠름)
    transposed = array.array(typecode)
    for col in range(cols):
        transposed.extend(source[col::cols])
    return transposed.tobytes()


#----------------------------------------------------------------------
# 2. 변환 (순수 계산 — 시험 대상)
#----------------------------------------------------------------------

#------------------------------------------------------------------
# MLX 어댑터 설정(adapter_config.json)에서 rank · scale · dropout 을 읽는다.
# -in : mlx_config:dict = {'fine_tune_type': 'lora', 'lora_parameters': {'rank': 16, 'scale': 2.0, 'dropout': 0.05, 'keys': [...]}}
# -out: params:dict = {'rank': 16, 'scale': 2.0, 'dropout': 0.05}
# -에러: LoRA 가 아니거나 rank · scale 이 없으면 ValueError
#------------------------------------------------------------------
def read_mlx_lora_params(mlx_config:dict) -> dict:
    fine_tune_type = str(mlx_config.get("fine_tune_type") or "lora")
    if fine_tune_type != "lora":
        raise ValueError(f"LoRA 어댑터만 변환합니다 (fine_tune_type={fine_tune_type}) — dora · full 은 병합 대안 사용")
    lora_parameters = mlx_config.get("lora_parameters") or {}
    if "rank" not in lora_parameters or "scale" not in lora_parameters:
        raise ValueError("adapter_config.json 의 lora_parameters 에 rank · scale 이 없습니다")
    return {"rank": int(lora_parameters["rank"]), "scale": float(lora_parameters["scale"]),
            "dropout": float(lora_parameters.get("dropout", 0.0))}


#------------------------------------------------------------------
# MLX 키 하나를 PEFT 키로 바꾼다.
# -in : mlx_key = 'language_model.model.layers.3.self_attn.q_proj.lora_a'
# -option : source_prefix · target_prefix = 위 전역 기본값
# -out: (module_path:str, peft_key:str, kind:str)
#        = ('layers.3.self_attn.q_proj', 'base_model.model.model.language_model.layers.3.self_attn.q_proj.lora_A.weight', 'a')
# -에러: 모양이 다르면 ValueError
#------------------------------------------------------------------
def map_key(mlx_key:str, source_prefix:str=DEFAULT_SOURCE_PREFIX, target_prefix:str=DEFAULT_TARGET_PREFIX):
    # 1) 끝 이름 (lora_a / lora_b)
    if mlx_key.endswith(".lora_a"):
        kind = "a"
        module_full = mlx_key[:-len(".lora_a")]
    elif mlx_key.endswith(".lora_b"):
        kind = "b"
        module_full = mlx_key[:-len(".lora_b")]
    else:
        raise ValueError(f"LoRA 키가 아닙니다: {mlx_key}")

    # 2) 앞부분 바꾸기
    if not module_full.startswith(source_prefix):
        raise ValueError(f"키가 '{source_prefix}' 로 시작하지 않습니다: {mlx_key} (--source-prefix 확인)")
    module_path = module_full[len(source_prefix):]

    peft_suffix = ".lora_A.weight"
    if kind == "b":
        peft_suffix = ".lora_B.weight"
    peft_key = PEFT_ROOT + target_prefix + module_path + peft_suffix
    return module_path, peft_key, kind


#------------------------------------------------------------------
# MLX 텐서들을 PEFT 텐서 · 설정으로 바꾼다.
# -in : mlx_tensors:dict = read_safetensors 결과
# -in : params:dict = read_mlx_lora_params 결과
# -in : base_model:str = 'Qwen/Qwen3.5-4B' (PEFT 설정 base_model_name_or_path)
# -option : source_prefix · target_prefix
# -out: peft_tensors:dict = {'base_model.model.….lora_A.weight': {'dtype','shape','data'}, ...}
# -out: peft_config:dict = adapter_config.json 내용
# -out: summary:dict = {'modules': 248, 'target_modules': [...], 'rank': 16, 'lora_alpha': 32.0}
# -에러: a · b 짝이 안 맞거나 모양 · rank 가 다르면 ValueError (조용히 틀린 어댑터를 만들지 않도록)
#------------------------------------------------------------------
def convert_tensors(mlx_tensors:dict, params:dict, base_model:str,
                    source_prefix:str=DEFAULT_SOURCE_PREFIX, target_prefix:str=DEFAULT_TARGET_PREFIX):
    rank = params["rank"]

    # 1) 모듈별로 a · b 짝 모으기
    pairs:Dict[str, dict] = {}
    for mlx_key, tensor in mlx_tensors.items():
        module_path, peft_key, kind = map_key(mlx_key=mlx_key, source_prefix=source_prefix, target_prefix=target_prefix)
        if module_path not in pairs:
            pairs[module_path] = {}
        pairs[module_path][kind] = (peft_key, tensor)

    # 2) 모듈마다 모양 확인 · 전치
    peft_tensors:dict = {}
    target_names:set = set()
    for module_path in sorted(pairs.keys()):
        pair = pairs[module_path]
        if "a" not in pair or "b" not in pair:
            raise ValueError(f"lora_a · lora_b 짝이 맞지 않습니다: {module_path}")
        peft_key_a, tensor_a = pair["a"]
        peft_key_b, tensor_b = pair["b"]

        in_dims, rank_a = tensor_a["shape"]      # lora_a : (in, r)
        rank_b, out_dims = tensor_b["shape"]     # lora_b : (r, out)
        if rank_a != rank or rank_b != rank:
            raise ValueError(f"rank 가 설정({rank})과 다릅니다: {module_path} a={tensor_a['shape']} b={tensor_b['shape']}")
        if tensor_a["dtype"] not in DTYPE_SIZES or tensor_b["dtype"] not in DTYPE_SIZES:
            raise ValueError(f"모르는 dtype: {module_path} {tensor_a['dtype']} / {tensor_b['dtype']}")

        item_size_a = DTYPE_SIZES[tensor_a["dtype"]]
        item_size_b = DTYPE_SIZES[tensor_b["dtype"]]
        peft_tensors[peft_key_a] = {"dtype": tensor_a["dtype"], "shape": [rank, in_dims],
                                    "data": transpose_bytes(tensor_a["data"], in_dims, rank, item_size_a)}
        peft_tensors[peft_key_b] = {"dtype": tensor_b["dtype"], "shape": [out_dims, rank],
                                    "data": transpose_bytes(tensor_b["data"], rank, out_dims, item_size_b)}
        target_names.add(module_path.split(".")[-1])   # q_proj · in_proj_qkv 같은 마지막 이름

    # 3) PEFT 설정 (lora_alpha / r = MLX scale)
    lora_alpha = params["scale"] * rank
    target_modules = sorted(target_names)
    peft_config = {
        "peft_type": "LORA",
        "task_type": "CAUSAL_LM",
        "base_model_name_or_path": base_model,
        "r": rank,
        "lora_alpha": lora_alpha,
        "lora_dropout": params["dropout"],
        "target_modules": target_modules,
        "bias": "none",
        "fan_in_fan_out": False,
        "inference_mode": True,
        "use_rslora": False,
        "use_dora": False,
        "modules_to_save": None,
    }
    summary = {"modules": len(pairs), "target_modules": target_modules, "rank": rank, "lora_alpha": lora_alpha}
    return peft_tensors, peft_config, summary


#----------------------------------------------------------------------
# 3. 실행
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 파일 sha256 (변환 기록에 원본 지문을 남겨 MD-006 지문과 이어지게)
#------------------------------------------------------------------
def file_sha256(path:str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source_file:
        for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


#------------------------------------------------------------------
# MLX 어댑터 폴더를 PEFT 폴더로 변환한다.
# -in : mlx_dir = '/…/qwen35-4b-mc-lora' (adapter_config.json + adapters.safetensors)
# -in : out_dir = 'out/qwen35-4b-mc-lora-peft'
# -in : base_model = 'Qwen/Qwen3.5-4B'
# -option : source_prefix · target_prefix
# -out: summary:dict (convert_tensors 의 summary + 'out_dir')
#------------------------------------------------------------------
def convert_folder(mlx_dir:str, out_dir:str, base_model:str,
                   source_prefix:str=DEFAULT_SOURCE_PREFIX, target_prefix:str=DEFAULT_TARGET_PREFIX) -> dict:
    assert mlx_dir, f'mlx_dir is empty'
    assert out_dir, f'out_dir is empty'
    assert base_model, f'base_model is empty'

    # 1) 읽기
    config_path = os.path.join(mlx_dir, "adapter_config.json")
    weights_path = os.path.join(mlx_dir, MLX_WEIGHTS_NAME)
    with open(config_path, encoding="utf-8") as config_file:
        mlx_config = json.load(config_file)
    params = read_mlx_lora_params(mlx_config=mlx_config)
    mlx_tensors, _ = read_safetensors(path=weights_path)

    # 2) 변환
    peft_tensors, peft_config, summary = convert_tensors(mlx_tensors=mlx_tensors, params=params, base_model=base_model,
                                                         source_prefix=source_prefix, target_prefix=target_prefix)

    # 3) 쓰기 (adapter_config.json · adapter_model.safetensors · 변환 기록)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "adapter_config.json"), "w", encoding="utf-8") as config_file:
        json.dump(peft_config, config_file, ensure_ascii=False, indent=2)
    write_safetensors(path=os.path.join(out_dir, PEFT_WEIGHTS_NAME), tensors=peft_tensors, metadata={"format": "pt"})
    conversion_record = {
        "tool": "moai_decide tools/convert_lora_mlx_to_peft.py (MD-019)",
        "source_dir": os.path.abspath(mlx_dir),
        "source_sha256": file_sha256(weights_path),
        "source_params": params,
        "source_prefix": source_prefix,
        "target_prefix": target_prefix,
        "summary": summary,
    }
    with open(os.path.join(out_dir, "conversion_from_mlx.json"), "w", encoding="utf-8") as record_file:
        json.dump(conversion_record, record_file, ensure_ascii=False, indent=2)

    summary = dict(summary)
    summary["out_dir"] = out_dir
    return summary


#------------------------------------------------------------------
# 명령줄 본체
# -out: exit_code:int = 0 성공, 1 실패
#------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MLX LoRA 어댑터 → PEFT(vLLM) 형식 변환 (MD-019)")
    parser.add_argument("--mlx", required=True, help="MLX 어댑터 폴더 (adapter_config.json + adapters.safetensors)")
    parser.add_argument("--base", required=True, help="원본 모델 이름 · 경로 (PEFT base_model_name_or_path, 예: Qwen/Qwen3.5-4B)")
    parser.add_argument("--out", required=True, help="PEFT 폴더 (vllm --lora-modules mc=<이 폴더>)")
    parser.add_argument("--source-prefix", default=DEFAULT_SOURCE_PREFIX, help=f"MLX 키 앞부분 (default={DEFAULT_SOURCE_PREFIX})")
    parser.add_argument("--target-prefix", default=DEFAULT_TARGET_PREFIX, help=f"HF 원본 층 이름 앞부분 (default={DEFAULT_TARGET_PREFIX})")
    args = parser.parse_args(argv)

    print("=" * 80)
    try:
        summary = convert_folder(mlx_dir=args.mlx, out_dir=args.out, base_model=args.base,
                                 source_prefix=args.source_prefix, target_prefix=args.target_prefix)
    except Exception as e:
        print(f"[error]convert_lora_mlx_to_peft=>{e}")
        return 1
    print(f"*변환 완료 : {summary['out_dir']}")
    print(f"*모듈 {summary['modules']}개, rank {summary['rank']}, lora_alpha {summary['lora_alpha']}")
    print(f"*대상 모듈 : {', '.join(summary['target_modules'])}")
    print("*다음 : 리눅스 GPU 서버에서 vllm serve <원본> --enable-lora --lora-modules mc=<이 폴더> 후 LLM 자가 점검 (미검증)")
    print("=" * 80)
    return 0


if __name__ == "__main__":
    sys.exit(main())
