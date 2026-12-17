#----------------------------------------------------------------------
# 음성 추출 서버 래퍼 — 음성 워커(스트림 확인 · 받아쓰기) 실행 · 결과 JSON 읽기 · 작업 폴더 지우기 (MD-017)
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.extractor.audio_extractor import build_audio_worker_config, probe_audio, extract_audio
# - 출처 : cli_decide/specs/MD-017-audio-classify/plan.md '워커 계약' · video_extractor.py 와 같은 꼴
# - 주의 : 이 모듈은 서버(.venv Python 3.12)에서 실행된다.
#          무거운 작업(ffmpeg · mlx-whisper)은 VIDEO.WORKER_PYTHON (Decide/samples/.venv) 의 워커가 한다.
#----------------------------------------------------------------------
# 처리 흐름 (extract_audio):
#   1) 요청마다 겹치지 않는 작업 폴더를 AUDIO.TMP_DIR 아래에 만듦
#   2) URL 이면 작업 폴더 안에 내려받음 (MAX_DOWNLOAD_MB 한도, 내부망 차단은 서버 입구에서 이미 검사)
#   3) 워커를 인자 목록으로 실행 (셸을 쓰지 않음 → 경로에 특수문자가 있어도 안전)
#   4) <작업폴더>/extract_result.json 을 읽음
#   5) 작업 폴더를 지움 — 전사 원문이 디스크에 남지 않게 (FR-012, KEEP_WORK_DIR 예외)
#----------------------------------------------------------------------
# 호출 예시
# audio_cfg = build_audio_worker_config(settings)
# probe, error_code, message = probe_audio(path="/data/회의.mp4", audio_cfg=audio_cfg)
# => probe = {"has_video": False, "has_audio": True, "duration_sec": 183.2, ...}
# result, error_code, message = extract_audio(source="/data/회의.mp3", audio_cfg=audio_cfg)
# => result = {"transcript": [{"start":0.0,"end":4.2,"text":"…"}], "duration_sec": 183.2, ...}
#----------------------------------------------------------------------

import os
import sys
import json
import time
import shutil
import tempfile
import subprocess
import uuid

# [bong][2026-12-17] MD-017 : URL 음성 직링크를 서버가 먼저 내려받음 (워커는 로컬 파일만 받음)
from src.loader.doc_loader import download_url
from src.loader.audio_detect import DEFAULT_AUDIO_EXTENSIONS, normalize_extensions

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
RESULT_JSON_NAME:str = "extract_result.json"
PROBE_JSON_NAME:str = "probe.json"

# 오류 코드 (응답 error.code 로 그대로 씀)
ERROR_DECODE_FAILED:str = "AUDIO_DECODE_FAILED"   # ffmpeg 가 읽지 못함
ERROR_EXTRACTION:str = "EXTRACTION_ERROR"         # 워커 실패 · 시간 초과 · 결과 없음 · STT 실패
ERROR_DOWNLOAD:str = "DL_ERROR"                   # URL 내려받기 실패
ERROR_MODEL:str = "MODEL_ERROR"                   # 받아쓰기 모델 · 워커 환경 없음
ERROR_NOT_FOUND:str = "PATH_NOT_FOUND"

# settings.yaml AUDIO 절이 비었을 때 쓰는 기본값 (settings.yaml 과 같게)
DEFAULT_AUDIO_SETTINGS = {
    "ENABLED": True,
    "EXTENSIONS": list(DEFAULT_AUDIO_EXTENSIONS),
    "WORKER_SCRIPT": "src/worker/audio_worker.py",
    "TMP_DIR": "/tmp/moai_decide_audio",
    "WORKER_TIMEOUT_SEC": 3600,
    "PROBE_TIMEOUT_SEC": 20,
    "MAX_AUDIO_SEC": 7200,
    "SYNC_MAX_SEC": 600,
    "CHUNK_CHARS": 150,                # [bong][2026-12-17] 0 → 150 (e2e 희석 문제, settings.yaml 주석 참고)
    "CHUNK_OVERLAP_SEGMENTS": 1,
    "SPLIT_SENTENCES": True,           # [bong][2026-12-17] 받아쓰기 조각을 문장 단위로 나눠 묶음 (희석 방지)
    "COMBINE_MIN_P": 0.02,
    "MIN_SPEECH_RATIO": 0.05,
    "MIN_TRANSCRIPT_CHARS": 20,
    "REPEAT_COLLAPSE": 3,
    "KEEP_WORK_DIR": False,
}

# 판정 결과에 영향을 주는 AUDIO 값 → 정책 지문 구성 요소 'audio_settings' (MD-006, tasks T013)
#   => 워커 시간 · 폴더처럼 결과를 바꾸지 않는 값은 넣지 않는다 (지문이 쓸데없이 바뀌어 재분류 대상이 되지 않게)
AUDIO_FINGERPRINT_KEYS = ["CHUNK_CHARS", "CHUNK_OVERLAP_SEGMENTS", "SPLIT_SENTENCES", "COMBINE_MIN_P", "MIN_SPEECH_RATIO",
                          "MIN_TRANSCRIPT_CHARS", "REPEAT_COLLAPSE"]

# 워커 결과 status=error 일 때 워커 error_code → 응답 오류 코드
WORKER_ERROR_TO_RESPONSE = {
    "AUDIO_DECODE_FAILED": ERROR_DECODE_FAILED,
    "STT_FAILED": ERROR_EXTRACTION,
    "PATH_NOT_FOUND": ERROR_NOT_FOUND,
}


#------------------------------------------------------------------
# AUDIO 설정에 빠진 키를 기본값으로 채운 새 dict 를 돌려준다.
# -in : audio_section:dict = settings.yaml 의 AUDIO 절 (None 이어도 됨)
# -out: merged:dict = 모든 키가 있는 설정 (EXTENSIONS 는 소문자 '.mp3' 모양으로 정리)
#------------------------------------------------------------------
def merge_audio_settings(audio_section) -> dict:
    merged:dict = dict(DEFAULT_AUDIO_SETTINGS)
    if audio_section:
        for key, value in audio_section.items():
            if value is not None:
                merged[key] = value
    merged["EXTENSIONS"] = normalize_extensions(merged.get("EXTENSIONS"))
    if not merged["EXTENSIONS"]:
        merged["EXTENSIONS"] = list(DEFAULT_AUDIO_EXTENSIONS)
    return merged


#------------------------------------------------------------------
# 정책 지문에 넣을 AUDIO 값만 골라낸다. (기본값까지 합친 값)
# -in : audio_settings:dict = merge_audio_settings() 결과
# -out: values:dict = {"CHUNK_CHARS": 0, ...}
#------------------------------------------------------------------
def audio_fingerprint_values(audio_settings:dict) -> dict:
    values:dict = {}
    for key in AUDIO_FINGERPRINT_KEYS:
        values[key] = audio_settings.get(key)
    return values


#------------------------------------------------------------------
# 워커 실행에 필요한 값을 모은다. (VIDEO 절의 워커 파이썬 · STT 모델 · 언어 · '말 아님' 임계값을 같이 씀)
# -in : settings:dict = settings.yaml 전체
# -out: audio_cfg:dict = {'worker_python','worker_script','stt_model_path','stt_language','no_speech_threshold',
#                         'tmp_dir','worker_timeout_sec','probe_timeout_sec','max_audio_sec','repeat_collapse',
#                         'max_download_mb','keep_work_dir','extensions'}
#------------------------------------------------------------------
def build_audio_worker_config(settings:dict) -> dict:
    assert isinstance(settings, dict), f'settings must be dict'

    video_section = settings.get("VIDEO") or {}
    limits_section = settings.get("LIMITS") or {}
    audio_settings = merge_audio_settings(settings.get("AUDIO"))

    # 서버 루트(moai_decide/) 절대 경로 — 이 파일 위치: <base>/src/extractor/audio_extractor.py
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    # 워커 스크립트 : 상대 경로면 서버 루트 기준으로 바꿈
    worker_script = str(audio_settings.get("WORKER_SCRIPT") or DEFAULT_AUDIO_SETTINGS["WORKER_SCRIPT"])
    if not os.path.isabs(worker_script):
        worker_script = os.path.normpath(os.path.join(base_dir, worker_script))

    audio_cfg = {
        "worker_python": video_section.get("WORKER_PYTHON", "/Volumes/데이터/project/Decide/samples/.venv/bin/python"),
        "worker_script": worker_script,
        "stt_model_path": video_section.get("STT_MODEL_PATH", "/Volumes/데이터/project/Decide/models/whisper-large-v3-turbo"),
        "stt_language": str(video_section.get("STT_LANGUAGE", "None")),
        "no_speech_threshold": float(video_section.get("NO_SPEECH_THRESHOLD", 0.6)),
        "tmp_dir": str(audio_settings.get("TMP_DIR") or os.path.join(tempfile.gettempdir(), "moai_decide_audio")),
        "worker_timeout_sec": int(audio_settings.get("WORKER_TIMEOUT_SEC", 3600)),
        "probe_timeout_sec": int(audio_settings.get("PROBE_TIMEOUT_SEC", 20)),
        "max_audio_sec": int(audio_settings.get("MAX_AUDIO_SEC", 7200)),
        "repeat_collapse": int(audio_settings.get("REPEAT_COLLAPSE", 3)),
        "max_download_mb": int(limits_section.get("MAX_DOWNLOAD_MB", 500)),
        "keep_work_dir": bool(audio_settings.get("KEEP_WORK_DIR", False)),
        "extensions": list(audio_settings["EXTENSIONS"]),
    }
    return audio_cfg


#------------------------------------------------------------------
# 받아쓰기를 할 수 있는 환경인지 본다. (리눅스 설치형은 mlx-whisper 가 없음 — spec Assumptions)
# -in : audio_cfg:dict = build_audio_worker_config() 결과
# -out: ok:bool = True 면 받아쓰기 가능
# -out: message:str = 안 되면 이유 (응답 MODEL_ERROR 상세)
#------------------------------------------------------------------
def stt_available(audio_cfg:dict):
    is_mac = sys.platform == "darwin"
    if not is_mac:
        return False, "음성 받아쓰기 모델 없음 — 받아쓰기(mlx-whisper)는 macOS(애플 실리콘)에서만 됩니다."
    if not os.path.isfile(str(audio_cfg.get("worker_python") or "")):
        return False, f"음성 받아쓰기 모델 없음 — 워커 파이썬이 없습니다: {audio_cfg.get('worker_python')}"
    if not os.path.isfile(str(audio_cfg.get("worker_script") or "")):
        return False, f"음성 워커 스크립트가 없습니다: {audio_cfg.get('worker_script')}"
    if not os.path.isdir(str(audio_cfg.get("stt_model_path") or "")):
        return False, f"음성 받아쓰기 모델 없음 — 모델 폴더가 없습니다: {audio_cfg.get('stt_model_path')}"
    return True, ""


#------------------------------------------------------------------
# 요청마다 겹치지 않는 작업 폴더를 만든다. (uuid 12자리)
# -in : audio_cfg:dict, prefix:str = 'probe' | 'stt'
# -out: work_dir:str = '/tmp/moai_decide_audio/stt_3f9a1c0b2d4e'
#------------------------------------------------------------------
def make_work_dir(audio_cfg:dict, prefix:str) -> str:
    tmp_root = audio_cfg["tmp_dir"]
    os.makedirs(tmp_root, exist_ok=True)
    work_dir = os.path.join(tmp_root, f"{prefix}_{uuid.uuid4().hex[:12]}")
    os.makedirs(work_dir, exist_ok=True)
    return work_dir


#------------------------------------------------------------------
# 작업 폴더를 지운다. (TMP_DIR 아래 폴더만 — 다른 경로를 실수로 지우지 않게, KEEP_WORK_DIR 이면 남김)
# -in : work_dir:str, audio_cfg:dict
# -out: removed:bool = True 면 지움
#------------------------------------------------------------------
def remove_work_dir(work_dir:str, audio_cfg:dict) -> bool:
    if not work_dir or not os.path.isdir(work_dir):
        return False
    if audio_cfg.get("keep_work_dir"):
        print(f"*음성 작업 폴더 남김(KEEP_WORK_DIR): {work_dir}")
        return False

    real_work_dir = os.path.realpath(work_dir)
    real_tmp_root = os.path.realpath(audio_cfg["tmp_dir"])
    if not real_work_dir.startswith(real_tmp_root + os.sep):
        print(f"[warn]remove_work_dir=>TMP_DIR 밖의 폴더라 지우지 않음: {work_dir}")
        return False

    shutil.rmtree(real_work_dir, ignore_errors=True)
    return True


#------------------------------------------------------------------
# 워커를 실행하고 결과 JSON 을 읽는다. (probe · 받아쓰기 공용)
# -in : command:list = 워커 명령 (인자 목록 — 셸 안 씀)
# -in : timeout_sec:int = 최대 대기(초)
# -in : result_path:str = 워커가 쓸 JSON 경로
# -out: result:dict = JSON 내용 (실패시 {} 또는 status=error 인 dict)
# -out: error_code:str = '' 이면 성공, 아니면 응답 오류 코드
# -out: message:str = 오류 메시지
#------------------------------------------------------------------
def run_audio_worker(command:list, timeout_sec:int, result_path:str):
    assert command, f'command is empty'

    # 1) 실행
    start_time = time.time()
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        print(f"[error]run_audio_worker=>워커 시간 초과({timeout_sec}초)")
        return {}, ERROR_EXTRACTION, f"음성 워커 시간 초과 ({timeout_sec}초)"
    except Exception as e:
        print(f"[error]run_audio_worker=>{e}")
        return {}, ERROR_EXTRACTION, f"음성 워커 실행 실패: {e}"

    elapsed_time = "{:.2f}".format(time.time() - start_time)
    print(f"*음성 워커 종료: {elapsed_time}초, 종료코드: {completed.returncode}")
    # 워커 stderr 는 앞부분만 로그로 (전사 원문은 stdout · stderr 에 찍지 않음 — FR-012)
    if completed.stderr and completed.returncode != 0:
        print(f"*음성 워커 stderr:\n{completed.stderr[:800]}")

    # 2) 결과 JSON 읽기
    if not os.path.exists(result_path):
        return {}, ERROR_EXTRACTION, "음성 워커 결과 없음"
    try:
        with open(result_path, "r", encoding="utf-8") as result_file:
            result = json.load(result_file)
    except Exception as e:
        print(f"[error]run_audio_worker=>JSON 파싱 실패: {e}")
        return {}, ERROR_EXTRACTION, "음성 워커 결과를 읽지 못함"

    # 3) 워커가 알린 오류
    if result.get("status") == "error":
        worker_code = str(result.get("error_code") or "")
        response_code = WORKER_ERROR_TO_RESPONSE.get(worker_code, ERROR_EXTRACTION)
        return result, response_code, str(result.get("error") or "음성 처리 실패")

    # 4) JSON 은 성공인데 종료코드가 0 이 아니면 실패로 봄 (동영상 래퍼와 같은 규칙)
    if completed.returncode != 0:
        return result, ERROR_EXTRACTION, f"음성 워커 비정상 종료 (종료코드={completed.returncode})"

    return result, "", ""


#------------------------------------------------------------------
# 로컬 파일의 스트림을 확인한다. (영상 스트림 유무 · 길이 · 코덱) — 소리만 든 .mp4 판별 · 동기 길이 검사에 씀
# -in : path:str = '/data/회의.mp4' (로컬 파일만)
# -in : audio_cfg:dict = build_audio_worker_config() 결과
# -out: probe:dict = {'has_video','has_audio','duration_sec','format_name','audio_codec','sample_rate',…}
# -out: error_code:str = '' 이면 성공 (AUDIO_DECODE_FAILED = 읽지 못함)
# -out: message:str
#------------------------------------------------------------------
def probe_audio(path:str, audio_cfg:dict):
    assert path, f'path is empty'

    work_dir = make_work_dir(audio_cfg=audio_cfg, prefix="probe")
    try:
        result_path = os.path.join(work_dir, PROBE_JSON_NAME)
        command:list = [
            audio_cfg["worker_python"],
            audio_cfg["worker_script"],
            "--probe", "1",
            "--source", path,
            "--out-dir", work_dir,
            "--probe-timeout-sec", str(audio_cfg["probe_timeout_sec"]),
        ]
        # 워커 자체가 뜨는 시간까지 더해 넉넉하게 (파이썬 시작 + ffmpeg)
        probe, error_code, message = run_audio_worker(command=command, timeout_sec=audio_cfg["probe_timeout_sec"] + 30,
                                                      result_path=result_path)
        return probe, error_code, message
    finally:
        remove_work_dir(work_dir=work_dir, audio_cfg=audio_cfg)


#------------------------------------------------------------------
# 음성을 받아쓴다. (URL 이면 먼저 내려받음) — 작업 폴더는 끝나면 늘 지움
# -in : source:str = '/data/회의.mp3' 또는 'https://…/a.mp3'
# -in : audio_cfg:dict = build_audio_worker_config() 결과
# -option : max_audio_sec:int = 받아쓸 최대 길이(초) (default=0 → audio_cfg 값)
# -out: result:dict = 워커 결과 {transcript, duration_sec, transcribed_sec, truncated, language, speech_features,
#                                format, codec, sample_rate, has_video, repeat_dropped, timing}
# -out: error_code:str = '' 이면 성공
# -out: message:str
#------------------------------------------------------------------
def extract_audio(source:str, audio_cfg:dict, max_audio_sec:int=0):
    assert source, f'source is empty'

    if max_audio_sec <= 0:
        max_audio_sec = audio_cfg["max_audio_sec"]

    work_dir = make_work_dir(audio_cfg=audio_cfg, prefix="stt")
    try:
        #==============================================================
        # 1) URL 이면 작업 폴더 안에 내려받기 (크기 한도 — 내부망 차단은 서버 입구 validate_source_path 가 함)
        #==============================================================
        local_path = source
        is_url = source.startswith("http://") or source.startswith("https://")
        if is_url:
            download_dir = os.path.join(work_dir, "_src")
            max_bytes = audio_cfg["max_download_mb"] * 1024 * 1024
            local_path, _file_size, download_error = download_url(source, tmp_dir=download_dir, max_bytes=max_bytes)
            if download_error != 0:
                message = f"음성 다운로드 실패 (code={download_error}, 최대 {audio_cfg['max_download_mb']}MB)"
                return {}, ERROR_DOWNLOAD, message

        #==============================================================
        # 2) 워커 실행 (받아쓰기 모드)
        #==============================================================
        result_path = os.path.join(work_dir, RESULT_JSON_NAME)
        command:list = [
            audio_cfg["worker_python"],
            audio_cfg["worker_script"],
            "--source", local_path,
            "--out-dir", work_dir,
            "--stt-model", audio_cfg["stt_model_path"],
            "--stt-language", audio_cfg["stt_language"],
            "--max-audio-sec", str(int(max_audio_sec)),
            "--no-speech-threshold", str(audio_cfg["no_speech_threshold"]),
            "--repeat-collapse", str(audio_cfg["repeat_collapse"]),
            "--probe-timeout-sec", str(audio_cfg["probe_timeout_sec"]),
        ]
        print(f"*음성 워커 실행: 상한 {max_audio_sec}초, 작업 폴더 {work_dir}")
        result, error_code, message = run_audio_worker(command=command, timeout_sec=audio_cfg["worker_timeout_sec"],
                                                       result_path=result_path)
        return result, error_code, message
    finally:
        #==============================================================
        # 3) 작업 폴더 지우기 — 전사 JSON · 내려받은 파일이 남지 않게 (FR-012)
        #==============================================================
        remove_work_dir(work_dir=work_dir, audio_cfg=audio_cfg)
