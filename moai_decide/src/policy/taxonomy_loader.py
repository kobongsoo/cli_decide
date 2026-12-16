#----------------------------------------------------------------------
# 고객 분류체계(택소노미) 로더 (MD-004)
# - 설치 : pip install PyYAML (1차 YAML 형식만)
# - 실행 : from src.policy.taxonomy_loader import load_taxonomy
# - 출처 : cli_decide/specs/MD-004-taxonomy-classify-poc (FR-001 · FR-008 · plan 결정 6)
#          엠파워 DOC_CLASSIFICATION 내보내기 형식 = MpowerClassify resources/policy/samples/README.md
#----------------------------------------------------------------------
# 읽는 형식 두 가지 :
#   1) 엠파워 내보내기 JSON (doc_classification_export.json)
#      {"source": …, "node_count": 28, "nodes": [{"dc_id", "parent_dc_id", "order_num", "title", "status", "path_ids", "path_titles", "path"}]}
#   2) 1차 단층 YAML (시험용) : NAME · QUESTION · NODES[{ID, TITLE, DESCRIPTION}] — 모두 최상위 노드
#
# 폐지 노드 처리 (plan 결정 6, 2026-12-16 MpowerClassify 확인) :
#   => MpowerClassify 는 노드 '자기' status 만 본다 (axes.py TaxonomyNode.active, doc_rules.py T6).
#      부모가 status 0 이어도 사용 중인 자식의 규칙은 그대로 살아 있다.
#   => 단계별 판정에서는 꺼진 부모를 보기에서 빼고, 그 아래 사용 중인 자손을 부모 자리로 끌어올린다
#      (꺼진 노드는 고를 수 없지만 그 자식은 고를 수 있게 — MpowerClassify 와 같은 결과).
#----------------------------------------------------------------------
# 호출 예시
# taxonomy, error = load_taxonomy(path="tests/samples/taxonomy/doc_classification_export.itsec.json", name="itsec")
# taxonomy.choices_under(None)        # 최상위 보기 노드 목록 (사용 중, 순서대로)
# taxonomy.path_text("DC_002_001")    # '제품/기술 > 매뉴얼'
#----------------------------------------------------------------------

import json
import os
from typing import Dict, List, Optional, Tuple

import yaml  # pip install PyYAML

# 전역 변수들 선언
#----------------------------------------------------------------------
PATH_SEPARATOR = " > "         # 경로 구분자 (제목에 '/' 가 들어갈 수 있어 '>' 만 씀)
DEFAULT_MAX_CHOICES = 10       # 한 단계 보기 최대 수 (보기 글자 A~J, 최상위는 NONE 포함)
NONE_CHOICE_COUNT = 1          # 최상위에 더하는 '해당 없음' 보기 수


#######################################################################################################
# 분류 노드 하나
#######################################################################################################
class TaxonomyNode:

    #------------------------------------------------------------------
    # -in : dc_id:str = 'DC_002_001'
    # -in : parent:str|None = 'DC_002' (최상위면 None)
    # -in : order:int = 같은 부모 안의 표시 순서
    # -in : title:str = '매뉴얼'
    # -in : active:bool = True 면 사용 중 (status 1)
    #------------------------------------------------------------------
    def __init__(self, dc_id:str, parent:Optional[str], order:int, title:str, active:bool):
        assert dc_id, f'dc_id is empty'
        self.dc_id = dc_id            # 분류 고유 ID (문서중앙화 분류 키)
        self.parent = parent          # 부모 dc_id
        self.order = order            # 표시 순서
        self.title = title            # 화면 이름
        self.active = active          # 사용 여부
        self.children:List[str] = []  # 자식 dc_id (순서대로, 로더가 채움)
        self.description = ""         # 보기 글에 쓸 설명 (taxonomy_describe 가 채움)
        self.description_source = ""  # 'auto' | 'custom'

    def to_dict(self) -> dict:
        return {"dc_id": self.dc_id, "parent": self.parent, "order": self.order, "title": self.title,
                "active": self.active, "children": list(self.children), "description": self.description,
                "description_source": self.description_source}


#######################################################################################################
# 분류체계 전체
#######################################################################################################
class Taxonomy:

    #------------------------------------------------------------------
    # -in : name:str = 'empower'
    # -in : source:str = 'export' | 'yaml'
    # -in : nodes:dict = {dc_id: TaxonomyNode}
    # -option : question:str = 보기 프롬프트 질문 (default="" → 분류기 기본 질문)
    #------------------------------------------------------------------
    def __init__(self, name:str, source:str, nodes:Dict[str, TaxonomyNode], question:str=""):
        self.name = name
        self.source = source
        self.nodes = nodes
        self.question = question
        self.root_ids:List[str] = []   # 최상위 dc_id (순서대로)
        self._link_children()

    #------------------------------------------------------------------
    # 부모 → 자식 목록을 order 순서로 만든다.
    #------------------------------------------------------------------
    def _link_children(self):
        def order_key(dc_id:str):
            return (self.nodes[dc_id].order, dc_id)

        for node in self.nodes.values():
            node.children = []
        for node in self.nodes.values():
            if node.parent is None:
                self.root_ids.append(node.dc_id)
            else:
                self.nodes[node.parent].children.append(node.dc_id)
        self.root_ids.sort(key=order_key)
        for node in self.nodes.values():
            node.children.sort(key=order_key)

    #------------------------------------------------------------------
    # 어떤 노드(또는 최상위) 아래에서 고를 수 있는 보기 목록
    #   => 사용 중인 자식은 그대로, 꺼진 자식은 빼고 그 아래 사용 중인 자손을 그 자리로 끌어올림
    # -in : parent_id:str|None = None 이면 최상위
    # -out: choice_ids:list = ['DC_001', 'DC_002', …]
    #------------------------------------------------------------------
    def choices_under(self, parent_id:Optional[str]) -> List[str]:
        if parent_id is None:
            child_ids = self.root_ids
        else:
            child_ids = self.nodes[parent_id].children

        choice_ids:List[str] = []
        for child_id in child_ids:
            child = self.nodes[child_id]
            if child.active:
                choice_ids.append(child_id)
            else:
                # 꺼진 노드 → 그 아래 사용 중인 자손을 끌어올림 (재귀)
                for promoted_id in self.choices_under(child_id):
                    choice_ids.append(promoted_id)
        return choice_ids

    #------------------------------------------------------------------
    # 루트부터 이 노드까지의 dc_id 목록 (실제 부모 관계 그대로, 꺼진 조상 포함)
    #------------------------------------------------------------------
    def path_ids(self, dc_id:str) -> List[str]:
        ids:List[str] = []
        current_id = dc_id
        while current_id is not None:
            ids.append(current_id)
            current_id = self.nodes[current_id].parent
        ids.reverse()
        return ids

    #------------------------------------------------------------------
    # '제품/기술 > 매뉴얼 > 사용자매뉴얼'
    #------------------------------------------------------------------
    def path_text(self, dc_id:str) -> str:
        titles:List[str] = []
        for path_id in self.path_ids(dc_id):
            titles.append(self.nodes[path_id].title)
        return PATH_SEPARATOR.join(titles)

    #------------------------------------------------------------------
    # 최상위 조상 dc_id (평가의 '최상위 적중'에 씀)
    #------------------------------------------------------------------
    def root_of(self, dc_id:str) -> str:
        return self.path_ids(dc_id)[0]

    #------------------------------------------------------------------
    # ancestor_id 가 dc_id 의 조상이거나 같은지
    #------------------------------------------------------------------
    def is_same_or_descendant(self, dc_id:str, ancestor_id:str) -> bool:
        return ancestor_id in self.path_ids(dc_id)

    @property
    def active_count(self) -> int:
        count:int = 0
        for node in self.nodes.values():
            if node.active:
                count += 1
        return count

    #------------------------------------------------------------------
    # 단계별 보기 수 중 가장 큰 값 (최상위는 NONE 포함)
    #------------------------------------------------------------------
    def max_choices_per_level(self) -> int:
        largest = len(self.choices_under(None)) + NONE_CHOICE_COUNT
        for dc_id in self.nodes:
            choice_count = len(self.choices_under(dc_id))
            if choice_count > largest:
                largest = choice_count
        return largest

    def summary(self) -> dict:
        depth_counts:dict = {}
        leaf_count:int = 0
        for dc_id, node in self.nodes.items():
            depth = len(self.path_ids(dc_id))
            depth_counts[depth] = depth_counts.get(depth, 0) + 1
            if node.active and not self.choices_under(dc_id):
                leaf_count += 1
        return {"name": self.name, "source": self.source, "node_count": len(self.nodes),
                "active_count": self.active_count, "depth_counts": depth_counts, "leaf_count": leaf_count,
                "max_choices_per_level": self.max_choices_per_level()}


#------------------------------------------------------------------
# 순환 검사 : 부모를 따라 올라가다 같은 노드를 다시 만나면 순환
# -out: cycle_id:str = 순환에 걸린 dc_id ('' 이면 없음)
#------------------------------------------------------------------
def _find_cycle(parents:Dict[str, Optional[str]]) -> str:
    for start_id in parents:
        seen:list = []
        current_id = start_id
        while current_id is not None:
            if current_id in seen:
                return start_id
            seen.append(current_id)
            current_id = parents.get(current_id)
    return ""


#------------------------------------------------------------------
# 엠파워 내보내기 JSON 을 읽는다. (FR-001)
# -in : path:str = '…/doc_classification_export.json'
# -in : name:str = 'empower'
# -option : max_choices:int = 한 단계 보기 상한 (default=10, 최상위는 NONE 포함)
# -out: taxonomy:Taxonomy|None
# -out: error:str = '' 이면 성공, 아니면 거부 이유
#------------------------------------------------------------------
def load_export_json(path:str, name:str, max_choices:int=DEFAULT_MAX_CHOICES) -> Tuple[Optional[Taxonomy], str]:
    assert path, f'path is empty'
    assert name, f'name is empty'

    # 1) 파일 읽기
    try:
        with open(path, "r", encoding="utf-8") as json_file:
            data = json.load(json_file)
    except Exception as e:
        return None, f"분류체계 파일을 읽지 못했습니다: {e}"

    raw_nodes = data.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        return None, "nodes 가 없거나 비었습니다."

    # 2) node_count 일치
    node_count = data.get("node_count")
    if node_count is not None and node_count != len(raw_nodes):
        return None, f"node_count({node_count}) 와 실제 노드 수({len(raw_nodes)})가 다릅니다."

    # 3) 노드 만들기 + dc_id 중복
    nodes:Dict[str, TaxonomyNode] = {}
    for raw_node in raw_nodes:
        dc_id = str(raw_node.get("dc_id") or "").strip()
        if not dc_id:
            return None, "dc_id 가 빈 노드가 있습니다."
        if dc_id in nodes:
            return None, f"dc_id 가 중복됩니다: {dc_id}"
        parent_id = raw_node.get("parent_dc_id")
        if parent_id is not None:
            parent_id = str(parent_id).strip() or None
        nodes[dc_id] = TaxonomyNode(dc_id=dc_id, parent=parent_id, order=int(raw_node.get("order_num") or 0),
                                    title=str(raw_node.get("title") or dc_id).strip(),
                                    active=int(raw_node.get("status", 1)) == 1)

    # 4) 부모 없음 · 순환
    parents:Dict[str, Optional[str]] = {}
    for dc_id, node in nodes.items():
        if node.parent is not None and node.parent not in nodes:
            return None, f"{dc_id} 의 부모 {node.parent} 가 없습니다."
        parents[dc_id] = node.parent
    cycle_id = _find_cycle(parents)
    if cycle_id:
        return None, f"부모 관계가 순환합니다: {cycle_id}"

    taxonomy = Taxonomy(name=name, source="export", nodes=nodes)

    # 5) 한 단계 보기 수 상한 (FR-008)
    error = _check_choice_limit(taxonomy=taxonomy, max_choices=max_choices)
    if error:
        return None, error
    return taxonomy, ""


#------------------------------------------------------------------
# 한 단계 보기 수가 상한을 넘는지 검사 (최상위는 NONE 포함)
#------------------------------------------------------------------
def _check_choice_limit(taxonomy:Taxonomy, max_choices:int) -> str:
    root_choice_count = len(taxonomy.choices_under(None)) + NONE_CHOICE_COUNT
    if root_choice_count > max_choices:
        return f"한 단계 보기 {max_choices}개 초과 : 최상위 {root_choice_count}개 ('해당 없음' 포함)"
    for dc_id in taxonomy.nodes:
        choice_count = len(taxonomy.choices_under(dc_id))
        if choice_count > max_choices:
            return f"한 단계 보기 {max_choices}개 초과 : {dc_id} 아래 {choice_count}개"
    if root_choice_count <= NONE_CHOICE_COUNT:
        return "사용 중인 분류가 없습니다."
    return ""


#------------------------------------------------------------------
# 1차 단층 YAML 을 읽는다. (시험 · 단층 택소노미용)
#   NAME: 부서문서
#   QUESTION: 이 문서는 어느 부서 문서인가?     (선택)
#   NODES:
#     - {ID: HR, TITLE: 인사, DESCRIPTION: 채용 · 평가 · 급여}
# -out: taxonomy:Taxonomy|None, error:str
#------------------------------------------------------------------
def load_yaml(path:str, name:str="", max_choices:int=DEFAULT_MAX_CHOICES) -> Tuple[Optional[Taxonomy], str]:
    assert path, f'path is empty'
    try:
        with open(path, "r", encoding="utf-8") as yaml_file:
            data = yaml.safe_load(yaml_file) or {}
    except Exception as e:
        return None, f"분류체계 YAML 을 읽지 못했습니다: {e}"

    raw_nodes = data.get("NODES") or []
    if not raw_nodes:
        return None, "NODES 가 없거나 비었습니다."

    nodes:Dict[str, TaxonomyNode] = {}
    for index, raw_node in enumerate(raw_nodes):
        node_id = str(raw_node.get("ID") or "").strip()
        if not node_id:
            return None, f"{index + 1}번째 노드에 ID 가 없습니다."
        if node_id in nodes:
            return None, f"ID 가 중복됩니다: {node_id}"
        node = TaxonomyNode(dc_id=node_id, parent=None, order=index + 1,
                            title=str(raw_node.get("TITLE") or node_id), active=True)
        description = str(raw_node.get("DESCRIPTION") or "").strip()
        if description:
            node.description = description
            node.description_source = "custom"
        nodes[node_id] = node

    taxonomy_name = name or str(data.get("NAME") or os.path.splitext(os.path.basename(path))[0])
    taxonomy = Taxonomy(name=taxonomy_name, source="yaml", nodes=nodes, question=str(data.get("QUESTION") or ""))
    error = _check_choice_limit(taxonomy=taxonomy, max_choices=max_choices)
    if error:
        return None, error
    return taxonomy, ""


#------------------------------------------------------------------
# 확장자로 형식을 골라 읽는다. (.json → 엠파워 내보내기, .yaml · .yml → 단층 YAML)
#------------------------------------------------------------------
def load_taxonomy(path:str, name:str, max_choices:int=DEFAULT_MAX_CHOICES) -> Tuple[Optional[Taxonomy], str]:
    extension = os.path.splitext(path)[1].lower()
    if extension == ".json":
        return load_export_json(path=path, name=name, max_choices=max_choices)
    if extension in [".yaml", ".yml"]:
        return load_yaml(path=path, name=name, max_choices=max_choices)
    return None, f"모르는 분류체계 형식입니다 (.json · .yaml): {path}"
