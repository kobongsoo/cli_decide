#----------------------------------------------------------------------
# 공공 · 방산 문서유형(doc_type) 판별 (MD-023)
# - 설치 : 없음 (PyYAML 은 이미 씀, VLM 서버 8085 는 실제 판정 때만 필요)
# - 실행 : from src.classifier.doc_type import load_doc_type_pack, judge_doc_type
# - 출처 : cli_decide/specs/MD-023-doc-type-pack/spec-v2.md (FR-001 ~ FR-009, Clarifications 2026-12-21)
#          판정 엔진은 택소노미 단계별 분류기(src/classifier/taxonomy_classifier.py)를 그대로 쓴다.
#----------------------------------------------------------------------
# 무엇을 하나 :
#   1) 문서유형 팩(config/taxonomies/doc_types_public.yaml, 2단 : 상위 묶음 → 유형)을 읽고
#      고객 확장 파일(DOC_TYPE.EXTENSION_FILE)이 있으면 같은 ID 는 덮어쓰고 · 끄고 · 새 ID 는 더한다.
#   2) 문서 분류마다 택소노미 분류기를 이 팩으로 한 번 더 돌려 응답 doc_type 을 만든다.
#      => 보기 순서 섞기 끔 (단계당 1회, 택소노미 PoC : 섞기 이득 없음) → 묶음 1회 + 유형 1회 = VLM 2회
#   3) CAD 는 모델을 부르지 않고 '도면'(DOC_TYPE.CAD_TYPE_ID) 으로 정한다.
#   4) 유형의 기본 등급은 '힌트' 로만 쓴다 : grade_hint · hint_conflict · 근거 문장 · (켜면) 검토 사유.
#      => 최종 등급 · label · probs 는 절대 바꾸지 않는다 (FR-004).
#   5) 운영자가 정한 신뢰 표시(RELIABILITY : reference | production)를 함께 낸다.
#      => 정확도 목표(상위 묶음 90% · 유형 top-1 80%)를 넘기 전에는 reference (참고용).
#----------------------------------------------------------------------
# 호출 예시
# settings = merge_doc_type_settings(raw_settings.get("DOC_TYPE"))
# taxonomy, warnings, error = load_doc_type_pack(pack_path="config/taxonomies/doc_types_public.yaml",
#                                                extension_path="", name="doc_types_public")
# classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://localhost:8085",
#                                 settings=classifier_settings_for(taxonomy_settings=raw_settings.get("TAXONOMY"), doc_type_settings=settings))
# doc_type = judge_doc_type(classifier=classifier, text="본문 …", file_name="입찰평가표.hwp", doc_type_settings=settings)
# => {"taxonomy":"doc_types_public", "id":"bid_evaluation", "name":"입찰 평가표", "group":"계약 · 조달", "prob":0.81,
#     "status":"ok", "source":"vlm", "reliability":"reference", "grade_hint":"S", …}
#----------------------------------------------------------------------

import copy
import os
import time
from typing import Optional, Tuple

import yaml  # pip install PyYAML

from src.classifier.taxonomy_classifier import NONE_ID
from src.policy.taxonomy_describe import describe_nodes
from src.policy.taxonomy_loader import DEFAULT_MAX_CHOICES, load_yaml_data

# 전역 변수들 선언
#----------------------------------------------------------------------
# 판정 상태 (응답 doc_type.status)
STATUS_OK = "ok"                    # 유형을 정함
STATUS_UNASSIGNED = "unassigned"    # 1위 확률이 문턱 미만 → 유형을 단정하지 않음 (2위 후보만 남김)
STATUS_SKIPPED = "skipped"          # 글이 너무 적어 판정하지 않음 (스캔 이미지 PDF 등)
STATUS_ERROR = "error"              # VLM 오류 등 — 등급 판정은 그대로 성공 (FR-009)

# 판정 출처 (응답 doc_type.source)
SOURCE_VLM = "vlm"                  # 택소노미 분류기(첫 토큰 logits)로 판정
SOURCE_CAD_FIXED = "cad_fixed"      # CAD 파일이라 모델 없이 '도면'

# 신뢰 표시 (응답 doc_type.reliability)
RELIABILITY_REFERENCE = "reference"     # 참고용 — 정확도 목표 미달 (기본)
RELIABILITY_PRODUCTION = "production"   # 운영용 — 측정 목표를 넘고 사용자가 확인한 뒤
VALID_RELIABILITIES = [RELIABILITY_REFERENCE, RELIABILITY_PRODUCTION]

# 검토 사유 (트리아지 review_reason, src/server/triage.py 의 REVIEW_REASONS_BY_RISK 에도 있음)
REASON_DOC_TYPE_HINT_CONFLICT = "doc_type_hint_conflict"
# 힌트 충돌이 덮어써도 되는 '약한' 검토 결과 : 자동 확정(None) · 확신 · 여유 부족 · 표본 점검
#   => 과소 분류 위험 · 표시 등급 같은 더 위험한 사유는 그대로 둔다 (위험 순서 = triage.REVIEW_REASONS_BY_RISK)
WEAK_REVIEW_REASONS = [None, "low_confidence", "low_margin", "sample_audit"]

VALID_GRADES = ["C", "S", "O"]
MAX_SECOND_CANDIDATES = 2           # unassigned 일 때 남길 후보 수 (1 · 2위)

DEFAULT_DOC_TYPE_SETTINGS = {
    "ENABLED": False,                                     # 기본 꺼짐 (FR-001) — 켜면 문서 분류마다 VLM 2회 더
    "FILE": "config/taxonomies/doc_types_public.yaml",    # 문서유형 팩 (상대 경로는 moai_decide 기준)
    "EXTENSION_FILE": "",                                 # 고객 확장 파일 (같은 형식, 비면 없음)
    "TAXONOMY": "doc_types_public",                       # 분류체계 이름 (GET /taxonomies · 정책 지문 'taxonomy:<이름>')
    "PERMUTATIONS_BY_LEVEL": [1, 1],                      # 섞기 끔 (단계당 VLM 1회)
    "MIN_PROB": 0.35,                                     # 묶음 1위 확률이 이보다 낮으면 unassigned
    "STOP_PROB": 0.5,                                     # 유형 1위 확률이 이보다 낮으면 묶음에서 멈춤 → unassigned (묶음만 표시)
    "SECOND_MIN_PROB": 0.1,                               # 2위 후보로 보일 최소 확률 (최종 확률 기준)
    "MIN_TEXT_CHARS": 50,                                 # 글이 이보다 적으면 skipped (글 부족)
    "RELIABILITY": RELIABILITY_REFERENCE,                 # reference | production (측정 뒤 사용자 결정)
    "HINT_TO_REVIEW": False,                              # true 면 힌트 충돌을 트리아지 검토 사유로 (TRIAGE.ENABLED 필요)
    "CAD_TYPE_ID": "drawing",                             # CAD 파일에 붙일 유형 ID
}


#------------------------------------------------------------------
# settings.yaml 의 DOC_TYPE 절을 기본값과 합친다. (빠진 키 · null 은 기본값)
# -in : raw_settings:dict|None = settings["DOC_TYPE"]
# -out: merged:dict
#------------------------------------------------------------------
def merge_doc_type_settings(raw_settings:Optional[dict]) -> dict:
    merged = copy.deepcopy(DEFAULT_DOC_TYPE_SETTINGS)
    if not isinstance(raw_settings, dict):
        return merged
    for key, value in raw_settings.items():
        if value is not None:
            merged[key] = value

    # 신뢰 표시는 두 값만 받는다 (오타면 안전한 쪽 reference)
    reliability = str(merged.get("RELIABILITY") or "").strip().lower()
    if reliability not in VALID_RELIABILITIES:
        print(f"[warn]merge_doc_type_settings=>DOC_TYPE.RELIABILITY 값이 잘못되어 reference 로 씀: {merged.get('RELIABILITY')}")
        reliability = RELIABILITY_REFERENCE
    merged["RELIABILITY"] = reliability
    return merged


#------------------------------------------------------------------
# 정책 지문(MD-006)에 넣을 DOC_TYPE 설정 값 (판정 결과에 영향을 주는 것만)
#   => ENABLED 는 넣지 않는다 (켜고 끄는 것 자체는 결과의 doc_type 유무로 보임)
# -out: values:dict
#------------------------------------------------------------------
def doc_type_fingerprint_values(doc_type_settings:dict) -> dict:
    keys = ["TAXONOMY", "PERMUTATIONS_BY_LEVEL", "MIN_PROB", "STOP_PROB", "SECOND_MIN_PROB",
            "MIN_TEXT_CHARS", "RELIABILITY", "HINT_TO_REVIEW", "CAD_TYPE_ID"]
    values:dict = {}
    for key in keys:
        values[key] = doc_type_settings.get(key)
    return values


#------------------------------------------------------------------
# 택소노미 분류기에 줄 설정 = TAXONOMY 절(글자 수 · 시간 한도) + DOC_TYPE 의 덮어쓸 값
# -in : taxonomy_settings:dict|None = settings["TAXONOMY"]
# -in : doc_type_settings:dict = merge_doc_type_settings 결과
# -out: classifier_settings:dict = TaxonomyClassifier(settings=…) 에 그대로
#------------------------------------------------------------------
def classifier_settings_for(taxonomy_settings:Optional[dict], doc_type_settings:dict) -> dict:
    classifier_settings:dict = {}
    # 1) 택소노미 공통 값 (본문 앞부분 글자 수 · VLM 시간 한도)
    for key in ["MAX_TEXT_CHARS", "TIMEOUT_SEC"]:
        if isinstance(taxonomy_settings, dict) and taxonomy_settings.get(key) is not None:
            classifier_settings[key] = taxonomy_settings[key]
    # 2) 문서유형 전용 값 (섞기 끔 · 문턱)
    for key in ["PERMUTATIONS_BY_LEVEL", "MIN_PROB", "STOP_PROB", "SECOND_MIN_PROB"]:
        classifier_settings[key] = doc_type_settings[key]
    return classifier_settings


#------------------------------------------------------------------
# 상대 경로를 moai_decide 폴더 기준 절대 경로로 바꾼다. (빈 값이면 '')
# -in : path:str = 'config/taxonomies/doc_types_public.yaml'
# -in : base_dir:str = moai_decide 폴더
# -out: full_path:str
#------------------------------------------------------------------
def resolve_path(path:str, base_dir:str) -> str:
    path_text = str(path or "").strip()
    if not path_text:
        return ""
    if os.path.isabs(path_text):
        return path_text
    return os.path.normpath(os.path.join(base_dir, path_text))


#------------------------------------------------------------------
# 기본 팩 dict 에 고객 확장 dict 를 합친다. (원래 dict 는 바꾸지 않음)
#   => 확장 NODES 의 ID 가 기본 팩에 있으면 적힌 칸만 덮어씀 (ACTIVE: false 면 끄기)
#   => 없는 ID 면 기본 팩 노드들 뒤에 더함 (PARENT 로 기존 묶음 아래에 넣을 수 있음)
#   => 확장 머리의 QUESTION · VERSION 이 있으면 덮어씀 (NAME · HINT_ONLY 는 기본 팩 것 유지 — 힌트 전용을 고객 파일이 풀 수 없게)
# -in : base_data:dict = 기본 팩 YAML dict
# -in : extension_data:dict = 고객 확장 YAML dict
# -out: merged_data:dict, warnings:list
#------------------------------------------------------------------
def merge_pack_data(base_data:dict, extension_data:dict) -> Tuple[dict, list]:
    warnings:list = []
    merged_data = copy.deepcopy(base_data)
    merged_nodes:list = list(merged_data.get("NODES") or [])

    # 1) ID → 기본 팩 목록 안 위치
    index_by_id:dict = {}
    for index, raw_node in enumerate(merged_nodes):
        if isinstance(raw_node, dict):
            node_id = str(raw_node.get("ID") or "").strip()
            index_by_id[node_id] = index

    # 2) 확장 노드를 하나씩 덮어쓰거나 더함
    for raw_extension_node in extension_data.get("NODES") or []:
        if not isinstance(raw_extension_node, dict):
            warnings.append("고객 확장 파일에 사전(키: 값) 형식이 아닌 노드가 있어 건너뜀")
            continue
        node_id = str(raw_extension_node.get("ID") or "").strip()
        if not node_id:
            warnings.append("고객 확장 파일에 ID 가 없는 노드가 있어 건너뜀")
            continue
        if node_id in index_by_id:
            # 있는 노드 : 적힌 칸만 덮어씀
            target_index = index_by_id[node_id]
            updated_node = dict(merged_nodes[target_index])
            for key, value in raw_extension_node.items():
                updated_node[key] = value
            merged_nodes[target_index] = updated_node
        else:
            # 새 노드 : 뒤에 더함
            merged_nodes.append(dict(raw_extension_node))
            index_by_id[node_id] = len(merged_nodes) - 1

    merged_data["NODES"] = merged_nodes

    # 3) 머리 칸
    for header_key in ["QUESTION", "VERSION"]:
        if extension_data.get(header_key):
            merged_data[header_key] = extension_data[header_key]
    if "HINT_ONLY" in extension_data:
        warnings.append("고객 확장 파일의 HINT_ONLY 는 무시함 (문서유형 팩은 늘 힌트 전용)")
    return merged_data, warnings


#------------------------------------------------------------------
# YAML 파일 하나를 dict 로 읽는다.
# -out: data:dict|None, error:str
#------------------------------------------------------------------
def _read_yaml_file(path:str) -> Tuple[Optional[dict], str]:
    try:
        with open(path, "r", encoding="utf-8") as yaml_file:
            data = yaml.safe_load(yaml_file) or {}
    except Exception as e:
        return None, f"YAML 을 읽지 못했습니다: {path} ({e})"
    if not isinstance(data, dict):
        return None, f"YAML 맨 위가 사전(키: 값) 형식이 아닙니다: {path}"
    return data, ""


#------------------------------------------------------------------
# 문서유형 팩을 읽는다. (기본 팩 + 고객 확장 → 2단 분류체계)
# -in : pack_path:str = 기본 팩 절대 경로
# -option : extension_path:str = 고객 확장 파일 절대 경로 (default='' → 없음, 파일이 없으면 경고만)
# -option : name:str = 분류체계 이름 (default='' → 팩의 NAME)
# -option : max_choices:int = 한 단계 보기 상한 (default=10)
# -out: taxonomy:Taxonomy|None
# -out: warnings:list = 로드는 됐지만 알릴 것
# -out: error:str = '' 이면 성공
#------------------------------------------------------------------
def load_doc_type_pack(pack_path:str, extension_path:str="", name:str="",
                       max_choices:int=DEFAULT_MAX_CHOICES):
    assert pack_path, f'pack_path is empty'
    warnings:list = []

    # 1) 기본 팩
    base_data, error = _read_yaml_file(pack_path)
    if base_data is None:
        return None, warnings, f"문서유형 팩을 읽지 못했습니다: {error}"

    # 2) 고객 확장 (있으면 합침)
    merged_data = base_data
    if extension_path:
        if os.path.isfile(extension_path):
            extension_data, error = _read_yaml_file(extension_path)
            if extension_data is None:
                return None, warnings, f"고객 확장 파일을 읽지 못했습니다: {error}"
            merged_data, merge_warnings = merge_pack_data(base_data=base_data, extension_data=extension_data)
            warnings.extend(merge_warnings)
        else:
            warnings.append(f"고객 확장 파일이 없어 기본 팩만 씀: {extension_path}")

    # 3) 분류체계 만들기 (PARENT 2단 · 단계당 보기 상한 · 순환 검사는 로더가 함)
    default_name = os.path.splitext(os.path.basename(pack_path))[0]
    taxonomy, error = load_yaml_data(data=merged_data, name=name, default_name=default_name, max_choices=max_choices)
    if taxonomy is None:
        return None, warnings, error

    # 4) 문서유형 팩은 늘 힌트 전용 (기본 팩에 HINT_ONLY 를 빠뜨려도 등급 상향에 쓰이지 않게)
    taxonomy.hint_only = True

    # 5) 설명이 빈 노드는 자동 설명 (제목만 있는 고객 노드) — 유의어 사전은 쓰지 않음 (팩 설명이 이미 구체적)
    counts = describe_nodes(taxonomy=taxonomy, synonyms={}, overrides={})
    taxonomy.description_counts = counts
    if counts.get("auto", 0) > 0:
        warnings.append(f"설명이 없는 노드 {counts['auto']}개는 자동 설명을 씀 (정확도를 위해 DESCRIPTION 을 적어 주세요)")
    return taxonomy, warnings, ""


#------------------------------------------------------------------
# 모든 칸을 갖춘 빈 doc_type dict 를 만든다. (상태마다 같은 모양이 되게)
# -in : taxonomy_name:str · status:str · source:str · reliability:str
# -out: doc_type:dict
#------------------------------------------------------------------
def empty_doc_type(taxonomy_name:str, status:str, source:str, reliability:str) -> dict:
    return {
        "taxonomy": taxonomy_name,    # 문서유형 팩 이름
        "id": None,                   # 유형 ID (예 'bid_evaluation'), 정하지 못하면 null
        "name": None,                 # 유형 이름 (예 '입찰 평가표')
        "group_id": None,             # 상위 묶음 ID (예 'grp_contract')
        "group": None,                # 상위 묶음 이름 (예 '계약 · 조달')
        "path_text": "",              # '계약 · 조달 > 입찰 평가표'
        "prob": None,                 # 최종 확률 (묶음 확률 × 유형 확률), 정하지 못하면 null (묶음만 정했으면 묶음 확률)
        "second": [],                 # 2위 후보 [{id, name, prob}] (unassigned 면 1 · 2위 후보)
        "status": status,             # ok | unassigned | skipped | error
        "source": source,             # vlm | cad_fixed
        "reliability": reliability,   # reference | production
        "grade_hint": None,           # 유형 기본 등급 힌트 C/S/O (없으면 null)
        "hint_conflict": None,        # 힌트 ≠ 최종 등급이면 true (힌트가 없으면 null)
        "rationale": "",              # 판정 근거 (단계별 고른 것 · 확률)
        "vlm_calls": 0,               # 이번 판정의 VLM 호출 수
        "elapsed_sec": 0.0,           # 이번 판정 시간
        "error": None,                # status=error · skipped 일 때 이유
    }


#------------------------------------------------------------------
# 노드 ID → {id, name, prob} 후보 하나
#------------------------------------------------------------------
def _candidate(taxonomy, node_id:str, prob:float) -> dict:
    return {"id": node_id, "name": taxonomy.nodes[node_id].title, "prob": round(prob, 4)}


#------------------------------------------------------------------
# 한 단계 확률표에서 상위 후보를 고른다. ('해당 없음' 은 뺌)
# -in : level_probs:dict = {node_id: 확률} (큰 순서)
# -option : parent_prob:float = 위 단계 확률 (최종 확률 = 위 단계 × 이 단계, default=1.0)
# -option : limit:int = 최대 개수 (default=2)
# -out: candidates:list = [{id, name, prob}]
#------------------------------------------------------------------
def _top_candidates(taxonomy, level_probs:dict, parent_prob:float=1.0, limit:int=MAX_SECOND_CANDIDATES) -> list:
    sorted_pairs = sorted(level_probs.items(), key=lambda pair: -pair[1])   # 확률 큰 순서
    candidates:list = []
    for node_id, prob in sorted_pairs:
        if node_id == NONE_ID or node_id not in taxonomy.nodes:
            continue
        candidates.append(_candidate(taxonomy=taxonomy, node_id=node_id, prob=parent_prob * prob))
        if len(candidates) >= limit:
            break
    return candidates


#------------------------------------------------------------------
# 문서 하나의 문서유형을 판정한다. (택소노미 분류기 결과 → doc_type)
#   - 글이 MIN_TEXT_CHARS 보다 적으면 skipped (모델 호출 없음)
#   - 분류기 오류 → error (등급 판정과 상관없음, FR-009)
#   - 묶음 단계 unassigned ('해당 없음' 1위 · 1위 < MIN_PROB) → unassigned, 1 · 2위 묶음 후보 (FR-006)
#   - 유형 단계 1위 < STOP_PROB (묶음에서 멈춤) → unassigned, 묶음만 표시 + 1 · 2위 유형 후보
#   - 그 밖 → ok, 2위 후보 1개 (SECOND_MIN_PROB 이상일 때)
# -in : classifier:TaxonomyClassifier = 문서유형 팩 분류기
# -in : text:str = 분류에 쓴 본문 (C/S/O 판정과 같은 글을 다시 씀)
# -in : doc_type_settings:dict = merge_doc_type_settings 결과
# -option : file_name:str = '입찰평가표.hwp' (프롬프트 [파일명] 줄)
# -out: doc_type:dict = empty_doc_type 모양
#------------------------------------------------------------------
def judge_doc_type(classifier, text:str, doc_type_settings:dict, file_name:str="") -> dict:
    assert classifier is not None, f'classifier is empty'
    taxonomy = classifier.taxonomy
    doc_type = empty_doc_type(taxonomy_name=taxonomy.name, status=STATUS_SKIPPED, source=SOURCE_VLM,
                              reliability=doc_type_settings["RELIABILITY"])

    # 1) 글 부족 → 판정하지 않음 (스캔 이미지 PDF 처럼 글이 거의 없는 문서)
    stripped_text = (text or "").strip()
    min_text_chars = int(doc_type_settings.get("MIN_TEXT_CHARS") or 0)
    if len(stripped_text) < min_text_chars:
        doc_type["error"] = f"글이 {len(stripped_text)}자라 문서유형을 판정하지 않음 (DOC_TYPE.MIN_TEXT_CHARS={min_text_chars})"
        return doc_type

    # 2) 택소노미 분류기로 판정 (묶음 → 유형, 섞기 끔이면 VLM 2회)
    result = classifier.classify(text=stripped_text, file_name=file_name)
    doc_type["vlm_calls"] = int(result.get("vlm_calls") or 0)
    doc_type["elapsed_sec"] = float(result.get("elapsed_sec") or 0.0)
    doc_type["rationale"] = str(result.get("rationale") or "")

    # 3) 분류기 오류
    if result.get("status") != "success":
        doc_type["status"] = STATUS_ERROR
        doc_type["error"] = str(result.get("error") or "문서유형 판정 실패")
        return doc_type

    levels = result.get("levels") or []

    # 4) 묶음 단계에서 unassigned → 1 · 2위 묶음 후보만
    if result.get("unassigned"):
        doc_type["status"] = STATUS_UNASSIGNED
        if levels:
            doc_type["second"] = _top_candidates(taxonomy=taxonomy, level_probs=levels[0]["probs"])
        return doc_type

    final_id = result.get("dc_id")
    path_ids = taxonomy.path_ids(final_id)
    group_id = path_ids[0]
    doc_type["group_id"] = group_id
    doc_type["group"] = taxonomy.nodes[group_id].title
    doc_type["path_text"] = taxonomy.path_text(final_id)
    doc_type["prob"] = round(float(result.get("prob") or 0.0), 4)

    # 5) 묶음에서 멈춤 (유형 1위 < STOP_PROB, 또는 묶음 아래 사용 중인 유형이 없음) → 묶음만, 유형 1 · 2위 후보
    stopped_at_group = len(path_ids) == 1
    if stopped_at_group:
        doc_type["status"] = STATUS_UNASSIGNED
        group_prob = levels[0]["probs"].get(group_id, 0.0)
        if len(levels) > 1:
            doc_type["second"] = _top_candidates(taxonomy=taxonomy, level_probs=levels[1]["probs"], parent_prob=group_prob)
        return doc_type

    # 6) 유형 확정
    type_node = taxonomy.nodes[final_id]
    doc_type["status"] = STATUS_OK
    doc_type["id"] = final_id
    doc_type["name"] = type_node.title
    doc_type["grade_hint"] = type_node.default_grade
    second = result.get("second")
    if second and second.get("dc_id") in taxonomy.nodes:
        doc_type["second"] = [_candidate(taxonomy=taxonomy, node_id=second["dc_id"], prob=float(second.get("prob") or 0.0))]
    return doc_type


#------------------------------------------------------------------
# CAD 파일의 문서유형 : 모델 호출 없이 '도면' (FR-005)
#   => 팩에 CAD_TYPE_ID 노드가 있으면 그 이름 · 묶음 · 등급 힌트를 씀, 없으면 이름 '도면' 만
# -in : taxonomy:Taxonomy|None = 문서유형 팩 (로드 실패면 None)
# -in : taxonomy_name:str = 'doc_types_public'
# -in : doc_type_settings:dict
# -out: doc_type:dict
#------------------------------------------------------------------
def cad_fixed_doc_type(taxonomy, taxonomy_name:str, doc_type_settings:dict) -> dict:
    cad_type_id = str(doc_type_settings.get("CAD_TYPE_ID") or "drawing")
    doc_type = empty_doc_type(taxonomy_name=taxonomy_name, status=STATUS_OK, source=SOURCE_CAD_FIXED,
                              reliability=doc_type_settings["RELIABILITY"])
    doc_type["id"] = cad_type_id
    doc_type["name"] = "도면"
    doc_type["prob"] = 1.0
    doc_type["rationale"] = "CAD 파일 — 모델 호출 없이 도면으로 정함 (DOC_TYPE.CAD_TYPE_ID)"

    has_node = taxonomy is not None and cad_type_id in taxonomy.nodes
    if has_node:
        type_node = taxonomy.nodes[cad_type_id]
        group_id = taxonomy.path_ids(cad_type_id)[0]
        doc_type["name"] = type_node.title
        doc_type["path_text"] = taxonomy.path_text(cad_type_id)
        doc_type["grade_hint"] = type_node.default_grade
        if group_id != cad_type_id:
            doc_type["group_id"] = group_id
            doc_type["group"] = taxonomy.nodes[group_id].title
    return doc_type


#------------------------------------------------------------------
# 판정할 수 없을 때 (팩 로드 실패 · 예외)의 error doc_type
#------------------------------------------------------------------
def error_doc_type(taxonomy_name:str, doc_type_settings:dict, message:str) -> dict:
    doc_type = empty_doc_type(taxonomy_name=taxonomy_name, status=STATUS_ERROR, source=SOURCE_VLM,
                              reliability=doc_type_settings["RELIABILITY"])
    doc_type["error"] = message
    return doc_type


#------------------------------------------------------------------
# 등급 힌트를 최종 등급과 비교한다. (US2 — 등급은 바꾸지 않음, FR-004)
#   => doc_type.hint_conflict 를 채우고, 충돌이면 근거에 붙일 문장을 돌려준다.
# -in : doc_type:dict|None = 응답 doc_type (고침)
# -in : final_grade:str = 최종 등급 'C' · 'S' · 'O' (업무 상속 · 탐지기 뒤, 없으면 내용 판정)
# -in : content_grade:str = 내용 판정 등급 (문장에 '내용 판정' · '최종 판정' 중 무엇으로 적을지)
# -out: sentence:str = 충돌이면 "유형 힌트 S · 내용 판정 O — 담당자 확인 권장 (…)", 아니면 ''
#------------------------------------------------------------------
def apply_grade_hint(doc_type:Optional[dict], final_grade:str, content_grade:str) -> str:
    if not doc_type:
        return ""
    if doc_type.get("status") != STATUS_OK:
        return ""
    grade_hint = doc_type.get("grade_hint")
    if grade_hint not in VALID_GRADES or final_grade not in VALID_GRADES:
        doc_type["hint_conflict"] = None   # 힌트가 없으면 비교하지 않음
        return ""

    is_conflict = grade_hint != final_grade
    doc_type["hint_conflict"] = is_conflict
    if not is_conflict:
        return ""

    # 최종 등급이 내용 판정 그대로면 '내용 판정', 업무 상속 등으로 바뀌었으면 '최종 판정'
    grade_label = "내용 판정"
    if final_grade != content_grade:
        grade_label = "최종 판정"
    sentence = (f"유형 힌트 {grade_hint} · {grade_label} {final_grade} — 담당자 확인 권장 "
                f"(문서유형 '{doc_type.get('name')}', 등급은 바꾸지 않음)")
    return sentence


#------------------------------------------------------------------
# 힌트 충돌을 트리아지 검토 사유로 올린다. (US2 시나리오 2, DOC_TYPE.HINT_TO_REVIEW — 기본 끔)
#   => 지금 검토 결과가 '약한' 것(자동 확정 · 확신 부족 · 여유 부족 · 표본 점검)일 때만 바꾼다.
#      과소 분류 위험 같은 더 위험한 사유가 이미 있으면 그대로 둔다 (그 사유가 먼저 보여야 함).
#   => 잠정 등급은 바꾸지 않는다 (힌트는 등급 근거가 아님 — 지금 잠정 등급, 없으면 최종 등급)
# -in : review:dict = decide_review_status 결과 (복사본을 돌려줌)
# -in : doc_type:dict|None = 응답 doc_type
# -in : doc_type_settings:dict
# -in : final_code:str = 최종 등급
# -out: new_review:dict
#------------------------------------------------------------------
def review_with_hint_conflict(review:dict, doc_type:Optional[dict], doc_type_settings:dict, final_code:str) -> dict:
    new_review = dict(review)
    if not doc_type_settings.get("ENABLED") or not doc_type_settings.get("HINT_TO_REVIEW"):
        return new_review
    if not doc_type or doc_type.get("hint_conflict") is not True:
        return new_review
    if new_review.get("review_reason") not in WEAK_REVIEW_REASONS:
        return new_review   # 더 위험한 사유가 이미 있음

    provisional_grade = new_review.get("provisional_grade") or final_code
    new_review["review_status"] = "needs_review"
    new_review["review_reason"] = REASON_DOC_TYPE_HINT_CONFLICT
    new_review["provisional_grade"] = provisional_grade
    return new_review


#######################################################################################################
# 서버(app.py) 연결 함수 — app.py 는 아래 함수를 한 줄씩만 부른다 (공유 파일 수정을 작게)
#######################################################################################################

#------------------------------------------------------------------
# 문서유형 팩을 읽어 서버의 택소노미 분류기 사전에 넣는다. (서버 시작 · POST /policy/reload)
#   => 같은 사전에 넣으므로 GET /taxonomies · /taxonomies/{name} 에 그대로 보이고,
#      다시 읽기 실패 때 이전 분류기로 되돌리는 _reload_taxonomies 도 그대로 적용된다.
#   => 정책 지문 : 'taxonomy:<이름>' (팩 + 고객 확장 파일) · 'doc_type_settings' (DOC_TYPE 판정 설정) (FR-008)
#   => TAXONOMY.ENABLED 와 상관없이 DOC_TYPE.ENABLED 만 본다 (문서유형은 요청 options.taxonomy 와 별개 기능)
# -in : settings:dict = settings.yaml 전체
# -in : classifiers · errors · warnings:dict = app 의 _g_taxonomy_classifiers · _g_taxonomy_errors · _g_taxonomy_warnings (고침)
# -in : registry:PolicyRegistry = app 의 _g_policy_registry
# -in : base_dir:str = moai_decide 폴더 (상대 경로 기준)
# -in : classifier_factory = TaxonomyClassifier (시험에서 바꿔 끼우려고 인자로 받음)
# -out: loaded_name:str = 읽은 분류체계 이름 (꺼짐 · 실패면 '')
#------------------------------------------------------------------
def load_pack_into(settings:dict, classifiers:dict, errors:dict, warnings:dict, registry, base_dir:str,
                   classifier_factory) -> str:
    registry.unregister("doc_type_settings")
    doc_type_settings = merge_doc_type_settings(settings.get("DOC_TYPE"))
    if not doc_type_settings.get("ENABLED"):
        return ""

    taxonomy_settings = settings.get("TAXONOMY") or {}
    taxonomy_name = str(doc_type_settings.get("TAXONOMY") or "doc_types_public")

    # 1) 탐지기(custom) 이름과 겹치면 거부 — 탐지기 기본 등급 상향 경로와 섞이지 않게
    detector_name = str((settings.get("DETECTORS") or {}).get("TAXONOMY_NAME") or "custom")
    if taxonomy_name == detector_name:
        errors[taxonomy_name] = f"DOC_TYPE.TAXONOMY 가 탐지기 이름({detector_name})과 같습니다. 다른 이름을 쓰세요."
        print(f"[error]문서유형 팩 '{taxonomy_name}' => {errors[taxonomy_name]}")
        return ""
    if taxonomy_name in classifiers:
        warnings.setdefault(taxonomy_name, []).append("TAXONOMY.SETS 의 같은 이름 분류체계를 문서유형 팩으로 바꿔 씀")

    # 2) 팩 + 고객 확장 읽기
    pack_path = resolve_path(path=doc_type_settings.get("FILE"), base_dir=base_dir)
    extension_path = resolve_path(path=doc_type_settings.get("EXTENSION_FILE"), base_dir=base_dir)
    taxonomy, pack_warnings, error = load_doc_type_pack(
        pack_path=pack_path, extension_path=extension_path, name=taxonomy_name,
        max_choices=int(taxonomy_settings.get("MAX_CHOICES", DEFAULT_MAX_CHOICES)),
    )
    warnings[taxonomy_name] = list(warnings.get(taxonomy_name, [])) + pack_warnings
    if taxonomy is None:
        classifiers.pop(taxonomy_name, None)
        errors[taxonomy_name] = error
        print(f"[error]문서유형 팩 '{taxonomy_name}' 로드 실패 => {error}")
        return ""
    errors.pop(taxonomy_name, None)

    # 3) 분류기 (섞기 끔 · 문서유형 문턱)
    models_settings = settings.get("MODELS") or {}
    classifiers[taxonomy_name] = classifier_factory(
        taxonomy=taxonomy,
        vlm_base_url=models_settings.get("VLM_BASE_URL", "http://localhost:8085"),
        vlm_model=models_settings.get("VLM_MODEL", ""),
        settings=classifier_settings_for(taxonomy_settings=taxonomy_settings, doc_type_settings=doc_type_settings),
    )

    # 4) 정책 지문 (팩 + 고객 확장 파일, 판정 설정)
    registry.register_files(name=f"taxonomy:{taxonomy_name}", paths=[pack_path, extension_path])
    registry.register_settings(name="doc_type_settings", values=doc_type_fingerprint_values(doc_type_settings),
                               section="DOC_TYPE")
    summary = taxonomy.summary()
    print(f"*문서유형 팩 '{taxonomy_name}' 로드 : 묶음 {len(taxonomy.choices_under(None))}개 · 노드 {summary['node_count']}개 "
          f"· 신뢰 표시 {doc_type_settings['RELIABILITY']}")
    for warning in pack_warnings:
        print(f"[warn]문서유형 팩 '{taxonomy_name}' => {warning}")
    return taxonomy_name


#------------------------------------------------------------------
# 분류 요청 하나의 문서유형을 판정한다. (문서 · CAD 응답 조립 때)
#   => 꺼져 있으면 None (응답 doc_type = null → 끔과 같은 모양)
#   => 어떤 예외도 밖으로 던지지 않는다 (FR-009 : 문서유형이 실패해도 등급 판정은 성공)
# -in : settings:dict = settings.yaml 전체
# -in : classifiers · errors:dict = app 의 택소노미 분류기 · 로드 오류 사전
# -in : text:str = C/S/O 판정에 쓴 글
# -in : file_kind:str = 'document' | 'cad'
# -option : file_name:str = 파일 이름 (프롬프트 [파일명] 줄)
# -out: doc_type:dict|None
#------------------------------------------------------------------
def run_for_request(settings:dict, classifiers:dict, errors:dict, text:str, file_kind:str,
                    file_name:str="") -> Optional[dict]:
    doc_type_settings = merge_doc_type_settings(settings.get("DOC_TYPE"))
    if not doc_type_settings.get("ENABLED"):
        return None
    taxonomy_name = str(doc_type_settings.get("TAXONOMY") or "doc_types_public")
    try:
        classifier = classifiers.get(taxonomy_name)

        # 1) CAD → 도면 고정 (팩이 없어도 '도면' 은 냄)
        if file_kind == "cad":
            taxonomy = None
            if classifier is not None:
                taxonomy = classifier.taxonomy
            return cad_fixed_doc_type(taxonomy=taxonomy, taxonomy_name=taxonomy_name, doc_type_settings=doc_type_settings)

        # 2) 팩 로드 실패
        if classifier is None:
            reason = errors.get(taxonomy_name) or f"문서유형 팩 '{taxonomy_name}' 을 읽지 못했습니다 (서버 로그 · GET /taxonomies 확인)."
            return error_doc_type(taxonomy_name=taxonomy_name, doc_type_settings=doc_type_settings, message=reason)

        # 3) VLM 판정
        return judge_doc_type(classifier=classifier, text=text, doc_type_settings=doc_type_settings, file_name=file_name)

    except Exception as e:
        print(f"[error]run_for_request=>{e}")
        return error_doc_type(taxonomy_name=taxonomy_name, doc_type_settings=doc_type_settings,
                              message=f"문서유형 판정 중 예외: {e}")


#------------------------------------------------------------------
# 응답에 등급 힌트 비교 · 근거 문장을 넣는다. (_classify_and_save 의 업무 상속 · 탐지기 · 예시 상향 뒤, 트리아지 앞)
#   => 최종 등급 · code · probs 는 읽기만 한다 (FR-004)
#   => 근거 문장은 rationale.detail 끝에 ' | ' 로 붙임
# -in : response:ClassifyResponse|None
#------------------------------------------------------------------
def apply_hint_to_response(response) -> None:
    try:
        if response is None or response.result is None:
            return
        result = response.result
        doc_type = getattr(result, "doc_type", None)
        if not doc_type:
            return
        content_grade = result.code
        final_grade = result.final_grade or content_grade
        sentence = apply_grade_hint(doc_type=doc_type, final_grade=final_grade, content_grade=content_grade)
        if sentence and result.rationale is not None:
            current_detail = result.rationale.detail or ""
            if current_detail:
                result.rationale.detail = f"{current_detail} | {sentence}"
            else:
                result.rationale.detail = sentence
    except Exception as e:
        print(f"[error]apply_hint_to_response=>{e}")
