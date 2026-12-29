#----------------------------------------------------------------------
# cso_policy.yaml 로드 모듈
# - 설치 : pip install PyYAML
# - 실행 : from src.policy.policy_loader import load_policy
# - 출처 : /project/Decide/finetune/cso/cso_policy.yaml
#         cli_decide/doc/design.md 2절 (분류 기준)
#----------------------------------------------------------------------
# cso_policy.yaml 구조:
#   QUESTION: "공공기관 정보공개 규정에 따르면..."
#   LABELS:
#     critical:
#       CODE: "C"
#       OPTION_TEXT: "Critical: ..."
#       ITEMS: {"1": "...", "2": "...", ...}
#     secure:
#       CODE: "S"
#       OPTION_TEXT: "Secure: ..."
#       ITEMS: {"5": "...", "6": "...", ...}
#     open:
#       CODE: "O"
#       OPTION_TEXT: "Open: ..."
#       ITEMS: {"O": "..."}
#   RULES: ["경계 판단 규칙 1", "경계 판단 규칙 2", ...]
# [bong][2026-12-24] MD-028 정책 프로파일 (config/policies/*.yaml, settings POLICY.PROFILE)
#   위 칸에 PROFILE · NAME · NOTICE · DISPLAY · FEATURES · REASONS · KEYWORDS 를 더한 파일. PROFILE 이 없으면 지금의 공공 기준이다.
#----------------------------------------------------------------------

import os
from typing import Dict, List, Optional, Tuple

import yaml  # pip install PyYAML

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 기본 정책 파일 경로 (settings.yaml의 POLICY.PATH에서 덮어씀)
DEFAULT_POLICY_PATH = "config/cso_policy.yaml"

# 등급 코드 → 등급 이름 매핑
CODE_TO_NAME = {"C": "critical", "S": "secure", "O": "open"}

# 등급 이름 → 등급 코드 매핑
NAME_TO_CODE = {"critical": "C", "secure": "S", "open": "O"}

# 등급 우선순위 (높을수록 높은 등급)
# C > S > O — 여러 등급 사유가 섞이면 가장 높은 등급을 따름
GRADE_PRIORITY = {"C": 3, "S": 2, "O": 1}

# [bong][2026-12-24] MD-028 : 정책 프로파일(PoC)이 받을 수 있는 입력. 이미지 · CAD · 음성 · 동영상 규칙은 공공용뿐이라 넣지 않음
PROFILE_FEATURES = ["document", "text"]

# [bong][2026-12-09] 등급 이름 → 제9조 호수 '범위' 매핑
#   => 지금 분류기는 C/S/O 등급만 판정하고, 1~8호 중 정확히 몇 호인지는 판정하지 않는다.
#   => 예전에는 critical 은 무조건 '3호', secure 는 무조건 '6호' 로 적어서 근거를 지어냈다
#      (국방 기밀 문서도 '3호 생명·신체·재산', 입찰 문서도 '6호 개인정보' 로 나감).
#   => 그래서 확인된 정보인 '범위'만 돌려준다.
GRADE_ITEM_RANGE = {
    "critical": "1~4",   # 제9조 1~4호 (법령상 비밀, 국가안보·국방·외교, 생명·신체·재산, 재판·수사)
    "secure": "5~8",     # 제9조 5~8호 (감사·입찰·인사·의사결정, 개인정보, 영업비밀, 부동산 투기)
    "open": "O",         # 비공개 사유 해당 없음
}


#------------------------------------------------------------------
# 등급 이름으로 제9조 호수 범위와 근거 한 줄을 만든다.
# => 세부 호수(몇 호)는 판정하지 않으므로 범위만 적고, 그 사실을 문장에 밝힌다.
# -in : grade = 'critical' | 'secure' | 'open'
# -out: item_range:str = '1~4' | '5~8' | 'O' (모르는 등급이면 '')
# -out: reason:str = 'critical 등급 — 제9조 1~4호 범위 (세부 호수는 판정하지 않음)'
#------------------------------------------------------------------
# [bong][2026-12-09] 등급별 한 줄 설명 (응답 근거 detail 에 쓰임) (L3)
#   => 예전에는 같은 문구가 llm_classifier.py · app.py(이미지) · app.py(동영상) 세 곳에 복사돼 있었다.
#------------------------------------------------------------------
GRADE_DESCRIPTIONS = {
    "critical": "법령상 비밀, 국가안보·국방·외교, 국민의 생명·신체·재산 보호, 진행 중인 재판·수사에 관한 정보",
    "secure": "감사·입찰계약·기술개발·인사관리·의사결정 과정, 개인정보, 법인 영업비밀, 부동산 투기 우려 정보",
    "open": "위 비공개 사유에 해당하지 않아 공개해도 되는 정보",
}


#------------------------------------------------------------------
# 등급 설명 + 확률 분포(1% 이상) 문장을 만든다.
# [bong][2026-12-09] 새로 추가 (L3) => 문서 · 이미지 · 동영상 근거가 같은 형식을 쓰도록
# -in : grade:str = 'secure'
# -in : probs:dict = {'critical':0.04, 'secure':0.87, 'open':0.09}
# -out: detail:str = '감사·입찰계약·... (확률: critical: 4.0%, secure: 87.0%, open: 9.0%)'
#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : description 인자 — 정책 프로파일의 등급 설명 (None 이면 공공 기준 문장, 지금과 같음)
def build_grade_detail(grade:str, probs:dict, description:Optional[str]=None) -> str:
    detail = GRADE_DESCRIPTIONS.get(grade, "")
    if description is not None:
        detail = description

    prob_parts:list = []
    for grade_name, prob in (probs or {}).items():
        if prob > 0.01:   # 1% 이상인 등급만 표시
            prob_parts.append(f"{grade_name}: {prob*100:.1f}%")

    if prob_parts:
        detail += f" (확률: {', '.join(prob_parts)})"
    return detail


#------------------------------------------------------------------
def build_policy_reason(grade:str):
    assert grade, f'grade is empty'

    item_range:str = GRADE_ITEM_RANGE.get(grade, "")   # 등급별 호수 범위
    reason:str = ""

    #-------------------------------------------------------------------
    if grade == "open":
        # 공개 : 비공개 사유가 없다는 뜻
        reason = "open 등급 — 제9조 비공개 사유(1~8호)에 해당하지 않음"
    #-------------------------------------------------------------------
    elif item_range:
        # critical / secure : 범위만 적고, 세부 호수는 판정하지 않았음을 밝힘
        reason = f"{grade} 등급 — 제9조 {item_range}호 범위 (세부 호수는 판정하지 않음)"
    #-------------------------------------------------------------------
    else:
        # 알 수 없는 등급
        reason = f"{grade} 등급"

    return item_range, reason


#######################################################################################################
class CsoPolicy:
    """C/S/O 분류 기준 객체.

    속성:
      question  : 분류 질문 ("공공기관 정보공개 규정에 따르면...")
      labels    : 라벨별 정보 dict
                  {"critical": {"code": "C", "option_text": "...", "items": {...}},
                   "secure":   {...},
                   "open":     {...}}
      rules     : 경계 판단 규칙 목록
      label_order : 라벨 이름 순서 (프롬프트의 A/B/C 매핑 순서)
    """

    def __init__(self, policy_dict:dict):
        # 질문 추출
        self.question:str = policy_dict.get("QUESTION", "")

        # 라벨 정보 추출
        self.labels:Dict[str, dict] = {}
        raw_labels:dict = policy_dict.get("LABELS", {})
        for name, info in raw_labels.items():
            self.labels[name] = {
                "code": info.get("CODE", ""),
                "option_text": info.get("OPTION_TEXT", ""),
                "items": info.get("ITEMS", {}),
            }

        # 경계 판단 규칙
        self.rules:List[str] = policy_dict.get("RULES", [])

        # [bong][2026-12-08] 개인정보 감지 키워드 (VLM 이미지 분석 후처리용)
        self.pii_keywords:List[str] = policy_dict.get("PII_KEYWORDS", [])

        # [bong][2026-12-08] 이미지 판단 규칙 (VLM 직접 분류용)
        self.image_rules:List[str] = policy_dict.get("IMAGE_RULES", [])

        # [bong][2026-12-15] CAD 판단 규칙 (CAD VLM 통합 판정용) => 없으면 빈 목록 (CAD 블록이 IMAGE_RULES 로 대신)
        self.cad_rules:List[str] = policy_dict.get("CAD_RULES", [])

        #==============================================================
        # [bong][2026-12-16] MD-010 CAD 표시(마킹) 사전 · 부정어 · 부정어 창 (specs/MD-010, src/cad/cad_markings.py)
        #   => 키가 없으면 None — 서버가 워커에 사전을 넘기지 않아 워커 기본 사전을 씀 (FR-003)
        #   => 빈 목록([])이면 '표시 신호를 쓰지 않음' (None 과 다름)
        #==============================================================
        self.cad_marking_keywords:Optional[List[dict]] = None
        if "CAD_MARKING_KEYWORDS" in policy_dict:
            self.cad_marking_keywords = normalize_marking_keywords(policy_dict.get("CAD_MARKING_KEYWORDS") or [])
        self.cad_marking_negations:Optional[list] = None
        if "CAD_MARKING_NEGATIONS" in policy_dict:
            self.cad_marking_negations = list(policy_dict.get("CAD_MARKING_NEGATIONS") or [])
        self.cad_marking_negation_window:Optional[dict] = None
        if isinstance(policy_dict.get("CAD_MARKING_NEGATION_WINDOW"), dict):
            self.cad_marking_negation_window = dict(policy_dict["CAD_MARKING_NEGATION_WINDOW"])

        # [bong][2026-12-29] MD-044 비밀값 유형별 등급 · 예외 (검사는 src/classifier/secret_detector.py, 키가 없으면 내장 기본값)
        self.secret_rules = policy_dict.get("SECRET_RULES")
        # [bong][2026-12-29] MD-041 문서 표시 사전 (읽기 · 검사는 src/extractor/doc_markings.py)
        #   => 키가 없으면 None = 내장 기본 사전, 빈 목록([])이면 문서 표시를 찾지 않음
        self.doc_marking_keywords:Optional[list] = None
        if "DOC_MARKING_KEYWORDS" in policy_dict:
            self.doc_marking_keywords = list(policy_dict.get("DOC_MARKING_KEYWORDS") or [])
        self.doc_marking_negations:Optional[list] = None
        if "DOC_MARKING_NEGATIONS" in policy_dict:
            self.doc_marking_negations = list(policy_dict.get("DOC_MARKING_NEGATIONS") or [])
        self.doc_marking_negation_window:Optional[dict] = policy_dict.get("DOC_MARKING_NEGATION_WINDOW")

        #==============================================================
        # [bong][2026-12-24] MD-028 정책 프로파일 칸 (없으면 모두 빈 값 = 공공 기준)
        #==============================================================
        self.profile:str = str(policy_dict.get("PROFILE") or "")          # 'trade_secret'
        self.profile_name:str = str(policy_dict.get("NAME") or "")        # 화면에 보일 정책 이름
        self.notice:str = str(policy_dict.get("NOTICE") or "")            # '법률 자문이 아님' 안내
        self.display_labels:Dict[str, str] = dict(policy_dict.get("DISPLAY") or {})   # {'C': '극비', …}
        self.features:List[str] = list(policy_dict.get("FEATURES") or [])  # 받는 입력 ['document', 'text']
        self.reasons:Dict[str, str] = dict(policy_dict.get("REASONS") or {})
        self.keywords:List[str] = list(policy_dict.get("KEYWORDS") or [])  # 근거 낱말 (빈 목록이면 공공용 KEYWORD_LIST)

        # 라벨 순서: critical, secure, open (A, B, C에 매핑될 순서)
        self.label_order:List[str] = ["critical", "secure", "open"]

    #------------------------------------------------------------------
    # [bong][2026-12-16] MD-010 : CAD 워커에 넘길 표시 사전 설정
    # -out: config:dict|None = {'keywords', 'negations', 'window'} (빠진 값은 넣지 않음 → 워커 기본값)
    #        => 정책에 셋 다 없으면 None (워커가 기본 사전)
    #------------------------------------------------------------------
    def cad_marking_config(self) -> Optional[dict]:
        config:dict = {}
        if self.cad_marking_keywords is not None:
            config["keywords"] = self.cad_marking_keywords
        if self.cad_marking_negations is not None:
            config["negations"] = self.cad_marking_negations
        if self.cad_marking_negation_window is not None:
            config["window"] = self.cad_marking_negation_window
        if not config:
            return None
        return config

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-028 : 프로파일의 근거 한 줄. 호수는 늘 빈 글 (정보공개법 조항이 섞이지 않게)
    # -out: (policy_item, reason) = ('', '대외비 등급 — …')
    #------------------------------------------------------------------
    def reason_of(self, grade:str) -> Tuple[str, str]:
        assert self.profile, f'profile is empty'
        return "", self.reasons[grade]

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-028 : 등급 설명 + 확률 문장. 프로파일이면 보기 설명(OPTION_TEXT)과 회사용 등급 이름을 씀
    # -out: detail:str = '대외비: 회사 안에서만 … (확률: 극비: 4.0%, 대외비: 95.0%)'
    #------------------------------------------------------------------
    def detail_of(self, grade:str, probs:dict) -> str:
        assert self.profile, f'profile is empty'
        named_probs:dict = {}
        for grade_name, prob in (probs or {}).items():
            named_probs[self.display_labels[NAME_TO_CODE[grade_name]]] = prob
        return build_grade_detail(grade=grade, probs=named_probs, description=self.get_option_text(grade))

    #------------------------------------------------------------------
    # [bong][2026-12-24] MD-028 : 응답 display 칸
    # => label 은 '판정 등급' 의 이름. 사람이 나중에 등급을 바꾸면 final_grade 를 labels 로 바꿔 읽는다 (저장된 값이 낡지 않게)
    # -out: display:dict = {'profile', 'name', 'label', 'labels', 'notice'}
    #------------------------------------------------------------------
    def display_of(self, code:str) -> dict:
        assert self.profile, f'profile is empty'
        return {"profile": self.profile, "name": self.profile_name, "label": self.display_labels[code],
                "labels": dict(self.display_labels), "notice": self.notice}

    def get_option_text(self, label_name:str) -> str:
        """라벨 이름으로 OPTION_TEXT를 반환한다."""
        return self.labels.get(label_name, {}).get("option_text", "")

    def get_code(self, label_name:str) -> str:
        """라벨 이름으로 코드(C/S/O)를 반환한다."""
        return self.labels.get(label_name, {}).get("code", "")

    def get_label_from_code(self, code:str) -> str:
        """코드로 라벨 이름을 반환한다."""
        return CODE_TO_NAME.get(code, "unknown")

    def get_items_text(self, label_name:str, item_key:str) -> str:
        """라벨과 조문 호수로 항목 설명 텍스트를 반환한다."""
        items = self.labels.get(label_name, {}).get("items", {})
        return items.get(item_key, "")


#------------------------------------------------------------------
# [bong][2026-12-16] MD-010 : CAD_MARKING_KEYWORDS 를 같은 모양({word, grade, review})으로 맞춘다. (T002)
# => 옛 형식(문자열 목록 ['대외비', 'ITAR'])도 읽고, 그때 grade 는 C, review 는 true
# => 워커(src/cad/cad_markings.normalize_keywords)도 같은 규칙으로 한 번 더 맞춘다
#    (서버에서 src.cad 를 부르면 src.cad.__init__ → cad_classifier → 이 모듈로 돌아와 순환 import 가 되어 따로 둠)
# -in : raw_keywords = [{'word':'대외비','grade':'C'}, 'ITAR', {'word':'CONFIDENTIAL','grade':'S','review':False}]
# -out: keywords:list = [{'word':'대외비','grade':'C','review':True}, {'word':'ITAR','grade':'C','review':True}, ...]
#------------------------------------------------------------------
def normalize_marking_keywords(raw_keywords:list) -> List[dict]:
    keywords:List[dict] = []
    for raw_item in raw_keywords:
        # 1) 문자열이면 옛 형식
        if isinstance(raw_item, str):
            raw_item = {"word": raw_item}
        if not isinstance(raw_item, dict):
            print(f"[error]normalize_marking_keywords=>모르는 항목이라 건너뜀: {raw_item}")
            continue

        # 2) 낱말
        word = " ".join(str(raw_item.get("word", "")).split())
        if not word:
            continue

        # 3) 등급 : C | S (그 밖이면 C — 표시 사전은 올리는 쪽이라 모르면 높게)
        grade = str(raw_item.get("grade", "C")).strip().upper()
        if grade not in ("C", "S"):
            print(f"[error]normalize_marking_keywords=>등급은 C 또는 S 여야 함, C 로 봄: {word}={grade}")
            grade = "C"

        # 4) 검토 연동 (기본 true, YAML 의 false 는 bool 로 읽힘)
        review = raw_item.get("review", True)
        if isinstance(review, str):
            review = review.strip().lower() not in ("false", "no", "0", "off")
        keywords.append({"word": word, "grade": grade, "review": bool(review)})
    return keywords


#------------------------------------------------------------------
# cso_policy.yaml 파일을 읽어 CsoPolicy 객체를 반환한다.
# -in : path = 'config/cso_policy.yaml' (yaml 파일 경로)
# -out: Tuple[CsoPolicy, int] = (정책 객체, 에러코드)
#        에러코드: 0=성공, 4001=파일 없음, 4002=파싱 실패, 4003=형식 오류
#----------------------------------------------------------------------
def load_policy(path:str = DEFAULT_POLICY_PATH) -> Tuple[CsoPolicy, int]:
    """cso_policy.yaml을 읽어 CsoPolicy 객체를 반환한다."""
    assert path, "path is empty"

    # 파일 존재 확인
    if not os.path.exists(path):
        print(f"[error]load_policy=>파일 없음: {path}")
        return None, 4001

    # YAML 파싱
    try:
        with open(path, "r", encoding="utf-8") as f:
            policy_dict = yaml.safe_load(f)
    except yaml.YAMLError as e:
        print(f"[error]load_policy=>YAML 파싱 실패: {e}")
        return None, 4002
    except Exception as e:
        print(f"[error]load_policy=>{e}")
        return None, 4002

    # 필수 키 확인
    if not isinstance(policy_dict, dict):
        print(f"[error]load_policy=>형식 오류: dict가 아닙니다")
        return None, 4003

    # QUESTION, LABELS, RULES 키가 있는지 확인
    required_keys = {"QUESTION", "LABELS", "RULES"}
    missing_keys = required_keys - set(policy_dict.keys())
    if missing_keys:
        print(f"[error]load_policy=>필수 키 누락: {missing_keys}")
        return None, 4003

    # LABELS 내부 구조 확인
    labels = policy_dict.get("LABELS", {})
    for label_name in ["critical", "secure", "open"]:
        if label_name not in labels:
            print(f"[error]load_policy=>LABELS에 '{label_name}' 없음")
            return None, 4003

    # [bong][2026-12-24] MD-028 : 프로파일 파일이면 빠진 칸이 없는지 (공공 기준 파일은 검사하지 않음)
    if "PROFILE" in policy_dict:
        profile_error = check_profile(policy_dict)
        if profile_error:
            print(f"[error]load_policy=>정책 프로파일 오류: {profile_error} ({path})")
            return None, 4004

    # CsoPolicy 객체 생성
    policy = CsoPolicy(policy_dict)
    return policy, 0


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 정책 프로파일 파일에 빠진 칸 · 틀린 값이 있는지 (FR-007)
# => 빠진 채 켜지면 공공용 문장으로 조용히 채워질 수 있어 모두 필수로 본다
# -out: error:str = '' 이면 정상
#------------------------------------------------------------------
def check_profile(policy_dict:dict) -> str:
    for key in ["PROFILE", "NAME", "NOTICE", "QUESTION"]:
        if not str(policy_dict.get(key) or "").strip():
            return f"{key} 가 비어 있음"
    for key in ["FEATURES", "KEYWORDS"]:
        if not isinstance(policy_dict.get(key), list) or not policy_dict[key]:
            return f"{key} 는 비어 있지 않은 목록이어야 함"
    unknown_features = [str(name) for name in policy_dict["FEATURES"] if name not in PROFILE_FEATURES]
    if unknown_features:
        return f"FEATURES 에 쓸 수 없는 입력: {', '.join(unknown_features)} (가능: {', '.join(PROFILE_FEATURES)})"

    for grade, code in NAME_TO_CODE.items():
        label = policy_dict["LABELS"][grade] or {}
        if str(label.get("CODE") or "") != code:
            return f"LABELS.{grade}.CODE 는 {code} 여야 함"
        if not str(label.get("OPTION_TEXT") or "").strip():
            return f"LABELS.{grade}.OPTION_TEXT 가 비어 있음"
        if not str((policy_dict.get("DISPLAY") or {}).get(code) or "").strip():
            return f"DISPLAY.{code} 가 비어 있음"
        if not str((policy_dict.get("REASONS") or {}).get(grade) or "").strip():
            return f"REASONS.{grade} 가 비어 있음"
    return ""


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 정책 프로파일이면 그 정책, 공공 기준이면 None
# => 부르는 쪽은 None 이면 예전 함수(build_policy_reason · build_grade_detail · KEYWORD_LIST)를 그대로 쓴다
# -in : policy = 판정기의 policy (시험용 가짜 판정기는 None · 다른 객체일 수 있음)
#------------------------------------------------------------------
def active_profile(policy) -> Optional[CsoPolicy]:
    if isinstance(policy, CsoPolicy) and policy.profile:
        return policy
    return None


#------------------------------------------------------------------
# [bong][2026-12-24] MD-028 : 설정에서 쓸 정책 파일을 고른다. (FR-001)
# -in : policy_settings:dict = {'PATH': 'config/cso_policy.yaml', 'PROFILE': 'trade_secret', 'PROFILES': {'trade_secret': '…'}}
# -out: path:str = 정책 파일 경로 (설정에 적힌 그대로)
# -out: profile:str = '' 이면 공공 기준
# -에러: PROFILES 에 없는 이름이면 ValueError (서버가 시작하지 않음 — 조용히 공공 기준으로 가지 않게)
#------------------------------------------------------------------
def select_policy_path(policy_settings:dict) -> Tuple[str, str]:
    profile = str(policy_settings.get("PROFILE") or "").strip()
    if not profile:
        return policy_settings.get("PATH", DEFAULT_POLICY_PATH), ""
    profiles = policy_settings.get("PROFILES") or {}
    if profile not in profiles:
        raise ValueError(f"POLICY.PROFILE '{profile}' 이 PROFILES 에 없습니다 (있는 이름: {', '.join(profiles) or '없음'})")
    return profiles[profile], profile
