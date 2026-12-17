#----------------------------------------------------------------------
# 음성 판정 — 전사를 구간으로 묶기 → 구간마다 LLM C/S/O 판정 → 최고 등급 · noisy-OR 확률로 합치기 (MD-017)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.classifier.audio_classifier import build_chunks, classify_audio
# - 출처 : cli_decide/specs/MD-017-audio-classify/plan.md 결정 2 · 3 · 4 · 7, '분류기 — audio_classifier.py'
#----------------------------------------------------------------------
# 왜 이렇게 판정하나:
#   => LLM 은 앞 LIMITS.MAX_DOC_CHARS(1,500자)만 본다. 1시간 회의 전사는 수만 자라서 앞부분만 보면
#      40분째의 "이건 대외비인데…" 를 놓친다 (과소 분류 = 유출). 그래서 전사 전체를 구간으로 나눠 모두 판정한다.
#   => 구간은 전사 조각(segment) 경계로 자르고, 앞 구간의 마지막 조각 1개를 다음 구간 앞에 겹친다.
#      문장 중간에서 자르면 "대외비인데 … 주민번호" 같은 맥락이 끊기기 때문이다.
#   => 최종 등급 = 구간 중 최고 등급, 겉 확률 = 압축 · 메일(MD-011)과 같은 noisy-OR.
#      트리아지는 이 확률로 과소 분류 위험을 본다 (구간 10개가 각각 P(C)=0.08 이면 합친 P(C)≈0.57).
#   => 구간이 하나면 그 판정 확률을 그대로 쓴다 → 같은 대사를 글 파일로 판정한 결과와 같다 (SC-002).
#   => 음성 특징(말하는 비율 등) 문구는 LLM 글에 넣지 않는다 (LoRA 가 본 적 없는 입력, 결정 4).
#   => 말소리가 없거나 전사가 너무 짧으면 판정할 대사가 없다 → O 로 두되 검토(no_speech)로 보낸다 (결정 7).
#----------------------------------------------------------------------
# 호출 예시
# chunks = build_chunks(transcript=[{"start":0,"end":4,"text":"안녕하세요"}, ...], max_chars=1500, overlap_segments=1)
# outcome, error = classify_audio(extract_result=worker_result, llm_classifier=classifier,
#                                 audio_settings=merge_audio_settings(settings["AUDIO"]), max_chars=1500)
# => outcome = {"code":"C", "label":"critical", "probs":{...}, "confidence":0.93,
#               "deciding_chunk":{"start":2412.0,"end":2425.5,"code":"C",...}, "chunks":[...], "review_hint":None}
#----------------------------------------------------------------------

from src.server.container_merge import combine_noisy_or, combined_to_probs
from src.server.triage import GRADE_RANK, CODE_TO_LABEL

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
REVIEW_HINT_NO_SPEECH = "no_speech"        # 말소리 없음 → 트리아지 사유 no_speech
MAX_KEYWORDS = 10                          # 근거 키워드 최대 개수 (문서 판정과 같게)
NO_SPEECH_PROBS = {"critical": 0.0, "secure": 0.0, "open": 1.0}   # 판정할 대사가 없을 때 (검토로 보내므로 확률은 의미 없음)
DEFAULT_MAX_CHARS = 1500                   # 구간 글자 기본값 (LIMITS.MAX_DOC_CHARS)


#------------------------------------------------------------------
# 초를 'mm:ss' (1시간 넘으면 'h:mm:ss') 로 바꾼다. (근거의 구간 시각)
# -in : seconds:float = 192.4
# -out: text:str = '03:12'
#------------------------------------------------------------------
def format_clock(seconds:float) -> str:
    total_seconds = int(max(seconds or 0.0, 0.0))
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    remain_seconds = total_seconds % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{remain_seconds:02d}"
    return f"{minutes:02d}:{remain_seconds:02d}"


#------------------------------------------------------------------
# 구간 시각 문장 '03:12~03:25' 를 만든다.
# -in : start:float, end:float
# -out: text:str
#------------------------------------------------------------------
def format_range(start:float, end:float) -> str:
    return f"{format_clock(start)}~{format_clock(end)}"


#------------------------------------------------------------------
# 전사 조각 하나의 글자를 다듬는다. (앞뒤 공백)
#------------------------------------------------------------------
def _segment_text(segment:dict) -> str:
    return str(segment.get("text", "") or "").strip()


#------------------------------------------------------------------
# 조각 목록을 구간(chunk) dict 로 만든다.
# -in : segments:list = [{'start','end','text'}, ...] (비어 있지 않음)
# -out: chunk:dict = {'start','end','text','segment_count'}
#------------------------------------------------------------------
def _make_chunk(segments:list) -> dict:
    texts:list = []
    for segment in segments:
        texts.append(_segment_text(segment))
    chunk = {
        "start": float(segments[0].get("start", 0.0)),
        "end": float(segments[-1].get("end", 0.0)),
        "text": " ".join(texts),
        "segment_count": len(segments),
    }
    return chunk


#==============================================================
# [bong][2026-12-17] 받아쓰기 조각을 문장 단위로 나눔 (실서버 e2e 에서 찾은 '희석' 문제 대응)
#   => e2e : 1,500자 구간 · 288자 창에서도 민감 발언(S)이 앞뒤 공개 안내 문장에 묻혀 O(0.998)로 판정됨.
#      민감 문장만 주면 S(0.9998), 공개 문장 1개만 붙어도 S(0.99), 2개 붙으면 반반(0.499).
#      그래서 구간을 문장 몇 개 크기로 잘게 만들어야 함.
#   => Whisper 조각 하나에 여러 문장이 들어 있으므로 문장 끝(. ? ! 。)에서 자르고,
#      문장 시각은 조각 안 글자 위치 비율로 나눠 줌 (결정 구간 시각도 더 정확해짐 — SC-003)
#==============================================================
SENTENCE_END_CHARS = ".?!。？！"


#------------------------------------------------------------------
# 조각 목록 → 문장 목록 (시각은 글자 비율로 나눔)
# -in : transcript:list = [{"start":0, "end":10, "text":"문장1. 문장2."}, ...]
# -out: sentences:list = [{"start":0, "end":5.0, "text":"문장1."}, {"start":5.0, "end":10, "text":"문장2."}]
#------------------------------------------------------------------
def split_into_sentences(transcript:list) -> list:
    sentences:list = []
    for segment in transcript:
        text = _segment_text(segment)
        if not text:
            continue
        start = float(segment.get("start", 0.0) or 0.0)
        end = float(segment.get("end", start) or start)

        # 1) 문장 끝 글자에서 자름 (끝 글자는 앞 문장에 붙임)
        #    => 뒤에 공백이 오거나 글이 끝날 때만 자름 ('3.5%' · '1.5억' 같은 소수점은 자르지 않음)
        pieces:list = []
        current = ""
        for char_index, character in enumerate(text):
            current = current + character
            is_last = char_index == len(text) - 1
            next_is_space = (not is_last) and text[char_index + 1].isspace()
            if character in SENTENCE_END_CHARS and (is_last or next_is_space):
                pieces.append(current)
                current = ""
        if current.strip():
            pieces.append(current)

        # 2) 글자 위치 비율로 시각을 나눔
        total_chars = len(text)
        position = 0
        for piece in pieces:
            piece_start = start + (end - start) * position / total_chars
            position = position + len(piece)
            piece_end = start + (end - start) * position / total_chars
            piece_text = piece.strip()
            if piece_text:
                sentences.append({"start": round(piece_start, 2), "end": round(piece_end, 2), "text": piece_text})
    return sentences


#------------------------------------------------------------------
# 상한보다 긴 조각 하나를 글자 수로 잘라 여러 구간으로 만든다. (시각은 그 조각의 시각 그대로)
# -in : segment:dict, max_chars:int
# -out: chunks:list = [{'start','end','text','segment_count':1}, ...]
#------------------------------------------------------------------
def _split_long_segment(segment:dict, max_chars:int) -> list:
    chunks:list = []
    text = _segment_text(segment)
    position = 0
    while position < len(text):
        piece = text[position:position + max_chars]
        chunks.append({
            "start": float(segment.get("start", 0.0)),
            "end": float(segment.get("end", 0.0)),
            "text": piece,
            "segment_count": 1,
        })
        position = position + max_chars
    return chunks


#------------------------------------------------------------------
# 전사 조각들을 판정 구간으로 묶는다. (plan 결정 3)
#   규칙
#   1) 조각을 시간순으로 이어 붙이다가, 다음 조각을 넣으면 max_chars 를 넘으면 거기서 구간을 끝냄
#   2) 다음 구간은 앞 구간의 마지막 overlap_segments 개 조각으로 시작 (맥락 유지)
#      => 겹친 조각 + 새 조각이 상한을 넘으면 겹침을 줄임 (새 조각이 늘 들어가게 — 무한 반복 방지)
#   3) 조각 하나가 max_chars 보다 길면 그 조각만 글자 수로 잘라 따로 구간을 만듦
#   4) 글이 빈 조각은 뺌
# -in : transcript:list = [{'start':0.0,'end':4.2,'text':'…'}, ...] 시간순
# -option : max_chars:int = 구간 최대 글자 (default=1500, 0 이하면 1500)
# -option : overlap_segments:int = 겹칠 조각 수 (default=1, 0 이면 겹치지 않음)
# -out: chunks:list = [{'start','end','text','segment_count'}, ...] 시간순 (전사가 비면 [])
#------------------------------------------------------------------
def build_chunks(transcript:list, max_chars:int=DEFAULT_MAX_CHARS, overlap_segments:int=1) -> list:
    if max_chars <= 0:
        max_chars = DEFAULT_MAX_CHARS
    if overlap_segments < 0:
        overlap_segments = 0

    # 0) 빈 조각 빼기
    segments:list = []
    for segment in transcript or []:
        if _segment_text(segment):
            segments.append(segment)

    chunks:list = []
    current_segments:list = []    # 지금 모으는 구간의 조각들
    current_new_count:int = 0     # 그중 겹침이 아닌 '새' 조각 수 (새 조각이 없으면 구간을 내지 않음)

    for segment in segments:
        segment_text = _segment_text(segment)

        #-------------------------------------------------------------------
        # 1) 조각 하나가 상한보다 긴 경우 → 모으던 구간을 먼저 내고, 이 조각은 잘라서 따로
        #-------------------------------------------------------------------
        if len(segment_text) > max_chars:
            if current_new_count > 0:
                chunks.append(_make_chunk(current_segments))
            chunks.extend(_split_long_segment(segment=segment, max_chars=max_chars))
            current_segments = []      # 잘린 조각은 겹침으로 쓰지 않음 (그 자체로 상한만큼 길어서)
            current_new_count = 0
            continue

        #-------------------------------------------------------------------
        # 2) 넣으면 상한을 넘는지 확인 (조각 사이 공백 1자 포함)
        #-------------------------------------------------------------------
        candidate_segments = current_segments + [segment]
        candidate_chunk = _make_chunk(candidate_segments)
        fits = len(candidate_chunk["text"]) <= max_chars
        if fits:
            current_segments = candidate_segments
            current_new_count = current_new_count + 1
            continue

        # 3) 넘으면 지금 구간을 내고, 겹칠 조각으로 다음 구간 시작
        if current_new_count > 0:
            chunks.append(_make_chunk(current_segments))
        overlap:list = []
        if overlap_segments > 0 and current_segments:
            overlap = current_segments[-overlap_segments:]
        # 겹침 + 새 조각이 상한을 넘으면 겹침을 앞에서부터 하나씩 뺌
        while overlap and len(_make_chunk(overlap + [segment])["text"]) > max_chars:
            overlap = overlap[1:]
        current_segments = overlap + [segment]
        current_new_count = 1

    # 4) 남은 구간
    if current_new_count > 0:
        chunks.append(_make_chunk(current_segments))
    return chunks


#------------------------------------------------------------------
# 전사 글자 수 (띄어쓰기 빼고) — 말소리 없음 판단에 씀
# -in : transcript:list
# -out: char_count:int
#------------------------------------------------------------------
def transcript_char_count(transcript:list) -> int:
    char_count:int = 0
    for segment in transcript or []:
        char_count = char_count + len(_segment_text(segment).replace(" ", ""))
    return char_count


#------------------------------------------------------------------
# 말소리가 없거나 판정할 대사가 너무 적은지 본다. (plan 결정 7, US4)
# -in : extract_result:dict = 워커 결과 (transcript · speech_features)
# -in : min_speech_ratio:float = 0.05 (말하는 비율이 이보다 작으면)
# -in : min_chars:int = 20 (전사 글자가 이보다 적으면)
# -out: is_no_speech:bool
# -out: reason:str = '말하는 비율 0.01 < 0.05' 같은 설명 (아니면 "")
#------------------------------------------------------------------
def check_no_speech(extract_result:dict, min_speech_ratio:float, min_chars:int):
    transcript = extract_result.get("transcript") or []
    speech_features = extract_result.get("speech_features") or {}
    speech_ratio = float(speech_features.get("speech_ratio", 0.0) or 0.0)
    char_count = transcript_char_count(transcript)

    if char_count < min_chars:
        return True, f"전사 글자 {char_count}자 < 최소 {min_chars}자"
    if speech_ratio < min_speech_ratio:
        return True, f"말하는 비율 {speech_ratio:.2f} < {min_speech_ratio:.2f}"
    return False, ""


#------------------------------------------------------------------
# 결정 구간을 고른다. => 등급이 가장 높은 구간, 같으면 그 등급 확률이 큰 구간, 그래도 같으면 앞 구간
# -in : chunk_results:list = [{'code','label','probs',...}, ...]
# -out: deciding_index:int = 결정 구간 번호 (0부터)
#------------------------------------------------------------------
def pick_deciding_chunk(chunk_results:list) -> int:
    assert chunk_results, f'chunk_results is empty'

    deciding_index = 0
    for index in range(1, len(chunk_results)):
        candidate = chunk_results[index]
        best = chunk_results[deciding_index]
        candidate_rank = GRADE_RANK.get(candidate["code"], -1)
        best_rank = GRADE_RANK.get(best["code"], -1)

        #-------------------------------------------------------------------
        if candidate_rank > best_rank:
            deciding_index = index
        #-------------------------------------------------------------------
        elif candidate_rank == best_rank:
            candidate_prob = float(candidate["probs"].get(candidate["label"], 0.0))
            best_prob = float(best["probs"].get(best["label"], 0.0))
            if candidate_prob > best_prob:
                deciding_index = index
    return deciding_index


#------------------------------------------------------------------
# 음성 하나를 판정한다. (말소리 없음 검사 → 구간 묶기 → 구간마다 LLM → 합치기)
# -in : extract_result:dict = 워커 결과 (transcript · speech_features …)
# -in : llm_classifier = LlmClassifier (classify_with_rationale(text) 를 씀 — 문서 판정과 같은 함수)
# -in : audio_settings:dict = merge_audio_settings() 결과
# -option : max_chars:int = LIMITS.MAX_DOC_CHARS (AUDIO.CHUNK_CHARS 가 0 이면 이 값, default=1500)
# -out: outcome:dict = {
#         "code","label","probs","confidence","policy_item","keywords",
#         "deciding_chunk": {start,end,code,label,confidence,text} | None,
#         "chunks": [{start,end,code,label,probs,confidence}],   # 글 없이 (DB 에 전사 원문을 남기지 않음)
#         "chunk_count": int, "combined": {C,S} | None,
#         "review_hint": 'no_speech' | None, "no_speech_reason": str,
#       }
# -out: error:int = 0=성공, 그 외 = LLM 오류 코드 (문서 판정과 같은 값)
#------------------------------------------------------------------
def classify_audio(extract_result:dict, llm_classifier, audio_settings:dict, max_chars:int=DEFAULT_MAX_CHARS):
    assert isinstance(extract_result, dict), f'extract_result must be dict'
    assert llm_classifier is not None, f'llm_classifier is None'

    outcome:dict = {}

    #==============================================================
    # 1) 말소리 없음 → O + 검토 (LLM 을 부르지 않음)
    #==============================================================
    min_speech_ratio = float(audio_settings.get("MIN_SPEECH_RATIO", 0.05))
    min_chars = int(audio_settings.get("MIN_TRANSCRIPT_CHARS", 20))
    is_no_speech, no_speech_reason = check_no_speech(extract_result=extract_result,
                                                     min_speech_ratio=min_speech_ratio, min_chars=min_chars)
    if is_no_speech:
        outcome = {
            "code": "O",
            "label": "open",
            "probs": dict(NO_SPEECH_PROBS),
            "confidence": 1.0,
            "policy_item": "O",
            "keywords": [],
            "deciding_chunk": None,
            "chunks": [],
            "chunk_count": 0,
            "combined": None,
            "review_hint": REVIEW_HINT_NO_SPEECH,
            "no_speech_reason": no_speech_reason,
        }
        return outcome, 0

    #==============================================================
    # 2) 구간 묶기
    #==============================================================
    chunk_chars = int(audio_settings.get("CHUNK_CHARS", 0) or 0)
    if chunk_chars <= 0:
        chunk_chars = max_chars
    overlap_segments = int(audio_settings.get("CHUNK_OVERLAP_SEGMENTS", 1))
    transcript = extract_result.get("transcript") or []
    if audio_settings.get("SPLIT_SENTENCES", True):
        transcript = split_into_sentences(transcript)   # [bong][2026-12-17] 문장 단위로 나눠 묶음 (희석 방지)
    chunks = build_chunks(transcript=transcript, max_chars=chunk_chars, overlap_segments=overlap_segments)

    #==============================================================
    # 3) 구간마다 LLM 판정 (문서 판정과 같은 함수 · 같은 입력 모양 — 음성 특징 문구 없음)
    #==============================================================
    chunk_results:list = []
    for chunk in chunks:
        classify_result, classify_error = llm_classifier.classify_with_rationale(chunk["text"])
        if classify_error != 0:
            return {}, classify_error
        rationale = classify_result.get("rationale") or {}
        chunk_results.append({
            "start": chunk["start"],
            "end": chunk["end"],
            "code": classify_result["code"],
            "label": classify_result["grade"],
            "probs": dict(classify_result["probs"]),
            "confidence": float(classify_result["confidence"]),
            "policy_item": rationale.get("policy_item", "O"),
            "keywords": list(rationale.get("keywords") or []),
            "text": chunk["text"],
        })

    #==============================================================
    # 4) 결정 구간 · 확률 합치기
    #==============================================================
    deciding_index = pick_deciding_chunk(chunk_results)
    deciding = chunk_results[deciding_index]

    combined = None
    if len(chunk_results) == 1:
        probs = dict(deciding["probs"])              # 구간 하나 = 문서 판정과 같은 확률 (SC-002)
    else:
        probs_list:list = []
        for chunk_result in chunk_results:
            probs_list.append(chunk_result["probs"])
        min_p = float(audio_settings.get("COMBINE_MIN_P", 0.0) or 0.0)
        combined = combine_noisy_or(probs_list=probs_list, min_p=min_p)
        probs = combined_to_probs(combined)

    # 키워드 : 결정 구간 것을 앞에, 다른 구간 것을 뒤에 (겹치지 않게, 최대 10개)
    keywords:list = []
    ordered_results = [deciding] + chunk_results
    for chunk_result in ordered_results:
        for keyword in chunk_result["keywords"]:
            if keyword not in keywords and len(keywords) < MAX_KEYWORDS:
                keywords.append(keyword)

    # 저장 · 응답에 남길 구간 요약 (글은 빼서 전사 원문이 DB 에 들어가지 않게 — FR-012)
    chunk_summaries:list = []
    for chunk_result in chunk_results:
        chunk_summaries.append({
            "start": chunk_result["start"],
            "end": chunk_result["end"],
            "code": chunk_result["code"],
            "label": chunk_result["label"],
            "probs": chunk_result["probs"],
            "confidence": chunk_result["confidence"],
        })

    outcome = {
        "code": deciding["code"],
        "label": CODE_TO_LABEL[deciding["code"]],
        "probs": probs,
        "confidence": deciding["confidence"],
        "policy_item": deciding["policy_item"],
        "keywords": keywords,
        "deciding_chunk": {
            "index": deciding_index,
            "start": deciding["start"],
            "end": deciding["end"],
            "code": deciding["code"],
            "label": deciding["label"],
            "confidence": deciding["confidence"],
            "text": deciding["text"],                # 근거 발췌 · 세부 호수 추정에만 씀 (응답에 넣을 때 INCLUDE_EXCERPT 확인)
        },
        "chunks": chunk_summaries,
        "chunk_count": len(chunk_results),
        "combined": combined,
        "review_hint": None,
        "no_speech_reason": "",
    }
    return outcome, 0
