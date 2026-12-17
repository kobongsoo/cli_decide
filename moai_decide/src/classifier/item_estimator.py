#----------------------------------------------------------------------
# 세부 호수 추정기 — 등급(C/S) 판정이 끝난 자료가 정보공개법 제9조 몇 호에 해당하는지 '참고용'으로 추정
# - 만든 이유 : 등급만 판정하면 근거가 "secure 등급 — 5~8호 범위 (세부 호수는 판정하지 않음)" 처럼 범위로만 나와
#               사람이 검토하기 어려웠다. (예: 협력사 단가표는 7호 영업비밀인데 '5~8호' 로만 보임)
# - 방법 : VLM(8085, Qwen4) 에 자료(글 + 있으면 그림) 와 그 등급의 호 보기(C → 1~4호, S → 5~8호)를 주고
#          첫 토큰 숫자 확률(logits)로 호마다 확률을 낸다. 등급 판정 결과는 바꾸지 않는다.
# - 쓰는 곳 : src/server/app.py (문서 · 이미지 · 동영상), src/cad/cad_classifier.py (CAD — 그림이 판정 중에만 있어서)
# - 설정 : settings.yaml ITEM_ESTIMATE (ENABLED · MIN_SHOW_PROB · MAX_SHOW · MAX_TEXT_CHARS · TIMEOUT_SEC)
# - [bong][2026-12-17] MD-016 : 기관 세부기준(settings AGENCY_CRITERIA, config/agency_criteria/*.yaml)이 붙어 있으면
#   호 추정 뒤 고른 호 안에서 기관 세부항목을 VLM 숫자 첫 토큰으로 한 번 더 고른다 (estimate_criteria, 등급 · 확률 불변).
#----------------------------------------------------------------------
# 호출 예시
#   estimator = ItemEstimator(policy=policy, vlm_base_url="http://localhost:8085", vlm_model="/Volumes/데이터/model/qwen4-35b-a3b-reap25-ssd")
#   estimate = estimator.estimate(grade="secure", text="협력사 단가표 …", kind="CAD 도면", image_b64=None)
#   => {"status": "success", "items": [{"item": "7", "prob": 0.82}, {"item": "5", "prob": 0.15}, …],
#       "top_item": "7", "summary": "7호 82% · 5호 15%", "coverage": 0.99, "elapsed_sec": 1.2}
#----------------------------------------------------------------------

import time
from typing import Dict, List, Optional

from src.classifier.logits import _post, label_variants, loaded_model, score

#----------------------------------------------------------------------
# 전역 상수 선언
#----------------------------------------------------------------------
GRADE_ITEMS:Dict[str, List[str]] = {   # 등급별로 고를 수 있는 호
    "critical": ["1", "2", "3", "4"],
    "secure": ["5", "6", "7", "8"],
}
GRADE_NAMES:Dict[str, str] = {"critical": "Critical(비공개, 1~4호)", "secure": "Secure(비공개, 5~8호)"}
DEFAULT_MIN_SHOW_PROB:float = 0.15   # 이 확률 이상인 호만 요약에 보임 (1위는 늘 보임)
DEFAULT_MAX_SHOW:int = 3             # 요약에 보일 최대 호 수
DEFAULT_MAX_TEXT_CHARS:int = 3000    # 자료 글 최대 길이
DEFAULT_TIMEOUT_SEC:float = 60.0     # VLM 요청 최대 시간
# [bong][2026-12-17] MD-016 기관 세부항목 매칭 기본값 (settings.yaml AGENCY_CRITERIA 로 바꿈)
DEFAULT_CRITERIA_MIN_PROB:float = 0.4   # 세부항목 1위 확률이 이 미만이면 criteria_id 를 비움 (status=none)
CRITERIA_NONE_CHOICE:str = "0"          # 세부항목 보기의 '해당 없음' 번호
CRITERIA_SHOW_MAX:int = 3               # 결과 items 에 남길 세부항목 후보 수


#######################################################################################################
# 세부 호수 추정기
#######################################################################################################
class ItemEstimator:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : policy = CsoPolicy (labels[등급]['items'] = {'5': '감사·…', …}, rules = 판단 규칙)
    # -in : vlm_base_url:str = 'http://localhost:8085'
    # -option : vlm_model:str = 모델 이름 (default="" → 서버에 올라간 모델 자동 감지)
    # -option : settings:dict = settings.yaml 의 ITEM_ESTIMATE 섹션 (default=None → 기본값)
    #------------------------------------------------------------------
    def __init__(self, policy, vlm_base_url:str, vlm_model:str="", settings:Optional[dict]=None):
        assert policy is not None, f'policy is empty'
        assert vlm_base_url, f'vlm_base_url is empty'
        section = settings or {}
        self.policy = policy                                                     # 정책 (호 설명 · 판단 규칙)
        self.vlm_base_url = vlm_base_url.rstrip("/")                             # VLM 서버 주소
        self.vlm_model = vlm_model                                               # 비면 첫 요청 때 자동 감지
        self.min_show_prob = float(section.get("MIN_SHOW_PROB", DEFAULT_MIN_SHOW_PROB))
        self.max_show = int(section.get("MAX_SHOW", DEFAULT_MAX_SHOW))
        self.max_text_chars = int(section.get("MAX_TEXT_CHARS", DEFAULT_MAX_TEXT_CHARS))
        self.timeout = float(section.get("TIMEOUT_SEC", DEFAULT_TIMEOUT_SEC))
        # [bong][2026-12-17] MD-016 기관 세부기준 (서버 시작 · POST /policy/reload 때 set_agency_criteria 로 붙임, 없으면 None)
        self.agency_criteria = None             # AgencyCriteria (src/policy/agency_criteria.py)
        self.criteria_min_prob:float = DEFAULT_CRITERIA_MIN_PROB
        self.inject_item:bool = False           # true 면 호 보기 설명에 세부항목 이름을 덧붙임

    #------------------------------------------------------------------
    # [bong][2026-12-17] MD-016 기관 세부기준을 붙이거나 뗀다. (서버 시작 · 다시 읽기)
    #   => 속성 대입 한 번이라 분류 중인 다른 요청은 앞 기준 또는 새 기준 하나를 온전히 씀
    # -in : agency_criteria = AgencyCriteria 또는 None (None 이면 세부항목 매칭 안 함)
    # -option : settings:dict = settings.yaml AGENCY_CRITERIA 절 (MIN_PROB · INJECT_ITEM)
    #------------------------------------------------------------------
    def set_agency_criteria(self, agency_criteria, settings:Optional[dict]=None):
        section = settings or {}
        self.criteria_min_prob = float(section.get("MIN_PROB", DEFAULT_CRITERIA_MIN_PROB))
        self.inject_item = bool(section.get("INJECT_ITEM", False))
        self.agency_criteria = agency_criteria

    #------------------------------------------------------------------
    # 등급의 호 보기 글을 만든다.
    # -in : grade:str = 'secure'
    # -out: options_text:str = '5: 감사·…\n6: 성명·…\n…', item_numbers:list = ['5','6','7','8']
    #------------------------------------------------------------------
    def build_options(self, grade:str):
        item_numbers = GRADE_ITEMS[grade]
        label_info = self.policy.labels.get(grade, {})
        items = label_info.get("items", {})
        lines:list = []
        agency_criteria = self.agency_criteria   # [bong][2026-12-17] MD-016 (한 번만 읽어 다시 읽기와 섞이지 않게)
        for number in item_numbers:
            line = f"{number}: {items.get(number, '')}"
            # [bong][2026-12-17] MD-016 INJECT_ITEM : 기관 세부항목 이름을 호 설명 뒤에 덧붙임 (기본 끔)
            if self.inject_item and agency_criteria is not None:
                hint = agency_criteria.hint_for(number)
                if hint:
                    line = f"{line} [{agency_criteria.name} 세부기준: {hint}]"
            lines.append(line)
        return "\n".join(lines), item_numbers

    #------------------------------------------------------------------
    # 추정 프롬프트(사용자 글)를 만든다.
    # -in : grade:str = 'secure', text:str = 자료 글, kind:str = '문서' · '이미지' · '동영상' · 'CAD 도면'
    # -out: prompt:str, item_numbers:list
    #------------------------------------------------------------------
    def build_prompt(self, grade:str, text:str, kind:str):
        options_text, item_numbers = self.build_options(grade=grade)

        # 1) 자료 글 자르기
        material = (text or "").strip()
        if len(material) > self.max_text_chars:
            material = material[:self.max_text_chars] + " …(뒤 생략)"
        if not material:
            material = "(글 없음 — 그림만 보고 판단)"

        # 2) 판단 규칙 (정책 공통 규칙 + 호 고르기 규칙)
        rule_lines:list = []
        for rule in getattr(self.policy, "rules", []):
            rule_lines.append(f"- {rule}")
        rule_lines.append("- 표시 문구('대외비' 등)가 아니라 자료 내용에서 드러나는 비공개 사유로 고른다.")
        rule_lines.append("- 여러 호에 걸치면 가장 핵심적인 사유 하나를 고른다.")

        prompt = (
            f"공공기관 정보공개법 제9조 기준으로 아래 {kind} 자료는 이미 {GRADE_NAMES[grade]} 등급으로 판정되었다.\n"
            f"이 자료의 비공개 사유로 가장 알맞은 호를 아래 보기에서 하나 고르라.\n\n"
            f"보기:\n{options_text}\n\n"
            f"판단 규칙:\n" + "\n".join(rule_lines) + "\n\n"
            f"[자료 종류] {kind}\n[자료]\n{material}\n\n"
            f"Answer with one number ({'/'.join(item_numbers)}):"
        )
        return prompt, item_numbers

    #------------------------------------------------------------------
    # 세부 호수를 추정한다.
    # -in : grade:str = 'critical' 또는 'secure' (open 이면 추정하지 않음)
    # -in : text:str = 자료 글 (문서 본문 · 이미지 설명 · 동영상 장면 설명과 대사 · CAD 뽑은 글)
    # -in : kind:str = '문서' (프롬프트에 들어가는 자료 종류)
    # -option : image_b64:str = 함께 볼 그림 (default=None → 글만)
    # -option : mime_type:str = 그림 형식 (default='image/png')
    # -out: estimate:dict = {status, items, top_item, summary, coverage, elapsed_sec} 또는 {status:'skipped'|'error', error}
    #------------------------------------------------------------------
    def estimate(self, grade:str, text:str, kind:str, image_b64:Optional[str]=None, mime_type:str="image/png") -> dict:
        if grade not in GRADE_ITEMS:
            return {"status": "skipped", "error": f"{grade} 등급은 세부 호수가 없음"}

        start_time = time.time()
        try:
            # 1) 모델 이름 (비어 있으면 서버에 올라간 모델)
            if not self.vlm_model:
                self.vlm_model = loaded_model(self.vlm_base_url)

            # 2) 메시지 (그림이 있으면 함께)
            prompt, item_numbers = self.build_prompt(grade=grade, text=text, kind=kind)
            user_content = prompt
            if image_b64:
                user_content = [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_b64}"}},
                ]
            messages = [
                {"role": "system", "content": "You are a strict classifier. Answer with only one number."},
                {"role": "user", "content": user_content},
            ]

            # 3) 첫 토큰 확률 요청 (등급 판정과 같은 방식: 생각 끔 · 1토큰 · 상위 20개)
            body = {
                "model": self.vlm_model,
                "messages": messages,
                "max_tokens": 1,
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "logprobs": True,
                "top_logprobs": 20,
            }
            response = _post(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)

            # 4) 숫자 토큰 확률 → 호별 확률 (변형 토큰 '7' · ' 7' 은 합침, score() 와 같은 계산)
            content_data = response["choices"][0]["logprobs"]["content"]
            top_pairs:list = []
            for candidate in content_data[0].get("top_logprobs", []):
                top_pairs.append((candidate.get("token", ""), candidate.get("logprob", -100.0)))
            variants:dict = {}
            for number in item_numbers:
                variants[number] = label_variants(number, cases=False)
            scores = score(top_pairs, variants)
        except Exception as e:
            print(f"[error]ItemEstimator.estimate=>{e}")
            return {"status": "error", "error": f"세부 호수 추정 실패: {e}", "elapsed_sec": round(time.time() - start_time, 2)}

        # 5) 확률 높은 순으로 정리 + 요약 글
        items:list = []
        for number, prob in sorted(scores.probs.items(), key=lambda pair: -pair[1]):
            items.append({"item": number, "prob": round(prob, 4)})

        summary_parts:list = []
        for index, entry in enumerate(items):
            is_top = index == 0
            is_shown = entry["prob"] >= self.min_show_prob and len(summary_parts) < self.max_show
            if is_top or is_shown:
                summary_parts.append(f"{entry['item']}호 {entry['prob'] * 100:.0f}%")

        estimate_result = {
            "status": "success",
            "items": items,
            "top_item": items[0]["item"],
            "summary": " · ".join(summary_parts),
            "coverage": round(scores.coverage, 4),   # 첫 토큰 확률 중 숫자 보기가 차지한 비율 (낮으면 추정을 덜 믿음)
            "missing": scores.missing,               # 상위 20개에 없어서 하한값으로 채운 호
            "elapsed_sec": round(time.time() - start_time, 2),
        }

        #==============================================================
        # [bong][2026-12-17] MD-016 : 기관 세부기준이 붙어 있으면 고른 호 안에서 세부항목을 한 번 더 고름
        #   => 호 추정이 성공했을 때만 (실패 · skipped 는 위에서 이미 return). 등급 · 확률은 건드리지 않음
        #==============================================================
        agency_criteria = self.agency_criteria
        if agency_criteria is not None:
            estimate_result["criteria"] = self.estimate_criteria(
                agency_criteria=agency_criteria, item_number=estimate_result["top_item"],
                text=text, kind=kind, image_b64=image_b64, mime_type=mime_type,
            )
        return estimate_result

    #------------------------------------------------------------------
    # [bong][2026-12-17] MD-016 숫자 보기 하나를 VLM 첫 토큰 확률로 고른다. (세부항목 매칭용 — estimate() 의 2~4 단계와 같은 방식)
    # -in : prompt:str = 사용자 글 (보기 · 자료 포함), numbers:list = ['0','1','2',…]
    # -option : image_b64 · mime_type = 함께 볼 그림
    # -out: scores:Scores (probs = {'0': 0.1, '1': 0.7, …}, coverage, missing) — 실패면 예외
    #------------------------------------------------------------------
    def _ask_numbers(self, prompt:str, numbers:list, image_b64:Optional[str]=None, mime_type:str="image/png"):
        assert prompt, f'prompt is empty'
        assert numbers, f'numbers is empty'

        # 1) 모델 이름 (비어 있으면 서버에 올라간 모델)
        if not self.vlm_model:
            self.vlm_model = loaded_model(self.vlm_base_url)

        # 2) 메시지 (그림이 있으면 함께)
        user_content = prompt
        if image_b64:
            user_content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_b64}"}},
            ]
        messages = [
            {"role": "system", "content": "You are a strict classifier. Answer with only one number."},
            {"role": "user", "content": user_content},
        ]

        # 3) 첫 토큰 확률 요청 (생각 끔 · 1토큰 · 상위 20개)
        body = {
            "model": self.vlm_model,
            "messages": messages,
            "max_tokens": 1,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "logprobs": True,
            "top_logprobs": 20,
        }
        response = _post(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)

        # 4) 숫자 토큰 확률 (변형 '3' · ' 3' 합침)
        content_data = response["choices"][0]["logprobs"]["content"]
        top_pairs:list = []
        for candidate in content_data[0].get("top_logprobs", []):
            top_pairs.append((candidate.get("token", ""), candidate.get("logprob", -100.0)))
        variants:dict = {}
        for number in numbers:
            variants[number] = label_variants(number, cases=False)
        return score(top_pairs, variants)

    #------------------------------------------------------------------
    # [bong][2026-12-17] MD-016 세부항목 매칭 프롬프트를 만든다.
    # -in : agency_criteria = AgencyCriteria, item_number:str = '6', choices:list = [('1', CriteriaItem), …]
    # -in : text:str = 자료 글, kind:str = '문서'
    # -out: prompt:str, numbers:list = ['0','1',…]
    #------------------------------------------------------------------
    def build_criteria_prompt(self, agency_criteria, item_number:str, choices:list, text:str, kind:str):
        # 1) 호 설명 (정책 파일의 호 글)
        item_description = ""
        for grade_name, grade_numbers in GRADE_ITEMS.items():
            if item_number in grade_numbers:
                item_description = self.policy.labels.get(grade_name, {}).get("items", {}).get(item_number, "")

        # 2) 보기 ('0' = 해당 없음, 1부터 세부항목)
        option_lines:list = [f"{CRITERIA_NONE_CHOICE}: 해당 없음 (아래 어느 세부항목에도 맞지 않음)"]
        numbers:list = [CRITERIA_NONE_CHOICE]
        for choice_number, criteria_item in choices:
            option_lines.append(f"{choice_number}: {criteria_item.choice_text()}")
            numbers.append(choice_number)

        # 3) 자료 글 자르기 (호 추정과 같은 길이)
        material = (text or "").strip()
        if len(material) > self.max_text_chars:
            material = material[:self.max_text_chars] + " …(뒤 생략)"
        if not material:
            material = "(글 없음 — 그림만 보고 판단)"

        prompt = (
            f"공공기관 정보공개법 제9조 기준으로 아래 {kind} 자료는 {item_number}호({item_description}) 비공개 사유로 추정되었다.\n"
            f"{agency_criteria.name} 비공개 세부기준 가운데 이 자료에 가장 알맞은 세부항목을 하나 고르라. "
            f"맞는 세부항목이 없으면 {CRITERIA_NONE_CHOICE} 을 고르라.\n\n"
            f"보기:\n" + "\n".join(option_lines) + "\n\n"
            f"[자료 종류] {kind}\n[자료]\n{material}\n\n"
            f"Answer with one number ({'/'.join(numbers)}):"
        )
        return prompt, numbers

    #------------------------------------------------------------------
    # [bong][2026-12-17] MD-016 고른 호 안에서 기관 세부항목을 고른다. (등급 · 호 추정 결과는 바꾸지 않음)
    # -in : agency_criteria = AgencyCriteria, item_number:str = '6' (호 추정 1위)
    # -in : text:str = 자료 글, kind:str = '문서'
    # -option : image_b64 · mime_type = 함께 볼 그림 (호 추정과 같은 그림)
    # -out: match:dict = {status, agency, agency_name, item, criteria_id, name, prob, items, coverage, elapsed_sec, error}
    #       status : matched(문턱 이상) · none(해당 없음 1위 또는 문턱 미만) · skipped(그 호에 세부항목 없음 · 상한 초과) · error(VLM 오류)
    #------------------------------------------------------------------
    def estimate_criteria(self, agency_criteria, item_number:str, text:str, kind:str,
                          image_b64:Optional[str]=None, mime_type:str="image/png") -> dict:
        assert agency_criteria is not None, f'agency_criteria is empty'
        start_time = time.time()
        match:dict = {"status": "skipped", "agency": agency_criteria.key, "agency_name": agency_criteria.name,
                      "item": str(item_number), "criteria_id": "", "name": "", "prob": None, "items": [],
                      "coverage": None, "elapsed_sec": 0.0, "error": ""}

        # 1) 그 호의 보기 (없거나 상한 초과면 VLM 을 부르지 않음)
        choices = agency_criteria.choices_for(item_number)
        if not choices:
            if str(item_number) in agency_criteria.over_limit_numbers:
                match["error"] = f"{item_number}호 세부항목이 보기 상한을 넘어 매칭하지 않음"
            else:
                match["error"] = f"{item_number}호에 {agency_criteria.name} 세부항목이 없음"
            return match

        # 2) VLM 에 묻기
        try:
            prompt, numbers = self.build_criteria_prompt(agency_criteria=agency_criteria, item_number=str(item_number),
                                                         choices=choices, text=text, kind=kind)
            scores = self._ask_numbers(prompt=prompt, numbers=numbers, image_b64=image_b64, mime_type=mime_type)
        except Exception as e:
            print(f"[error]ItemEstimator.estimate_criteria=>{e}")
            match["status"] = "error"
            match["error"] = f"기관 세부기준 매칭 실패: {e}"
            match["elapsed_sec"] = round(time.time() - start_time, 2)
            return match

        # 3) 확률 높은 순 후보 (보기 번호 → 세부항목)
        item_by_choice:dict = {}
        for choice_number, criteria_item in choices:
            item_by_choice[choice_number] = criteria_item
        ranked:list = []
        for choice_number, prob in sorted(scores.probs.items(), key=lambda pair: -pair[1]):
            if choice_number == CRITERIA_NONE_CHOICE:
                ranked.append({"id": "", "name": "해당 없음", "prob": round(prob, 4)})
            else:
                criteria_item = item_by_choice[choice_number]
                ranked.append({"id": f"{agency_criteria.key}:{criteria_item.item_id}", "name": criteria_item.name,
                               "prob": round(prob, 4)})
        match["items"] = ranked[:CRITERIA_SHOW_MAX]
        match["coverage"] = round(scores.coverage, 4)
        match["elapsed_sec"] = round(time.time() - start_time, 2)

        # 4) 1위가 '해당 없음' 이거나 문턱 미만이면 none
        top_entry = ranked[0]
        is_none_choice = top_entry["id"] == ""
        is_below_threshold = top_entry["prob"] < self.criteria_min_prob
        if is_none_choice or is_below_threshold:
            match["status"] = "none"
            return match

        top_item = agency_criteria.find(top_entry["id"])
        match["status"] = "matched"
        match["criteria_id"] = top_entry["id"]
        match["name"] = top_entry["name"]
        match["prob"] = top_entry["prob"]
        match["default_grade"] = top_item.default_grade if top_item is not None else ""
        return match


#------------------------------------------------------------------
# 근거 글에 추정 결과를 반영한다. (문서 · 이미지 · 동영상 · CAD 공통)
# => '(세부 호수는 판정하지 않음)' 을 '(세부 호수 추정: 7호 82% · 5호 15% — 참고용)' 으로 바꾸고,
#    추정이 실패했으면 원래 문장을 두고 실패 이유를 붙인다.
# -in : primary_reason:str, detail:str = 원래 근거
# -in : estimate:dict = estimate() 결과 (없으면 None)
# -out: primary_reason:str, detail:str, estimated_item:str ('7' 또는 ''), estimated_items:list
#------------------------------------------------------------------
NOT_ESTIMATED_PHRASE:str = "(세부 호수는 판정하지 않음)"   # policy_loader.build_policy_reason() 이 붙이는 문구


def apply_item_estimate(primary_reason:str, detail:str, estimate:Optional[dict]):
    if not estimate or estimate.get("status") == "skipped":
        return primary_reason, detail, "", []

    if estimate.get("status") != "success":
        detail = f"{detail} | {estimate.get('error', '세부 호수 추정 실패')}"
        return primary_reason, detail, "", []

    replacement = f"(세부 호수 추정: {estimate['summary']} — 참고용, 등급 판정과 별개)"
    primary_reason = primary_reason.replace(NOT_ESTIMATED_PHRASE, replacement)
    detail = detail.replace(NOT_ESTIMATED_PHRASE, replacement)
    if replacement not in primary_reason and replacement not in detail:
        detail = f"{detail} | 세부 호수 추정(참고용): {estimate['summary']}"   # 문구가 없는 근거면 뒤에 붙임
    # [bong][2026-12-17] MD-016 기관 세부항목 매칭 문장 (매칭을 했을 때만)
    criteria_sentence = criteria_detail_sentence(estimate.get("criteria"))
    if criteria_sentence:
        detail = f"{detail} | {criteria_sentence}"
    return primary_reason, detail, estimate["top_item"], estimate["items"]


#------------------------------------------------------------------
# [bong][2026-12-17] MD-016 근거 detail 에 붙일 기관 세부항목 문장
# -in : match:dict = estimate_criteria() 결과 (없으면 None)
# -out: sentence:str = "서울특별시 세부기준 6-03 '징계 · 범죄 기록' (확률 72%, 참고용)" · '기관 세부기준 매칭 없음 (…)' · ''
#------------------------------------------------------------------
def criteria_detail_sentence(match:Optional[dict]) -> str:
    if not match:
        return ""
    status = match.get("status")
    agency_name = match.get("agency_name") or match.get("agency") or ""

    if status == "matched":
        plain_id = str(match.get("criteria_id", "")).split(":", 1)[-1]   # 'seoul:6-03' → '6-03'
        prob_percent = float(match.get("prob") or 0.0) * 100
        return f"{agency_name} 세부기준 {plain_id} '{match.get('name', '')}' (확률 {prob_percent:.0f}%, 참고용 — 등급 판정과 별개)"
    if status == "none":
        candidates = match.get("items") or []
        if candidates and candidates[0].get("id"):
            top_name = candidates[0].get("name", "")
            top_percent = float(candidates[0].get("prob") or 0.0) * 100
            return f"기관 세부기준 매칭 없음 ({agency_name} 후보 '{top_name}' {top_percent:.0f}% — 문턱 미만)"
        return f"기관 세부기준 매칭 없음 ({agency_name} 세부항목 중 해당 없음)"
    if status == "skipped":
        return f"기관 세부기준 매칭 없음 ({match.get('error', '')})"
    if status == "error":
        return f"기관 세부기준 매칭 실패 (분류 결과는 정상): {match.get('error', '')}"
    return ""


#------------------------------------------------------------------
# [bong][2026-12-17] MD-016 Rationale 에 넣을 기관 세부항목 필드
#   => 매칭을 하지 않았으면(기능 끔 · O 판정 · 호 추정 실패) 빈 dict → Rationale 기본값(빈 값) 그대로
# -in : estimate:dict = ItemEstimator.estimate() 결과 (없으면 None)
# -out: fields:dict = {agency, criteria_id, criteria_name, criteria_prob, criteria_status, criteria_default_grade}
#------------------------------------------------------------------
def criteria_rationale_fields(estimate:Optional[dict]) -> dict:
    if not estimate:
        return {}
    match = estimate.get("criteria")
    if not match:
        return {}
    fields:dict = {
        "agency": match.get("agency", ""),
        "criteria_id": match.get("criteria_id", ""),
        "criteria_name": match.get("name", ""),
        "criteria_prob": match.get("prob"),
        "criteria_status": match.get("status", ""),
        "criteria_default_grade": match.get("default_grade", "") or "",
    }
    return fields
