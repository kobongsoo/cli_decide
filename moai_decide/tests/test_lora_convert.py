#----------------------------------------------------------------------
# moai_decide LoRA 변환 시험 (MD-019 T017) — 작은 가짜 MLX 어댑터를 PEFT 로 바꿔 키 · 모양 · 계산값을 확인
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_lora_convert -v
# - 출처 : specs/MD-019-inference-backend-vllm (US3, tasks T016 · T017)
#----------------------------------------------------------------------
# 확인하는 것 :
#   SafetensorsTest — 쓰고 다시 읽기, 머리 8바이트 정렬, 2차원 전치 (F32 · 2바이트형)
#   ConvertTest     — 키 이름 · 모양 · PEFT 설정(r · lora_alpha · target_modules) · 변환 기록,
#                     같은 입력에서 MLX 식과 PEFT 식의 LoRA 보정값이 같음, 짝 · rank · 앞부분 오류
#   RealHeaderTest  — (있을 때만) 실제 4B 어댑터의 '이름' 만 읽어 키 바꾸기가 모두 되는지 — 텐서 변환 · 기동은 안 함
#----------------------------------------------------------------------

import json
import os
import random
import shutil
import struct
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))

import convert_lora_mlx_to_peft as converter   # noqa: E402

REAL_ADAPTER_DIR = "/Volumes/데이터/project/Decide/finetune/out/qwen35-4b-mc-lora"


#------------------------------------------------------------------
# float 목록 → F32 바이트 / 바이트 → float 목록
#------------------------------------------------------------------
def floats_to_bytes(values:list) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def bytes_to_floats(data:bytes) -> list:
    return list(struct.unpack(f"<{len(data) // 4}f", data))


#------------------------------------------------------------------
# 행 우선 1차원 목록을 2차원으로
#------------------------------------------------------------------
def to_matrix(flat:list, rows:int, cols:int) -> list:
    matrix:list = []
    for row in range(rows):
        matrix.append(flat[row * cols:(row + 1) * cols])
    return matrix


def matmul(left:list, right:list) -> list:
    rows = len(left)
    inner = len(right)
    cols = len(right[0])
    result:list = []
    for row in range(rows):
        result_row:list = []
        for col in range(cols):
            total = 0.0
            for index in range(inner):
                total = total + left[row][index] * right[index][col]
            result_row.append(total)
        result.append(result_row)
    return result


#------------------------------------------------------------------
# 가짜 MLX 어댑터 폴더 만들기 (모듈 두 개, rank 2)
# -out: module_values:dict = {'layers.0.self_attn.q_proj': (a_flat, b_flat, in, out)}
#------------------------------------------------------------------
def make_fake_mlx_adapter(folder:str, rank:int=2, scale:float=2.0) -> dict:
    random_source = random.Random(20261218)
    modules = {"layers.0.self_attn.q_proj": (3, 4), "layers.1.linear_attn.in_proj_qkv": (3, 5)}
    tensors:dict = {}
    module_values:dict = {}
    for module_path, (in_dims, out_dims) in modules.items():
        a_flat = [round(random_source.uniform(-1, 1), 3) for _ in range(in_dims * rank)]
        b_flat = [round(random_source.uniform(-1, 1), 3) for _ in range(rank * out_dims)]
        prefix = converter.DEFAULT_SOURCE_PREFIX + module_path
        tensors[prefix + ".lora_a"] = {"dtype": "F32", "shape": [in_dims, rank], "data": floats_to_bytes(a_flat)}
        tensors[prefix + ".lora_b"] = {"dtype": "F32", "shape": [rank, out_dims], "data": floats_to_bytes(b_flat)}
        module_values[module_path] = (a_flat, b_flat, in_dims, out_dims)
    os.makedirs(folder, exist_ok=True)
    converter.write_safetensors(os.path.join(folder, "adapters.safetensors"), tensors, metadata={})
    config = {"fine_tune_type": "lora", "num_layers": -1,
              "lora_parameters": {"rank": rank, "scale": scale, "dropout": 0.05, "keys": list(modules.keys())}}
    with open(os.path.join(folder, "adapter_config.json"), "w", encoding="utf-8") as config_file:
        json.dump(config, config_file)
    return module_values


#######################################################################################################
class SafetensorsTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_st_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_round_trip(self):
        path = os.path.join(self.temp_dir, "x.safetensors")
        tensors = {"b": {"dtype": "F32", "shape": [2], "data": floats_to_bytes([1.5, -2.0])},
                   "a": {"dtype": "BF16", "shape": [3], "data": b"\x01\x02\x03\x04\x05\x06"}}
        converter.write_safetensors(path, tensors, metadata={"format": "pt"})
        with open(path, "rb") as weights_file:
            header_length = struct.unpack("<Q", weights_file.read(8))[0]
        self.assertEqual(header_length % 8, 0)
        loaded, metadata = converter.read_safetensors(path)
        self.assertEqual(metadata, {"format": "pt"})
        self.assertEqual(loaded["a"]["data"], tensors["a"]["data"])
        self.assertEqual(bytes_to_floats(loaded["b"]["data"]), [1.5, -2.0])
        self.assertEqual(loaded["a"]["shape"], [3])

    def test_transpose(self):
        # (2, 3) → (3, 2)
        data = floats_to_bytes([1, 2, 3, 4, 5, 6])
        transposed = converter.transpose_bytes(data, rows=2, cols=3, item_size=4)
        self.assertEqual(bytes_to_floats(transposed), [1, 4, 2, 5, 3, 6])
        # 2바이트형(BF16 · F16)도 칸 단위로
        two_byte = struct.pack("<6H", 1, 2, 3, 4, 5, 6)
        self.assertEqual(struct.unpack("<6H", converter.transpose_bytes(two_byte, 2, 3, 2)), (1, 4, 2, 5, 3, 6))
#######################################################################################################


#######################################################################################################
class ConvertTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_lora_")
        self.mlx_dir = os.path.join(self.temp_dir, "mc-lora")
        self.out_dir = os.path.join(self.temp_dir, "mc-lora-peft")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_convert_keys_shapes_config(self):
        make_fake_mlx_adapter(self.mlx_dir)
        summary = converter.convert_folder(mlx_dir=self.mlx_dir, out_dir=self.out_dir, base_model="Qwen/Qwen3.5-4B")
        self.assertEqual(summary["modules"], 2)
        tensors, _ = converter.read_safetensors(os.path.join(self.out_dir, "adapter_model.safetensors"))
        expected_shapes = {
            "base_model.model.model.language_model.layers.0.self_attn.q_proj.lora_A.weight": [2, 3],
            "base_model.model.model.language_model.layers.0.self_attn.q_proj.lora_B.weight": [4, 2],
            "base_model.model.model.language_model.layers.1.linear_attn.in_proj_qkv.lora_A.weight": [2, 3],
            "base_model.model.model.language_model.layers.1.linear_attn.in_proj_qkv.lora_B.weight": [5, 2],
        }
        actual_shapes:dict = {}
        for name, tensor in tensors.items():
            actual_shapes[name] = tensor["shape"]
        self.assertEqual(actual_shapes, expected_shapes)

        with open(os.path.join(self.out_dir, "adapter_config.json"), encoding="utf-8") as config_file:
            peft_config = json.load(config_file)
        self.assertEqual(peft_config["peft_type"], "LORA")
        self.assertEqual(peft_config["r"], 2)
        self.assertEqual(peft_config["lora_alpha"], 4.0)          # scale 2.0 × r 2
        self.assertEqual(peft_config["target_modules"], ["in_proj_qkv", "q_proj"])
        self.assertEqual(peft_config["base_model_name_or_path"], "Qwen/Qwen3.5-4B")
        with open(os.path.join(self.out_dir, "conversion_from_mlx.json"), encoding="utf-8") as record_file:
            record = json.load(record_file)
        self.assertEqual(len(record["source_sha256"]), 64)

    def test_same_lora_delta(self):   # 같은 입력에서 MLX 보정값 = PEFT 보정값
        module_values = make_fake_mlx_adapter(self.mlx_dir, rank=2, scale=2.0)
        converter.convert_folder(mlx_dir=self.mlx_dir, out_dir=self.out_dir, base_model="base",
                                 target_prefix="model.")
        tensors, _ = converter.read_safetensors(os.path.join(self.out_dir, "adapter_model.safetensors"))
        with open(os.path.join(self.out_dir, "adapter_config.json"), encoding="utf-8") as config_file:
            peft_config = json.load(config_file)
        peft_scaling = peft_config["lora_alpha"] / peft_config["r"]

        for module_path, (a_flat, b_flat, in_dims, out_dims) in module_values.items():
            x_row = [[0.5, -1.25, 2.0]]   # 입력 1개 (1, in)
            # MLX : scale · (x @ lora_a) @ lora_b
            mlx_a = to_matrix(a_flat, in_dims, 2)
            mlx_b = to_matrix(b_flat, 2, out_dims)
            mlx_delta = matmul(matmul(x_row, mlx_a), mlx_b)[0]
            mlx_delta = [2.0 * value for value in mlx_delta]

            # PEFT : (alpha/r) · B @ (A @ x)  — 행 벡터로 쓰면 x @ Aᵀ @ Bᵀ
            key_root = "base_model.model.model." + module_path
            peft_a = to_matrix(bytes_to_floats(tensors[key_root + ".lora_A.weight"]["data"]), 2, in_dims)        # (r, in)
            peft_b = to_matrix(bytes_to_floats(tensors[key_root + ".lora_B.weight"]["data"]), out_dims, 2)       # (out, r)
            a_times_x = matmul(peft_a, [[value] for value in x_row[0]])   # (r, 1)
            peft_delta = matmul(peft_b, a_times_x)                         # (out, 1)
            for index in range(out_dims):
                self.assertAlmostEqual(peft_scaling * peft_delta[index][0], mlx_delta[index], places=4)

    def test_errors(self):
        params = {"rank": 2, "scale": 2.0, "dropout": 0.0}
        a_only = {converter.DEFAULT_SOURCE_PREFIX + "layers.0.q_proj.lora_a":
                  {"dtype": "F32", "shape": [3, 2], "data": floats_to_bytes([0.0] * 6)}}
        with self.assertRaises(ValueError):   # 짝 없음
            converter.convert_tensors(mlx_tensors=a_only, params=params, base_model="b")
        wrong_rank = dict(a_only)
        wrong_rank[converter.DEFAULT_SOURCE_PREFIX + "layers.0.q_proj.lora_b"] = \
            {"dtype": "F32", "shape": [4, 2], "data": floats_to_bytes([0.0] * 8)}
        with self.assertRaises(ValueError):   # rank 4 ≠ 2
            converter.convert_tensors(mlx_tensors=wrong_rank, params=params, base_model="b")
        with self.assertRaises(ValueError):   # 앞부분 다름
            converter.map_key("vision_tower.blocks.0.attn.qkv.lora_a")
        with self.assertRaises(ValueError):   # LoRA 아님
            converter.read_mlx_lora_params({"fine_tune_type": "dora", "lora_parameters": {"rank": 2, "scale": 1}})

    def test_cli(self):
        make_fake_mlx_adapter(self.mlx_dir)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            exit_code = converter.main(["--mlx", self.mlx_dir, "--base", "Qwen/Qwen3.5-4B", "--out", self.out_dir])
            missing_code = converter.main(["--mlx", os.path.join(self.temp_dir, "없음"), "--base", "b", "--out", self.out_dir])
        self.assertEqual(exit_code, 0)
        self.assertEqual(missing_code, 1)
        self.assertTrue(os.path.exists(os.path.join(self.out_dir, "adapter_model.safetensors")))
#######################################################################################################


#######################################################################################################
@unittest.skipUnless(os.path.exists(os.path.join(REAL_ADAPTER_DIR, "adapters.safetensors")), "실제 4B 어댑터 없음")
class RealHeaderTest(unittest.TestCase):

    def test_all_real_keys_map(self):   # 이름만 확인 (텐서 변환 · vLLM 기동은 리눅스 GPU 서버 확보 후)
        with open(os.path.join(REAL_ADAPTER_DIR, "adapters.safetensors"), "rb") as weights_file:
            header_length = struct.unpack("<Q", weights_file.read(8))[0]
            header = json.loads(weights_file.read(header_length))
        modules:set = set()
        for key, info in header.items():
            if key == "__metadata__":
                continue
            module_path, peft_key, kind = converter.map_key(key)
            self.assertTrue(peft_key.startswith("base_model.model.model.language_model.layers."))
            modules.add(module_path)
            if kind == "a":
                self.assertEqual(info["shape"][1], 16)   # rank 16
        self.assertEqual(len(modules), 248)
#######################################################################################################


if __name__ == "__main__":
    unittest.main()
