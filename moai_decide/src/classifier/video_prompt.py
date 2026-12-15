#----------------------------------------------------------------------
# 동영상 장면 프롬프트 + 통합 텍스트 빌더 (moai_decide Phase 3)
# - 설치 : 없음
# - 실행 : from src.classifier.video_prompt import build_scene_prompt, build_video_text
# - 출처 : moai_decide design.md Phase 3 (3-5 VLM 통합 판정)
#----------------------------------------------------------------------
# 이 모듈은 두 가지 일을 한다:
#   1) VLM 에 장면(또는 모자이크) 이미지를 보내고 설명을 받을 때 쓰는 프롬프트
#   2) VLM 장면 설명 + STT 전사 텍스트 + 음성 특징을 한 덩어리로 합치는 텍스트 빌더
#
# ※ 3단계 판정(화면만/소리만/통합)을 위해 빌더가 세 종류 텍스트를 만든다:
#   - build_visual_text()  : 장면 설명 + 모자이크 설명 (화면만)
#   - build_audio_text()   : STT 전사 + 음성 특징 (소리만)
#   - build_integrated_text() : 화면 + 소리 모두 (통합)
#----------------------------------------------------------------------

from typing import List, Dict


# VLM 시스템 프롬프트 (동영상 장면용)
# => 이미지 분석(vlm_prompt.py)과 역할은 같지만, 동영상 맥락에 맞게 약간 다르게
VLM_SYSTEM_PROMPT = "You are a helpful video scene analysis assistant. Describe video scenes accurately."

# 장면 설명 프롬프트 템플릿
# => VLM 에 한 장면(또는 모자이크) 이미지를 보내고 무엇을 보는지 설명 받기
SCENE_ANALYSIS_PROMPT = """이 동영상 한 장면을 주의 깊게 분석해서 다음을 답변하세요.

1. **장면 설명**: 이 장면에는 무엇이 나오나요? (인물, 배경, 사물, 자막, 화면 글자 등)
   - 사람이 나오면무엇을 하는지 설명하세요.
   - 화면에 자막·텍스트가 있으면 그대로 읽어서 적으세요.
   - 텍스트가 전혀 없다면 시각적 특징(색상, 장소, 상황)을 설명하세요.

2. **개인정보 여부**: 이 장면에 주민등록번호, 계좌번호, 전화번호, 주소, 여권번호 등 개인정보가 보이나요?
   - 개인정보가 있다면 어떤 종류인지 적으세요.
   - 개인정보가 없다면 "없음"이라고만 작성하세요.

**중요**: 각 섹션은 반드시 [설명], [개인정보] 형식으로 시작하세요.

답변 형식:
[설명]
(여기에 장면 설명)

[개인정보]
(여기에 개인정보 종류, 없으면 "없음")"""

# 모자이크 설명 프롬프트
# => 여러 장면을 격자로 붙인 모자이크는 '영상 전체 흐름'을 보여준다
MOSAIC_ANALYSIS_PROMPT = """이 이미지는 한 동영상의 여러 장면을 격자(모자이크)로 이어 붙인 것입니다.
영상 전체를 한눈에 보고 다음을 답변하세요.

1. **전체 영상 설명**: 이 동영상은 전체적으로 어떤 내용인가요? (주제, 장르, 분위기)
2. **개인정보 여부**: 영상 전체에 개인정보(주민등록번호, 계좌번호, 전화번호, 주소 등)가 보이나요?
   - 있다면 종류를 적으세요, 없다면 "없음"이라고만 작성하세요.

**중요**: 각 섹션은 반드시 [설명], [개인정보] 형식으로 시작하세요.

답변 형식:
[설명]
(여기서 전체 영상 설명)

[개인정보]
(여기서 개인정보 종류, 없으면 "없음")"""


#------------------------------------------------------------------
# VLM 시스템 프롬프트 반환 (동영상 장면용)
# -out: system_prompt:str = 시스템 프롬프트
#------------------------------------------------------------------
def get_vlm_system_prompt() -> str:
    """동영상 장면 분석용 VLM 시스템 프롬프트를 반환한다."""
    return VLM_SYSTEM_PROMPT


#------------------------------------------------------------------
# 한 장면 설명용 프롬프트 조립
# -out: prompt:str = VLM 에 보낼 사용자 프롬프트
#------------------------------------------------------------------
def build_scene_prompt() -> str:
    """한 장면 분석용 프롬프트를 반환한다."""
    return SCENE_ANALYSIS_PROMPT


#------------------------------------------------------------------
# 모자이크(전체 영상) 설명용 프롬프트 조립
# -out: prompt:str = VLM 에 보낼 사용자 프롬프트
#------------------------------------------------------------------
def build_mosaic_prompt() -> str:
    """모자이크(전체 영상 흐름) 분석용 프롬프트를 반환한다."""
    return MOSAIC_ANALYSIS_PROMPT


#------------------------------------------------------------------
# VLM 장면 응답에서 [설명], [개인정보] 섹션을 분리한다.
# => vlm_prompt.py 의 parse_image_analysis() 와 같은 형식이지만
#    개인정보 섹션만 따로 뽑는다 (동영상 장면엔 텍스트 추출이 없으므로).
# -in : vlm_response:str = VLM 응답 텍스트
# -out: description:str = 장면 설명 부분
# -out: pii_info:str = 개인정보 부분
#------------------------------------------------------------------
def parse_scene_response(vlm_response: str):
    """VLM 장면 응답에서 [설명], [개인정보]를 분리한다."""
    description = ""
    pii_info = ""

    # 라인별로 훑으며 섹션 마커 감지
    lines = vlm_response.split('\n')
    current_section = ""

    for line in lines:
        line_stripped = line.strip()

        # 섹션 마커 감지
        if '[설명]' in line_stripped or '설명:' in line_stripped:
            current_section = "description"
            continue
        elif '[개인정보]' in line_stripped or '개인정보:' in line_stripped:
            current_section = "pii"
            continue

        # 현재 섹션에 라인 추가
        if current_section == "description":
            description += line + "\n"
        elif current_section == "pii":
            pii_info += line + "\n"

    # 앞뒤 공백 제거
    description = description.strip()
    pii_info = pii_info.strip()

    return description, pii_info


#------------------------------------------------------------------
# STT 전사 세그먼트 목록을 시간순 텍스트 한 덩어리로 합친다.
# => [{'start':0.0,'end':3.6,'text':'...'}, ...] 를
#    "0.0~3.6초: ...\n3.6~7.2초: ..." 형식으로 만든다.
# -in : transcript:list = 워커가 만든 세그먼트 목록
# -option : max_chars:int = 최대 글자 수 (초과하면 앞부분만, default=6000)
# -out: transcript_text:str = 합친 전사 텍스트
#------------------------------------------------------------------
def format_transcript(transcript:list, max_chars:int=6000) -> str:
    """STT 세그먼트를 시간 표시가 붙은 텍스트로 합친다."""
    if not transcript:
        return ""

    parts:list = []
    total_chars:int = 0

    for segment in transcript:
        start = segment.get("start", 0.0)
        end = segment.get("end", 0.0)
        text = segment.get("text", "")
        # 한 줄 형식 : [0.0~3.6초] 텍스트
        line = f"[{start:.1f}~{end:.1f}초] {text}"
        parts.append(line)
        total_chars = total_chars + len(line)

    transcript_text = "\n".join(parts)

    # 최대 글자 수 제한 (초과하면 앞부분만)
    if max_chars > 0 and len(transcript_text) > max_chars:
        transcript_text = transcript_text[:max_chars]

    return transcript_text


#------------------------------------------------------------------
# 음성 특징 dict 를 사람이 읽을 수 있는 텍스트로 바꾼다.
# => {'speech_ratio':0.99,'chars_per_min':200.0,...} 를
#    "말하는 비율: 0.99 (99%), 분당 글자 수: 200.0자, 구간 수: 11개" 로 변환
# -in : speech_features:dict = 워커가 만든 음성 특징
# -out: feature_text:str = 특징 설명 텍스트
#------------------------------------------------------------------
def format_speech_features(speech_features:dict) -> str:
    """음성 특징을 읽기 쉬운 텍스트로 변환한다."""
    if not speech_features:
        return ""

    speech_ratio = speech_features.get("speech_ratio", 0.0)
    chars_per_min = speech_features.get("chars_per_min", 0.0)
    segment_count = speech_features.get("segment_count", 0)
    speech_sec = speech_features.get("speech_sec", 0.0)

    # 비율을 퍼센트로 변환
    ratio_percent = int(speech_ratio * 100)

    feature_text = (
        f"말하는 시간: {speech_sec:.1f}초, "
        f"말하는 비율: {ratio_percent}%, "
        f"분당 글자 수: {chars_per_min:.0f}자, "
        f"전사 구간 수: {segment_count}개"
    )
    return feature_text


#------------------------------------------------------------------
# [화면만] 텍스트 빌더 : 장면 설명 + 모자이크 설명을 합친다.
# => 3단계 판정 중 '화면만' 단계에서 LLM 에 보내는 텍스트
# -in : scene_descriptions:list = 각 장면 설명 문자열 목록
# -in : mosaic_description:str = 모자이크(전체 영상) 설명
# -in : video_title:str = 영상 제목 (있으면 추가)
# -out: visual_text:str = 화면만으로 만든 텍스트
#------------------------------------------------------------------
def build_visual_text(scene_descriptions:List[str], mosaic_description:str="", video_title:str="") -> str:
    """화면(장면+모자이크)만으로 분류용 텍스트를 만든다."""
    parts:list = []

    # 영상 제목이 있으면 첫 줄에 추가
    if video_title:
        parts.append(f"영상 제목: {video_title}")

    # 모자이크(전체 흐름) 설명
    if mosaic_description:
        parts.append(f"전체 영상 흐름: {mosaic_description}")

    # 각 장면 설명 (번호 붙여서)
    for index, description in enumerate(scene_descriptions):
        if description:
            parts.append(f"장면 {index + 1}: {description}")

    visual_text = "\n".join(parts)
    return visual_text


#------------------------------------------------------------------
# [소리만] 텍스트 빌더 : STT 전사 + 음성 특징을 합친다.
# => 3단계 판정 중 '소리만' 단계에서 LLM 에 보내는 텍스트
# -in : transcript:list = STT 세그먼트 목록
# -in : speech_features:dict = 음성 특징
# -option : max_chars:int = 전사 텍스트 최대 글자 수 (default=6000)
# -out: audio_text:str = 소리만으로 만든 텍스트
#------------------------------------------------------------------
def build_audio_text(transcript:list, speech_features:dict, max_chars:int=6000) -> str:
    """소리(STT 전사+음성 특징)만으로 분류용 텍스트를 만든다."""
    parts:list = []

    # 음성 특징 (말하는 비율 등)
    feature_text = format_speech_features(speech_features=speech_features)
    if feature_text:
        parts.append(f"음성 특징: {feature_text}")

    # STT 전사 텍스트
    transcript_text = format_transcript(transcript=transcript, max_chars=max_chars)
    if transcript_text:
        parts.append(f"대사/내레이션:\n{transcript_text}")

    audio_text = "\n".join(parts)
    return audio_text


#------------------------------------------------------------------
# [통합] 텍스트 빌더 : 화면(장면+모자이크) + 소리(전사+특징) 모두 합친다.
# => 3단계 판정 중 '통합' 단계(최종 판정)에서 LLM 에 보내는 텍스트
# -in : scene_descriptions:list = 각 장면 설명 목록
# -in : mosaic_description:str = 모자이크 설명
# -in : transcript:list = STT 세그먼트 목록
# -in : speech_features:dict = 음성 특징
# -in : video_title:str = 영상 제목
# -option : max_chars:int = 전사 텍스트 최대 글자 수 (default=6000)
# -out: integrated_text:str = 통합 텍스트
#------------------------------------------------------------------
def build_integrated_text(scene_descriptions:List[str], mosaic_description:str="",
                          transcript:list=None, speech_features:dict=None,
                          video_title:str="", max_chars:int=6000) -> str:
    """화면+소리 모두를 합친 통합 분류용 텍스트를 만든다."""
    # 기본값 처리 (None 이면 빈 목록/dict)
    if transcript is None:
        transcript = []
    if speech_features is None:
        speech_features = {}

    parts:list = []

    # 1) 영상 제목
    if video_title:
        parts.append(f"영상 제목: {video_title}")

    # 2) 화면 : 모자이크 설명 + 각 장면 설명
    if mosaic_description:
        parts.append(f"[전체 영상 흐름] {mosaic_description}")

    for index, description in enumerate(scene_descriptions):
        if description:
            parts.append(f"[장면 {index + 1}] {description}")

    # 3) 소리 : 음성 특징 + STT 전사
    feature_text = format_speech_features(speech_features=speech_features)
    if feature_text:
        parts.append(f"[음성 특징] {feature_text}")

    transcript_text = format_transcript(transcript=transcript, max_chars=max_chars)
    if transcript_text:
        parts.append(f"[대사/내레이션]\n{transcript_text}")

    integrated_text = "\n".join(parts)
    return integrated_text