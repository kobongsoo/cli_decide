#----------------------------------------------------------------------
# 동영상 분류기 (moai_decide Phase 3)
# - 설치 : pip install requests
# - 실행 : from src.classifier.video_classifier import VideoClassifier
# - 출처 : moai_decide design.md Phase 3 (3-5 VLM 통합 판정)
#----------------------------------------------------------------------
# 동작 방식 (3단계 판정):
#   1) VLM(Qwen4.0, 포트 8085)으로 각 장면 + 모자이크 설명 받기
#   2) 3단계로 LLM(포트 8082) logits 분류 :
#      - 화면만 : 장면 설명 + 모자이크 설명 → C/S/O
#      - 소리만 : STT 전사 + 음성 특징 → C/S/O
#      - 통합   : 화면 + 소리 모두 → C/S/O (최종 판정)
#   3) 개인정보 감지 시 등급 상향 (open → secure)
#
#   ※ LLM logits 분류는 logits.py의 first_token()을,
#     VLM 호출은 vlm_classifier.py의 패턴을 각각 재활용한다.
#----------------------------------------------------------------------

import os
import json
import time
import base64
import urllib.request
import urllib.error
from typing import Optional, Dict, List, Tuple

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
from src.classifier.video_prompt import (
    get_vlm_system_prompt,
    build_scene_prompt,
    build_mosaic_prompt,
    parse_scene_response,
    build_visual_text,
    build_audio_text,
    build_integrated_text,
)
# [bong][2026-12-09] 글 분류 공통 함수 (L3)
from src.classifier.llm_classifier import run_cso_logits
from src.classifier.logits import DEFAULT_BIAS
from src.classifier.vlm_prompt import adjust_label_for_pii
# [bong][2026-12-09] 세 판정 중 가장 엄격한 등급을 고르기 위한 우선순위 (C=3 > S=2 > O=1)
from src.policy.policy_loader import GRADE_PRIORITY
from src.policy.policy_version import note_model_call   # [bong][2026-12-16] MD-006 모델 호출 기록

# 등급 letter → grade 이름 매핑 (vlm_classifier.py와 동일)
GRADE_LETTERS = ["A", "B", "C"]
LETTER_TO_GRADE = dict(zip(GRADE_LETTERS, ["critical", "secure", "open"]))
# grade 이름 → letter 매핑
GRADE_TO_LETTER = {"critical": "A", "secure": "B", "open": "C"}
# [bong][2026-12-09] grade 이름 → 등급 코드 (GRADE_PRIORITY 조회용)
GRADE_TO_CODE = {"critical": "C", "secure": "S", "open": "O"}

# [bong][2026-12-09] LLM 에 넣을 글의 기본 최대 글자 수 (서버는 MAX_DOC_CHARS*4 = 6000 을 넘김)
DEFAULT_MAX_TEXT_CHARS = 6000


#######################################################################################################
class VideoClassifier:
    """동영상을 VLM 장면 설명 + LLM logits 로 C/S/O 등급을 판정한다.

    3단계 판정:
      - classify_visual()  : 화면만 (장면+모자이크 설명)
      - classify_audio()   : 소리만 (STT 전사+음성 특징)
      - classify_integrated(): 화면+소리 통합 (최종)
    """

    def __init__(self, policy: Dict, vlm_base_url: str = "http://localhost:8085",
                 llm_base_url: str = "http://localhost:8082",
                 vlm_model: str = "", llm_model: str = "",
                 timeout: float = 120.0):
        """
        -in : policy:dict = C/S/O 정책 (cso_policy.yaml 로드 결과)
        -in : vlm_base_url:str = VLM 서버 URL (default='http://localhost:8085')
        -in : llm_base_url:str = LLM 서버 URL (default='http://localhost:8082')
        -in : vlm_model:str = VLM 모델 이름 (빈 문자열이면 자동 감지)
        -in : llm_model:str = LLM 모델 이름 (빈 문자열이면 자동 감지)
        -option : timeout:float = 요청 타임아웃 (초, default=120.0)
        """
        # 정책 저장
        self.policy = policy
        # CsoPolicy는 dict가 아니라 객체이므로 속성 접근 사용
        self.labels = getattr(policy, 'labels', {})

        # VLM 서버 설정
        self.vlm_base_url = vlm_base_url
        self.vlm_model = vlm_model
        self.timeout = timeout

        # LLM 서버 설정
        self.llm_base_url = llm_base_url
        self.llm_model = llm_model

        # Vocab 초기화 (LLM용) — 지연 초기화
        self.vocab: Optional[Vocab] = None
        if llm_model:
            vocab_path = find_vocab(llm_model)
            self.vocab = Vocab(vocab_path)

    #=================================================================================================
    # VLM 호출 도우미
    #=================================================================================================

    #------------------------------------------------------------------
    # JSON POST 요청을 보내고 응답 dict 를 반환한다.
    # => vlm_classifier.py의 _post_json()과 동일한 패턴
    # -in : url:str = 요청 URL
    # -in : body:dict = 요청 본문
    # -in : timeout:float = 타임아웃
    # -out: dict = JSON 응답
    #------------------------------------------------------------------
    def _post_json(self, url: str, body: Dict, timeout: float) -> Dict:
        """JSON POST 요청을 보내고 응답 dict 를 반환한다."""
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
    # 이미지 파일 경로를 읽고 base64 data URI 를 만들어 반환한다.
    # -in : image_path:str = 이미지 파일 절대 경로
    # -out: data_uri:str = 'data:image/jpeg;base64,...' 형식 문자열
    #------------------------------------------------------------------
    def _image_to_data_uri(self, image_path: str) -> str:
        """이미지 파일을 읽어 base64 data URI 로 변환한다."""
        with open(image_path, 'rb') as f:
            image_bytes = f.read()
        image_b64 = base64.b64encode(image_bytes).decode('utf-8')
        return f"data:image/jpeg;base64,{image_b64}"

    #------------------------------------------------------------------
    # VLM 에 이미지를 보내고 [설명], [개인정보] 응답을 받는다.
    # => 한 장면 또는 모자이크 하나를 분석할 때 쓴다.
    # -in : image_path:str = 이미지 파일 경로
    # -in : prompt:str = 사용자 프롬프트 (장면용 or 모자이크용)
    # -out: description:str = 장면/모자이크 설명
    # -out: pii_info:str = 개인정보 관련 텍스트
    #------------------------------------------------------------------
    def _analyze_image(self, image_path: str, prompt: str) -> Tuple[str, str]:
        """VLM 에 이미지를 보내고 설명 + 개인정보 응답을 받는다."""
        # 1) VLM 모델 확인 (자동 감지)
        if not self.vlm_model:
            try:
                self.vlm_model = loaded_model(self.vlm_base_url)
            except Exception:
                self.vlm_model = "qwen4-35b-a3b"  # 기본값

        # 2) 이미지를 data URI 로 변환
        data_uri = self._image_to_data_uri(image_path)

        # 3) VLM 요청 본문 조립
        system_prompt = get_vlm_system_prompt()
        body = {
            "model": self.vlm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}}
                    ]
                }
            ],
            "max_tokens": 500,
            "temperature": 0.1,
            "stream": False
        }

        # 4) VLM 요청
        data = self._post_json(f"{self.vlm_base_url}/v1/chat/completions", body, self.timeout)

        # 5) 응답 파싱
        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError(f"VLM 응답에 choices가 없습니다: {data}")

        message = choices[0].get("message", {})
        # Qwen4.0은 reasoning_content 에 실제 답변이 있는 경우가 많음
        content = message.get("content") or message.get("reasoning_content") or ""

        # 6) [설명], [개인정보] 섹션 분리
        description, pii_info = parse_scene_response(content)

        return description, pii_info

    #=================================================================================================
    # LLM logits 분류 도우미 (vlm_classifier.py의 classify_text() 패턴 재활용)
    #=================================================================================================

    #------------------------------------------------------------------
    # 텍스트를 LLM logits 로 분류해서 C/S/O 확률을 반환한다.
    # => vlm_classifier.py의 classify_text()와 동일한 로직
    # -in : text:str = 분류할 텍스트
    # -option : max_chars:int = LLM 에 넣을 최대 글자 수 (default=6000, [bong][2026-12-09] 추가)
    #   => 예전에는 안에서 text[:1500] 으로 고정 자르기를 해서, 서버가 max_chars=6000 으로 만든 통합 글의
    #      뒤쪽(대사·음성 특징)이 판정에 전혀 들어가지 않았다. (M2)
    # -out: result:dict = {best_letter, best_grade, best_code, probs, confidence}
    #------------------------------------------------------------------
    def _classify_text(self, text: str, max_chars: int = DEFAULT_MAX_TEXT_CHARS) -> Dict:
        """텍스트를 LLM logits 로 분류해서 C/S/O 확률을 반환한다."""
        # 1) LLM 모델 확인
        if not self.llm_model:
            try:
                self.llm_model = loaded_model(self.llm_base_url)
            except Exception:
                raise RuntimeError("LLM 모델 이름을 설정하거나 서버에서 자동 감지할 수 없습니다.")

        # 2) Vocab 초기화 (지연 초기화)
        if self.vocab is None and self.llm_model:
            vocab_path = find_vocab(self.llm_model)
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
            max_chars=max_chars, timeout=self.timeout,
        )

        # 예전 반환 형식(best_*) 유지 => 호출하는 곳을 바꾸지 않기 위해
        return {
            "best_letter": common["letter"],
            "best_grade": common["grade"],
            "best_code": common["code"],
            "probs": common["probs"],
            "confidence": common["confidence"],
        }

    #=================================================================================================
    # 3단계 판정 메서드
    #=================================================================================================

    #------------------------------------------------------------------
    # [화면만] 장면 설명 + 모자이크 설명으로 C/S/O 판정
    # => VLM 으로 각 장면을 설명받은 뒤, 그 설명만으로 LLM logits 분류
    # -in : scene_descriptions:list = 각 장면 설명 문자열 목록
    # -in : mosaic_description:str = 모자이크(전체 영상) 설명
    # -in : video_title:str = 영상 제목
    # -out: result:dict = {grade, code, confidence, probs}
    #------------------------------------------------------------------
    def classify_visual(self, scene_descriptions: List[str],
                        mosaic_description: str = "", video_title: str = "") -> Dict:
        """화면(장면+모자이크)만으로 C/S/O 판정한다."""
        # 화면만 텍스트 조립
        visual_text = build_visual_text(
            scene_descriptions=scene_descriptions,
            mosaic_description=mosaic_description,
            video_title=video_title,
        )

        # 텍스트가 비어있으면 open 처리
        if not visual_text or not visual_text.strip():
            return {
                "grade": "open",
                "code": "O",
                "confidence": 1.0,
                "probs": {"critical": 0.0, "secure": 0.0, "open": 1.0},
            }

        # LLM logits 분류
        result = self._classify_text(visual_text)
        return {
            "grade": result["best_grade"],
            "code": result["best_code"],
            "confidence": result["confidence"],
            "probs": result["probs"],
        }

    #------------------------------------------------------------------
    # [소리만] STT 전사 + 음성 특징으로 C/S/O 판정
    # -in : transcript:list = STT 세그먼트 목록
    # -in : speech_features:dict = 음성 특징
    # -option : max_chars:int = 전사 텍스트 최대 글자 수 (default=6000)
    # -out: result:dict = {grade, code, confidence, probs}
    #------------------------------------------------------------------
    def classify_audio(self, transcript: List[dict], speech_features: dict,
                       max_chars: int = 6000) -> Dict:
        """소리(STT 전사+음성 특징)만으로 C/S/O 판정한다."""
        # 소리만 텍스트 조립
        audio_text = build_audio_text(
            transcript=transcript,
            speech_features=speech_features,
            max_chars=max_chars,
        )

        # 텍스트가 비어있으면 (STT 결과 없음) open 처리
        if not audio_text or not audio_text.strip():
            return {
                "grade": "open",
                "code": "O",
                "confidence": 1.0,
                "probs": {"critical": 0.0, "secure": 0.0, "open": 1.0},
            }

        # LLM logits 분류
        result = self._classify_text(audio_text, max_chars=max_chars)   # [bong][2026-12-09] max_chars 전달 (M2)
        return {
            "grade": result["best_grade"],
            "code": result["best_code"],
            "confidence": result["confidence"],
            "probs": result["probs"],
        }

    #------------------------------------------------------------------
    # [통합] 화면 + 소리 모두로 C/S/O 판정 (최종 판정)
    # -in : scene_descriptions:list = 각 장면 설명 목록
    # -in : mosaic_description:str = 모자이크 설명
    # -in : transcript:list = STT 세그먼트 목록
    # -in : speech_features:dict = 음성 특징
    # -in : video_title:str = 영상 제목
    # -option : max_chars:int = 전사 텍스트 최대 글자 수 (default=6000)
    # -out: result:dict = {grade, code, confidence, probs}
    #------------------------------------------------------------------
    def classify_integrated(self, scene_descriptions: List[str],
                            mosaic_description: str = "",
                            transcript: List[dict] = None,
                            speech_features: dict = None,
                            video_title: str = "",
                            max_chars: int = 6000) -> Dict:
        """화면+소리 통합으로 C/S/O 판정한다 (최종)."""
        # 통합 텍스트 조립
        integrated_text = build_integrated_text(
            scene_descriptions=scene_descriptions,
            mosaic_description=mosaic_description,
            transcript=transcript,
            speech_features=speech_features,
            video_title=video_title,
            max_chars=max_chars,
        )

        # 텍스트가 비어있으면 open 처리
        if not integrated_text or not integrated_text.strip():
            return {
                "grade": "open",
                "code": "O",
                "confidence": 1.0,
                "probs": {"critical": 0.0, "secure": 0.0, "open": 1.0},
            }

        # LLM logits 분류
        result = self._classify_text(integrated_text, max_chars=max_chars)   # [bong][2026-12-09] max_chars 전달 (M2)
        return {
            "grade": result["best_grade"],
            "code": result["best_code"],
            "confidence": result["confidence"],
            "probs": result["probs"],
        }

    #=================================================================================================
    # 전체 파이프라인 (VLM 장면 설명 → 3단계 판정 → 개인정보 상향)
    #=================================================================================================

    #------------------------------------------------------------------
    # 화면만 · 소리만 · 통합 판정 중 가장 엄격한(높은) 등급의 판정을 고른다.
    # [bong][2026-12-09] 새로 추가 (M3)
    # -in : result:dict = classify_video() 진행 중 결과 ('visual', 'audio', 'integrated' 키 사용)
    # -out: source:str = 고른 판정 이름 ('integrated' | 'visual' | 'audio')
    # -out: judgment:dict = 고른 판정 {grade, code, confidence, probs}
    #------------------------------------------------------------------
    def _pick_strictest(self, result: dict):
        # 통합 판정을 기본값으로 둠 (등급이 같으면 통합이 이김)
        best_source = "integrated"
        best_judgment = result.get("integrated", {})
        best_code = GRADE_TO_CODE.get(best_judgment.get("grade", "open"), "O")
        best_priority = GRADE_PRIORITY.get(best_code, 0)

        # 화면만 → 소리만 순서로 비교
        for source in ["visual", "audio"]:
            judgment = result.get(source, {})
            grade = judgment.get("grade", "")
            if grade not in GRADE_TO_CODE:
                continue   # 실패(failed) 또는 빈 판정은 제외

            priority = GRADE_PRIORITY.get(GRADE_TO_CODE[grade], 0)
            if priority > best_priority:   # 더 엄격할 때만 바꿈 (같으면 기존 유지)
                best_source = source
                best_judgment = judgment
                best_priority = priority

        return best_source, best_judgment

    #------------------------------------------------------------------
    # 동영상 추출 결과를 받아서 전체 분류를 수행한다.
    # => extract_video() 가 돌려준 dict 를 입력으로 받는다.
    # -in : extract_result:dict = video_extractor.extract_video() 결과
    # -option : max_chars:int = 전사 텍스트 최대 글자 수 (default=6000)
    # -out: result:dict = {
    #         'status', 'error',
    #         'scene_descriptions':[{index,time,description,pii},...],
    #         'mosaic_description':str,
    #         'visual':{...}, 'audio':{...}, 'integrated':{...},
    #         'final_grade':str, 'final_code':str,
    #         'final_confidence':float, 'final_probs':dict,
    #       }
    #------------------------------------------------------------------
    def classify_video(self, extract_result: dict, max_chars: int = DEFAULT_MAX_TEXT_CHARS) -> Dict:
        """동영상 추출 결과를 받아서 전체 분류를 수행한다."""
        result: Dict = {
            "status": "success",
            "error": None,
            "scene_descriptions": [],
            "mosaic_description": "",
            "visual": {},
            "audio": {},
            "integrated": {},
            "final_grade": "open",
            "final_code": "O",
            "final_confidence": 0.0,
            "final_probs": {},
        }

        # 1) 추출 결과에서 필요한 데이터 뽑기
        scenes = extract_result.get("scenes", [])
        mosaic_path = extract_result.get("mosaic_path", "")
        transcript = extract_result.get("transcript", [])
        speech_features = extract_result.get("speech_features", {})
        video_info = extract_result.get("video", {})
        video_title = video_info.get("title", "")

        # 2) VLM 으로 각 장면 설명 + 개인정보 감지
        scene_prompt = build_scene_prompt()
        scene_descriptions: List[str] = []
        scene_details: List[dict] = []
        all_pii_info: List[str] = []   # 모든 장면의 개인정보 정보 모음

        for scene in scenes:
            scene_path = scene.get("path", "")
            scene_index = scene.get("index", 0)
            scene_time = scene.get("time", 0.0)

            if not scene_path or not os.path.exists(scene_path):
                print(f"[warn]classify_video=>장면 파일 없음: {scene_path}")
                continue

            try:
                # VLM 으로 장면 설명 받기
                description, pii_info = self._analyze_image(scene_path, scene_prompt)
                scene_descriptions.append(description)
                all_pii_info.append(pii_info)

                scene_details.append({
                    "index": scene_index,
                    "time": scene_time,
                    "description": description,
                    "pii": pii_info,
                })
                print(f"*장면 {scene_index} 설명 완료 ({len(description)}자)")

            except Exception as e:
                print(f"[error]classify_video=>장면 {scene_index} VLM 실패: {e}")
                # VLM 실패해도 빈 설명으로 계속 진행
                scene_descriptions.append("")
                scene_details.append({
                    "index": scene_index,
                    "time": scene_time,
                    "description": "",
                    "pii": "",
                })

        result["scene_descriptions"] = scene_details

        # 3) VLM 으로 모자이크(전체 영상) 설명 받기
        mosaic_description = ""
        if mosaic_path and os.path.exists(mosaic_path):
            try:
                mosaic_prompt = build_mosaic_prompt()
                mosaic_description, mosaic_pii = self._analyze_image(mosaic_path, mosaic_prompt)
                all_pii_info.append(mosaic_pii)
                result["mosaic_description"] = mosaic_description
                print(f"*모자이크 설명 완료 ({len(mosaic_description)}자)")
            except Exception as e:
                print(f"[error]classify_video=>모자이크 VLM 실패: {e}")
        else:
            print(f"*모자이크 없음 (스킵)")

        #==============================================================
        # [bong][2026-12-09] 판정에 쓸 재료가 하나도 없으면 오류로 돌려줌 (fail-closed)
        #   => 장면 VLM 이 전부 실패하고 모자이크·대사도 없으면, 예전에는 제목만으로(또는 빈 글로)
        #      판정해서 'open' 이 나갔다. 내용을 못 봤으면 공개로 판정하면 안 된다.
        #==============================================================
        described_scene_count:int = 0   # 설명을 받은 장면 수
        for scene_description in scene_descriptions:
            if scene_description.strip():
                described_scene_count += 1

        has_scene_text = described_scene_count > 0                  # 장면 설명이 하나라도 있는지
        has_mosaic_text = bool(mosaic_description.strip())         # 모자이크 설명이 있는지
        has_transcript = len(transcript) > 0                       # STT 대사가 있는지

        if not has_scene_text and not has_mosaic_text and not has_transcript:
            result["status"] = "error"
            result["error"] = "장면·모자이크 설명과 대사를 하나도 얻지 못해 등급을 판정할 수 없습니다 (VLM 서버 확인 필요)"
            return result

        # 4) 3단계 판정
        # 4-1) 화면만
        try:
            visual_result = self.classify_visual(
                scene_descriptions=scene_descriptions,
                mosaic_description=mosaic_description,
                video_title=video_title,
            )
            result["visual"] = visual_result
            print(f"*[화면만] 판정: {visual_result['grade']} ({visual_result['confidence']*100:.1f}%)")
        except Exception as e:
            print(f"[error]classify_video=>화면만 판정 실패: {e}")
            # [bong][2026-12-09] 실패를 open 으로 표시하지 않고 failed 로 표시 (참고용 판정이라 최종 등급에는 영향 없음)
            result["visual"] = {"grade": "failed", "code": "", "confidence": 0.0, "probs": {}}

        # 4-2) 소리만
        try:
            audio_result = self.classify_audio(
                transcript=transcript,
                speech_features=speech_features,
                max_chars=max_chars,
            )
            result["audio"] = audio_result
            print(f"*[소리만] 판정: {audio_result['grade']} ({audio_result['confidence']*100:.1f}%)")
        except Exception as e:
            print(f"[error]classify_video=>소리만 판정 실패: {e}")
            # [bong][2026-12-09] 실패를 open 으로 표시하지 않고 failed 로 표시 (참고용 판정이라 최종 등급에는 영향 없음)
            result["audio"] = {"grade": "failed", "code": "", "confidence": 0.0, "probs": {}}

        # 4-3) 통합 (최종)
        try:
            integrated_result = self.classify_integrated(
                scene_descriptions=scene_descriptions,
                mosaic_description=mosaic_description,
                transcript=transcript,
                speech_features=speech_features,
                video_title=video_title,
                max_chars=max_chars,
            )
            result["integrated"] = integrated_result
            print(f"*[통합] 판정: {integrated_result['grade']} ({integrated_result['confidence']*100:.1f}%)")
        except Exception as e:
            #==============================================================
            # [bong][2026-12-09] 통합(최종) 판정이 실패하면 open 이 아니라 오류로 돌려줌 (fail-closed)
            #   => 예전에는 open 으로 채우고 status=success 로 나가서,
            #      LLM 서버(8082)가 꺼져 있으면 모든 동영상이 '공개'로 저장됐다.
            #==============================================================
            print(f"[error]classify_video=>통합 판정 실패: {e}")
            result["status"] = "error"
            result["error"] = f"통합 판정 실패 (LLM 서버 확인 필요): {e}"
            return result

        #==============================================================
        # 5) 최종 등급 = 화면만 · 소리만 · 통합 중 가장 엄격한 등급
        # [bong][2026-12-09] 예전에는 통합 판정만 썼다 (M3)
        #   => 화면만 판정이 critical(예: 군사 장비가 보임)이어도 통합이 open 이면 open 으로 나갔다.
        #   => 보안 분류는 '놓치는 것'이 '과하게 막는 것'보다 위험하므로, 세 판정 중 가장 높은 등급을 고른다.
        #   => 실패(failed)한 판정은 제외한다. 등급이 같으면 통합 판정을 우선한다.
        #==============================================================
        final_source, final_judgment = self._pick_strictest(result=result)
        final_grade = final_judgment.get("grade", "open")
        final_code = final_judgment.get("code", "O")
        final_confidence = final_judgment.get("confidence", 0.0)
        final_probs = final_judgment.get("probs", {})
        result["final_source"] = final_source   # 'integrated' | 'visual' | 'audio' (어느 판정에서 최종 등급이 나왔는지)
        if final_source != "integrated":
            print(f"*최종 등급을 {final_source} 판정에서 가져옴: 통합 {result['integrated'].get('grade')} → {final_grade}")

        # 6) 개인정보 감지 시 등급 상향
        # => 장면/모자이크 VLM 응답에서 개인정보가 감지되면 open → secure 로 올림
        pii_keywords = getattr(self.policy, 'pii_keywords', None)
        # [bong][2026-12-09] '없음' 이 한 글자라도 들어간 장면 응답을 통째로 버리던 것을 고침
        #   => 예) '주민등록번호 보임, 계좌번호는 없음' 장면이 버려져 개인정보를 놓쳤다.
        #   => 비어 있지 않은 응답은 모두 줄바꿈으로 이어 붙이고, 부정 판단은 adjust_label_for_pii() 가 조각 단위로 한다.
        non_empty_pii_list:list = []
        for pii_text in all_pii_info:
            if pii_text and pii_text.strip():
                non_empty_pii_list.append(pii_text.strip())
        combined_pii = "\n".join(non_empty_pii_list)
        if combined_pii:
            adjusted_label = adjust_label_for_pii(combined_pii, final_grade, pii_keywords)
            if adjusted_label != final_grade:
                print(f"*개인정보 감지 → 등급 상향: {final_grade} → {adjusted_label}")
                final_grade = adjusted_label
                # code 도 업데이트
                if hasattr(self.policy, 'get_code'):
                    final_code = self.policy.get_code(final_grade)
                result["pii_adjusted"] = True
                result["adjustment_reason"] = f"개인정보 감지: {combined_pii[:100]}"

        result["final_grade"] = final_grade
        result["final_code"] = final_code
        result["final_confidence"] = final_confidence
        result["final_probs"] = final_probs

        return result