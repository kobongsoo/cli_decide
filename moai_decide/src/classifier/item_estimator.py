#----------------------------------------------------------------------
# 세부 호수 추정기 — 등급(C/S) 판정이 끝난 자료가 정보공개법 제9조 몇 호에 해당하는지 '참고용'으로 추정
# - 만든 이유 : 등급만 판정하면 근거가 "secure 등급 — 5~8호 범위 (세부 호수는 판정하지 않음)" 처럼 범위로만 나와
#               사람이 검토하기 어려웠다. (예: 협력사 단가표는 7호 영업비밀인데 '5~8호' 로만 보임)
# - 방법 : VLM(8085, Qwen4) 에 자료(글 + 있으면 그림) 와 그 등급의 호 보기(C → 1~4호, S → 5~8호)를 주고
#          첫 토큰 숫자 확률(logits)로 호마다 확률을 낸다. 등급 판정 결과는 바꾸지 않는다.
# - 쓰는 곳 : src/server/app.py (문서 · 이미지 · 동영상), src/cad/cad_classifier.py (CAD — 그림이 판정 중에만 있어서)
# - 설정 : settings.yaml ITEM_ESTIMATE (ENABLED · MIN_SHOW_PROB · MAX_SHOW · MAX_TEXT_CHARS · TIMEOUT_SEC)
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
        for number in item_numbers:
            lines.append(f"{number}: {items.get(number, '')}")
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

        return {
            "status": "success",
            "items": items,
            "top_item": items[0]["item"],
            "summary": " · ".join(summary_parts),
            "coverage": round(scores.coverage, 4),   # 첫 토큰 확률 중 숫자 보기가 차지한 비율 (낮으면 추정을 덜 믿음)
            "missing": scores.missing,               # 상위 20개에 없어서 하한값으로 채운 호
            "elapsed_sec": round(time.time() - start_time, 2),
        }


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
    return primary_reason, detail, estimate["top_item"], estimate["items"]
