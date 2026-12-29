#----------------------------------------------------------------------
# 긴 문서 구간 판정 — 전체 글을 구간으로 나눔 → 구간마다 LLM C/S/O 판정 → 최고 등급 · noisy-OR 확률 (MD-026)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.classifier.text_chunk_judge import merge_doc_chunk_settings, judge_document
# - 출처 : cli_decide/specs/MD-026-long-doc-chunk-judge (spec FR-001 ~ FR-010, plan '판정 흐름')
#----------------------------------------------------------------------
# 왜 이렇게 판정하나:
#   => 문서 판정은 앞 LIMITS.MAX_DOC_CHARS(1,500자)만 본다. 뒤쪽 부록 · 첨부 표의 C/S 내용을 놓친다 (과소 분류 = 유출).
#   => 그래서 전체 글을 블록(없으면 문단 · 줄 · 문장) 경계로 나눠 구간마다 '같은 함수'(classify_with_rationale)로 판정한다.
#   => 최종 등급 = 구간 중 최고 등급, 확률 = noisy-OR — 음성(MD-017) · 압축(MD-011)과 같은 규칙.
#   => [bong][2026-12-22] 1,500자 이하 짧은 문서도 CHUNK_CHARS(150자)를 넘으면 나눈다 (SPLIT_SHORT_DOCS=true).
#      공개 글에 민감 문단 하나가 섞이면 짧은 글도 O 로 나왔기 때문 (합성 20건 모두 놓침).
#   => [bong][2026-12-22] 늘 '기준 판정'(끔과 똑같이 앞 1,500자를 한 번에 봄)을 함께 한다 → 끔보다 등급이 낮아지는 일이 없다.
#   => [bong][2026-12-22] 구간은 '민감할 확률'(1 − P(O))이 RAISE_MIN_P 이상일 때만 등급 · 확률에 넣는다.
#      300자만 떼어 보면 공개 규정 · 행정문서도 S · C 로 나오기 때문 (실제 공개 짧은 문서 141건 중 59건 오탐).
#      문턱에 못 미친 S · C 구간은 근거에 개수만 적는다 (document.weak_chunk_count). 확실한 구간이 없으면 결과는 끔과 같다.
#      SPLIT_SHORT_DOCS=false 면 예전처럼 통째로 한 번만 (켬 · 끔의 등급 · 확률이 같음).
#   => 구간 하나라도 LLM 오류면 문서 전체를 실패로 한다 (부분 결과로 등급을 내지 않음).
#
# 글을 남기지 않는 규칙 (SC-005):
#   => document 칸에는 위치 · 등급 · 확률만 있다. 발췌(excerpt)는 INCLUDE_EXCERPT=true 일 때 '응답' 에만 있고,
#      DB 에 쓰기 전에 without_excerpt() 로 뺀다. 로그에도 글을 찍지 않는다.
#----------------------------------------------------------------------
# 호출 예시
# chunk_settings = merge_doc_chunk_settings(settings.get("DOC_CHUNK"))
# judged, error = judge_document(extraction_stats=stats, llm_classifier=classifier, chunk_settings=chunk_settings,
#                                max_doc_chars=1500, max_pages=200)
# => judged = {"grade":"secure", "code":"S", "confidence":0.93, "probs":{...}, "rationale":{...},
#              "document":{"chunk_count":21, "deciding_chunk":{...}, "chunks":[...], ...}, "judged_text":"결정 구간 글"}
#----------------------------------------------------------------------

from typing import Optional

from src.classifier.chunk_common import pick_deciding_chunk
from src.classifier.form_chunk_filter import is_form_only   # [bong][2026-12-22] 결재란 · 빈 서식 빼기
from src.policy.policy_loader import active_profile   # [bong][2026-12-24] MD-028
from src.policy.policy_loader import build_grade_detail, build_policy_reason
from src.server.container_merge import combine_noisy_or, combined_to_probs

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
COMPONENT_NAME = "doc_chunk_settings"   # 정책 지문(MD-006) 구성 요소 이름
MAX_KEYWORDS = 10                       # 근거 키워드 최대 개수 (문서 · 음성 판정과 같게)
EXCERPT_CHARS = 200                     # 발췌 글자 수 (결정 구간 앞부분)
SENTENCE_END_CHARS = ".?!。？！"        # 문장 끝 글자 (음성 구간 나누기와 같음)

# settings.yaml DOC_CHUNK 에 빠진 키를 채울 기본값
DEFAULT_DOC_CHUNK_SETTINGS:dict = {
    "ENABLED": False,            # 기본 꺼짐 (측정 뒤 사용자 확인을 받아 켬)
    "CHUNK_CHARS": 150,          # [bong][2026-12-22] 측정으로 600 → 300 → 150 : 구간 최대 글자 수 (LIMITS.MAX_DOC_CHARS 보다 크면 그 값으로 낮춤)
    "SPLIT_SHORT_DOCS": True,    # [bong][2026-12-22] LIMITS.MAX_DOC_CHARS 이하 글도 CHUNK_CHARS 를 넘으면 나눔 (통째 판정도 함께)
    "RAISE_MIN_P": 0.9998,       # [bong][2026-12-22] 구간의 1 − P(O) 가 이 값 이상일 때만 등급을 올림 (0 = 문턱 없음)
    "SKIP_FORM_CHUNKS": True,    # [bong][2026-12-22] 결재란 표 · 빈 서식 구간은 판정하지 않음 (form_chunk_filter)
    "OVERLAP_BLOCKS": 1,         # 다음 구간 앞에 겹칠 앞 구간의 조각(블록 · 문단) 수 (0 = 겹치지 않음)
    "OVERLAP_MAX_CHARS": 100,    # 겹치는 글자 수 상한 (블록이 길면 끝부분 이만큼만 → 판정 수가 두 배로 늘지 않게)
    "MAX_CHUNKS": 320,           # [bong][2026-12-22] 100 → 200 → 320 (150자면 3만 자 문서가 약 300개) : 한 문서에서 판정할 구간 상한 (0 이하 = 제한 없음)
    "MAX_PAGES": 200,            # 읽을 쪽 상한 (0 이하 = 제한 없음)
    "EARLY_STOP_ON_C": True,     # C 구간이 나오면 나머지는 판정하지 않음 (더 높은 등급이 없으므로)
    "COMBINE_MIN_P": 0.02,       # noisy-OR 에서 이보다 작은 확률은 뺌
    "INCLUDE_EXCERPT": False,    # true 면 응답에만 결정 구간 앞 200자
}
# 판정 결과를 바꾸는 값만 정책 지문에 넣는다 (발췌는 보여 주기만 하므로 뺌)
FINGERPRINT_KEYS:list = ["CHUNK_CHARS", "SPLIT_SHORT_DOCS", "RAISE_MIN_P", "SKIP_FORM_CHUNKS", "OVERLAP_BLOCKS", "OVERLAP_MAX_CHARS", "MAX_CHUNKS", "MAX_PAGES",
                         "EARLY_STOP_ON_C", "COMBINE_MIN_P"]


#######################################################################################################
# 1) 설정
#######################################################################################################

#------------------------------------------------------------------
# DOC_CHUNK 설정에 빠진 키를 기본값으로 채운 새 dict 를 돌려준다.
# -in : section:dict = settings.yaml 의 DOC_CHUNK 절 (None 이어도 됨)
# -out: merged:dict = 모든 키가 있는 설정 (숫자는 int · float 로 바꿈)
#------------------------------------------------------------------
def merge_doc_chunk_settings(section:Optional[dict]) -> dict:
    merged:dict = dict(DEFAULT_DOC_CHUNK_SETTINGS)
    if section:
        for key, value in section.items():
            if value is not None:
                merged[key] = value

    # 숫자 정리 ('600' 처럼 글자로 적어도 되게)
    for key in ["CHUNK_CHARS", "OVERLAP_BLOCKS", "OVERLAP_MAX_CHARS", "MAX_CHUNKS", "MAX_PAGES"]:
        merged[key] = int(merged[key])
    merged["COMBINE_MIN_P"] = float(merged["COMBINE_MIN_P"])
    merged["RAISE_MIN_P"] = float(merged["RAISE_MIN_P"])

    # 구간 크기가 0 이하면 판정할 수 없으므로 기본값으로
    if merged["CHUNK_CHARS"] <= 0:
        merged["CHUNK_CHARS"] = DEFAULT_DOC_CHUNK_SETTINGS["CHUNK_CHARS"]
    return merged


#------------------------------------------------------------------
# settings.yaml 전체에서 구간 판정 설정을 읽는다. (분류 요청마다 부름)
# => 발췌는 두 설정이 모두 켜져야 나간다 : DOC_CHUNK.INCLUDE_EXCERPT 와 서버 전체 규칙 SECURITY.INCLUDE_EXCERPT
# -in : settings:dict = settings.yaml 전체
# -out: chunk_settings:dict
#------------------------------------------------------------------
def load_doc_chunk_settings(settings:dict) -> dict:
    chunk_settings = merge_doc_chunk_settings(settings.get("DOC_CHUNK"))
    security_allows_excerpt = (settings.get("SECURITY") or {}).get("INCLUDE_EXCERPT", True)
    if not security_allows_excerpt:
        chunk_settings["INCLUDE_EXCERPT"] = False
    return chunk_settings


#------------------------------------------------------------------
# DOC_CHUNK 설정을 정책 지문 구성 요소로 등록하고 시작 로그를 남긴다. (FR-009)
# => 꺼져 있으면 등록하지 않는다 → 끔일 때 정책 지문은 이 기능이 생기기 전과 같다 (FR-010).
# => 켜면 묶음 지문(policy_version)이 바뀌므로 끔으로 판정한 결과를 재분류 대상으로 고를 수 있다.
# -in : registry:PolicyRegistry = 서버의 정책 등록부
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def register_doc_chunk_component(registry, settings:dict):
    chunk_settings = merge_doc_chunk_settings(settings.get("DOC_CHUNK"))
    if not chunk_settings["ENABLED"]:
        registry.unregister(COMPONENT_NAME)
        print("*긴 문서 구간 판정: 꺼짐 (DOC_CHUNK.ENABLED=false)")
        return

    values:dict = {}
    for key in FINGERPRINT_KEYS:
        values[key] = chunk_settings[key]
    registry.register_settings(name=COMPONENT_NAME, values=values, section="settings.yaml DOC_CHUNK")
    print(f"*긴 문서 구간 판정: 구간 {chunk_settings['CHUNK_CHARS']}자 · 상한 {chunk_settings['MAX_CHUNKS']}개 · "
          f"{chunk_settings['MAX_PAGES']}쪽")


#------------------------------------------------------------------
# 이 요청에서 읽을 쪽 상한을 정한다.
# => 요청 options.max_pages 의 기본값(20)은 LIMITS.MAX_PAGES 와 같은 '예전 기본' 이라 DOC_CHUNK.MAX_PAGES 로 바꾼다.
# => 부르는 쪽이 기본값과 다른 쪽 수를 일부러 줬으면 그 값을 지킨다.
#    (비동기 · 재분류는 options 를 통째로 저장했다 다시 보내므로 '직접 줬는지' 는 값으로만 알 수 있음)
# -in : requested_pages:int = request.options.max_pages, default_pages:int = 그 칸의 기본값 20
# -in : chunk_settings:dict = merge_doc_chunk_settings() 결과
# -out: max_pages:int = 200 (0 이하 = 제한 없음)
#------------------------------------------------------------------
def resolve_max_pages(requested_pages:int, default_pages:int, chunk_settings:dict) -> int:
    is_custom_request = requested_pages > 0 and requested_pages != default_pages
    if is_custom_request:
        return requested_pages
    return chunk_settings["MAX_PAGES"]


#######################################################################################################
# 2) 구간 만들기
#######################################################################################################

#------------------------------------------------------------------
# text[start:end] 에서 앞뒤 공백을 뺀 위치를 돌려준다. (글이 없으면 None)
# -out: (start:int, end:int) 또는 None
#------------------------------------------------------------------
def _trim_range(text:str, start:int, end:int):
    while start < end and text[start].isspace():
        start = start + 1
    while end > start and text[end - 1].isspace():
        end = end - 1
    if start >= end:
        return None
    return (start, end)


#------------------------------------------------------------------
# text[start:end] 를 문단(빈 줄) · 줄 · 문장 가운데 하나의 경계로 나눈다.
# -in : level:str = 'paragraph' | 'line' | 'sentence'
# -out: ranges:list = [(start, end), ...] 앞뒤 공백을 뺀 위치, 빈 조각은 뺌
#------------------------------------------------------------------
def _split_by_level(text:str, start:int, end:int, level:str) -> list:
    cut_points:list = []   # 이 위치에서 새 조각이 시작됨
    #-------------------------------------------------------------------
    if level == "paragraph":
        # 줄바꿈 뒤에 빈 줄(공백만 있는 줄)이 오면 문단 끝
        line_start = start
        while line_start < end:
            line_end = text.find("\n", line_start, end)
            if line_end < 0:
                break
            is_blank_line = not text[line_start:line_end].strip()
            if is_blank_line:
                cut_points.append(line_end + 1)
            line_start = line_end + 1
    #-------------------------------------------------------------------
    elif level == "line":
        position = text.find("\n", start, end)
        while position >= 0:
            cut_points.append(position + 1)
            position = text.find("\n", position + 1, end)
    #-------------------------------------------------------------------
    else:
        # 문장 끝 글자 뒤에 공백이 올 때만 ('3.5%' 같은 소수점은 자르지 않음)
        for position in range(start, end - 1):
            if text[position] in SENTENCE_END_CHARS and text[position + 1].isspace():
                cut_points.append(position + 1)

    # 자른 위치로 조각 만들기
    ranges:list = []
    piece_start = start
    for cut_point in cut_points + [end]:
        trimmed = _trim_range(text=text, start=piece_start, end=cut_point)
        if trimmed is not None:
            ranges.append(trimmed)
        piece_start = cut_point
    return ranges


#------------------------------------------------------------------
# text[start:end] 를 max_chars 이하 조각으로 나눈다. (문단 → 줄 → 문장 → 글자 수 차례로 더 잘게)
# -in : levels:list = ['paragraph','line','sentence'] 남은 단계
# -out: ranges:list = [(start, end), ...]
#------------------------------------------------------------------
def _split_to_fit(text:str, start:int, end:int, max_chars:int, levels:list) -> list:
    trimmed = _trim_range(text=text, start=start, end=end)
    if trimmed is None:
        return []
    start, end = trimmed
    if end - start <= max_chars:
        return [(start, end)]

    # 1) 경계가 더 없으면 글자 수로 자름
    if not levels:
        ranges:list = []
        position = start
        while position < end:
            piece_end = min(position + max_chars, end)
            piece = _trim_range(text=text, start=position, end=piece_end)
            if piece is not None:
                ranges.append(piece)
            position = piece_end
        return ranges

    # 2) 이 단계 경계로 나누고, 아직 긴 조각은 다음 단계로
    ranges = []
    for piece_start, piece_end in _split_by_level(text=text, start=start, end=end, level=levels[0]):
        ranges.extend(_split_to_fit(text=text, start=piece_start, end=piece_end, max_chars=max_chars, levels=levels[1:]))
    return ranges


#------------------------------------------------------------------
# 블록 목록을 '구간에 담을 조각' 목록으로 만든다.
#   => 파싱 문서 : 블록 하나 = 조각 하나 (구간보다 긴 블록만 줄 · 문장으로 쪼갬)
#   => 텍스트 파일 · legacy(hwp 등) : 블록이 한 덩어리라 늘 문단으로 나누고, 긴 문단만 더 쪼갬
# -in : text:str = 전체 글, spans:list = [{'start','end','page','type'}, ...], max_chars:int
# -out: units:list = [(start, end), ...]
#------------------------------------------------------------------
def _build_units(text:str, spans:list, max_chars:int) -> list:
    units:list = []
    for span in spans:
        is_plain_text = span.get("type") in ("text", "legacy")   # 블록 구조가 없는 평문
        if is_plain_text:
            for start, end in _split_by_level(text=text, start=span["start"], end=span["end"], level="paragraph"):
                units.extend(_split_to_fit(text=text, start=start, end=end, max_chars=max_chars,
                                           levels=["line", "sentence"]))
        else:
            units.extend(_split_to_fit(text=text, start=span["start"], end=span["end"], max_chars=max_chars,
                                       levels=["paragraph", "line", "sentence"]))
    return units


#------------------------------------------------------------------
# 다음 구간이 시작할 위치를 정한다. (앞 구간의 끝부분을 겹침)
# => 앞 구간 마지막 조각 overlap_blocks 개를 겹치되, overlap_max_chars 와 구간 상한을 넘지 않게 뒤로 당긴다.
# => 당긴 위치가 낱말 가운데면 다음 공백 뒤로 옮긴다.
# -in : previous_units:list = 앞 구간의 조각들 [(start,end), ...]
# -in : next_unit:tuple = 다음 구간에 새로 들어갈 조각 (start, end)
# -out: chunk_start:int (겹치지 않으면 next_unit 의 start)
#------------------------------------------------------------------
def _overlap_start(text:str, previous_units:list, next_unit:tuple, max_chars:int,
                   overlap_blocks:int, overlap_max_chars:int) -> int:
    next_start, next_end = next_unit
    if overlap_blocks <= 0 or overlap_max_chars <= 0:
        return next_start

    # 1) 겹칠 조각의 시작 위치, 글자 상한, 구간 상한 중 가장 뒤쪽
    unit_start = previous_units[-overlap_blocks:][0][0]
    chunk_start = max(unit_start, next_start - overlap_max_chars, next_end - max_chars)
    if chunk_start >= next_start:
        return next_start
    if chunk_start == unit_start:
        return chunk_start   # 조각 경계라 그대로 씀

    # 2) 낱말 가운데면 다음 공백 뒤로 (공백이 없는 글이면 그 자리 그대로)
    if not text[chunk_start - 1].isspace():
        for position in range(chunk_start, next_start):
            if text[position].isspace():
                chunk_start = position
                break
    while chunk_start < next_start and text[chunk_start].isspace():
        chunk_start = chunk_start + 1
    return chunk_start


#------------------------------------------------------------------
# 블록의 쪽 번호를 돌려준다. (1부터, 모르면 None)
# => 문서 파서(sdp)는 PDF 쪽을 1부터 센다. docx · hwpx 처럼 쪽이 없는 형식은 블록에 page 가 없어
#    extract_text 가 0 으로 채운다 → 0 은 '첫 쪽' 이 아니라 '모름' 이다 (2026-12-22 실제 파일로 확인).
# -in : span:dict = {'start','end','page','type'}
# -out: page:int 또는 None
#------------------------------------------------------------------
def _known_page(span:dict):
    page = span.get("page")
    if not page:
        return None
    return page


#------------------------------------------------------------------
# 구간이 걸친 쪽 범위를 구한다. (1부터, 쪽을 모르는 글이면 None)
# -out: (page_from, page_to)
#------------------------------------------------------------------
def _page_range(spans:list, start:int, end:int):
    pages:list = []
    for span in spans:
        overlaps = span["start"] < end and span["end"] > start
        page = _known_page(span)
        if overlaps and page is not None:
            pages.append(page)
    if not pages:
        return None, None
    return min(pages), max(pages)


#------------------------------------------------------------------
# 전체 글을 판정 구간으로 나눈다. (FR-002)
#   규칙
#   1) 조각(블록 · 문단)을 차례로 담다가 CHUNK_CHARS 를 넘으면 거기서 구간을 끝냄
#   2) 다음 구간은 앞 구간의 끝부분을 조금 겹쳐 시작 (OVERLAP_BLOCKS 조각, 최대 OVERLAP_MAX_CHARS 자)
#   3) 구간 글은 늘 text[start:end] 그대로 (위치만으로 원문에서 다시 찾을 수 있게)
#      => 큰 표를 쪼갤 때 머리줄을 조각마다 붙이지 않는 것도 이 때문 (plan Phase 0)
#   => MAX_CHUNKS 로 자르는 일은 judge_document 가 한다 (전체 구간 수를 알려 줘야 하므로)
# -in : text:str = 전체 글 (stats['full_text'])
# -in : spans:list = 블록 위치 (stats['spans'])
# -in : chunk_settings:dict = merge_doc_chunk_settings() 결과
# -out: chunks:list = [{'start','end','page_from','page_to','text'}, ...]
#------------------------------------------------------------------
def build_doc_chunks(text:str, spans:list, chunk_settings:dict) -> list:
    max_chars = chunk_settings["CHUNK_CHARS"]
    overlap_blocks = chunk_settings["OVERLAP_BLOCKS"]
    # 겹침이 구간의 1/3 을 넘지 않게 (작은 구간에서 새 글이 거의 안 들어가는 것을 막음)
    overlap_max_chars = min(chunk_settings["OVERLAP_MAX_CHARS"], max_chars // 3)

    # 1) 조각을 담아 구간의 시작 · 끝을 정함
    chunk_ranges:list = []
    chunk_units:list = []    # 지금 구간에 새로 담은 조각들
    chunk_start:int = 0
    for unit in _build_units(text=text, spans=spans, max_chars=max_chars):
        if not chunk_units:
            chunk_start = unit[0]            # 첫 구간
        elif unit[1] - chunk_start > max_chars:
            chunk_ranges.append((chunk_start, chunk_units[-1][1]))
            chunk_start = _overlap_start(text=text, previous_units=chunk_units, next_unit=unit, max_chars=max_chars,
                                         overlap_blocks=overlap_blocks, overlap_max_chars=overlap_max_chars)
            chunk_units = []
        chunk_units.append(unit)
    if chunk_units:
        chunk_ranges.append((chunk_start, chunk_units[-1][1]))

    # 2) 쪽 범위 · 글을 붙임
    chunks:list = []
    for start, end in chunk_ranges:
        page_from, page_to = _page_range(spans=spans, start=start, end=end)
        chunks.append({"start": start, "end": end, "page_from": page_from, "page_to": page_to, "text": text[start:end]})
    return chunks


#------------------------------------------------------------------
# 쪽 상한을 넘는 블록을 뺀 글을 만든다.
# => 추출은 제한 없이 하고(full_max_pages=0) 여기서 자른다. 그래야 '못 읽은 쪽이 있음' 을 알 수 있다.
# -in : max_pages:int = 200 (0 이하 = 제한 없음)
# -out: text:str, spans:list = 남은 글 · 블록, is_cut:bool = 뺀 블록이 있었는지
#------------------------------------------------------------------
def limit_pages(text:str, spans:list, max_pages:int):
    if max_pages <= 0:
        return text, spans, False

    kept_spans:list = []
    for span in spans:
        page = _known_page(span)
        if page is None or page <= max_pages:
            kept_spans.append(span)
    if len(kept_spans) == len(spans):
        return text, spans, False

    kept_length = 0
    for span in kept_spans:
        kept_length = max(kept_length, span["end"])
    return text[:kept_length], kept_spans, True


#######################################################################################################
# 3) 판정
#######################################################################################################

#------------------------------------------------------------------
# [bong][2026-12-22] 구간 판정을 등급에 써도 될 만큼 확실한지
# -in : result:dict = 구간 판정 (probs 있음), raise_min_p:float = 0.9995 (0 이하 = 문턱 없음 → 늘 True)
# -out: bool = 1 − P(O) 가 문턱 이상
#------------------------------------------------------------------
def _is_strong(result:dict, raise_min_p:float) -> bool:
    if raise_min_p <= 0:
        return True
    sensitive_prob = round(1.0 - float(result["probs"]["open"]), 6)   # 0.9995 가 0.99949999… 로 계산되는 것을 막음
    return sensitive_prob >= raise_min_p


#------------------------------------------------------------------
# 구간들을 차례로 판정한다. (FR-003 — 문서 판정과 같은 함수)
# -in : chunks:list = build_doc_chunks() 결과 (MAX_CHUNKS 로 이미 자른 것)
# -in : llm_classifier = LlmClassifier
# -in : chunk_settings:dict
# -option : has_baseline:bool = True 면 chunks[0] 은 구간이 아니라 '기준 판정'(끔과 같은 글) → 문턱과 상관없이 늘 씀 (default=False)
# -out: outcome:dict = {'weak_indexes':list = 문턱에 못 미쳐 등급에 쓰지 않은 S · C 구간, 'results': [{index, start, end, page_from, page_to, text, code, label, probs, confidence,
#                                    policy_item, keywords}], 'deciding_index':int, 'probs':dict, 'keywords':list,
#                       'stopped_early':bool}
# -out: error:int = 0=성공, 그 외 = LLM 오류 코드 (하나라도 실패하면 전체 실패)
#------------------------------------------------------------------
def classify_doc_chunks(chunks:list, llm_classifier, chunk_settings:dict, has_baseline:bool=False):
    assert chunks, f'chunks is empty'
    assert llm_classifier is not None, f'llm_classifier is None'

    # 1) 구간마다 판정
    results:list = []
    used_indexes:list = []      # [bong][2026-12-22] 등급 · 확률에 쓰는 것 (기준 판정 + 문턱을 넘은 구간)
    weak_indexes:list = []      # [bong][2026-12-22] S · C 로 나왔지만 문턱에 못 미친 구간
    stopped_early = False
    for index, chunk in enumerate(chunks):
        classify_result, classify_error = llm_classifier.classify_with_rationale(chunk["text"])
        if classify_error != 0:
            print(f"[error]classify_doc_chunks=>구간 {index + 1}/{len(chunks)} 판정 실패 (code={classify_error})")
            return {}, classify_error
        rationale = classify_result.get("rationale") or {}
        results.append({
            "index": index,
            "start": chunk["start"], "end": chunk["end"],
            "page_from": chunk["page_from"], "page_to": chunk["page_to"],
            "text": chunk["text"],
            "code": classify_result["code"],
            "label": classify_result["grade"],
            "probs": dict(classify_result["probs"]),
            "confidence": float(classify_result["confidence"]),
            "policy_item": rationale.get("policy_item", "O"),
            "keywords": list(rationale.get("keywords") or []),
        })

        # C 보다 높은 등급은 없으므로 나머지 구간은 보지 않아도 등급이 같음
        # [bong][2026-12-22] 문턱에 못 미친 C 는 등급에 쓰지 않으므로 멈추지 않음
        is_last = index == len(chunks) - 1
        is_baseline = has_baseline and index == 0
        is_usable = is_baseline or _is_strong(result=results[index], raise_min_p=chunk_settings["RAISE_MIN_P"])
        if is_usable:
            used_indexes.append(index)
        elif classify_result["code"] != "O":
            weak_indexes.append(index)
        if classify_result["code"] == "C" and is_usable and chunk_settings["EARLY_STOP_ON_C"] and not is_last:
            stopped_early = True
            break

    # 2) 결정 구간 (FR-004) · 확률 합치기 (FR-005)
    # => 기준 판정 없이 부르고(시험 · 나누지 않는 글) 문턱을 넘은 구간도 없으면 전부 씀 (고를 것이 없으므로)
    if not used_indexes:
        used_indexes = list(range(len(results)))
        weak_indexes = []
    used_results:list = []
    for index in used_indexes:
        used_results.append(results[index])
    deciding_index = used_indexes[pick_deciding_chunk(used_results)]
    if len(used_results) == 1:
        probs = dict(used_results[0]["probs"])   # 하나면 원래 확률 그대로 (확실한 구간이 없으면 끔과 같은 확률)
    else:
        probs_list:list = []
        for result in used_results:
            probs_list.append(result["probs"])
        combined = combine_noisy_or(probs_list=probs_list, min_p=chunk_settings["COMBINE_MIN_P"])
        probs = combined_to_probs(combined)

    # 3) 키워드 : 결정 구간 것을 앞에 (FR-007)
    keywords:list = []
    for result in [results[deciding_index]] + used_results:
        for keyword in result["keywords"]:
            if keyword not in keywords and len(keywords) < MAX_KEYWORDS:
                keywords.append(keyword)

    outcome = {"results": results, "deciding_index": deciding_index, "probs": probs, "keywords": keywords,
               "stopped_early": stopped_early, "weak_indexes": weak_indexes}
    return outcome, 0


#------------------------------------------------------------------
# 결정 구간 위치를 사람이 읽는 말로 바꾼다. (근거 문장)
# -in : deciding:dict = 결정 구간
# -out: text:str = '28쪽 · 글자 41210~41790' 또는 '글자 3021~3580' (쪽을 모르는 글)
#------------------------------------------------------------------
def format_location(deciding:dict) -> str:
    char_text = f"글자 {deciding['start']}~{deciding['end']}"
    page_from = deciding.get("page_from")
    page_to = deciding.get("page_to")
    if page_from is None:
        return char_text
    if page_from == page_to:
        return f"{page_from}쪽 · {char_text}"
    return f"{page_from}~{page_to}쪽 · {char_text}"


#------------------------------------------------------------------
# 응답 document 칸을 만든다. (FR-006 — 구간 글은 넣지 않음)
# -in : results:list · deciding_index:int = 구간 판정
# -in : chunk_total:int = 만든 구간 수 (판정하지 않은 것까지)
# -in : truncated_chunks:bool = MAX_CHUNKS 로 뒤 구간을 버렸는지, truncated_pages:bool = 쪽 상한으로 못 읽은 쪽이 있는지
# -out: document:dict
#------------------------------------------------------------------
def _build_document_info(results:list, deciding_index:int, chunk_total:int, chunk_settings:dict,
                         stopped_early:bool, truncated_chunks:bool, truncated_pages:bool) -> dict:
    position_keys = ["index", "start", "end", "page_from", "page_to", "code"]

    chunk_summaries:list = []
    for result in results:
        summary = {}
        for key in position_keys:
            summary[key] = result[key]
        summary["probs"] = result["probs"]
        chunk_summaries.append(summary)

    deciding = results[deciding_index]
    deciding_summary = {}
    for key in position_keys + ["label", "confidence"]:
        deciding_summary[key] = deciding[key]
    if chunk_settings["INCLUDE_EXCERPT"]:
        deciding_summary["excerpt"] = deciding["text"][:EXCERPT_CHARS]   # 응답에만 (저장 전 without_excerpt 로 뺌)

    return {
        "chunk_count": len(results),              # 실제로 판정한 구간 수
        "chunk_total": chunk_total,               # 나눈 구간 수 (조기 종료 · 상한으로 안 본 것까지)
        "chunk_chars": chunk_settings["CHUNK_CHARS"],
        "deciding_chunk": deciding_summary,
        "chunks": chunk_summaries,
        "stopped_early": stopped_early,
        "truncated_chunks": truncated_chunks,
        "truncated_pages": truncated_pages,
        "truncated": truncated_chunks or truncated_pages,   # 글의 일부를 못 보고 판정했는지
    }


#------------------------------------------------------------------
# 문서 하나를 판정한다. (짧으면 지금 경로 그대로, 길면 구간 판정)
#   1) 쪽 상한 적용 → 2) 나누지 않을 글이면 한 번만 판정 → 3) 구간으로 나눠 판정 · 합치기
#   [bong][2026-12-22] 나눌 때는 기준 판정(앞 max_doc_chars 자)을 첫 '구간' 으로 함께 넣음 (document.baseline_judged=true)
# -in : extraction_stats:dict = _extract_document_text(keep_full=True, full_max_pages=0) 의 stats
#       => 여기서 'full_text' · 'spans' 를 꺼내 지우고, char_count · pages · truncated 를 전체 글 기준으로 고친다
# -in : llm_classifier = LlmClassifier, chunk_settings:dict = merge_doc_chunk_settings() 결과
# -in : max_doc_chars:int = LIMITS.MAX_DOC_CHARS (한 번에 LLM 에 넣는 글자 상한, 0 = 제한 없음)
# -in : max_pages:int = resolve_max_pages() 결과
# -out: judged:dict = classify_with_rationale 과 같은 모양 {grade, code, confidence, probs, rationale}
#                     + 'document' (응답 칸) + 'judged_text' (결정 구간 글 — 세부 호수 추정에만 씀, 남기지 말 것)
# -out: error:int = 0=성공, 그 외 = LLM 오류 코드
#------------------------------------------------------------------
def judge_document(extraction_stats:dict, llm_classifier, chunk_settings:dict, max_doc_chars:int, max_pages:int):
    # 0) 구간 크기는 LLM 입력 상한을 넘지 않게
    chunk_settings = dict(chunk_settings)
    if max_doc_chars > 0 and chunk_settings["CHUNK_CHARS"] > max_doc_chars:
        chunk_settings["CHUNK_CHARS"] = max_doc_chars
    # 나누기 시작하는 길이 (이보다 길면 나눔)
    # [bong][2026-12-22] 짧은 문서도 나누면 구간 크기부터, 아니면 지금 경로가 통째로 보는 길이(1,500자)부터
    split_threshold = max_doc_chars
    if max_doc_chars <= 0 or chunk_settings["SPLIT_SHORT_DOCS"]:
        split_threshold = chunk_settings["CHUNK_CHARS"]

    # 1) 전체 글 꺼내기 · 쪽 상한
    full_text = extraction_stats.pop("full_text")
    spans = extraction_stats.pop("spans")
    text, spans, truncated_pages = limit_pages(text=full_text, spans=spans, max_pages=max_pages)
    extraction_stats["char_count"] = len(text)
    extraction_stats["truncated"] = False   # '앞 N자만 봤음' 문구 대신 document 칸이 알려 줌
    used_pages:set = set()                  # 글이 있는 쪽 번호 모음
    for span in spans:
        page = _known_page(span)
        if page is not None:
            used_pages.add(page)
    if used_pages:
        extraction_stats["pages"] = len(used_pages)

    #==============================================================
    # 2) 나누지 않을 글 : 지금 경로와 똑같이 한 번 판정 (같은 글 · 같은 함수 → 같은 확률)
    #==============================================================
    if len(text) <= split_threshold:
        judged, error = llm_classifier.classify_with_rationale(text)
        if error != 0:
            return {}, error
        page_from, page_to = _page_range(spans=spans, start=0, end=len(text))
        only_result = {"index": 0, "start": 0, "end": len(text), "page_from": page_from, "page_to": page_to, "text": text,
                       "code": judged["code"], "label": judged["grade"], "probs": dict(judged["probs"]),
                       "confidence": judged["confidence"]}
        judged = dict(judged)
        judged["document"] = _build_document_info(results=[only_result], deciding_index=0, chunk_total=1,
                                                  chunk_settings=chunk_settings, stopped_early=False,
                                                  truncated_chunks=False, truncated_pages=truncated_pages)
        judged["document"]["baseline_judged"] = True   # [bong][2026-12-22] 나누지 않고 한 번에 본 판정
        judged["document"]["weak_chunk_count"] = 0
        judged["document"]["form_chunk_count"] = 0
        judged["judged_text"] = text
        _add_truncated_note(judged=judged)
        return judged, 0

    #==============================================================
    # 3) 구간으로 나눠 판정
    #==============================================================
    chunks = build_doc_chunks(text=text, spans=spans, chunk_settings=chunk_settings)

    # [bong][2026-12-22] 결재란 표 · 빈 서식 구간을 뺌 (MAX_CHUNKS 로 자르기 전 → 상한을 내용 있는 구간에만 씀)
    form_count:int = 0
    skipped_chunks:list = []   # [bong][2026-12-29] MD-042 : 판정하지 않은 구간의 자리 (글 없음)
    if chunk_settings["SKIP_FORM_CHUNKS"]:
        content_chunks:list = []
        for chunk in chunks:
            if is_form_only(text=chunk["text"]):
                form_count += 1
                skipped_chunks.append(_skipped_position(chunk=chunk, status="form_skipped"))
            else:
                content_chunks.append(chunk)
        chunks = content_chunks

    chunk_total = len(chunks)
    max_chunks = chunk_settings["MAX_CHUNKS"]
    truncated_chunks = max_chunks > 0 and chunk_total > max_chunks
    if truncated_chunks:
        for chunk in chunks[max_chunks:]:   # [bong][2026-12-29] MD-042
            skipped_chunks.append(_skipped_position(chunk=chunk, status="not_judged"))
        chunks = chunks[:max_chunks]

    # [bong][2026-12-22] 맨 앞에 기준 판정(끔과 똑같은 글 = 앞 max_doc_chars 자)을 더함
    # => 조각만 보면 맥락이 끊기거나 문턱에 못 미쳐 끔보다 낮은 등급이 나올 수 있음. 기준 판정을 함께 쓰면 낮아지지 않음.
    # => MAX_CHUNKS 로 자른 뒤에 더함 : 상한은 '나눈 구간' 에만 적용하고, 기준 판정은 늘 한다.
    baseline_text = text
    if max_doc_chars > 0:
        baseline_text = text[:max_doc_chars]
    page_from, page_to = _page_range(spans=spans, start=0, end=len(baseline_text))
    baseline_chunk = {"start": 0, "end": len(baseline_text), "page_from": page_from, "page_to": page_to, "text": baseline_text}
    chunks = [baseline_chunk] + chunks
    chunk_total += 1

    outcome, error = classify_doc_chunks(chunks=chunks, llm_classifier=llm_classifier, chunk_settings=chunk_settings,
                                         has_baseline=True)
    if error != 0:
        return {}, error
    results = outcome["results"]
    deciding = results[outcome["deciding_index"]]
    print(f"*문서 구간 판정: {len(text)}자 · 구간 {len(results)}/{chunk_total}개 · 결정 구간 {deciding['index']} ({deciding['code']})")

    # 4) 근거 (등급 · 확률 설명 + 결정 구간 위치)
    policy_item, primary_reason = build_policy_reason(grade=deciding["label"])
    grade_detail = build_grade_detail(grade=deciding["label"], probs=outcome["probs"])
    profile_policy = active_profile(getattr(llm_classifier, "policy", None))   # [bong][2026-12-24] MD-028 : 정책 프로파일이면 그 문장
    if profile_policy is not None:
        policy_item, primary_reason = profile_policy.reason_of(grade=deciding["label"])
        grade_detail = profile_policy.detail_of(grade=deciding["label"], probs=outcome["probs"])
    detail_parts:list = [grade_detail]
    split_count = len(results) - 1           # 기준 판정을 뺀 구간 수
    weak_count = len(outcome["weak_indexes"])
    if outcome["deciding_index"] == 0:
        deciding_text = f"앞 {len(baseline_text)}자를 한 번에 본 판정이 등급을 정함"
    else:
        deciding_text = f"결정 구간 {format_location(deciding)}"
    detail_parts.append(f"문서를 구간 {split_count}개로 나눠 판정 — {deciding_text}")
    if weak_count > 0:
        detail_parts.append(f"S · C 로 나왔지만 확률이 문턱({chunk_settings['RAISE_MIN_P']})에 못 미쳐 등급에 쓰지 않은 구간 {weak_count}개")
    if form_count > 0:
        detail_parts.append(f"결재란 · 빈 서식이라 판정하지 않은 구간 {form_count}개")
    detail_parts.append("최종 등급은 확실한 판정 중 가장 높은 등급, 확률은 그 판정들의 noisy-OR")

    judged = {
        "grade": deciding["label"],
        "code": deciding["code"],
        "confidence": deciding["confidence"],
        "probs": outcome["probs"],
        "rationale": {"primary_reason": primary_reason, "detail": " | ".join(detail_parts),
                      "policy_item": policy_item, "keywords": outcome["keywords"]},
        "document": _build_document_info(results=results, deciding_index=outcome["deciding_index"], chunk_total=chunk_total,
                                         chunk_settings=chunk_settings, stopped_early=outcome["stopped_early"],
                                         truncated_chunks=truncated_chunks, truncated_pages=truncated_pages),
        "judged_text": deciding["text"],
    }
    judged["document"]["baseline_judged"] = True             # true 면 chunks[0] 은 구간이 아니라 기준 판정 (끔과 같은 글)
    judged["document"]["weak_chunk_count"] = weak_count      # S · C 로 나왔지만 등급에 쓰지 않은 구간 수
    if chunk_settings.get("KEEP_POSITIONS"):   # [bong][2026-12-29] MD-042 : 구간 목록이 켜져 있을 때만 판정하지 않은 자리 · 문턱을 남김
        for chunk in chunks[len(results):]:
            skipped_chunks.append(_skipped_position(chunk=chunk, status="not_judged"))
        judged["document"]["skipped_chunks"] = skipped_chunks
        judged["document"]["raise_min_p"] = chunk_settings["RAISE_MIN_P"]
    judged["document"]["form_chunk_count"] = form_count      # 결재란 · 빈 서식이라 판정하지 않은 구간 수
    _add_truncated_note(judged=judged)
    return judged, 0


# [bong][2026-12-29] MD-042 : 판정하지 않은 구간의 자리만 (글은 넣지 않음)
def _skipped_position(chunk:dict, status:str) -> dict:
    return {"start": chunk["start"], "end": chunk["end"], "page_from": chunk["page_from"], "page_to": chunk["page_to"], "status": status}


#------------------------------------------------------------------
# 글의 일부를 못 봤으면 근거에 밝힌다. (C 면 더 높은 등급이 없으므로 적지 않아도 되지만 사실은 그대로 적음)
# -in : judged:dict = 판정 결과 (rationale.detail 을 고침)
#------------------------------------------------------------------
def _add_truncated_note(judged:dict):
    document = judged["document"]
    notes:list = []
    if document["truncated_chunks"]:
        # [bong][2026-12-22] chunks[0] 은 기준 판정이라 구간 수에서 뺌
        notes.append(f"구간 {document['chunk_total'] - 1}개 중 앞 {len(document['chunks']) - 1}개까지만 봄 (DOC_CHUNK.MAX_CHUNKS)")
    if document["truncated_pages"]:
        notes.append("쪽 상한을 넘은 뒤쪽은 읽지 않음 (DOC_CHUNK.MAX_PAGES 또는 요청 max_pages)")
    if not notes:
        return
    rationale = dict(judged.get("rationale") or {})
    rationale["detail"] = " | ".join([rationale.get("detail", "")] + notes)
    judged["rationale"] = rationale


#######################################################################################################
# 4) 저장 · 압축 하위 항목 · 트리아지 연결 (app.py 는 아래 함수를 한 줄씩만 부른다)
#######################################################################################################

#------------------------------------------------------------------
# document 칸에서 발췌를 뺀 새 dict 를 돌려준다. (DB 에 쓰기 전에 꼭 거침 — SC-005)
# -in : document:dict 또는 None
# -out: stored:dict 또는 None (원래 dict 는 그대로)
#------------------------------------------------------------------
def without_excerpt(document:Optional[dict]) -> Optional[dict]:
    if document is None:
        return None
    stored = dict(document)
    deciding = dict(stored.get("deciding_chunk") or {})
    deciding.pop("excerpt", None)
    stored["deciding_chunk"] = deciding
    return stored


#------------------------------------------------------------------
# 저장할 결과 dict 에 구간 요약을 넣는다. (processing.document → DB processing_json, 새 컬럼 없음)
# => 응답 객체는 건드리지 않고 저장용 dict 만 고친다. 기능이 꺼져 있으면(칸 없음) 아무것도 하지 않는다.
# -in : response_dict:dict = ClassifyResponse.model_dump() 결과
#------------------------------------------------------------------
def store_document_info(response_dict:dict):
    result = response_dict.get("result") or {}
    document = result.get("document")
    if document is None:
        return
    stored = without_excerpt(document)
    result["document"] = stored
    processing = dict(result.get("processing") or {})
    processing["document"] = stored
    result["processing"] = processing


#------------------------------------------------------------------
# 압축 · 메일 하위 항목에 넣을 짧은 요약. (구간 목록 · 발췌는 뺌 — 하위가 많으면 응답 · DB 가 커지므로)
#------------------------------------------------------------------
def child_document_info(document:dict) -> dict:
    summary = without_excerpt(document)
    summary.pop("chunks", None)
    summary.pop("skipped_chunks", None)   # [bong][2026-12-29] MD-042
    return summary


#------------------------------------------------------------------
# 글의 일부를 못 보고 판정한 문서인지 (트리아지 사유 doc_chunks_truncated)
#------------------------------------------------------------------
def is_document_truncated(result) -> bool:
    document = getattr(result, "document", None) or {}
    return bool(document.get("truncated"))


#------------------------------------------------------------------
# 이 결과가 구간 판정 설정의 영향을 받았는지 (정책 구성 요소 기록 — 압축이면 하위 문서 중 하나라도)
#------------------------------------------------------------------
def used_doc_chunk_settings(result) -> bool:
    if getattr(result, "document", None):
        return True
    for child in result.children or []:
        if child.get("document"):
            return True
    return False
