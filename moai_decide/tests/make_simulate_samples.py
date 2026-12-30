#----------------------------------------------------------------------
# MD-045 시험 자료 — 결과 DB 행 1,000건 · 원본 txt · 후보 정책 파일 · 정답표 · 가짜 판정기
# - 실행 : from tests.make_simulate_samples import make_samples, FakeSimClassifier
# - 모델 서버 없이 돈다. 등급은 본문 첫 줄의 '지금=S 후보=O' 를 가짜 판정기가 읽어 정한다
#----------------------------------------------------------------------

import hashlib
import os

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CANDIDATE_MARK:str = "후보정책표시"                 # 후보 정책의 QUESTION 에 넣는 글 (가짜 판정기가 어느 정책인지 알아봄)
SECRET_TEXT:str = "합성표식 홍가상 900101-0000000"   # 리포트 · 저장소에서 찾으면 안 되는 글
LABELS:dict = {"C": "critical", "S": "secure", "O": "open"}
ITEMS:dict = {"C": "1~4", "S": "5~8", "O": "O"}


# 등급 하나에 0.9 를 준 확률
def probs_of(grade:str) -> dict:
    return {label: 0.9 if code == grade else 0.05 for code, label in LABELS.items()}


def result_of(grade:str, policy_item:str) -> dict:
    return {"grade": LABELS[grade], "code": grade, "confidence": 0.9, "probs": probs_of(grade),
            "rationale": {"primary_reason": SECRET_TEXT, "detail": SECRET_TEXT, "policy_item": policy_item, "keywords": [SECRET_TEXT]}}


#######################################################################################################
# 본문 첫 줄로 판정하는 가짜 판정기 : '지금=S 후보=O 근거=5~8>5~6'
#######################################################################################################
class FakeSimClassifier:
    model = "fake-llm"
    backend = "mlx"

    def __init__(self, policy):
        self.policy = policy

    def classify_with_rationale(self, text:str):
        values = dict(part.split("=") for part in text.splitlines()[0].split() if "=" in part)   # {'지금': 'S', '후보': 'O', '근거': '5~8>5~6'}
        is_candidate = CANDIDATE_MARK in self.policy.question
        if values["후보"] == "오류" and is_candidate:
            return {}, 5001
        before_item, after_item = values["근거"].split(">")
        if is_candidate:
            return result_of(values["후보"], after_item), 0
        return result_of(values["지금"], before_item), 0


#------------------------------------------------------------------
# 문서 하나의 정답 정하기 (번호만으로 정해 늘 같음)
# -out: truth:dict = {before, after, before_item, after_item, state}
#------------------------------------------------------------------
def truth_of(index:int) -> dict:
    before = "C" if index % 20 == 0 else ("S" if index % 2 else "O")     # C 5% · S 50% · O 45%
    after = before
    before_item, after_item = ITEMS[before], ITEMS[before]
    if index % 25 == 1:                 # S → O
        after = "O"
    elif index % 25 == 3:               # S → C
        after = "C"
    elif index % 40 == 20:              # C → S
        after = "S"
    elif index % 25 == 5:               # 등급은 같고 근거만
        after_item = "5~6"
    if after != before:
        after_item = ITEMS[after]
    state = "ok"
    if index % 50 == 7:
        state = "missing_source"
    elif index % 50 == 9:
        state = "content_changed"
    elif index % 100 == 11:
        state = "error"
    elif index % 50 == 13:
        state = "manual"                # 사람이 S 로 확정한 문서 (후보는 O 로 판정)
        after, after_item = "O", ITEMS["O"]
    return {"before": before, "after": after, "before_item": before_item, "after_item": after_item, "state": state}


#------------------------------------------------------------------
# 결과 DB 행 · 원본 · 후보 정책 만들기
# -in : store:ResultStore, folder:str = 빈 임시 폴더, count:int = 1000
# -in : policy_version:str = 결과에 적을 묶음 지문
# -out: truths:dict = {request_id: truth}
#------------------------------------------------------------------
def make_samples(store, folder:str, count:int, policy_version:str) -> dict:
    truths:dict = {}
    document_dir = os.path.join(folder, "원본")
    os.makedirs(document_dir, exist_ok=True)
    for index in range(count):
        truth = truth_of(index)
        after_text = "오류" if truth["state"] == "error" else truth["after"]
        text = f"지금={truth['before']} 후보={after_text} 근거={truth['before_item']}>{truth['after_item']}\n문서 {index}. {SECRET_TEXT}\n" + "내용을 채웁니다. " * 5
        path = os.path.join(document_dir, f"문서{index:04d}.{'md' if index % 3 == 0 else 'txt'}")
        with open(path, "w", encoding="utf-8") as document_file:
            document_file.write(text)
        with open(path, "rb") as document_file:
            sha256 = hashlib.sha256(document_file.read()).hexdigest()
        if truth["state"] == "missing_source":
            os.remove(path)
        if truth["state"] == "content_changed":
            with open(path, "a", encoding="utf-8") as document_file:
                document_file.write("나중에 고친 줄")

        request_id = f"r{index:04d}"
        truths[request_id] = truth
        result = result_of(truth["before"], truth["before_item"])
        review = None
        if truth["state"] == "manual":
            review = {"review_status": "reviewed", "review_reason": "low_confidence", "provisional_grade": None, "final_grade": "S",
                      "manual_override": True, "reviewer": "검토자", "reviewed_at": "2026-12-20T00:00:00+00:00"}
        business_code = {0: "A1", 1: "B2"}.get(index % 4, "")
        store.save_result({"request_id": request_id, "source_type": "document", "input_path": path, "status": "success", "error": None,
                           "result": {"label": result["grade"], "code": truth["before"], "confidence": 0.9, "probs": result["probs"],
                                      "rationale": result["rationale"], "processing": {}},
                           "elapsed_ms": 1, "timestamp": "2026-12-20T00:00:00+00:00"},
                          doc_id=None if index % 10 == 4 else f"DOC-{index:04d}", policy_version=policy_version, review=review,
                          content_sha256=sha256, options={"business_code": business_code} if business_code else {})

    # 1단계에서 다시 판정하지 않는 종류
    for name, source_type, path in (("t1", "text", ""), ("u1", "document", "https://example.com/a.pdf"), ("i1", "image", "/a/사진.jpg"), ("i2", "video", "/a/영상.mp4")):
        store.save_result({"request_id": name, "source_type": source_type, "input_path": path, "status": "success", "error": None,
                           "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": probs_of("O"), "rationale": {}, "processing": {}},
                           "elapsed_ms": 1, "timestamp": "2026-12-20T00:00:00+00:00"}, doc_id=name, policy_version=policy_version)
    write_candidate(folder)
    return truths


# 후보 정책 파일 (운영 정책의 질문 글만 바꿈)  -out: 후보 폴더 경로
def write_candidate(folder:str, name:str="cso_policy_test.yaml", mark:str=CANDIDATE_MARK) -> str:
    candidate_dir = os.path.join(folder, "candidates")
    os.makedirs(candidate_dir, exist_ok=True)
    with open(os.path.join(ROOT_DIR, "config", "cso_policy.yaml"), encoding="utf-8") as policy_file:
        lines = policy_file.read().splitlines(keepends=True)
    with open(os.path.join(candidate_dir, name), "w", encoding="utf-8") as candidate_file:
        for line in lines:
            if not line.startswith("QUESTION:"):
                candidate_file.write(line)
        candidate_file.write(f'\nQUESTION: "{mark} 이 문서의 등급은?"\n')
    return candidate_dir
