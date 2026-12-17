#----------------------------------------------------------------------
# moai_decide 음성 워커 — 스트림 확인(--probe) · 받아쓰기(STT) (MD-017)
# - 설치 : pip install imageio-ffmpeg mlx-whisper numpy opencv-python
#          (이 스크립트는 동영상 워커와 같은 Decide/samples/.venv 의 Python 3.12 에서 실행된다.
#           그 venv 에 이미 위 패키지가 다 설치되어 있음)
# - 실행 : 스트림 확인
#          /Volumes/데이터/project/Decide/samples/.venv/bin/python audio_worker.py \
#            --probe 1 --source <로컬경로> --out-dir <작업폴더>
#          받아쓰기
#          /Volumes/데이터/project/Decide/samples/.venv/bin/python audio_worker.py \
#            --source <로컬경로> --out-dir <작업폴더> --stt-model <whisper경로> --max-audio-sec 7200
# - 출처 : cli_decide/specs/MD-017-audio-classify/plan.md '워커 계약 — audio_worker.py'
#----------------------------------------------------------------------
# 왜 동영상 워커와 따로 두나:
#   => 동영상 워커는 장면 추출(OpenCV)을 먼저 해서, 소리만 든 파일은 '장면 추출 실패(1001)' 로 끝난다.
#      동영상 경로를 고치면 기존 동영상 판정이 흔들릴 수 있어(SC-007) 음성은 이 워커가 따로 맡는다.
#   => 받아쓰기 함수(load_audio · transcribe_audio · compute_speech_features)는 video_worker 에서 가져다 쓴다.
#      (같은 STT 설정 · 같은 환각 거르기 → 동영상 '소리만' 판정과 같은 전사)
#
# 처리 단계 (받아쓰기 모드):
#   1) ffmpeg -i 로 길이 · 코덱 · 영상 스트림 유무 확인 (ffprobe 는 imageio-ffmpeg 에 없음)
#   2) ffmpeg 로 앞 max_audio_sec 초까지 16kHz 모노 PCM 으로 읽기 (못 읽으면 AUDIO_DECODE_FAILED)
#   3) mlx-whisper STT (구간별 전사, '말 아님' 구간 버림)
#   4) 같은 문구가 연속으로 되풀이되면 한 번만 남김 (음악 · 잡음 구간 환각 거르기)
#   5) <out-dir>/extract_result.json 저장
#
# ※ 서버(.venv 3.12)의 시험이 이 파일의 파싱 함수(parse_ffmpeg_info · collapse_repeats)를 import 한다.
#   그래서 맨 위에서는 표준 라이브러리만 불러오고, 무거운 패키지는 함수 안에서 불러온다.
#----------------------------------------------------------------------

import os
import re
import sys
import json
import time
import argparse
import subprocess

# 전역 상수들 선언
# ──────────────────────────────────────────────────────────────────────
SAMPLE_RATE:int = 16000          # Whisper 가 받는 음성 형식 : 16kHz (1초 = 숫자 16000개)
RESULT_JSON_NAME:str = "extract_result.json"   # 받아쓰기 결과 파일 이름
PROBE_JSON_NAME:str = "probe.json"             # 스트림 확인 결과 파일 이름
TRUNCATE_MARGIN_SEC:float = 1.0  # 전체 길이가 상한보다 이만큼 넘게 길어야 '잘림'으로 봄 (반올림 오차 무시)

# 오류 코드 (서버가 응답 오류 코드로 그대로 씀)
ERROR_DECODE_FAILED:str = "AUDIO_DECODE_FAILED"   # ffmpeg 가 읽지 못함 (손상 · 암호화 · DRM · 지원 안 하는 코덱)
ERROR_STT_FAILED:str = "STT_FAILED"               # 받아쓰기 실패
ERROR_NOT_FOUND:str = "PATH_NOT_FOUND"            # 파일 없음

# ffmpeg -i 출력에서 값을 찾는 정규식
DURATION_PATTERN = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")                  # Duration: 00:03:12.45
INPUT_FORMAT_PATTERN = re.compile(r"Input #\d+,\s*([^,]+(?:,[^,\s]+)*?),\s*from")           # Input #0, mov,mp4,m4a,3gp, from '…'
STREAM_PATTERN = re.compile(r"Stream #\d+:\d+.*?:\s*(Video|Audio|Data|Subtitle|Attachment):\s*(.*)")
SAMPLE_RATE_PATTERN = re.compile(r"(\d+)\s*Hz")                                              # 44100 Hz
PUNCTUATION_PATTERN = re.compile(r"[\s\.\,\!\?\~\-…·。、！？]+")                              # 반복 비교 때 지울 문장부호 · 공백
SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[\.\!\?。！？])\s+")                               # 한 구간 안 문장 나누기


#==============================================================
# 1) 순수 함수 (서버 시험에서도 import)
#==============================================================

#------------------------------------------------------------------
# ffmpeg -i 의 stderr 글에서 길이 · 형식 · 스트림 정보를 뽑는다.
# => 표지 그림(MP3 · M4A 앨범 커버)은 'Video: mjpeg … (attached pic)' 로 찍히므로 영상 스트림으로 세지 않는다.
# -in : stderr_text:str = ffmpeg -i 출력
#       예) "Input #0, mp3, from 'a.mp3':\n  Duration: 00:00:03.03, …\n    Stream #0:0: Audio: mp3, 44100 Hz, mono, fltp, 64 kb/s"
# -out: info:dict = {"duration_sec": 3.03, "format_name": "mp3", "has_audio": True, "has_video": False,
#                    "audio_codec": "mp3", "sample_rate": 44100, "audio_stream_count": 1, "video_stream_count": 0}
#------------------------------------------------------------------
def parse_ffmpeg_info(stderr_text:str) -> dict:
    info:dict = {
        "duration_sec": 0.0,
        "format_name": "",
        "has_audio": False,
        "has_video": False,
        "audio_codec": "",
        "sample_rate": 0,
        "audio_stream_count": 0,
        "video_stream_count": 0,
    }
    if not stderr_text:
        return info

    # 1) 길이 (Duration: N/A 면 0 그대로)
    duration_match = DURATION_PATTERN.search(stderr_text)
    if duration_match:
        hours = int(duration_match.group(1))
        minutes = int(duration_match.group(2))
        seconds = float(duration_match.group(3))
        info["duration_sec"] = round(hours * 3600 + minutes * 60 + seconds, 2)

    # 2) 담는 형식 이름 (예: 'mov,mp4,m4a,3gp,3g2,mj2' · 'mp3' · 'wav')
    format_match = INPUT_FORMAT_PATTERN.search(stderr_text)
    if format_match:
        info["format_name"] = format_match.group(1).strip()

    # 3) 스트림 줄마다 종류 확인
    for line in stderr_text.splitlines():
        stream_match = STREAM_PATTERN.search(line)
        if not stream_match:
            continue
        stream_kind = stream_match.group(1)
        stream_detail = stream_match.group(2)

        #-------------------------------------------------------------------
        if stream_kind == "Audio":
            info["audio_stream_count"] = info["audio_stream_count"] + 1
            info["has_audio"] = True
            if not info["audio_codec"]:
                # 첫 음성 트랙의 코덱 이름 (예: 'aac (LC) (mp4a / 0x6134706D)' → 'aac')
                codec_text = stream_detail.split(",")[0].strip()
                info["audio_codec"] = codec_text.split(" ")[0]
                rate_match = SAMPLE_RATE_PATTERN.search(stream_detail)
                if rate_match:
                    info["sample_rate"] = int(rate_match.group(1))
        #-------------------------------------------------------------------
        elif stream_kind == "Video":
            is_cover_picture = "attached pic" in stream_detail   # 앨범 표지 그림 → 영상 아님
            if not is_cover_picture:
                info["video_stream_count"] = info["video_stream_count"] + 1
                info["has_video"] = True

    return info


#------------------------------------------------------------------
# 반복 비교용으로 글을 정리한다. (공백 · 문장부호 빼고 소문자)
# -in : text:str = '감사합니다. '
# -out: key:str = '감사합니다'
#------------------------------------------------------------------
def _repeat_key(text:str) -> str:
    stripped = PUNCTUATION_PATTERN.sub("", text or "")
    return stripped.lower()


#------------------------------------------------------------------
# 한 구간 글 안에서 같은 문장이 min_repeat 번 이상 연속되면 한 번만 남긴다.
# -in : text:str = '감사합니다. 감사합니다. 감사합니다. 안녕하세요.'
# -in : min_repeat:int = 3
# -out: new_text:str = '감사합니다. 안녕하세요.'
# -out: dropped:int = 지운 문장 수 (예: 2)
#------------------------------------------------------------------
def collapse_sentence_repeats(text:str, min_repeat:int):
    sentences = SENTENCE_SPLIT_PATTERN.split(text.strip())
    if min_repeat <= 1 or len(sentences) < min_repeat:
        return text, 0

    kept_sentences:list = []
    dropped:int = 0
    index = 0
    while index < len(sentences):
        # 지금 문장과 같은 문장이 몇 번 연속인지 셈
        current_key = _repeat_key(sentences[index])
        run_end = index + 1
        while run_end < len(sentences) and current_key and _repeat_key(sentences[run_end]) == current_key:
            run_end = run_end + 1
        run_length = run_end - index

        kept_sentences.append(sentences[index])          # 처음 한 번은 남김
        if run_length >= min_repeat:
            dropped = dropped + (run_length - 1)         # 나머지는 버림
        else:
            for extra_index in range(index + 1, run_end):
                kept_sentences.append(sentences[extra_index])   # 문턱 미만 반복은 그대로 둠 (실제 말일 수 있음)
        index = run_end

    new_text = " ".join(kept_sentences)
    return new_text, dropped


#------------------------------------------------------------------
# 같은 문구가 연속으로 되풀이되는 Whisper 환각을 거른다. (plan 결정 8)
# => 음악 · 잡음 구간에서 '감사합니다' · '시청해 주셔서 감사합니다' 같은 문구를 계속 지어내는 일이 흔하다.
#    연속 구간의 글이 같으면 첫 구간만 남기고, 한 구간 안의 문장 반복도 같은 규칙으로 줄인다.
# -in : segments:list = [{'start','end','text'}, ...] 시간순
# -in : min_repeat:int = 3 (이 횟수 이상 연속이면 1번만 남김, 0 · 1 이면 거르지 않음)
# -out: kept_segments:list = 거른 구간 목록 (원본은 바꾸지 않음)
# -out: dropped:int = 버린 구간 · 문장 수
#------------------------------------------------------------------
def collapse_repeats(segments:list, min_repeat:int):
    if min_repeat <= 1 or not segments:
        copied_segments:list = []
        for segment in segments or []:
            copied_segments.append(dict(segment))
        return copied_segments, 0

    kept_segments:list = []
    dropped:int = 0
    index = 0
    while index < len(segments):
        # 1) 같은 글의 구간이 몇 개 연속인지 셈
        current_key = _repeat_key(segments[index].get("text", ""))
        run_end = index + 1
        while run_end < len(segments) and current_key and _repeat_key(segments[run_end].get("text", "")) == current_key:
            run_end = run_end + 1
        run_length = run_end - index

        # 2) 문턱 이상이면 첫 구간만, 아니면 모두 남김
        if run_length >= min_repeat:
            kept_segments.append(dict(segments[index]))
            dropped = dropped + (run_length - 1)
        else:
            for keep_index in range(index, run_end):
                kept_segments.append(dict(segments[keep_index]))
        index = run_end

    # 3) 한 구간 안의 문장 반복도 줄임 ('감사합니다. 감사합니다. 감사합니다.')
    for segment in kept_segments:
        new_text, sentence_dropped = collapse_sentence_repeats(text=segment.get("text", ""), min_repeat=min_repeat)
        if sentence_dropped > 0:
            segment["text"] = new_text
            dropped = dropped + sentence_dropped

    return kept_segments, dropped


#==============================================================
# 2) ffmpeg 실행 (워커 venv 에서만)
#==============================================================

#------------------------------------------------------------------
# imageio-ffmpeg 가 주는 ffmpeg 실행파일 경로를 돌려줌 (동영상 워커와 같은 ffmpeg)
# -out: ffmpeg_path:str
#------------------------------------------------------------------
def get_ffmpeg_path() -> str:
    import imageio_ffmpeg        # pip install imageio-ffmpeg  (ffmpeg 실행파일 제공)
    return imageio_ffmpeg.get_ffmpeg_exe()


#------------------------------------------------------------------
# ffmpeg -i 로 파일의 스트림 정보를 읽는다.
# => 출력 파일을 주지 않으므로 ffmpeg 는 늘 종료코드 1 로 끝난다. 정보는 stderr 에 있다.
#    파일을 아예 못 읽으면 'Invalid data found' 같은 글만 있고 Stream 줄이 없다.
# -in : source_path:str = '/data/회의.m4a'
# -in : ffmpeg_path:str = ffmpeg 실행파일
# -option : timeout_sec:int = 최대 대기(초) (default=20)
# -out: info:dict = parse_ffmpeg_info() 결과 + {'readable': bool}
#------------------------------------------------------------------
def probe_streams(source_path:str, ffmpeg_path:str, timeout_sec:int=20) -> dict:
    assert source_path, f'source_path is empty'

    command:list = [ffmpeg_path, "-nostdin", "-hide_banner", "-i", source_path]
    stderr_text:str = ""
    try:
        completed = subprocess.run(command, capture_output=True, timeout=timeout_sec)
        stderr_text = completed.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        print(f"[error]probe_streams=>시간 초과({timeout_sec}초)")
    except Exception as e:
        print(f"[error]probe_streams=>{e}")

    info = parse_ffmpeg_info(stderr_text)
    info["readable"] = info["has_audio"] or info["has_video"]   # 스트림을 하나라도 알아봤으면 읽을 수 있는 파일
    return info


#------------------------------------------------------------------
# 결과 dict 를 JSON 파일로 저장한다.
# -in : result:dict, out_dir:str, file_name:str = 'extract_result.json'
# -out: result_path:str
#------------------------------------------------------------------
def write_json(result:dict, out_dir:str, file_name:str) -> str:
    result_path = os.path.join(out_dir, file_name)
    with open(result_path, "w", encoding="utf-8") as result_file:
        json.dump(result, result_file, ensure_ascii=False, indent=2)
    print(f"*RESULT_JSON:{result_path}")   # 서버가 경로를 찾을 수 있게 (동영상 워커와 같은 접두사)
    return result_path


#==============================================================
# 3) 메인 : 스트림 확인 모드 · 받아쓰기 모드
#==============================================================

#------------------------------------------------------------------
# CLI 인자를 파싱한다.
# -out: args = 파싱된 인자 객체
#------------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(description="moai_decide 음성 워커")
    parser.add_argument("--probe", type=int, default=0, help="1=스트림 확인만 (probe.json), 0=받아쓰기 (extract_result.json)")
    parser.add_argument("--source", required=True, help="로컬 음성 파일 경로 (URL 은 서버가 먼저 내려받아 넘김)")
    parser.add_argument("--out-dir", required=True, help="결과 JSON 을 쓸 작업 폴더")
    parser.add_argument("--stt-model", default="", help="whisper 모델 경로")
    parser.add_argument("--stt-language", default="None", help="STT 언어 (None=자동감지, ko, en)")
    parser.add_argument("--max-audio-sec", type=int, default=7200, help="받아쓸 최대 길이(초), 넘으면 앞부분만")
    parser.add_argument("--no-speech-threshold", type=float, default=0.6, help="STT '말 아님' 임계값")
    parser.add_argument("--repeat-collapse", type=int, default=3, help="같은 문구가 이 횟수 이상 연속이면 1번만 (0=끔)")
    parser.add_argument("--probe-timeout-sec", type=int, default=20, help="ffmpeg -i 최대 대기(초)")
    return parser.parse_args()


#------------------------------------------------------------------
# 스트림 확인 모드 : probe.json 만 쓴다. (영상 스트림 유무 · 길이 · 코덱)
# -in : args = parse_args() 결과
# -out: exit_code:int = 0=성공(읽을 수 있음), 1=읽지 못함
#------------------------------------------------------------------
def run_probe(args) -> int:
    result:dict = {"status": "success", "error": None, "error_code": None}

    if not os.path.isfile(args.source):
        result.update({"status": "error", "error": "파일을 찾을 수 없음", "error_code": ERROR_NOT_FOUND})
        write_json(result=result, out_dir=args.out_dir, file_name=PROBE_JSON_NAME)
        return 1

    ffmpeg_path = get_ffmpeg_path()
    info = probe_streams(source_path=args.source, ffmpeg_path=ffmpeg_path, timeout_sec=args.probe_timeout_sec)
    result.update(info)
    if not info["readable"]:
        result.update({"status": "error", "error": "ffmpeg 가 스트림을 읽지 못함", "error_code": ERROR_DECODE_FAILED})
        write_json(result=result, out_dir=args.out_dir, file_name=PROBE_JSON_NAME)
        return 1

    write_json(result=result, out_dir=args.out_dir, file_name=PROBE_JSON_NAME)
    return 0


#------------------------------------------------------------------
# 받아쓰기 모드 : 길이 확인 → 음성 읽기 → STT → 반복 거르기 → extract_result.json
# -in : args = parse_args() 결과
# -out: exit_code:int = 0=성공, 1=실패 (JSON 의 status · error_code 에도 기록)
#------------------------------------------------------------------
def run_transcribe(args) -> int:
    start_time = time.time()

    # 결과 JSON 기본 모양 (plan '워커 계약')
    result:dict = {
        "status": "success",
        "error": None,
        "error_code": None,
        "duration_sec": 0.0,       # 파일 전체 길이(초) — ffmpeg 가 모르면 0
        "transcribed_sec": 0.0,    # 실제로 읽어 받아쓴 길이(초)
        "truncated": False,        # 상한 때문에 앞부분만 들었는지
        "max_audio_sec": args.max_audio_sec,
        "language": "",
        "transcript": [],          # [{start, end, text}] — 전사 원문 (서버는 판정 뒤 이 폴더를 지움, FR-012)
        "speech_features": {},
        "format": "",
        "codec": "",
        "sample_rate": 0,
        "has_video": False,
        "audio_stream_count": 0,
        "repeat_dropped": 0,
        "timing": {},
    }

    #----------------------------------------------------------
    # 0) 파일 · 모델 확인
    #----------------------------------------------------------
    if not os.path.isfile(args.source):
        result.update({"status": "error", "error": "파일을 찾을 수 없음", "error_code": ERROR_NOT_FOUND})
        write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
        return 1
    if not args.stt_model:
        result.update({"status": "error", "error": "받아쓰기 모델 경로가 없음", "error_code": ERROR_STT_FAILED})
        write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
        return 1

    # 동영상 워커의 받아쓰기 함수 가져오기 (같은 폴더 — numpy · cv2 를 여기서 처음 불러옴)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from video_worker import load_audio, transcribe_audio, compute_speech_features   # noqa: E402

    ffmpeg_path = get_ffmpeg_path()
    print(f"*ffmpeg:{ffmpeg_path}")

    #----------------------------------------------------------
    # 1) 스트림 확인 (길이 · 코덱 — 잘림 판단에 씀)
    #----------------------------------------------------------
    stream_info = probe_streams(source_path=args.source, ffmpeg_path=ffmpeg_path, timeout_sec=args.probe_timeout_sec)
    result["duration_sec"] = stream_info["duration_sec"]
    result["format"] = stream_info["format_name"]
    result["codec"] = stream_info["audio_codec"]
    result["sample_rate"] = stream_info["sample_rate"]
    result["has_video"] = stream_info["has_video"]
    result["audio_stream_count"] = stream_info["audio_stream_count"]
    print(f"*길이:{stream_info['duration_sec']}초, 형식:{stream_info['format_name']}, 코덱:{stream_info['audio_codec']}")

    #----------------------------------------------------------
    # 2) 음성 읽기 (앞 max_audio_sec 초까지, 16kHz 모노) — 첫 음성 트랙만 (ffmpeg 기본 선택)
    #----------------------------------------------------------
    t0 = time.time()
    audio, load_error = load_audio(audio_path=args.source, ffmpeg_path=ffmpeg_path, max_sec=args.max_audio_sec)
    decode_sec = time.time() - t0
    if load_error != 0:
        result.update({"status": "error", "error": "음성을 디코딩하지 못함 (손상 · 암호화 · 지원하지 않는 코덱)",
                       "error_code": ERROR_DECODE_FAILED})
        write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
        return 1

    transcribed_sec = len(audio) / SAMPLE_RATE
    result["transcribed_sec"] = round(transcribed_sec, 2)

    # 잘림 판단 : 전체 길이를 알면 그 값으로, 모르면 '상한만큼 꽉 차게 읽었는지'로
    duration_sec = stream_info["duration_sec"]
    if duration_sec > 0:
        result["truncated"] = duration_sec > args.max_audio_sec + TRUNCATE_MARGIN_SEC
    else:
        result["truncated"] = args.max_audio_sec > 0 and transcribed_sec >= args.max_audio_sec - TRUNCATE_MARGIN_SEC
        result["duration_sec"] = round(transcribed_sec, 2)   # 모르면 읽은 길이로 채움

    # 음성 트랙을 못 읽었거나(소리 없는 파일) 길이가 0 이면 STT 를 건너뜀 → 서버가 no_speech 로 처리
    if transcribed_sec <= 0:
        print("*읽은 음성 없음 → 받아쓰기 건너뜀")
        result["speech_features"] = {"speech_sec": 0.0, "speech_ratio": 0.0, "chars_per_min": 0.0, "segment_count": 0}
        result["timing"] = {"decode_sec": round(decode_sec, 2), "stt_sec": 0.0, "total_sec": round(time.time() - start_time, 2)}
        write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
        return 0

    #----------------------------------------------------------
    # 3) 받아쓰기
    #----------------------------------------------------------
    stt_language = None
    if args.stt_language and args.stt_language != "None":
        stt_language = args.stt_language

    t0 = time.time()
    segments, detected_language, stt_error = transcribe_audio(audio=audio, model_path=args.stt_model,
                                                              language=stt_language,
                                                              no_speech_threshold=args.no_speech_threshold)
    stt_sec = time.time() - t0
    if stt_error != 0:
        result.update({"status": "error", "error": "받아쓰기(STT) 실패", "error_code": ERROR_STT_FAILED})
        write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
        return 1

    #----------------------------------------------------------
    # 4) 반복 환각 거르기 → 말소리 특징
    #----------------------------------------------------------
    kept_segments, repeat_dropped = collapse_repeats(segments=segments, min_repeat=args.repeat_collapse)
    if repeat_dropped > 0:
        print(f"*반복 문구 거름:{repeat_dropped}개")
    speech_features = compute_speech_features(segments=kept_segments, audio_sec=transcribed_sec)

    result["transcript"] = kept_segments
    result["language"] = detected_language
    result["speech_features"] = speech_features
    result["repeat_dropped"] = repeat_dropped
    result["timing"] = {"decode_sec": round(decode_sec, 2), "stt_sec": round(stt_sec, 2),
                        "total_sec": round(time.time() - start_time, 2)}
    print(f"*구간:{len(kept_segments)}개, 말하는 비율:{speech_features['speech_ratio']}, 잘림:{result['truncated']}")

    write_json(result=result, out_dir=args.out_dir, file_name=RESULT_JSON_NAME)
    return 0


#------------------------------------------------------------------
# 엔트리 포인트
#------------------------------------------------------------------
if __name__ == "__main__":
    parsed_args = parse_args()
    os.makedirs(parsed_args.out_dir, exist_ok=True)
    if parsed_args.probe:
        exit_code = run_probe(parsed_args)
    else:
        exit_code = run_transcribe(parsed_args)
    sys.exit(exit_code)
