#----------------------------------------------------------------------
# VLM 분류기 (moai_decide Phase 2)
# - 설치 : pip install requests
# - 실행 : from src.classifier.vlm_classifier import VlmClassifier
# - 출처 : moai_decide design.md Phase 2 (2-2 VLM 클라이언트)
#----------------------------------------------------------------------
# 동작 방식:
#   1) 이미지를 base64로 인코딩
#   2) VLM(Qwen4.0, 포트 8085)에 이미지 + 분석 프롬프트 전송
#   3) VLM 응답에서 이미지 설명 + 텍스트 추출
#   4) 추출된 텍스트를 LLM(포트 8082)에 보내 C/S/O 등급 판정
#   5) 개인정보 감지 시 등급 상향
#
#   ※ LLM 분류는 logits.py의 first_token()을 재활용한다.
#----------------------------------------------------------------------

import json
import time
import urllib.request
import urllib.error
from typing import Optional, Tuple, Dict, List

# 내 모듈 import
from src.classifier.logits import (
    first_token,
    loaded_model,
    Vocab,
    find_vocab,
    label_variants,
    build_bias,
    Scores,
    score,
    TOP_LOGPROBS,
)
# 등급 letter → grade 이름 매핑 (llm_classifier.py와 동일)
GRADE_LETTERS = ["A", "B", "C"]
LETTER_TO_GRADE = dict(zip(GRADE_LETTERS, ["critical", "secure", "open"]))

# [bong][2026-12-09] 이미지 속 글(OCR)·설명을 LLM 으로 분류할 때 넣을 최대 글자 수 (문서 MAX_DOC_CHARS 와 같은 값)
VLM_TEXT_MAX_CHARS = 1500

# [bong][2026-12-09] 글 분류 공통 함수 (L3)
from src.classifier.llm_classifier import run_cso_logits
from src.classifier.logits import DEFAULT_BIAS
from src.classifier.vlm_prompt import (
    build_image_prompt,
    get_system_prompt,
    parse_image_analysis,
    adjust_label_for_pii,
    TITLEBLOCK_READ_PROMPT,      # [bong][2026-12-16] MD-009 표제란 판독 (US2)
    parse_titleblock_reading,
)
from src.policy.policy_version import note_model_call   # [bong][2026-12-16] MD-006 모델 호출 기록


#------------------------------------------------------------------
# VLM 분류기 클래스
#------------------------------------------------------------------
class VlmClassifier:
    """이미지를 VLM으로 분석하고 LLM으로 C/S/O 등급을 판정한다."""

    def __init__(self, policy: Dict, vlm_base_url: str = "http://localhost:8085",
                 llm_base_url: str = "http://localhost:8082",
                 vlm_model: str = "", llm_model: str = "",
                 timeout: float = 60.0):
        """
        -in : policy:dict = C/S/O 정책 (cso_policy.yaml 로드 결과)
        -in : vlm_base_url:str = VLM 서버 URL (default='http://localhost:8085')
        -in : llm_base_url:str = LLM 서버 URL (default='http://localhost:8082')
        -in : vlm_model:str = VLM 모델 이름 (빈 문자열이면 자동 감지)
        -in : llm_model:str = LLM 모델 이름 (빈 문자열이면 자동 감지)
        -in : timeout:float = 요청 타임아웃 (초, default=60.0)
        """
        # 정책 저장
        self.policy = policy
        # CsoPolicy는 dict가 아니라 객체이므로 속성 접근 사용
        self.labels = getattr(policy, 'labels', {})  # {'critical': {...}, 'secure': {...}, 'open': {...}}

        # VLM 서버 설정
        self.vlm_base_url = vlm_base_url
        self.vlm_model = vlm_model
        self.timeout = timeout

        # LLM 서버 설정
        self.llm_base_url = llm_base_url
        self.llm_model = llm_model

        # Vocab 초기화 (LLM용)
        # find_vocab()으로 vocab.json 경로를 찾은 후 Vocab 생성
        self.vocab: Optional[Vocab] = None
        if llm_model:
            vocab_path = find_vocab(llm_model)  # 모델 경로에서 vocab.json 경로 찾기
            self.vocab = Vocab(vocab_path)

    def _post_json(self, url: str, body: Dict, timeout: float) -> Dict:
        """JSON POST 요청을 보내고 응답을 dict로 반환한다."""
        note_model_call(url, body.get("model"))   # [bong][2026-12-16] MD-006 : 이 요청이 부른 모델 기록 (결과의 models)
        data = json.dumps(body).encode('utf-8')
        req = urllib.request.Request(
            url,
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST'
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                result = json.loads(response.read().decode('utf-8'))
                return result
        except urllib.error.HTTPError as e:
            error_body = e.read().decode('utf-8') if e.fp else ''
            raise RuntimeError(f"서버 오류 {e.code}: {error_body}") from e
        except Exception as e:
            raise RuntimeError(f"요청 실패: {e}") from e

    #------------------------------------------------------------------
    # [bong][2026-12-15] VLM 모델 이름이 비어 있으면 서버에 올라간 모델로 채운다.
    # => 예전에는 analyze_image() 안에서만 해서, analyze_image 를 건너뛰는 CAD 통합 판정은
    #    model="" 로 요청해 400 'Config not found' 가 났다.
    # => settings.yaml MODELS.VLM_MODEL 을 주면 자동 감지를 안 함 (8085 를 다른 프로그램과 같이 쓰면
    #    '지금 올라간 모델'이 docling 같은 다른 모델일 수 있어서 자동 감지가 틀린 모델을 고른다)
    #------------------------------------------------------------------
    def _ensure_vlm_model(self):
        if self.vlm_model:
            return
        try:
            self.vlm_model = loaded_model(self.vlm_base_url)
        except Exception:
            self.vlm_model = "qwen4-35b-a3b"  # 기본값

    def analyze_image(self, image_b64: str, mime_type: str) -> Dict:
        """
        VLM에 이미지를 보내고 설명 + 텍스트 추출 결과를 받는다.
        -in : image_b64:str = base64 인코딩된 이미지
        -in : mime_type:str = 이미지 MIME 타입 (예: 'image/jpeg')
        -out: result:dict = {'description': str, 'text': str, 'pii': str, 'raw': str}
        """
        # 1) VLM 모델 확인 (자동 감지)
        # [bong][2026-12-15] 공통 함수로 옮김 (classify_image_with_rules 에서도 씀)
        self._ensure_vlm_model()

        # 2) 프롬프트 조립
        user_prompt = build_image_prompt(include_classification=False)
        system_prompt = get_system_prompt()

        # 3) VLM 요청 본문 조립
        body = {
            "model": self.vlm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{image_b64}"}
                        }
                    ]
                }
            ],
            "max_tokens": 500,
            "temperature": 0.1,
            "stream": False
        }

        # 4) VLM 요청
        t0 = time.perf_counter()
        data = self._post_json(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)
        elapsed = time.perf_counter() - t0

        # 5) 응답 파싱
        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError(f"VLM 응답에 choices가 없습니다: {data}")

        message = choices[0].get("message", {})
        # reasoning_content가 있으면 그것을 사용 (Qwen4.0은 reasoning_content에 실제 답변이 있음)
        content = message.get("content") or message.get("reasoning_content") or ""

        # 6) 구조화된 정보 파싱
        description, extracted_text, pii_info = parse_image_analysis(content)

        return {
            "description": description,
            "text": extracted_text,
            "pii": pii_info,
            "raw": content,
            "elapsed_ms": elapsed * 1000
        }

    def classify_text(self, text: str) -> Dict:
        """
        텍스트를 LLM으로 분류해서 C/S/O 확률을 반환한다.
        -in : text:str = 분류할 텍스트
        -out: result:dict = {best_letter, best_grade, best_code, probs, confidence}
              ([bong][2026-12-09] 설명이 Scores 로 잘못 적혀 있던 것 수정, L4)
        """
        # 1) LLM 모델 확인
        if not self.llm_model:
            try:
                self.llm_model = loaded_model(self.llm_base_url)
            except Exception:
                raise RuntimeError("LLM 모델 이름을 설정하거나 서버에서 자동 감지할 수 없습니다.")

        # 2) Vocab 초기화 (지연 초기화)
        if self.vocab is None and self.llm_model:
            vocab_path = find_vocab(self.llm_model)  # 모델 경로에서 vocab.json 경로 찾기
            self.vocab = Vocab(vocab_path)

        #==============================================================
        # [bong][2026-12-09] 프롬프트 조립 · 요청 · 확률 계산을 공통 함수 run_cso_logits() 로 교체 (L3)
        #   => 예전에는 llm_classifier 와 다른 시스템 프롬프트("You are a strict classifier. Answer with only one letter.")를
        #      썼다. 8082 의 C/S/O LoRA 는 llm_classifier 의 프롬프트로 학습했으므로 같은 프롬프트를 쓰는 게 맞다.
        #==============================================================
        variants:Dict[str, List[str]] = {}   # 등급 기호 → 변형 토큰 ('A' → ['A', ' A'])
        for letter in ["A", "B", "C"]:
            variants[letter] = label_variants(letter, cases=False)

        bias = None
        if self.vocab:
            bias = build_bias(self.vocab, variants, DEFAULT_BIAS)   # 라벨 토큰에 +10

        common = run_cso_logits(
            policy=self.policy, text=text,
            base_url=self.llm_base_url, model=self.llm_model, variants=variants,
            logit_bias=bias, top_logprobs=TOP_LOGPROBS,
            max_chars=VLM_TEXT_MAX_CHARS, timeout=self.timeout,
        )

        # 예전 반환 형식(best_*) 유지 => 호출하는 곳을 바꾸지 않기 위해
        return {
            "best_letter": common["letter"],
            "best_grade": common["grade"],
            "best_code": common["code"],
            "probs": common["probs"],
            "confidence": common["confidence"],
        }

    def classify_image(self, image_b64: str, mime_type: str, extra_image_rules: Optional[List[str]] = None) -> Dict:
        """
        이미지를 전체 파이프라인으로 분류한다.
        [bong][2026-12-08] 변경: IMAGE_RULES를 사용해 VLM이 직접 A/B/C 판정

        1) VLM으로 이미지 분석 (설명 + 텍스트 추출) — rationale용
        2) [NEW] VLM으로 IMAGE_RULES 기반 직접 분류 — 최종 등급
        3) 개인정보 감지 시 등급 상향

        -in : image_b64:str = base64 인코딩된 이미지
        -in : mime_type:str = 이미지 MIME 타입
        -option : extra_image_rules:list = [bong][2026-12-18] MD-022 IMAGE_RULES 끝에 덧붙일 규칙 (default=None → 예전과 같음)
                  => 예) ["이 사진은 기관이 등록한 예시 유형 '레이더장비'(기관 기본 등급 S)와 매우 비슷하다. …"]
                  => 판정 방식(첫 토큰 A/B/C 확률)은 그대로, 규칙 목록 끝에 한 줄만 늘어남 (cso_policy.yaml 원문은 안 바뀜)
        -out: result:dict = 분류 결과
        """
        result = {
            "status": "success",
            "image_analysis": {},
            "classification": {},
            "error": None
        }

        # 1) VLM 분석 (rationale용 — 설명, 텍스트, 개인정보)
        try:
            analysis = self.analyze_image(image_b64, mime_type)
            result["image_analysis"] = analysis
        except Exception as e:
            result["status"] = "error"
            result["error"] = f"VLM 분석 실패: {e}"
            return result

        # 2) [NEW] IMAGE_RULES 기반 직접 VLM 분류 (최종 등급)
        try:
            #==============================================================
            # [bong][2026-12-18] MD-022 : few-shot 힌트가 있으면 IMAGE_RULES 뒤에 붙여 규칙 목록을 바꿔 넘김
            #   => 힌트가 없으면 rules_override 를 주지 않아 예전 호출과 완전히 같다 (기능 끔 = 기존과 동일)
            #==============================================================
            if extra_image_rules:
                base_image_rules = list(getattr(self.policy, 'image_rules', []) or [])   # 원본 목록은 건드리지 않게 복사
                rules_with_hint = base_image_rules + list(extra_image_rules)
                direct_result = self.classify_image_with_rules(image_b64, mime_type, rules_override=rules_with_hint)
            else:
                direct_result = self.classify_image_with_rules(image_b64, mime_type)

            if direct_result["status"] == "success":
                result["classification"] = {
                    "grade": direct_result["label"],
                    "label": direct_result["label"],
                    "code": direct_result["code"],
                    "confidence": direct_result["confidence"],
                    "probs": direct_result["probs"],
                    "method": "vlm_direct_with_rules",  # 새 방식 표시
                }
            else:
                # 직접 분류 실패 시 기존 방식으로 fallback
                print(f"[warn]classify_image=>VLM 직접 분류 실패, 기존 방식 fallback: {direct_result.get('error')}")
                raise RuntimeError(direct_result.get("error", "VLM 직접 분류 실패"))
                
        except Exception as e:
            # fallback: 기존 방식 (텍스트 추출 → LLM 분류)
            print(f"[warn]classify_image=>기존 방식으로 fallback: {e}")
            
            extracted_text = analysis.get("text", "")
            if extracted_text and extracted_text != "없음":
                try:
                    scores_dict = self.classify_text(extracted_text)
                    result["classification"] = {
                        "grade": scores_dict.get("best_grade", "open"),
                        "label": scores_dict.get("best_grade", "open"),
                        "code": scores_dict.get("best_code", "O"),
                        "confidence": scores_dict.get("confidence", 0.0),
                        "probs": scores_dict.get("probs", {}),
                        "method": "llm_text_classification",  # 기존 방식 표시
                    }
                except Exception as e2:
                    result["status"] = "error"
                    result["error"] = f"LLM 분류 실패: {e2}"
                    return result
            else:
                # 텍스트가 없으면 이미지 설명만으로 분류 시도
                description = analysis.get("description", "")
                if description:
                    try:
                        scores_dict = self.classify_text(description)
                        result["classification"] = {
                            "grade": scores_dict.get("best_grade", "open"),
                            "label": scores_dict.get("best_grade", "open"),
                            "code": scores_dict.get("best_code", "O"),
                            "confidence": scores_dict.get("confidence", 0.0),
                            "probs": scores_dict.get("probs", {}),
                            "method": "llm_description_classification",
                        }
                    except Exception as e2:
                        result["status"] = "error"
                        result["error"] = f"LLM 분류 실패: {e2}"
                        return result

        #==============================================================
        # [bong][2026-12-09] 어떤 방식으로도 등급을 못 정했으면 오류로 돌려줌 (fail-closed)
        #   => 예전에는 classification 이 빈 dict 인 채로 status=success 가 나가고
        #      서버(app.py)가 label 기본값 'open' 으로 채워서 '공개' 판정이 됐다.
        #   => 예) 직접 판정 실패 + VLM 이 글·설명을 못 뽑은 경우
        #==============================================================
        if not result["classification"]:
            result["status"] = "error"
            result["error"] = "이미지 등급을 판정하지 못했습니다 (VLM 직접 판정 실패, 대체 판정에 쓸 글·설명 없음)"
            return result

        # 3) 개인정보 감지 시 등급 상향
        # [bong][2026-12-08] cso_policy.yaml에서 로드한 pii_keywords 사용
        pii_info = analysis.get("pii", "")
        current_label = result["classification"].get("label", "open")
        
        # policy에서 pii_keywords 가져오기
        pii_keywords = getattr(self.policy, 'pii_keywords', None)
        
        final_label = adjust_label_for_pii(pii_info, current_label, pii_keywords)

        if final_label != current_label:
            result["classification"]["label"] = final_label
            result["classification"]["grade"] = final_label
            # [bong][2026-12-09] code 도 상향한 등급에 맞춰 바꿈
            #   => 예전에는 label 만 바꿔서 'label=secure, code=O' 처럼 서로 모순된 응답이 나갔다.
            #   => probs · confidence 는 모델이 실제로 낸 값이므로 그대로 둔다 (상향은 pii_adjusted 로 표시).
            result["classification"]["code"] = self.policy.get_code(final_label)
            result["classification"]["pii_adjusted"] = True
            result["classification"]["adjustment_reason"] = f"개인정보 감지: {pii_info[:100]}"

        return result

    #------------------------------------------------------------------
    # [bong][2026-12-08] IMAGE_RULES 기반 직접 VLM 분류
    # => 기존 classify_text() 대신 VLM이 이미지 + IMAGE_RULES로 직접 A/B/C 판정
    # -in : image_b64:str = base64 인코딩된 이미지
    # -in : mime_type:str = 이미지 MIME 타입
    # -option : context_text:str = 그림과 함께 볼 글 (default="" → 그림만) [bong][2026-12-15] CAD 통합 판정용
    #           => 예) CAD 파일에서 뽑은 표제란 · 주석 · 부품 이름
    # -option : rules_override:list = IMAGE_RULES 대신 쓸 규칙 (default=None → IMAGE_RULES) [bong][2026-12-15]
    # -option : rules_title:str = 위 규칙 묶음 제목 (default='이미지 판단 규칙')
    # -option : extra_images:list = [bong][2026-12-16] MD-009 함께 넣을 그림 [(base64, mime), ...] (default=None → 그림 한 장)
    #           => 예) CAD 표제란 고해상도 크롭. 요청이 실패하면 그림들을 세로로 이어 붙인 한 장으로 다시 보냄
    # -option : image_note:str = [bong][2026-12-16] MD-009 그림 안내 글 (default="") — 예) '두 번째 그림은 표제란 확대'
    # -out: result:dict = {label, code, confidence, probs} (+ 'images':보낸 그림 수, 'stitched':이어 붙였는지)
    # => 세 옵션을 안 주면 예전과 똑같이 동작한다 (이미지 분류는 바뀌지 않음)
    #------------------------------------------------------------------
    def classify_image_with_rules(self, image_b64: str, mime_type: str,
                                  context_text: str = "", rules_override: Optional[List[str]] = None,
                                  rules_title: str = "이미지 판단 규칙",
                                  extra_images: Optional[List[Tuple[str, str]]] = None,
                                  image_note: str = "") -> Dict:
        """IMAGE_RULES를 사용해 VLM이 이미지를 직접 A/B/C로 분류한다.
        
        기존 방식:
          VLM → 이미지 설명/텍스트 추출 → LLM(8082) → C/S/O
        
        새 방식:
          VLM(8085) → 이미지 + QUESTION + OPTIONS + RULES + IMAGE_RULES → A/B/C 직접
        """
        result = {
            "status": "success",
            "label": "open",
            "code": "O",
            "confidence": 0.0,
            "probs": {},
        }
        
        try:
            # [bong][2026-12-15] 모델 이름 확인 (analyze_image 를 거치지 않는 호출도 있음)
            self._ensure_vlm_model()

            # 1) 정책에서 프롬프트 재료 가져오기
            question = getattr(self.policy, 'question', "")
            rules = getattr(self.policy, 'rules', [])
            image_rules = getattr(self.policy, 'image_rules', [])
            # [bong][2026-12-15] CAD 등 다른 규칙을 쓰는 경우
            if rules_override is not None:
                image_rules = rules_override
            
            # 2) 옵션 텍스트 조립 (A/B/C 각각)
            options_parts = []
            grade_to_letter = {"critical": "A", "secure": "B", "open": "C"}
            for grade_name in ["critical", "secure", "open"]:
                letter = grade_to_letter[grade_name]
                option_text = self.policy.get_option_text(grade_name)
                
                # ITEMS 1~8호 추가
                items = self.policy.labels.get(grade_name, {}).get("items", {})
                items_text = ""
                for item_key in sorted(items.keys()):
                    item_desc = items[item_key]
                    items_text += f"  {item_key}호: {item_desc}\n"
                
                options_parts.append(f"{letter}. {option_text}\n{items_text}")
            
            options_str = "\n".join(options_parts)
            
            # 3) RULES 조립
            rules_text = ""
            if rules:
                rules_text = "판단 규칙:\n" + "\n".join([f"- {r}" for r in rules]) + "\n\n"
            
            # 4) IMAGE_RULES 조립
            image_rules_text = ""
            if image_rules:
                image_rules_text = f"{rules_title}:\n" + "\n".join([f"- {r}" for r in image_rules]) + "\n\n"   # [bong][2026-12-15] 제목을 인자로
            
            # [bong][2026-12-15] 그림과 함께 볼 글 (CAD 에서 뽑은 글 등)
            context_block = ""
            if context_text and context_text.strip():
                context_block = f"[파일에서 뽑은 글]\n{context_text.strip()}\n\n"

            # [bong][2026-12-16] MD-009 그림 안내 (그림이 여러 장일 때 무엇인지)
            image_note_block = ""
            if image_note and image_note.strip():
                image_note_block = f"{image_note.strip()}\n\n"

            # 5) 프롬프트 조립
            user_prompt = (
                f"{question}\n\n"
                f"보기:\n{options_str}\n\n"
                f"{rules_text}"
                f"{image_rules_text}"
                f"{image_note_block}"
                f"{context_block}"
                f"Answer with one letter (A/B/C):"
            )
            
            # 6) VLM 요청 (logits 기반)
            system_prompt = "You are a strict classifier. Answer with only one letter."
            
            # 이미지를 data URI로 변환
            data_uri = f"data:{mime_type};base64,{image_b64}"
            
            # [bong][2026-12-16] MD-009 : 함께 넣을 그림이 있으면 뒤에 이어서 (순서 = 안내 글의 첫 번째 · 두 번째)
            user_content = [
                {"type": "text", "text": user_prompt},
                {"type": "image_url", "image_url": {"url": data_uri}}
            ]
            if extra_images is None:
                extra_images = []
            for extra_b64, extra_mime in extra_images:
                user_content.append({"type": "image_url", "image_url": {"url": f"data:{extra_mime};base64,{extra_b64}"}})
            result["images"] = 1 + len(extra_images)

            messages = [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": user_content
                }
            ]
            
            # 7) VLM 서버에 logits 요청
            # max_tokens=1, temperature=0, enable_thinking=false, logprobs=true, top_logprobs=10
            body = {
                "model": self.vlm_model,
                "messages": messages,
                "max_tokens": 1,
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "logprobs": True,
                "top_logprobs": 10,
            }
            
            #==============================================================
            # [bong][2026-12-16] MD-009 : 그림 여러 장 요청이 실패하면 세로로 이어 붙인 한 장으로 한 번 더
            #   => mlx_vlm.server(8085, 2026-12-16)는 여러 장을 받는다. 다른 VLM 서버가 못 받을 때를 위한 대체 경로 (plan 위험과 대책)
            #==============================================================
            try:
                response = self._post_json(
                    f"{self.vlm_base_url}/v1/chat/completions",
                    body,
                    self.timeout
                )
            except Exception as multi_error:
                if not extra_images:
                    raise
                print(f"[warn]classify_image_with_rules=>그림 {result['images']}장 요청 실패, 이어 붙인 한 장으로 다시: {multi_error}")
                all_images = [(image_b64, mime_type)] + list(extra_images)
                stitched_b64 = stitch_images_vertical(images=all_images)
                messages[1]["content"] = [
                    {"type": "text", "text": user_prompt.replace("그림이 두 장이다. 첫 번째 그림은", "그림 한 장에 위아래로 이어 붙였다. 위쪽은")
                                                       .replace("두 번째 그림은", "아래쪽은").replace("두 번째 그림에서", "아래쪽에서")
                                                       .replace("첫 번째 그림의", "위쪽의")},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{stitched_b64}"}}
                ]
                response = self._post_json(
                    f"{self.vlm_base_url}/v1/chat/completions",
                    body,
                    self.timeout
                )
                result["stitched"] = True
            
            # 8) 응답에서 logprobs 추출
            choices = response.get("choices", [])
            if not choices:
                raise RuntimeError(f"VLM 응답에 choices가 없습니다: {response}")
            
            choice = choices[0]
            logprobs_data = choice.get("logprobs", {})
            content_data = logprobs_data.get("content", [])
            
            if not content_data:
                raise RuntimeError(f"VLM 응답에 logprobs가 없습니다: {response}")
            
            # 9) 첫 토큰의 top_logprobs에서 A/B/C 확률 추출
            first_token_logprobs = content_data[0]
            top_logprobs_list = first_token_logprobs.get("top_logprobs", [])
            
            # [bong][2026-12-08] 로깅 강화: VLM 응답의 logprobs 전체 로깅
            print(f"[debug]classify_image_with_rules=>VLM logprobs 응답:")
            print(f"  첫 토큰: '{first_token_logprobs.get('token', '')}' (logprob={first_token_logprobs.get('logprob', 0):.4f})")
            print(f"  top_logprobs ({len(top_logprobs_list)}개):")
            import math  # [bong][2026-12-08] math 모듈 임포트 (로깅에서 사용)
            for i, item in enumerate(top_logprobs_list[:10], 1):  # 최대 10개만
                token = item.get("token", "")
                logprob = item.get("logprob", -999)
                prob = math.exp(logprob) if logprob > -999 else 0.0
                print(f"    {i}. '{token}' → logprob={logprob:.4f}, prob={prob*100:.2f}%")
            print()
            
            #==============================================================
            # 9-1) A/B/C 확률 계산 — 문서 분류기와 같은 공통 함수 score() 사용
            # [bong][2026-12-09] 손으로 짠 토큰 추출 코드를 score() 로 바꿈 (M5)
            #   => 예전 문제 1) 'B' 와 ' B' 처럼 같은 글자의 변형 토큰 중 '최댓값'만 써서 확률을 낮게 셌다.
            #                   (같은 답을 뜻하는 변형 토큰 확률은 더해야 맞다 → score() 는 logsumexp 로 합침)
            #   => 예전 문제 2) 목록에 ' A'(공백+A) 가 빠져 있어 A 의 변형 토큰을 놓쳤다.
            #   => 예전 문제 3) 후보 목록에 없는 등급을 0% 로 뒀다 → score() 는 후보 최솟값(floor)을 상한으로 씀.
            #==============================================================
            top_pairs:list = []   # [(토큰 문자열, logprob), ...]
            for item in top_logprobs_list:
                top_pairs.append((item.get("token", ""), item.get("logprob", -100.0)))

            variants:Dict[str, List[str]] = {}   # 등급 글자 → 변형 토큰 목록 (예: 'A' → ['A', ' A'])
            for letter in ["A", "B", "C"]:
                variants[letter] = label_variants(letter, cases=False)

            scores = score(top_pairs, variants)

            letter_probs = {}
            all_missing = len(scores.missing) == len(variants)   # A/B/C 가 하나도 후보에 없음
            if not all_missing:
                letter_probs = dict(scores.probs)   # 이미 세 등급 합이 1 이 되도록 정규화된 값

            # [bong][2026-12-08] 로깅 강화: 추출된 A/B/C 확률 로깅
            print(f"[debug]classify_image_with_rules=>추출된 A/B/C 확률 (없는 등급: {scores.missing}, 범위 {scores.coverage*100:.1f}%):")
            for letter in ["A", "B", "C"]:
                prob = letter_probs.get(letter, 0.0)
                print(f"  {letter}: {prob*100:.2f}%")
            print()

            # 11) 가장 높은 확률의 letter 찾기
            if letter_probs:
                best_letter = max(letter_probs, key=letter_probs.get)
                best_grade = LETTER_TO_GRADE.get(best_letter, "open")
                best_code = self.policy.get_code(best_grade)
                confidence = letter_probs.get(best_letter, 0.0)
                
                # probs를 grade 이름으로 변환
                grade_probs = {}
                for letter, grade_name in LETTER_TO_GRADE.items():
                    grade_probs[grade_name] = letter_probs.get(letter, 0.0)
                
                # [bong][2026-12-08] 로깅 강화: 최종 분류 결과 로깅
                print(f"[debug]classify_image_with_rules=>최종 분류 결과:")
                print(f"  best_letter: {best_letter}")
                print(f"  best_grade: {best_grade}")
                print(f"  best_code: {best_code}")
                print(f"  confidence: {confidence*100:.2f}%")
                print(f"  probs: {grade_probs}")
                print()
                
                result["label"] = best_grade
                result["code"] = best_code
                result["confidence"] = round(confidence, 4)
                result["probs"] = grade_probs
            else:
                #==============================================================
                # [bong][2026-12-09] A/B/C 를 못 찾으면 open 이 아니라 실패로 처리 (fail-closed)
                #   => 예전에는 open 100% 로 성공 처리해서, VLM 이 이상한 답을 하면
                #      군사 사진도 '공개'로 저장될 수 있었다. 보안 분류기는 모르면 공개하면 안 된다.
                #   => status=error 로 돌려주면 classify_image() 가 LLM 방식으로 다시 시도하고,
                #      그것도 안 되면 요청 전체를 오류로 돌려준다.
                #==============================================================
                print(f"[warn]classify_image_with_rules=>logprobs에서 A/B/C를 찾지 못함: {top_logprobs_list}")
                result["status"] = "error"
                result["error"] = "VLM 응답의 후보 토큰에 A/B/C 가 없습니다"
        
        except Exception as e:
            result["status"] = "error"
            result["error"] = f"VLM 직접 분류 실패: {e}"
            print(f"[error]classify_image_with_rules=>{e}")
        
        return result
    #------------------------------------------------------------------
    # [bong][2026-12-16] MD-009 : CAD 표제란 확대 그림에서 필드(기관 · 부서 · 도면명 · 도번 · 작성자 · 보안 표시)를 읽는다. (US2)
    # => 등급 판정(첫 토큰 logits)과 따로, 근거 글에 '표제란 판독: …' 을 남기려고 짧게 글을 생성한다.
    #    판독 결과는 등급을 바꾸지 않는다 (VLM 이 잘못 읽을 수 있으므로 근거 참고용).
    # -in : image_b64:str = 표제란 크롭 PNG (base64)
    # -in : mime_type:str = 'image/png'
    # -option : max_tokens:int = 생성 최대 토큰 (default=160, 한 줄 답이면 충분)
    # -out: result:dict = {'status':'success'|'error', 'fields_text':'기관: … / 보안 표시: 대외비' (판독 불가면 ""),
    #                      'field_count':int, 'raw':VLM 원문, 'elapsed_sec':float, 'error':오류 메시지}
    #------------------------------------------------------------------
    def read_titleblock(self, image_b64: str, mime_type: str = "image/png", max_tokens: int = 160) -> Dict:
        assert image_b64, f'image_b64 is empty'
        result = {"status": "success", "fields_text": "", "field_count": 0, "raw": "", "elapsed_sec": 0.0, "error": ""}
        start_time = time.time()

        try:
            # 1) 모델 이름 확인
            self._ensure_vlm_model()

            # 2) 요청 본문 (생각 끔 · 온도 0 → 같은 그림이면 같은 판독)
            body = {
                "model": self.vlm_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": TITLEBLOCK_READ_PROMPT},
                            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_b64}"}},
                        ],
                    }
                ],
                "max_tokens": max_tokens,
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
            }

            # 3) 요청
            response = self._post_json(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)
            choices = response.get("choices", [])
            if not choices:
                raise RuntimeError("VLM 응답에 choices 가 없습니다")
            message = choices[0].get("message", {})
            content = message.get("content") or message.get("reasoning_content") or ""

            # 4) 필드 정리 ('없음' 필드는 뺌)
            fields_text, field_count = parse_titleblock_reading(content)
            result["raw"] = content[:500]
            result["fields_text"] = fields_text
            result["field_count"] = field_count

        except Exception as e:
            result["status"] = "error"
            result["error"] = f"표제란 판독 실패: {e}"
            print(f"[error]read_titleblock=>{e}")

        result["elapsed_sec"] = round(time.time() - start_time, 2)
        return result


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 그림 여러 장을 세로로 이어 붙여 한 장(PNG base64)으로 만든다.
# => VLM 서버가 한 요청에 그림 여러 장을 못 받을 때의 대체 경로 (classify_image_with_rules)
#    가로는 가장 넓은 그림에 맞추고(작은 그림은 왼쪽 정렬, 남는 곳은 흰색), 그림 사이에 회색 줄을 넣는다.
# -in : images:list = [(base64, mime), ...] (1장 이상)
# -out: stitched_b64:str = 이어 붙인 PNG (base64)
#------------------------------------------------------------------
def stitch_images_vertical(images: List[Tuple[str, str]]) -> str:
    assert images, f'images is empty'
    import base64
    import io
    from PIL import Image   # pip install pillow (서버 파이썬에 있음, 2026-12-16 11.3.0)

    separator_px = 8   # 그림 사이 회색 줄 두께

    # 1) 그림 열기
    opened_images = []
    for image_b64, _mime in images:
        image_bytes = base64.b64decode(image_b64)
        opened_images.append(Image.open(io.BytesIO(image_bytes)).convert("RGB"))

    # 2) 캔버스 크기 = 가장 넓은 폭 × 높이 합
    canvas_width = max(image.width for image in opened_images)
    canvas_height = sum(image.height for image in opened_images) + separator_px * (len(opened_images) - 1)
    canvas = Image.new("RGB", (canvas_width, canvas_height), "white")

    # 3) 위에서부터 차례로 붙이기
    current_y = 0
    for index, image in enumerate(opened_images):
        canvas.paste(image, (0, current_y))
        current_y += image.height
        if index < len(opened_images) - 1:
            canvas.paste((160, 160, 160), (0, current_y, canvas_width, current_y + separator_px))
            current_y += separator_px

    # 4) PNG → base64
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")
