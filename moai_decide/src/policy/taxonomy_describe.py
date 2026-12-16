#----------------------------------------------------------------------
# 분류 노드 설명 자동 생성 (MD-004 US2)
# - 설치 : pip install PyYAML
# - 실행 : from src.policy.taxonomy_describe import describe_nodes, load_synonyms
# - 출처 : cli_decide/specs/MD-004-taxonomy-classify-poc (FR-002 · plan 결정 4)
#          유의어 사전 형식 = MpowerClassify resources/policy/synonyms/doc_synonyms.*.yaml (읽기만 함)
#----------------------------------------------------------------------
# 왜 필요한가 :
#   => 엠파워 내보내기에는 제목(title)만 있다. '정책방향' · '검사결과보고' 같은 짧은 이름만으로는 뜻이 모호해
#      VLM 이 보기를 헷갈린다. 그래서 ① 전체 경로 ② 유의어 사전의 별칭 ③ 자식 제목으로 설명을 만든다.
#   => 고객이 <name>.descriptions.yaml (dc_id → 설명)을 주면 그 노드는 고객 설명을 쓴다.
#
# 유의어 사전 겹 (MpowerClassify 와 같은 순서, 아래로 갈수록 셈) :
#   doc_synonyms.core.yaml → doc_synonyms.<업종>.yaml (INDUSTRY 목록 순서) → doc_synonyms.local.yaml
#   쓰는 칸 : aliases(제목 그대로 일치) · filename_only(제목 일치, 파일 이름 말) · tails(끝말 바꾸기)
#----------------------------------------------------------------------
# 호출 예시
# synonyms, warnings = load_synonyms(synonyms_dir="/…/synonyms", industries=["public"])
# describe_nodes(taxonomy=taxonomy, synonyms=synonyms, overrides=load_descriptions("…/empower.descriptions.yaml"))
# taxonomy.nodes["DC_002_001"].description  # '경로: 제품/기술 > 매뉴얼 / 하위: … / 별칭: …'
#----------------------------------------------------------------------

import os
from typing import Dict, List, Optional, Tuple

import yaml  # pip install PyYAML

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_MAX_ALIASES = 6         # 노드 하나에 붙일 별칭 최대 수
SYNONYM_FILE_PATTERN = "doc_synonyms.{layer}.yaml"
SYNONYM_SECTIONS = ["aliases", "filename_only", "tails"]   # 설명에 쓰는 칸


#------------------------------------------------------------------
# 목록 두 개를 '앞 목록 우선'으로 합친다 (중복 제거)
#------------------------------------------------------------------
def _merge_lists(stronger:list, weaker:list) -> list:
    merged:list = []
    for word in list(stronger) + list(weaker):
        word_text = str(word).strip()
        if word_text and word_text not in merged:
            merged.append(word_text)
    return merged


#------------------------------------------------------------------
# 유의어 사전 겹을 읽어 합친다. (읽기만, 파일은 고치지 않음)
# -in : synonyms_dir:str = '…/resources/policy/synonyms' ('' 이면 사전 없음)
# -option : industries:list = ['public'] (업종 겹, default=None → 없음)
# -out: synonyms:dict = {"aliases": {제목: [별칭…]}, "filename_only": {…}, "tails": {끝말: [바꿀 말…]}}
# -out: warnings:list = 사전이 없거나 읽지 못한 이유 (US2 시나리오 3)
#------------------------------------------------------------------
def load_synonyms(synonyms_dir:str, industries:Optional[list]=None) -> Tuple[dict, list]:
    synonyms:dict = {}
    for section in SYNONYM_SECTIONS:
        synonyms[section] = {}
    warnings:list = []

    if not synonyms_dir or not os.path.isdir(synonyms_dir):
        warnings.append(f"유의어 사전 폴더가 없어 경로 · 자식 목록만으로 설명을 만듭니다: {synonyms_dir or '(설정 없음)'}")
        return synonyms, warnings

    # 1) 겹 순서 : core → 업종들 → local (뒤 겹이 셈)
    layers:list = ["core"]
    for industry in industries or []:
        layers.append(str(industry))
    layers.append("local")

    loaded_count:int = 0
    for layer in layers:
        layer_path = os.path.join(synonyms_dir, SYNONYM_FILE_PATTERN.format(layer=layer))
        if not os.path.exists(layer_path):
            if layer != "local":   # local 은 없는 게 보통
                warnings.append(f"유의어 사전 겹이 없습니다: {os.path.basename(layer_path)}")
            continue
        try:
            with open(layer_path, "r", encoding="utf-8") as layer_file:
                layer_data = yaml.safe_load(layer_file) or {}
        except Exception as e:
            warnings.append(f"유의어 사전을 읽지 못했습니다: {os.path.basename(layer_path)} ({e})")
            continue
        loaded_count += 1

        # 2) 칸마다 합치기 (뒤 겹의 말을 앞에)
        for section in SYNONYM_SECTIONS:
            section_data = layer_data.get(section) or {}
            if not isinstance(section_data, dict):
                continue
            for key, words in section_data.items():
                previous_words = synonyms[section].get(str(key), [])
                synonyms[section][str(key)] = _merge_lists(stronger=words or [], weaker=previous_words)

    if loaded_count == 0:
        warnings.append("읽은 유의어 사전이 없어 경로 · 자식 목록만으로 설명을 만듭니다.")
    return synonyms, warnings


#------------------------------------------------------------------
# 제목 하나의 별칭을 찾는다.
#   ① 제목 그대로 aliases · filename_only 에 있으면 그 말
#   ② 제목에 '/' 가 있으면 조각마다 ① ('영업/제안' → '영업', '제안')
#   ③ 끝말(tails)이 맞으면 끝말만 바꾼 말 ('결과보고서' → '결과보고' …), 긴 끝말 먼저 하나만
# -in : title:str = '요구사항정의서'
# -in : synonyms:dict = load_synonyms() 결과
# -option : max_aliases:int = 최대 수 (default=6)
# -out: aliases:list = ['요구사항명세서', 'SRS', …] (제목 자신은 뺌)
#------------------------------------------------------------------
def aliases_for(title:str, synonyms:dict, max_aliases:int=DEFAULT_MAX_ALIASES) -> List[str]:
    found:list = []

    # ① · ② 제목 그대로 (또는 '/' 조각)
    title_keys:list = [title]
    if "/" in title:
        for part in title.split("/"):
            if part.strip():
                title_keys.append(part.strip())
    for title_key in title_keys:
        for section in ["aliases", "filename_only"]:
            for word in synonyms.get(section, {}).get(title_key, []):
                found.append(word)

    # ③ 끝말 바꾸기 (긴 끝말부터 처음 맞는 하나)
    tails:dict = synonyms.get("tails", {})
    sorted_tails = sorted(tails.keys(), key=lambda tail: -len(tail))
    for tail in sorted_tails:
        if title.endswith(tail):
            head = title[:len(title) - len(tail)]
            for replacement in tails[tail]:
                found.append(head + replacement)
            break

    # 중복 · 제목 자신 빼고 최대 수만
    aliases:list = []
    for word in found:
        if word != title and word not in aliases:
            aliases.append(word)
    return aliases[:max_aliases]


#------------------------------------------------------------------
# 고객 설명 YAML 을 읽는다. (dc_id → 설명)
#   DC_002_003: "인가 · 승인 신청과 그 결과 통지"
#   DC_002_004: {description: "검사 결과 보고", examples: ["정기검사 결과보고서"]}
# -out: overrides:dict = {dc_id: 설명 글}  (파일이 없으면 {})
#------------------------------------------------------------------
def load_descriptions(path:str) -> Dict[str, str]:
    overrides:Dict[str, str] = {}
    if not path or not os.path.exists(path):
        return overrides
    with open(path, "r", encoding="utf-8") as description_file:
        data = yaml.safe_load(description_file) or {}

    for dc_id, value in data.items():
        if isinstance(value, dict):
            description = str(value.get("description") or "").strip()
            examples = value.get("examples") or []
            if examples:
                example_text = ", ".join(str(example) for example in examples)
                description = f"{description} (예: {example_text})".strip()
        else:
            description = str(value or "").strip()
        if description:
            overrides[str(dc_id)] = description
    return overrides


#------------------------------------------------------------------
# 모든 노드의 설명을 채운다. (고객 설명이 있으면 그것, 없으면 자동)
#   자동 설명 = '경로: 상위 > 이것' (2단 이상) / '하위: 자식 제목들' (중간 노드) / '별칭: …' (사전에 있으면)
# -in : taxonomy:Taxonomy
# -option : synonyms:dict = load_synonyms() 결과 (default=None → 별칭 없음)
# -option : overrides:dict = load_descriptions() 결과 (default=None)
# -option : max_aliases:int = 별칭 최대 수
# -out: counts:dict = {"auto": 27, "custom": 1}
#------------------------------------------------------------------
def describe_nodes(taxonomy, synonyms:Optional[dict]=None, overrides:Optional[dict]=None,
                   max_aliases:int=DEFAULT_MAX_ALIASES) -> dict:
    if synonyms is None:
        synonyms = {}
    if overrides is None:
        overrides = {}

    counts = {"auto": 0, "custom": 0}
    for dc_id, node in taxonomy.nodes.items():
        # 1) 고객 설명 (YAML 단층 택소노미에 이미 적힌 설명도 고객 설명으로 봄)
        if dc_id in overrides:
            node.description = overrides[dc_id]
            node.description_source = "custom"
            counts["custom"] += 1
            continue
        if node.description_source == "custom" and node.description:
            counts["custom"] += 1
            continue

        # 2) 자동 설명
        parts:list = []
        if node.parent is not None:
            parts.append(f"경로: {taxonomy.path_text(dc_id)}")

        child_titles:list = []
        for child_id in taxonomy.choices_under(dc_id):
            child_titles.append(taxonomy.nodes[child_id].title)
        if child_titles:
            parts.append("하위: " + ", ".join(child_titles))

        aliases = aliases_for(title=node.title, synonyms=synonyms, max_aliases=max_aliases)
        if aliases:
            parts.append("별칭: " + ", ".join(aliases))

        node.description = " / ".join(parts)
        node.description_source = "auto"
        counts["auto"] += 1
    return counts


#------------------------------------------------------------------
# 분류체계 파일 하나를 읽고 설명까지 채운다. (서버 시작 · 평가 스크립트 공통)
#   => 고객 설명 파일은 따로 주지 않으면 분류체계 파일 옆 '<name>.descriptions.yaml' 을 찾는다.
# -in : path:str = 분류체계 파일 (.json · .yaml)
# -in : name:str = 'empower'
# -option : synonyms_dir:str = 유의어 사전 폴더 (default='' → 별칭 없음)
# -option : industries:list = 업종 겹 (default=None)
# -option : descriptions_path:str = 고객 설명 YAML (default='' → 분류체계 옆 <name>.descriptions.yaml)
# -option : max_choices:int · max_aliases:int
# -out: taxonomy:Taxonomy|None, warnings:list, error:str
#------------------------------------------------------------------
def prepare_taxonomy(path:str, name:str, synonyms_dir:str="", industries:Optional[list]=None,
                     descriptions_path:str="", max_choices:int=10, max_aliases:int=DEFAULT_MAX_ALIASES):
    from src.policy.taxonomy_loader import load_taxonomy

    taxonomy, error = load_taxonomy(path=path, name=name, max_choices=max_choices)
    if taxonomy is None:
        return None, [], error

    synonyms, warnings = load_synonyms(synonyms_dir=synonyms_dir, industries=industries)

    if not descriptions_path:
        descriptions_path = os.path.join(os.path.dirname(path), f"{name}.descriptions.yaml")
    try:
        overrides = load_descriptions(descriptions_path)
    except Exception as e:
        overrides = {}
        warnings.append(f"고객 설명 파일을 읽지 못해 자동 설명만 씁니다: {descriptions_path} ({e})")

    counts = describe_nodes(taxonomy=taxonomy, synonyms=synonyms, overrides=overrides, max_aliases=max_aliases)
    unknown_ids = [dc_id for dc_id in overrides if dc_id not in taxonomy.nodes]   # 설명 파일의 오타 dc_id
    if unknown_ids:
        warnings.append(f"고객 설명 파일에 분류체계에 없는 dc_id 가 있습니다: {unknown_ids}")
    taxonomy.description_counts = counts
    return taxonomy, warnings, ""
