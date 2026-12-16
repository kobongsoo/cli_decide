#----------------------------------------------------------------------
# 택소노미(고객 분류체계) 단계별 분류기 (MD-004 US1)
# - 설치 : 없음 (VLM 서버 8085 필요)
# - 실행 : from src.classifier.taxonomy_classifier import TaxonomyClassifier
# - 출처 : cli_decide/specs/MD-004-taxonomy-classify-poc (FR-003 ~ FR-006, plan 결정 3 · 5 · 8)
#          판정 방식은 세부 호수 추정기(src/classifier/item_estimator.py)와 같다 : VLM 첫 토큰 logits
#----------------------------------------------------------------------
# 어떻게 판정하나 (위에서 아래로) :
#   1) 최상위 : 사용 중인 최상위 분류 + '해당 없음(NONE)' 을 A, B, C … 보기로 주고 첫 토큰 확률을 본다.
#      => NONE 이 1위이거나 1위 확률 < MIN_PROB 이면 unassigned (어느 분류에도 넣지 않음)
#   2) 고른 분류에 자식이 있으면 그 자식들을 보기로 다시 묻는다.
#      => 1위 확률 < STOP_PROB 이면 내려가지 않고 지금 노드에서 멈춘다 ('애매하면 덜 구체적으로')
#   3) 최종 확률 = 지나온 단계 1위 확률의 곱
#   보기 순서 편향을 줄이려고 단계마다 순서를 바꿔 여러 번 묻고 평균한다 (PERMUTATIONS_BY_LEVEL, 기본 [2, 1])
#   => 순서 0 = 원래 순서, 1 = 뒤집은 순서, 2 이상 = 한 칸씩 돌린 순서 (난수 없음 — 같은 입력이면 같은 결과)
#   => '해당 없음' 보기는 늘 맨 뒤
#----------------------------------------------------------------------
# 호출 예시
# classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://localhost:8085", settings=settings["TAXONOMY"])
# result = classifier.classify(text="본문 …", file_name="05.파일공유_사용자매뉴얼.pdf")
# => {"status":"success", "taxonomy":"empower", "dc_id":"DC_002_002", "path":["DC_002","DC_002_002"], "prob":0.74, "levels":[…], …}
#----------------------------------------------------------------------

import os
import time
from typing import Callable, List, Optional

from src.classifier.logits import _post, label_variants, loaded_model, score

# 전역 변수들 선언
#----------------------------------------------------------------------
CHOICE_LETTERS = "ABCDEFGHIJ"       # 한 단계 보기 글자 (최대 10개)
NONE_ID = "NONE"                    # 최상위 '해당 없음' 보기
VLM_TOP_LOGPROBS = 20               # VLM 첫 토큰 후보 수 (세부 호수 추정과 같음)
MAX_DEPTH = 10                      # 내려가기 안전 상한 (순환 방지 — 로더가 이미 거름)
NO_TITLE_LINE_FORMATS = [".xlsx", ".xls", ".pptx", ".ppt", ".csv"]   # 첫 줄이 제목이 아닌 형식 (첫 줄을 제목으로 강조하지 않음)

DEFAULT_SETTINGS = {
    "PERMUTATIONS_BY_LEVEL": [2, 1],   # 단계별 순서 섞기 횟수 (목록보다 깊으면 마지막 값)
    "MIN_PROB": 0.35,                  # 최상위 1위가 이보다 낮으면 unassigned
    "STOP_PROB": 0.5,                  # 아래 단계 1위가 이보다 낮으면 부모에서 멈춤
    "SECOND_MIN_PROB": 0.15,           # 2위 후보로 보일 최소 확률 (최종 확률 기준)
    "MAX_TEXT_CHARS": 1500,            # 본문 앞부분 최대 글자 수
    "TIMEOUT_SEC": 60,                 # VLM 요청 최대 시간
}


#######################################################################################################
# 단계별 택소노미 분류기
#######################################################################################################
class TaxonomyClassifier:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : taxonomy:Taxonomy = 설명까지 채운 분류체계 (taxonomy_describe.describe_nodes 뒤)
    # -in : vlm_base_url:str = 'http://localhost:8085'
    # -option : vlm_model:str = 모델 이름 (default="" → 서버에 올라간 모델 자동 감지)
    # -option : settings:dict = settings.yaml 의 TAXONOMY 섹션 (default=None → 기본값)
    # -option : post_func = VLM 요청 함수 (default=logits._post, 시험에서 가짜로 바꿈)
    #------------------------------------------------------------------
    def __init__(self, taxonomy, vlm_base_url:str, vlm_model:str="", settings:Optional[dict]=None,
                 post_func:Optional[Callable]=None):
        assert taxonomy is not None, f'taxonomy is empty'
        assert vlm_base_url, f'vlm_base_url is empty'

        merged_settings = dict(DEFAULT_SETTINGS)
        for key, value in (settings or {}).items():
            if value is not None:
                merged_settings[key] = value

        self.taxonomy = taxonomy                                          # 분류체계
        self.vlm_base_url = vlm_base_url.rstrip("/")                      # VLM 서버 주소
        self.vlm_model = vlm_model                                        # 비면 첫 요청 때 자동 감지
        self.permutations_by_level = list(merged_settings["PERMUTATIONS_BY_LEVEL"]) or [1]
        self.min_prob = float(merged_settings["MIN_PROB"])
        self.stop_prob = float(merged_settings["STOP_PROB"])
        self.second_min_prob = float(merged_settings["SECOND_MIN_PROB"])
        self.max_text_chars = int(merged_settings["MAX_TEXT_CHARS"])
        self.timeout = float(merged_settings["TIMEOUT_SEC"])
        self.post_func = post_func or _post
        self.call_count = 0                                               # VLM 호출 수 (평가 · 지연 분석용)

    #------------------------------------------------------------------
    # 단계별 섞기 횟수 (level 0 = 최상위)
    #------------------------------------------------------------------
    def permutations_for(self, level:int) -> int:
        if level < len(self.permutations_by_level):
            return max(1, int(self.permutations_by_level[level]))
        return max(1, int(self.permutations_by_level[-1]))

    #------------------------------------------------------------------
    # 판정에 줄 자료 글 : 파일명 · 첫 줄(제목) · 본문 앞부분
    # -in : text:str = 본문 (또는 발췌)
    # -option : file_name:str = '05.파일공유_사용자매뉴얼.pdf'
    # -option : first_line:str = 첫 줄 (비면 본문 첫 줄)
    # -out: material:str
    #------------------------------------------------------------------
    def build_material(self, text:str, file_name:str="", first_line:str="") -> str:
        body = (text or "").strip()
        if not first_line:
            for line in body.splitlines():
                if line.strip():
                    first_line = line.strip()
                    break
        if len(body) > self.max_text_chars:
            body = body[:self.max_text_chars] + " …(뒤 생략)"

        lines:list = []
        if file_name:
            lines.append(f"[파일명] {file_name}")
        extension = os.path.splitext(file_name or "")[1].lower()
        title_line_is_meaningful = extension not in NO_TITLE_LINE_FORMATS
        if first_line and title_line_is_meaningful:
            lines.append(f"[첫 줄(제목)] {first_line[:200]}")
        lines.append(f"[본문 앞부분]\n{body or '(글 없음)'}")
        return "\n".join(lines)

    #------------------------------------------------------------------
    # 보기 순서 하나 : 0 = 원래, 1 = 뒤집기, 2 이상 = 한 칸씩 돌리기
    #------------------------------------------------------------------
    def order_for(self, choice_ids:List[str], permutation_index:int) -> List[str]:
        if permutation_index == 0 or len(choice_ids) < 2:
            return list(choice_ids)
        if permutation_index == 1:
            return list(reversed(choice_ids))
        shift = (permutation_index - 1) % len(choice_ids)
        return list(choice_ids[shift:]) + list(choice_ids[:shift])

    #------------------------------------------------------------------
    # 한 단계 프롬프트를 만든다.
    # -in : ordered_ids:list = 이번 순서의 보기 dc_id (NONE 포함 가능, 늘 맨 뒤)
    # -in : material:str = build_material() 결과
    # -in : parent_id:str|None = 지금 단계의 부모
    # -out: prompt:str, letter_to_id:dict = {'A': 'DC_001', …}
    #------------------------------------------------------------------
    def build_prompt(self, ordered_ids:List[str], material:str, parent_id:Optional[str]):
        letter_to_id:dict = {}
        option_lines:list = []
        for index, choice_id in enumerate(ordered_ids):
            letter = CHOICE_LETTERS[index]
            letter_to_id[letter] = choice_id
            if choice_id == NONE_ID:
                option_lines.append(f"{letter}. 해당 없음 — 위 어느 분류에도 속하지 않는 문서 (업무 문서가 아니거나 분류체계에 없는 종류)")
                continue
            node = self.taxonomy.nodes[choice_id]
            if node.description:
                option_lines.append(f"{letter}. {node.title} — {node.description}")
            else:
                option_lines.append(f"{letter}. {node.title}")

        question = self.taxonomy.question or "이 문서는 아래 업무분류 중 어디에 속하는가?"
        scope_line = ""
        if parent_id is not None:
            scope_line = f"이 문서는 '{self.taxonomy.path_text(parent_id)}' 분류로 정해졌다. 그 아래 세부 분류를 고르라.\n"

        letters_text = "/".join(letter_to_id.keys())
        prompt = (
            f"{scope_line}질문: {question} 알파벳 하나로 답하라.\n\n"
            f"문서:\n{material}\n\n"
            f"보기:\n" + "\n".join(option_lines) + "\n\n"
            f"Answer with one letter ({letters_text}):"
        )
        return prompt, letter_to_id

    #------------------------------------------------------------------
    # 프롬프트 하나를 VLM 에 묻고 보기별 확률을 얻는다.
    # -out: probs:dict = {dc_id: 확률} (합 1), coverage:float
    #------------------------------------------------------------------
    def ask(self, prompt:str, letter_to_id:dict):
        if not self.vlm_model:
            self.vlm_model = loaded_model(self.vlm_base_url)

        body = {
            "model": self.vlm_model,
            "messages": [
                {"role": "system", "content": "You are a strict classifier. Answer with only one letter."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 1,
            "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},   # 생각 끔 (첫 토큰이 바로 답)
            "logprobs": True,
            "top_logprobs": VLM_TOP_LOGPROBS,
        }
        self.call_count += 1
        response = self.post_func(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)

        # 첫 토큰 후보 → 글자별 확률 (변형 토큰 'A' · ' A' 합침)
        content_data = response["choices"][0]["logprobs"]["content"]
        top_pairs:list = []
        for candidate in content_data[0].get("top_logprobs", []):
            top_pairs.append((candidate.get("token", ""), candidate.get("logprob", -100.0)))
        variants:dict = {}
        for letter in letter_to_id:
            variants[letter] = label_variants(letter, cases=False)
        scores = score(top_pairs, variants)

        probs:dict = {}
        for letter, prob in scores.probs.items():
            probs[letter_to_id[letter]] = prob
        return probs, scores.coverage

    #------------------------------------------------------------------
    # 한 단계를 판정한다. (순서를 바꿔 여러 번 묻고 평균)
    # -in : parent_id:str|None = None 이면 최상위 (NONE 보기 추가)
    # -in : material:str
    # -in : level:int = 0 부터
    # -out: level_result:dict = {parent, probs, chosen, permutations, perm_top, coverage}
    #------------------------------------------------------------------
    def judge_level(self, parent_id:Optional[str], material:str, level:int) -> dict:
        choice_ids = self.taxonomy.choices_under(parent_id)
        permutation_count = self.permutations_for(level)

        summed_probs:dict = {}
        perm_top:list = []          # 순서마다 1위 (위치 편향 측정용, SC-004)
        coverage_sum:float = 0.0
        for permutation_index in range(permutation_count):
            ordered_ids = self.order_for(choice_ids=choice_ids, permutation_index=permutation_index)
            if parent_id is None:
                ordered_ids.append(NONE_ID)   # '해당 없음' 은 늘 맨 뒤
            prompt, letter_to_id = self.build_prompt(ordered_ids=ordered_ids, material=material, parent_id=parent_id)
            probs, coverage = self.ask(prompt=prompt, letter_to_id=letter_to_id)
            coverage_sum += coverage

            perm_top.append(max(probs, key=lambda choice_id: probs[choice_id]))
            for choice_id, prob in probs.items():
                summed_probs[choice_id] = summed_probs.get(choice_id, 0.0) + prob

        # 평균 → 다시 합 1 로 (반올림 오차 정리)
        total = sum(summed_probs.values()) or 1.0
        averaged_probs:dict = {}
        for choice_id, prob_sum in sorted(summed_probs.items(), key=lambda pair: -pair[1]):
            averaged_probs[choice_id] = round(prob_sum / total, 4)

        chosen_id = max(averaged_probs, key=lambda choice_id: averaged_probs[choice_id])
        return {"parent": parent_id, "probs": averaged_probs, "chosen": chosen_id,
                "permutations": permutation_count, "perm_top": perm_top,
                "coverage": round(coverage_sum / permutation_count, 4)}

    #------------------------------------------------------------------
    # 문서 하나를 분류한다.
    # -in : text:str = 본문 (또는 발췌)
    # -option : file_name:str = 파일 이름
    # -option : first_line:str = 첫 줄 (비면 본문 첫 줄)
    # -out: result:dict = {status, taxonomy, dc_id, path, path_text, prob, levels, second, stopped_at_level,
    #                      unassigned, rationale, vlm_calls, elapsed_sec} (실패면 {status:'error', error})
    #------------------------------------------------------------------
    def classify(self, text:str, file_name:str="", first_line:str="") -> dict:
        start_time = time.time()
        calls_before = self.call_count
        material = self.build_material(text=text, file_name=file_name, first_line=first_line)

        levels:list = []
        runner_ups:list = []         # 단계마다 2위 (최종 확률 기준) → second 후보
        try:
            # 1) 최상위
            top_level = self.judge_level(parent_id=None, material=material, level=0)
            levels.append(top_level)
            top_choice = top_level["chosen"]
            top_prob = top_level["probs"][top_choice]

            unassigned = top_choice == NONE_ID or top_prob < self.min_prob
            if unassigned:
                return self._result(levels=levels, final_id=None, final_prob=0.0, runner_ups=[],
                                    stopped_at_level=None, unassigned=True, start_time=start_time,
                                    calls=self.call_count - calls_before)

            self._add_runner_up(level_result=top_level, parent_prob=1.0, runner_ups=runner_ups)
            current_id = top_choice
            current_prob = top_prob
            stopped_at_level = None

            # 2) 아래 단계로
            for level in range(1, MAX_DEPTH):
                if not self.taxonomy.choices_under(current_id):
                    break   # 잎에 닿음
                level_result = self.judge_level(parent_id=current_id, material=material, level=level)
                levels.append(level_result)
                chosen_id = level_result["chosen"]
                chosen_prob = level_result["probs"][chosen_id]
                self._add_runner_up(level_result=level_result, parent_prob=current_prob, runner_ups=runner_ups)

                if chosen_prob < self.stop_prob:
                    stopped_at_level = level   # 애매하면 덜 구체적으로 : 부모에서 멈춤
                    break
                current_id = chosen_id
                current_prob = current_prob * chosen_prob

            return self._result(levels=levels, final_id=current_id, final_prob=current_prob, runner_ups=runner_ups,
                                stopped_at_level=stopped_at_level, unassigned=False, start_time=start_time,
                                calls=self.call_count - calls_before)

        except Exception as e:
            print(f"[error]TaxonomyClassifier.classify=>{e}")
            return {"status": "error", "taxonomy": self.taxonomy.name, "error": f"택소노미 판정 실패: {e}",
                    "levels": levels, "elapsed_sec": round(time.time() - start_time, 2)}

    #------------------------------------------------------------------
    # 단계의 2위를 '최종 확률' 기준 후보로 모은다. (NONE 제외)
    #------------------------------------------------------------------
    def _add_runner_up(self, level_result:dict, parent_prob:float, runner_ups:list):
        for choice_id, prob in level_result["probs"].items():
            if choice_id == level_result["chosen"] or choice_id == NONE_ID:
                continue
            runner_ups.append({"dc_id": choice_id, "prob": round(parent_prob * prob, 4)})
            break   # probs 는 큰 순서라 처음 만난 것이 2위

    #------------------------------------------------------------------
    # 결과 dict 를 만든다.
    #------------------------------------------------------------------
    def _result(self, levels:list, final_id:Optional[str], final_prob:float, runner_ups:list,
                stopped_at_level, unassigned:bool, start_time:float, calls:int) -> dict:
        # 2위 : 최종 확률이 가장 큰 후보, SECOND_MIN_PROB 이상일 때만
        second = None
        for candidate in sorted(runner_ups, key=lambda entry: -entry["prob"]):
            if candidate["prob"] >= self.second_min_prob:
                second = candidate
            break

        # 근거 : 단계별 고른 것과 확률
        rationale_parts:list = []
        for level_index, level_result in enumerate(levels):
            chosen_id = level_result["chosen"]
            chosen_prob = level_result["probs"][chosen_id]
            if chosen_id == NONE_ID:
                chosen_name = "해당 없음"
            else:
                chosen_name = f"{chosen_id}({self.taxonomy.nodes[chosen_id].title})"
            rationale_parts.append(f"{level_index + 1}단계 {chosen_name} {chosen_prob * 100:.0f}%")
        rationale = " → ".join(rationale_parts)
        if unassigned:
            rationale += f" — 분류하지 않음 (해당 없음이 1위이거나 1위 확률 < {self.min_prob})"
        elif stopped_at_level is not None:
            rationale += f" — {stopped_at_level + 1}단계 1위 확률 < {self.stop_prob} 이라 상위 분류에서 멈춤"

        path:list = []
        path_text = ""
        if final_id is not None:
            path = self.taxonomy.path_ids(final_id)
            path_text = self.taxonomy.path_text(final_id)

        return {
            "status": "success",
            "taxonomy": self.taxonomy.name,
            "dc_id": final_id,
            "path": path,
            "path_text": path_text,
            "prob": round(final_prob, 4),
            "levels": levels,
            "second": second,
            "stopped_at_level": stopped_at_level,
            "unassigned": unassigned,
            "rationale": rationale,
            "vlm_calls": calls,
            "elapsed_sec": round(time.time() - start_time, 2),
        }
