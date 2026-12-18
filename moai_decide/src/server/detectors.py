#----------------------------------------------------------------------
# 사용자 정의 문서유형 탐지기 셀프서비스 (MD-021 1단계 — API 만)
# - 설치 : pip install PyYAML (기존)
# - 실행 : from src.server.detectors import DetectorStore, DetectorError
# - 출처 : cli_decide/specs/MD-021-custom-detector-selfservice (spec FR-001 ~ FR-008, plan Phase 0 결정 1 ~ 5)
#          개념 참고 : Nightfall AI File Classifier (예시 1건 + Test Prompt, 신뢰도 문턱), Netskope (성능 미달 경고)
#----------------------------------------------------------------------
# 무엇을 하나 :
#   고객 담당자가 YAML 을 고치지 않고 이름 · 설명 · 키워드 · 예시 문서 1건으로 새 분류 대상(문서유형)을 등록한다.
#   1) 등록(draft)   : DB detectors 표에 초안을 만든다. 설명이 비면 MD-004 설명 자동 생성 + 키워드로 채운다.
#   2) 사전 시험     : 운영 custom 분류체계 + 초안 노드로 '임시' 분류체계를 만들어(운영 객체 무변경) 양성 · 음성 문서를
#                      기존 택소노미 판정기(VLM logits 다지선다)로 돌리고 경고(LOW_POSITIVE · NEGATIVE_HIT · CONFUSED · OVER_LIMIT)를 준다.
#   3) 승인(active)  : custom 분류체계 파일(config/taxonomies/custom.yaml)에 노드를 쓰고 택소노미를 다시 읽는다
#                      → 정책 묶음 지문(policy_version, MD-006)이 바뀐다. 실패하면 파일을 되돌려 이전 상태를 유지한다.
#   4) 끄기(disabled): 파일에서 노드를 빼고 다시 읽는다 (탐지기 0개가 되면 파일을 지워 custom 분류체계 자체가 빠짐).
#
# 안전 장치 :
#   - 파일 잠금(fcntl.flock) + 프로세스 안 잠금 : 동시에 두 요청이 파일을 쓰지 않게 (1단계는 단일 프로세스 가정)
#   - 파일 지문 대조 : 마지막 API 쓰기 뒤 사람이 손으로 고쳤으면(지문 다름) 덮어쓰지 않고 409
#   - 원자적 쓰기 : 같은 폴더 임시 파일에 쓰고 os.replace (쓰다 죽어도 반쯤 쓴 파일이 남지 않음)
#   - 한 단계 보기 한도 : TAXONOMY.MAX_CHOICES(10, '해당 없음' 포함) → 탐지기는 최대 9개
#
# 이 모듈은 app.py 를 가져오지 않는다 (순환 import 방지). 글 추출 · 분류기 만들기 · 다시 읽기는 app.py 가 함수로 넣어 준다.
#----------------------------------------------------------------------
# 호출 예시
# store = DetectorStore(result_store=get_result_store(), settings=settings, file_path="/…/config/taxonomies/custom.yaml",
#                       extract_text_func=..., classifier_factory=..., operational_taxonomy_func=...,
#                       reload_func=..., policy_version_func=...)
# detector = store.register(name="무기체계 시험평가 보고서", description="", keywords=["시험평가"],
#                           sample_path="/data/samples/te.hwp", default_grade="S")
# report = store.run_test(detector_id=detector["id"], negative_paths=["/data/memo.hwp"])
# store.approve(detector_id=detector["id"])      # 경고가 있으면 force=True 가 필요 (없으면 DetectorError 409)
# store.disable(detector_id=detector["id"])
#----------------------------------------------------------------------

import fcntl
import hashlib
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Callable, List, Optional, Tuple

import yaml  # pip install PyYAML

from src.policy.taxonomy_loader import Taxonomy, TaxonomyNode, with_extra_nodes, NONE_CHOICE_COUNT
from src.policy.taxonomy_describe import describe_nodes, load_synonyms
from src.classifier.taxonomy_classifier import NONE_ID
from src.server.security import validate_source_path

# 전역 변수들 선언
#----------------------------------------------------------------------
STATUS_DRAFT = "draft"           # 초안 (운영 판정에 안 쓰임)
STATUS_ACTIVE = "active"         # 승인 (custom 분류체계 파일에 있음 → options.taxonomy="custom" 판정에 쓰임)
STATUS_DISABLED = "disabled"     # 끔 (파일에서 빠짐, 이력은 남음)
SOURCE_DETECTOR = "detector"     # 최종 등급 출처 : 탐지기 기본 등급이 최종 등급을 올림 (result.grade_source, DETECTORS.APPLY_GRADE)

WARNING_LOW_POSITIVE = "LOW_POSITIVE"   # 양성 문서 확률 < 문턱, 또는 이 탐지기가 1위가 아님
WARNING_NEGATIVE_HIT = "NEGATIVE_HIT"   # 음성 문서가 이 탐지기를 1위로, 높은 확률로 고름
WARNING_CONFUSED = "CONFUSED"           # 양성 문서에서 다른 노드와 확률 차가 작음
WARNING_OVER_LIMIT = "OVER_LIMIT"       # 보기 수가 한 단계 한도(MAX_CHOICES)를 넘음 (판정 불가)

# 경고마다 한국어 안내 (응답 messages 에 그대로)
WARNING_MESSAGES = {
    WARNING_LOW_POSITIVE: "예시 문서가 이 탐지기로 충분히 잡히지 않습니다. 설명 · 키워드를 보강하세요.",
    WARNING_NEGATIVE_HIT: "걸리면 안 되는 문서가 이 탐지기로 잡힙니다. 설명을 더 좁게(이 유형만의 특징 위주로) 쓰세요.",
    WARNING_CONFUSED: "다른 탐지기와 확률 차가 작아 헷갈립니다. 두 탐지기의 설명이 겹치지 않게 차이를 적으세요.",
    WARNING_OVER_LIMIT: "탐지기가 한 단계 보기 한도(MAX_CHOICES)를 넘어 판정할 수 없습니다. 쓰지 않는 탐지기를 끄세요 (10개 이상 2단 묶음은 2단계).",
}

VALID_GRADES = ["C", "S", "O"]
DEFAULT_QUESTION = "이 문서는 다음 중 어떤 문서유형에 해당합니까?"   # custom 분류체계 파일의 QUESTION (plan data-model)
FILE_HEADER_COMMENT = ("# 사용자 정의 문서유형 탐지기 (MD-021) — /detectors API 가 쓰는 파일입니다.\n"
                       "# 손으로 고치면 다음 API 승인 · 끄기가 409 로 막힙니다 (덮어쓰기 방지). 고친 뒤에는 POST /policy/reload.\n")

DEFAULT_DETECTOR_SETTINGS = {
    "ENABLED": True,                              # false 면 /detectors API 를 막음
    "FILE": "config/taxonomies/custom.yaml",      # 승인된 탐지기를 쓰는 분류체계 파일
    "TAXONOMY_NAME": "custom",                    # TAXONOMY.SETS 에 자동 등록할 이름
    "TEST_MIN_PROB": None,                        # None 이면 TAXONOMY.MIN_PROB (0.35)
    "NEGATIVE_MAX_PROB": 0.5,                     # 음성 문서가 1위로 이 이상이면 NEGATIVE_HIT
    "CONFUSED_MARGIN": 0.2,                       # 양성 문서에서 다른 노드와 확률 차가 이보다 작으면 CONFUSED
    "APPLY_GRADE": False,                         # 탐지기 기본 등급을 최종 등급에 반영(상향만)
}
DEFAULT_MIN_PROB = 0.35          # TAXONOMY.MIN_PROB 기본값 (taxonomy_classifier 와 같음)
DEFAULT_MAX_CHOICES = 10         # TAXONOMY.MAX_CHOICES 기본값
CONFUSED_TOP_COUNT = 3           # 응답에 보일 혼동 노드 수 (top-3)

# 프로세스 안 잠금 (같은 프로세스의 여러 요청 스레드) — 다른 프로세스는 아래 파일 잠금이 막음
_g_file_write_lock = threading.Lock()


#######################################################################################################
# 탐지기 처리 오류 (HTTP 상태 코드와 한국어 메시지를 같이 들고 다님 → app.py 가 HTTPException 으로 바꿈)
#######################################################################################################
class DetectorError(Exception):

    #------------------------------------------------------------------
    # -in : status_code:int = 400 · 404 · 409 · 502 …
    # -in : message:str = 사용자에게 보일 한국어 이유
    #------------------------------------------------------------------
    def __init__(self, status_code:int, message:str):
        super().__init__(message)
        self.status_code = status_code   # HTTP 상태 코드
        self.message = message           # 한국어 이유


#------------------------------------------------------------------
# DETECTORS 설정 (빠진 키는 기본값)
# -in : section:dict|None = settings.yaml 의 DETECTORS 절
# -out: merged:dict
#------------------------------------------------------------------
def merge_detector_settings(section:Optional[dict]) -> dict:
    merged = dict(DEFAULT_DETECTOR_SETTINGS)
    for key, value in (section or {}).items():
        if value is not None:
            merged[key] = value
    return merged


#------------------------------------------------------------------
# 파일 지문 'sha256:…' (파일이 없으면 '')
#   => policy_version.files_sha256 과 같은 형식이라 정책 구성 요소 지문과 바로 비교할 수 있다
#------------------------------------------------------------------
def file_fingerprint(path:str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    hasher = hashlib.sha256()
    with open(path, "rb") as source_file:
        while True:
            chunk = source_file.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return "sha256:" + hasher.hexdigest()


#------------------------------------------------------------------
# 지금 시각 (서버 지역 시간대 ISO, 초까지)
#------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


#------------------------------------------------------------------
# 설명에 키워드를 붙인다. (이미 '(키워드:' 가 있으면 그대로) (FR-002)
# -in : description:str = '무기체계의 시험평가 결과 보고서'
# -in : keywords:list = ['시험평가', '운용시험']
# -out: text:str = '무기체계의 시험평가 결과 보고서 (키워드: 시험평가, 운용시험)'
#------------------------------------------------------------------
def description_with_keywords(description:str, keywords:List[str]) -> str:
    text = (description or "").strip()
    if not keywords or "(키워드:" in text:
        return text
    keyword_text = ", ".join(keywords)
    if text:
        return f"{text} (키워드: {keyword_text})"
    return f"(키워드: {keyword_text})"


#------------------------------------------------------------------
# custom 분류체계 파일을 읽는다. (없으면 빈 뼈대)
# -out: data:dict = {"NAME": …, "QUESTION": …, "NODES": [ {ID, TITLE, DESCRIPTION, DEFAULT_GRADE?, KEYWORDS?}, … ]}
#------------------------------------------------------------------
def read_custom_file(path:str, name:str) -> dict:
    data = {"NAME": name, "QUESTION": DEFAULT_QUESTION, "NODES": []}
    if not os.path.isfile(path):
        return data
    with open(path, "r", encoding="utf-8") as yaml_file:
        loaded = yaml.safe_load(yaml_file) or {}
    if not isinstance(loaded, dict):
        raise DetectorError(409, f"custom 분류체계 파일 형식이 잘못됐습니다 (사람이 고쳤는지 확인): {path}")
    data["NAME"] = loaded.get("NAME") or name
    data["QUESTION"] = loaded.get("QUESTION") or DEFAULT_QUESTION
    data["NODES"] = list(loaded.get("NODES") or [])
    return data


#------------------------------------------------------------------
# custom 분류체계 파일을 원자적으로 쓴다. (같은 폴더 임시 파일 → os.replace)
#   => 노드가 하나도 없으면 파일을 지운다 (빈 NODES 는 로더가 '비었음' 오류로 거부하므로)
# -in : path:str · data:dict
#------------------------------------------------------------------
def write_custom_file(path:str, data:dict):
    if not data.get("NODES"):
        if os.path.isfile(path):
            os.remove(path)
        return

    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    yaml_text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    file_descriptor, temp_path = tempfile.mkstemp(prefix=".custom_", suffix=".yaml.tmp", dir=folder)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temp_file:
            temp_file.write(FILE_HEADER_COMMENT)
            temp_file.write(yaml_text)
        os.replace(temp_path, path)   # 같은 파일 시스템 안 이름 바꾸기 = 원자적
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


#------------------------------------------------------------------
# 파일을 쓰기 전 상태로 되돌린다. (old_bytes 가 None 이면 원래 파일이 없었음 → 지움)
#------------------------------------------------------------------
def restore_custom_file(path:str, old_bytes:Optional[bytes]):
    if old_bytes is None:
        if os.path.isfile(path):
            os.remove(path)
        return
    with open(path, "wb") as restore_file:
        restore_file.write(old_bytes)


#------------------------------------------------------------------
# 파일 잠금 (다른 프로세스 · 스레드가 동시에 custom 파일을 쓰지 않게)
#   => '<파일>.lock' 을 열어 flock(배타 잠금). with 블록이 끝나면 풂.
#------------------------------------------------------------------
@contextmanager
def custom_file_lock(path:str):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    lock_path = path + ".lock"
    with _g_file_write_lock:
        with open(lock_path, "a") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


#------------------------------------------------------------------
# 한 문서의 최상위 판정 결과에서 이 탐지기의 확률 · 순위를 뽑는다.
# -in : taxonomy_result:dict = TaxonomyClassifier.classify() 결과
# -in : detector_id:str = 'det_001'
# -out: summary:dict = {prob, rank, chosen, probs}  (rank 1 = 1위, '해당 없음' 도 순위에 셈)
#------------------------------------------------------------------
def summarize_top_level(taxonomy_result:dict, detector_id:str) -> dict:
    levels = taxonomy_result.get("levels") or []
    if not levels:
        return {"prob": 0.0, "rank": None, "chosen": None, "probs": {}}
    top_probs:dict = levels[0].get("probs") or {}

    # 확률 큰 순서로 줄 세우기 (같으면 id 순 — 결과가 흔들리지 않게)
    ranked_ids = sorted(top_probs.keys(), key=lambda choice_id: (-top_probs[choice_id], choice_id))
    rank = None
    if detector_id in ranked_ids:
        rank = ranked_ids.index(detector_id) + 1

    return {"prob": round(float(top_probs.get(detector_id, 0.0)), 4), "rank": rank,
            "chosen": levels[0].get("chosen"), "probs": top_probs}


#------------------------------------------------------------------
# 경고 판정 (plan Phase 0 결정 3)
#   LOW_POSITIVE : 양성 문서 확률 < min_prob, 또는 이 탐지기가 1위가 아님
#   NEGATIVE_HIT : 음성 문서가 이 탐지기를 1위로 고르고 확률 ≥ negative_max_prob (entry['hit'] — run_test 가 미리 계산)
#   CONFUSED     : 예시(양성) 문서에서 이 탐지기 확률 - 다른 노드 확률 < confused_margin ('해당 없음' 제외)
# -in : positives:list · negatives:list = [{prob, rank, probs, error?}]
# -in : detector_id:str · thresholds:dict = {min_prob, confused_margin} (negative_max_prob 는 hit 계산에 이미 씀)
# -out: warnings:list · confused_with:list = [{id, prob, within_margin}] (예시 문서 기준 top-3, 제목은 부르는 쪽이 붙임)
#------------------------------------------------------------------
def judge_warnings(positives:list, negatives:list, detector_id:str, thresholds:dict) -> Tuple[list, list]:
    warnings:list = []
    min_prob = float(thresholds["min_prob"])
    confused_margin = float(thresholds["confused_margin"])

    # 1) LOW_POSITIVE (판정에 성공한 양성 문서만 봄)
    for positive in positives:
        if positive.get("error"):
            continue
        is_low = positive["prob"] < min_prob
        is_not_first = positive.get("rank") != 1
        if is_low or is_not_first:
            warnings.append(WARNING_LOW_POSITIVE)
            break

    # 2) NEGATIVE_HIT
    for negative in negatives:
        if negative.get("error"):
            continue
        if negative.get("hit"):
            warnings.append(WARNING_NEGATIVE_HIT)
            break

    # 3) CONFUSED + 혼동 노드 top-3 (예시 문서 = positives[0])
    confused_with:list = []
    if positives and not positives[0].get("error"):
        sample_probs:dict = positives[0].get("probs") or {}
        detector_prob = float(sample_probs.get(detector_id, 0.0))
        other_ids:list = []
        for choice_id in sample_probs:
            if choice_id == detector_id or choice_id == NONE_ID:
                continue   # 자기 자신 · '해당 없음' 은 혼동 노드가 아님
            other_ids.append(choice_id)
        other_ids.sort(key=lambda choice_id: (-sample_probs[choice_id], choice_id))

        any_within_margin = False
        for other_id in other_ids[:CONFUSED_TOP_COUNT]:
            other_prob = float(sample_probs[other_id])
            within_margin = (detector_prob - other_prob) < confused_margin
            if within_margin:
                any_within_margin = True
            confused_with.append({"id": other_id, "prob": round(other_prob, 4), "within_margin": within_margin})
        if any_within_margin:
            warnings.append(WARNING_CONFUSED)

    return warnings, confused_with


#######################################################################################################
# 탐지기 저장소 · 처리 (등록 · 시험 · 승인 · 끄기)
#######################################################################################################
class DetectorStore:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : result_store = ResultStore (detectors · detector_history 표)
    # -in : settings:dict = settings.yaml 전체 (DETECTORS · TAXONOMY · LIMITS · SECURITY 를 읽음)
    # -in : file_path:str = custom 분류체계 파일 절대 경로
    # -in : extract_text_func = (path:str) → (text:str, error_message:str)  — app.py 의 문서 글 추출 재사용
    # -in : classifier_factory = (taxonomy) → TaxonomyClassifier             — 시험용 판정기 (시험에서 가짜 VLM 을 넣음)
    # -in : operational_taxonomy_func = () → Taxonomy|None                   — 지금 운영 중인 custom 분류체계
    # -in : reload_func = () → error:str                                     — 택소노미 다시 읽기 ('' 이면 성공)
    # -in : policy_version_func = () → str                                   — 지금 정책 묶음 지문
    #------------------------------------------------------------------
    def __init__(self, result_store, settings:dict, file_path:str,
                 extract_text_func:Callable, classifier_factory:Callable, operational_taxonomy_func:Callable,
                 reload_func:Callable, policy_version_func:Callable):
        assert result_store is not None, f'result_store is empty'
        assert file_path, f'file_path is empty'

        self.result_store = result_store                                         # DB
        self.settings = settings or {}                                           # settings.yaml 전체
        self.detector_settings = merge_detector_settings(self.settings.get("DETECTORS"))
        self.taxonomy_settings = self.settings.get("TAXONOMY") or {}
        self.file_path = file_path                                               # custom.yaml 절대 경로
        self.taxonomy_name = str(self.detector_settings.get("TAXONOMY_NAME") or "custom")
        self.max_choices = int(self.taxonomy_settings.get("MAX_CHOICES", DEFAULT_MAX_CHOICES))
        self.min_doc_chars = int((self.settings.get("LIMITS") or {}).get("MIN_DOC_CHARS", 20))
        self.extract_text_func = extract_text_func
        self.classifier_factory = classifier_factory
        self.operational_taxonomy_func = operational_taxonomy_func
        self.reload_func = reload_func
        self.policy_version_func = policy_version_func

    #------------------------------------------------------------------
    # 승인할 수 있는 탐지기 최대 수 (한 단계 보기 한도 - '해당 없음' 1개, 기본 9)
    #------------------------------------------------------------------
    @property
    def max_detectors(self) -> int:
        return self.max_choices - NONE_CHOICE_COUNT

    #------------------------------------------------------------------
    # 시험 경고 문턱 (TEST_MIN_PROB 가 비면 TAXONOMY.MIN_PROB)
    #------------------------------------------------------------------
    def thresholds(self) -> dict:
        min_prob = self.detector_settings.get("TEST_MIN_PROB")
        if min_prob is None:
            min_prob = self.taxonomy_settings.get("MIN_PROB", DEFAULT_MIN_PROB)
        return {"min_prob": float(min_prob),
                "negative_max_prob": float(self.detector_settings.get("NEGATIVE_MAX_PROB", 0.5)),
                "confused_margin": float(self.detector_settings.get("CONFUSED_MARGIN", 0.2))}

    #------------------------------------------------------------------
    # 탐지기 하나를 찾는다. (없으면 404)
    #------------------------------------------------------------------
    def get(self, detector_id:str) -> dict:
        detector = self.result_store.get_detector(detector_id)
        if detector is None:
            raise DetectorError(404, f"탐지기가 없습니다: {detector_id}")
        return detector

    #------------------------------------------------------------------
    # 문서 경로 검사 + 글 추출 (FR-007 : 기존 허용 폴더 검사 그대로)
    # -out: text:str · error:str ('' 이면 성공)
    #------------------------------------------------------------------
    def _read_document(self, path:str) -> Tuple[str, str]:
        path_ok, path_message = validate_source_path(path=path, settings=self.settings)
        if not path_ok:
            return "", f"PATH_NOT_ALLOWED: {path_message}"
        text, error_message = self.extract_text_func(path)
        if error_message:
            return "", error_message
        return text or "", ""

    #------------------------------------------------------------------
    # 설명 자동 생성 (MD-004 taxonomy_describe 재사용 : 유의어 사전 별칭) + 키워드 (FR-002)
    #   => 최상위 노드 하나뿐이라 경로 · 하위 설명은 없고 별칭만 붙는다. 별칭도 없으면 '이름 + 키워드' 로 만든다.
    # -out: description:str
    #------------------------------------------------------------------
    def auto_description(self, name:str, keywords:List[str]) -> str:
        draft_node = TaxonomyNode(dc_id="draft", parent=None, order=1, title=name, active=True)
        single_taxonomy = Taxonomy(name="draft", source="yaml", nodes={"draft": draft_node})
        synonyms:dict = {}
        try:
            synonyms, _warnings = load_synonyms(synonyms_dir=str(self.taxonomy_settings.get("SYNONYMS_DIR") or ""),
                                                industries=list(self.taxonomy_settings.get("INDUSTRY") or []))
        except Exception as e:
            print(f"[warn]DetectorStore.auto_description=>유의어 사전을 읽지 못함: {e}")
        describe_nodes(taxonomy=single_taxonomy, synonyms=synonyms,
                       max_aliases=int(self.taxonomy_settings.get("MAX_ALIASES", 6)))

        description = draft_node.description.strip()
        if not description:
            description = f"'{name}' 유형의 문서"   # 별칭이 없으면 이름으로 최소 설명
        return description_with_keywords(description=description, keywords=keywords)

    #------------------------------------------------------------------
    # 탐지기 초안 등록 (US1 시나리오 1 · 4, FR-001 · FR-002 · FR-007)
    # -in : name:str = '무기체계 시험평가 보고서'
    # -in : sample_path:str = 예시 문서 경로 (허용 폴더 안)
    # -option : description:str = 설명 (비면 자동 생성)
    # -option : keywords:list = ['시험평가', '운용시험']
    # -option : default_grade:str = 'C' | 'S' | 'O' | None
    # -option : actor:str = 이력에 남길 행위자 (default='api')
    # -out: detector:dict (status=draft, description_source 포함)
    #------------------------------------------------------------------
    def register(self, name:str, sample_path:str, description:str="", keywords:Optional[List[str]]=None,
                 default_grade:Optional[str]=None, actor:str="api") -> dict:
        # 1) 입력 정리 · 검사
        clean_name = (name or "").strip()
        if not clean_name:
            raise DetectorError(400, "탐지기 이름이 비었습니다.")
        clean_keywords:list = []
        for keyword in keywords or []:
            keyword_text = str(keyword).strip()
            if keyword_text and keyword_text not in clean_keywords:
                clean_keywords.append(keyword_text)
        grade = None
        if default_grade:
            grade = str(default_grade).strip().upper()
            if grade not in VALID_GRADES:
                raise DetectorError(400, f"default_grade 는 C · S · O 중 하나여야 합니다: {default_grade}")

        # 2) 같은 이름 (상태와 상관없이) → 409
        if self.result_store.get_detector_by_name(clean_name) is not None:
            raise DetectorError(409, f"같은 이름의 탐지기가 이미 있습니다: {clean_name}")

        # 3) 예시 문서 : 허용 폴더 검사 → 글 추출 → 글 수 확인
        sample_text, read_error = self._read_document(path=sample_path)
        if read_error:
            raise DetectorError(400, f"예시 문서를 쓸 수 없습니다: {read_error}")
        if len(sample_text.strip()) < self.min_doc_chars:
            raise DetectorError(400, f"예시 문서에서 글이 거의 나오지 않습니다 ({len(sample_text.strip())}자 < "
                                     f"LIMITS.MIN_DOC_CHARS {self.min_doc_chars}자). 글이 있는 문서를 쓰세요.")
        sample_sha256 = file_fingerprint(sample_path) or None   # URL 이면 None

        # 4) 설명 : 입력이 있으면 그것 + 키워드, 없으면 자동 생성
        if (description or "").strip():
            final_description = description_with_keywords(description=description, keywords=clean_keywords)
            description_source = "custom"
        else:
            final_description = self.auto_description(name=clean_name, keywords=clean_keywords)
            description_source = "auto"

        # 5) 저장 (id 경쟁으로 실패하면 409)
        detector = {
            "id": self.result_store.next_detector_id(),
            "name": clean_name,
            "description": final_description,
            "keywords": clean_keywords,
            "sample_path": sample_path,
            "sample_sha256": sample_sha256,
            "default_grade": grade,
            "status": STATUS_DRAFT,
            "created_at": _now_iso(),
        }
        if not self.result_store.create_detector(detector):
            raise DetectorError(409, f"탐지기를 저장하지 못했습니다 (이름 · id 중복): {clean_name}")
        self.result_store.add_detector_history(detector_id=detector["id"], action="create", actor=actor,
                                               note=f"description_source={description_source}")

        saved = self.get(detector["id"])
        saved["description_source"] = description_source
        return saved

    #------------------------------------------------------------------
    # 탐지기 → 분류체계 노드 (TaxonomyNode)
    #------------------------------------------------------------------
    def _node_for(self, detector:dict) -> TaxonomyNode:
        node = TaxonomyNode(dc_id=detector["id"], parent=None, order=0, title=detector["name"], active=True)
        node.description = detector.get("description") or ""
        node.description_source = "custom"
        node.default_grade = detector.get("default_grade")
        node.keywords = list(detector.get("keywords") or [])
        return node

    #------------------------------------------------------------------
    # 시험용 임시 분류체계 = 운영 custom 분류체계 + 이 탐지기 노드 (운영 객체는 바꾸지 않음, plan 결정 2)
    # -out: test_taxonomy:Taxonomy
    #------------------------------------------------------------------
    def build_test_taxonomy(self, detector:dict) -> Taxonomy:
        operational_taxonomy = self.operational_taxonomy_func()
        test_taxonomy = with_extra_nodes(taxonomy=operational_taxonomy, nodes=[self._node_for(detector)],
                                         name=self.taxonomy_name)
        if not test_taxonomy.question:
            test_taxonomy.question = DEFAULT_QUESTION
        return test_taxonomy

    #------------------------------------------------------------------
    # 문서 한 건을 임시 분류체계로 판정한다.
    # -out: entry:dict = {path, prob, rank, chosen, probs, elapsed_sec, error?}
    #------------------------------------------------------------------
    def _judge_document(self, classifier, path:str, detector_id:str) -> dict:
        start_time = time.time()
        entry:dict = {"path": path, "prob": 0.0, "rank": None, "chosen": None, "probs": {}}

        text, read_error = self._read_document(path=path)
        if read_error:
            entry["error"] = read_error
            entry["elapsed_sec"] = round(time.time() - start_time, 2)
            return entry

        file_name = os.path.basename(path.split("?")[0])
        taxonomy_result = classifier.classify(text=text, file_name=file_name)
        if taxonomy_result.get("status") != "success":
            entry["error"] = taxonomy_result.get("error") or "택소노미 판정 실패"
            entry["elapsed_sec"] = round(time.time() - start_time, 2)
            return entry

        summary = summarize_top_level(taxonomy_result=taxonomy_result, detector_id=detector_id)
        entry.update(summary)
        entry["elapsed_sec"] = round(time.time() - start_time, 2)
        return entry

    #------------------------------------------------------------------
    # 사전 시험 (US1 시나리오 2 · 3, FR-003)
    #   => 운영 분류체계는 그대로, 결과는 detectors.last_test 에 저장하고 이력 'test' 를 남긴다.
    # -in : detector_id:str = 'det_001'
    # -option : negative_paths:list = 걸리면 안 되는 문서
    # -option : extra_positive_paths:list = 예시 말고 더 시험할 양성 문서
    # -out: report:dict = DetectorTestResponse 모양
    #------------------------------------------------------------------
    def run_test(self, detector_id:str, negative_paths:Optional[List[str]]=None,
                 extra_positive_paths:Optional[List[str]]=None, actor:str="api") -> dict:
        start_time = time.time()
        detector = self.get(detector_id)
        thresholds = self.thresholds()

        # 1) 임시 분류체계 · 보기 수 검사 (넘으면 판정 자체가 불가 → OVER_LIMIT 만 돌려줌)
        test_taxonomy = self.build_test_taxonomy(detector=detector)
        choice_ids = test_taxonomy.choices_under(None)
        report:dict = {"detector_id": detector_id, "positive": None, "positives": [], "negatives": [],
                       "confused_with": [], "warnings": [], "messages": [], "choices": list(choice_ids),
                       "policy_version": self.policy_version_func() or None, "vlm_calls": 0,
                       "thresholds": thresholds, "tested_at": _now_iso()}
        root_choice_count = len(choice_ids) + NONE_CHOICE_COUNT
        if root_choice_count > self.max_choices:
            report["warnings"] = [WARNING_OVER_LIMIT]
            report["messages"] = [WARNING_MESSAGES[WARNING_OVER_LIMIT]]
            return self._finish_test(detector_id=detector_id, report=report, start_time=start_time, actor=actor)

        classifier = self.classifier_factory(test_taxonomy)

        # 2) 양성 문서 (예시 + 추가) — 예시 문서를 판정하지 못하면 시험 자체가 의미 없으므로 오류
        positive_paths = [detector["sample_path"]] + list(extra_positive_paths or [])
        for positive_path in positive_paths:
            entry = self._judge_document(classifier=classifier, path=positive_path, detector_id=detector_id)
            report["positives"].append(entry)
        sample_entry = report["positives"][0]
        if sample_entry.get("error"):
            raise DetectorError(502, f"예시 문서를 판정하지 못했습니다: {sample_entry['error']}")
        report["positive"] = sample_entry

        # 3) 음성 문서 : 이 탐지기가 1위 + 확률 ≥ NEGATIVE_MAX_PROB 이면 hit
        for negative_path in negative_paths or []:
            entry = self._judge_document(classifier=classifier, path=negative_path, detector_id=detector_id)
            is_first = entry.get("rank") == 1
            is_high = entry.get("prob", 0.0) >= thresholds["negative_max_prob"]
            entry["hit"] = bool(not entry.get("error") and is_first and is_high)
            report["negatives"].append(entry)

        # 4) 경고 · 혼동 노드 (제목 붙이기)
        warnings, confused_with = judge_warnings(positives=report["positives"], negatives=report["negatives"],
                                                 detector_id=detector_id, thresholds=thresholds)
        for confused in confused_with:
            confused_node = test_taxonomy.nodes.get(confused["id"])
            confused["title"] = confused_node.title if confused_node is not None else confused["id"]
        report["warnings"] = warnings
        report["confused_with"] = confused_with
        for warning in warnings:
            report["messages"].append(WARNING_MESSAGES[warning])
        report["vlm_calls"] = classifier.call_count
        return self._finish_test(detector_id=detector_id, report=report, start_time=start_time, actor=actor)

    #------------------------------------------------------------------
    # 시험 마무리 : 응답에서 큰 확률 표(probs)를 빼고 저장 · 이력
    #------------------------------------------------------------------
    def _finish_test(self, detector_id:str, report:dict, start_time:float, actor:str) -> dict:
        report["elapsed_sec"] = round(time.time() - start_time, 2)
        for entry in report["positives"] + report["negatives"]:
            entry.pop("probs", None)   # 보기별 확률 전체는 응답이 길어져서 뺌 (순위 · 이 탐지기 확률만)
        self.result_store.update_detector(detector_id, {"last_test": report})
        self.result_store.add_detector_history(detector_id=detector_id, action="test", actor=actor,
                                               policy_version=report.get("policy_version"),
                                               note=",".join(report["warnings"]) or "no_warning")
        print(f"*탐지기 시험 {detector_id} : 경고 {report['warnings'] or '없음'}, VLM {report['vlm_calls']}회, {report['elapsed_sec']}초")
        return report

    #------------------------------------------------------------------
    # 파일 지문이 마지막 API 쓰기와 같은지 (다르면 사람이 손으로 고친 것 → 409, Edge Case)
    # -out: before_sha:str = 지금 파일 지문 ('' 이면 파일 없음)
    #------------------------------------------------------------------
    def _check_not_hand_edited(self) -> str:
        before_sha = file_fingerprint(self.file_path)
        last_api_sha = self.result_store.last_detector_file_sha()
        if last_api_sha is not None and before_sha != last_api_sha:
            raise DetectorError(409, "custom 분류체계 파일이 마지막 API 쓰기 뒤 바뀌었습니다 (손으로 고침?). "
                                     "덮어쓰지 않습니다 — 파일을 되돌리거나 내용을 확인하세요.")
        return before_sha

    #------------------------------------------------------------------
    # 파일을 바꾸고 다시 읽는다. 실패하면 파일을 되돌리고 다시 읽어 이전 상태를 유지한다. (FR-004)
    # -in : new_data:dict = 쓸 내용
    # -out: after_sha:str · error:str ('' 이면 성공)
    #------------------------------------------------------------------
    def _write_and_reload(self, new_data:dict) -> Tuple[str, str]:
        old_bytes:Optional[bytes] = None
        if os.path.isfile(self.file_path):
            with open(self.file_path, "rb") as old_file:
                old_bytes = old_file.read()

        try:
            write_custom_file(path=self.file_path, data=new_data)
        except Exception as e:
            return "", f"파일 쓰기 실패: {e}"

        reload_error = self.reload_func()
        if reload_error:
            # 되돌리기 → 다시 읽기 (이전 분류체계 그대로)
            restore_custom_file(path=self.file_path, old_bytes=old_bytes)
            self.reload_func()
            return "", reload_error
        return file_fingerprint(self.file_path), ""

    #------------------------------------------------------------------
    # 승인 (US2 시나리오 1 ~ 3, FR-004 · FR-006)
    # -in : detector_id:str
    # -option : force:bool = True 면 시험 경고가 있어도 승인 (한도 초과는 force 로도 안 됨)
    # -out: response:dict = DetectorActionResponse 모양
    #------------------------------------------------------------------
    def approve(self, detector_id:str, force:bool=False, actor:str="api") -> dict:
        detector = self.get(detector_id)

        # 1) 상태 · 시험 경고 확인
        if detector["status"] == STATUS_ACTIVE:
            raise DetectorError(409, f"이미 승인된 탐지기입니다: {detector_id}")
        last_test = detector.get("last_test")
        if last_test is None and not force:
            raise DetectorError(409, "아직 사전 시험을 하지 않았습니다. POST /detectors/{id}/test 로 먼저 시험하세요 (또는 force=true).")
        remaining_warnings:list = []
        if last_test is not None:
            remaining_warnings = list(last_test.get("warnings") or [])
        if remaining_warnings and not force:
            raise DetectorError(409, f"시험 경고가 있어 승인하지 않았습니다: {remaining_warnings} — 설명을 보강해 다시 시험하거나 force=true")

        with custom_file_lock(self.file_path):
            # 2) 손으로 고친 파일이면 막음
            before_sha = self._check_not_hand_edited()
            data = read_custom_file(path=self.file_path, name=self.taxonomy_name)

            # 3) 같은 ID 노드 · 한 단계 보기 한도 (파일의 노드 = 실제 보기)
            for raw_node in data["NODES"]:
                if str(raw_node.get("ID") or "") == detector_id:
                    raise DetectorError(409, f"custom 분류체계 파일에 같은 ID 노드가 이미 있습니다: {detector_id}")
            if len(data["NODES"]) + 1 > self.max_detectors:
                raise DetectorError(409, f"한 단계 보기 한도(MAX_CHOICES) 초과 : 탐지기는 최대 {self.max_detectors}개 "
                                         f"(지금 {len(data['NODES'])}개, '해당 없음' 포함 보기 {self.max_choices}개). 다른 탐지기를 끄세요.")

            # 4) 노드 추가 → 쓰기 → 다시 읽기
            new_node:dict = {"ID": detector_id, "TITLE": detector["name"], "DESCRIPTION": detector.get("description") or ""}
            if detector.get("default_grade"):
                new_node["DEFAULT_GRADE"] = detector["default_grade"]
            if detector.get("keywords"):
                new_node["KEYWORDS"] = list(detector["keywords"])
            data["NODES"].append(new_node)

            previous_version = self.policy_version_func() or None
            after_sha, error = self._write_and_reload(new_data=data)
            if error:
                self.result_store.add_detector_history(detector_id=detector_id, action="approve_failed", actor=actor,
                                                       policy_version=previous_version, note=error[:500])
                raise DetectorError(409, f"승인 반영 실패 (이전 분류체계 유지): {error}")

            # 5) 상태 · 이력
            new_version = self.policy_version_func() or None
            self.result_store.update_detector(detector_id, {"status": STATUS_ACTIVE, "approved_at": _now_iso()})
            note = "force" if (force and (remaining_warnings or last_test is None)) else ""
            self.result_store.add_detector_history(detector_id=detector_id, action="approve", actor=actor,
                                                   file_sha_before=before_sha, file_sha_after=after_sha,
                                                   policy_version=new_version, note=note)

        print(f"*탐지기 승인 {detector_id}({detector['name']}) : 정책 지문 {previous_version} → {new_version}")
        return {"id": detector_id, "status": STATUS_ACTIVE, "policy_version": new_version,
                "previous_policy_version": previous_version, "taxonomy": self.taxonomy_name,
                "active_count": len(self.result_store.list_detectors(status=STATUS_ACTIVE)),
                "file_sha256": after_sha, "warnings": remaining_warnings}

    #------------------------------------------------------------------
    # 끄기 (US2 시나리오 4) : active 면 파일에서 빼고 다시 읽음, draft 면 상태만 바꿈 (이력은 늘 남음)
    # -out: response:dict = DetectorActionResponse 모양
    #------------------------------------------------------------------
    def disable(self, detector_id:str, actor:str="api") -> dict:
        detector = self.get(detector_id)
        if detector["status"] == STATUS_DISABLED:
            raise DetectorError(409, f"이미 꺼진 탐지기입니다: {detector_id}")

        previous_version = self.policy_version_func() or None

        #==============================================================
        # 1) 초안 : 파일과 상관없음 → 상태만
        #==============================================================
        if detector["status"] == STATUS_DRAFT:
            self.result_store.update_detector(detector_id, {"status": STATUS_DISABLED})
            self.result_store.add_detector_history(detector_id=detector_id, action="disable", actor=actor,
                                                   policy_version=previous_version, note="draft")
            return {"id": detector_id, "status": STATUS_DISABLED, "policy_version": previous_version,
                    "previous_policy_version": previous_version, "taxonomy": self.taxonomy_name,
                    "active_count": len(self.result_store.list_detectors(status=STATUS_ACTIVE)),
                    "file_sha256": file_fingerprint(self.file_path), "warnings": []}

        #==============================================================
        # 2) 승인된 탐지기 : 파일에서 노드 빼기 → 쓰기 → 다시 읽기
        #==============================================================
        with custom_file_lock(self.file_path):
            before_sha = self._check_not_hand_edited()
            data = read_custom_file(path=self.file_path, name=self.taxonomy_name)
            kept_nodes:list = []
            for raw_node in data["NODES"]:
                if str(raw_node.get("ID") or "") != detector_id:
                    kept_nodes.append(raw_node)
            data["NODES"] = kept_nodes   # 비면 write_custom_file 이 파일을 지움

            after_sha, error = self._write_and_reload(new_data=data)
            if error:
                self.result_store.add_detector_history(detector_id=detector_id, action="disable_failed", actor=actor,
                                                       policy_version=previous_version, note=error[:500])
                raise DetectorError(409, f"끄기 반영 실패 (이전 분류체계 유지): {error}")

            new_version = self.policy_version_func() or None
            self.result_store.update_detector(detector_id, {"status": STATUS_DISABLED})
            self.result_store.add_detector_history(detector_id=detector_id, action="disable", actor=actor,
                                                   file_sha_before=before_sha, file_sha_after=after_sha,
                                                   policy_version=new_version)

        print(f"*탐지기 끔 {detector_id}({detector['name']}) : 정책 지문 {previous_version} → {new_version}")
        return {"id": detector_id, "status": STATUS_DISABLED, "policy_version": new_version,
                "previous_policy_version": previous_version, "taxonomy": self.taxonomy_name,
                "active_count": len(self.result_store.list_detectors(status=STATUS_ACTIVE)),
                "file_sha256": after_sha, "warnings": []}


#------------------------------------------------------------------
# 판정 결과의 탐지 정보 (US3, FR-008) — app.py 의 저장 직전 합치기에서 씀
#   => custom 분류체계 판정이 성공하고 어떤 탐지기 노드를 골랐으면 그 탐지기 정보
# -in : taxonomy_result:dict|None · taxonomy:Taxonomy|None = 운영 custom 분류체계
# -in : taxonomy_name:str = 'custom'
# -out: detected:dict|None = {id, name, default_grade, prob}
#------------------------------------------------------------------
def detected_detector(taxonomy_result:Optional[dict], taxonomy, taxonomy_name:str) -> Optional[dict]:
    if not taxonomy_result or taxonomy is None:
        return None
    is_custom = taxonomy_result.get("taxonomy") == taxonomy_name
    is_success = taxonomy_result.get("status") == "success" and not taxonomy_result.get("unassigned")
    detector_id = taxonomy_result.get("dc_id")
    if not (is_custom and is_success and detector_id):
        return None
    node = taxonomy.nodes.get(detector_id)
    if node is None:
        return None
    return {"id": detector_id, "name": node.title, "default_grade": node.default_grade,
            "prob": taxonomy_result.get("prob")}
