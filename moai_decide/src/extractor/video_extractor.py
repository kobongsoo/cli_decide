#----------------------------------------------------------------------
# 동영상 추출 서버 래퍼 (moai_decide Phase 3)
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.extractor.video_extractor import extract_video
# - 출처 : moai_decide design.md Phase 3 (태스크 3-1~3-4 통합)
# - 주의 : 이 모듈은 서버(Python 3.9)에서 실행된다.
#          무거운 추출 작업(yt-dlp·cv2·ffmpeg·mlx-whisper)은
#          Decide/samples/.venv (Python 3.12) 워커 subprocess 가 처리한다.
#----------------------------------------------------------------------
# design.md 의 태스크 3-1(다운로드)·3-2(ffmpeg)·3-3(장면)·3-4(STT)는
# 추출 의존성이 venv 에만 있어서 단일 워커 스크립트(video_worker.py)로
# 통합되었다. 이 모듈은 그 워커를 띄우고 결과를 읽어오는 얇은 래퍼다.
#
# 처리 흐름:
#   1) source 가 URL 인지 로컬 파일인지 판별
#   2) 작업 폴더(out_dir) 준비
#   3) settings.yaml 의 VIDEO 설정으로 워커 CLI 인자 조립
#   4) subprocess 로 워커 실행 (venv Python)
#   5) <out_dir>/extract_result.json 읽어 dict 로 반환
#----------------------------------------------------------------------

import os
import json
import subprocess
import tempfile
import time
# [bong][2026-12-09] 요청마다 겹치지 않는 작업 폴더 이름을 만들기 위해 추가
import uuid

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
# 워커 stdout 에서 결과 JSON 경로를 찾는 접두사 (video_worker.py 가 찍음)
RESULT_JSON_PREFIX:str = "*RESULT_JSON:"
# 워커 실패 시 반환할 기본 에러 코드
ERROR_WORKER_FAILED:int = 3001
ERROR_WORKER_TIMEOUT:int = 3002
ERROR_JSON_MISSING:int = 3003
ERROR_JSON_BAD:int = 3004


#------------------------------------------------------------------
# source 값이 URL인지 로컬 파일인지 판별한다.
# => http:// 또는 https:// 로 시작하면 URL, 아니면 로컬 파일로 본다.
# -in : source:str = '/.../video.mp4' 또는 'https://www.youtube.com/watch?v=...'
# -out: is_url:bool = True=URL, False=로컬 파일
#------------------------------------------------------------------
def is_url_source(source:str) -> bool:
    assert source, f'source is empty'

    is_url = source.startswith("http://") or source.startswith("https://")
    return is_url


#------------------------------------------------------------------
# settings.yaml 의 VIDEO 섹션을 읽어 워커 실행에 필요한 값들을 모은다.
# => VIDEO 섹션이 없으면 안전한 기본값을 쓴다 (서버가 안 꺼지게).
# -in : settings:dict = _load_settings() 결과 (settings.yaml 전체)
# -out: video_cfg:dict = {
#         'worker_python', 'worker_script', 'stt_model_path', 'tmp_dir',
#         'stt_language', 'scene_interval_sec', 'scene_threshold',
#         'min_frames', 'max_frames', 'no_speech_threshold', 'worker_timeout_sec',
#         'video_format', 'audio_format', 'max_audio_sec',
#       }
#------------------------------------------------------------------
def build_worker_config(settings:dict) -> dict:
    assert isinstance(settings, dict), f'settings must be dict'

    # VIDEO 섹션 읽기 (없으면 빈 dict → 아래에서 기본값 채움)
    video_section = settings.get("VIDEO", {})

    # LIMITS 섹션도 읽음 (max_frames, max_audio_sec 는 LIMITS 와 동기화)
    limits_section = settings.get("LIMITS", {})
    # DOWNLOAD 섹션 (yt-dlp 형식 문자열)
    download_section = settings.get("DOWNLOAD", {})

    # 서버 루트(moai_decide/) 절대 경로 계산
    # 이 파일 위치: <base>/src/extractor/video_extractor.py
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    # WORKER_PYTHON 기본값 : venv Python
    default_worker_python = "/Volumes/데이터/project/Decide/samples/.venv/bin/python"
    # WORKER_SCRIPT 기본값 : 서버 루트 기준 상대 경로
    default_worker_script = os.path.join(base_dir, "src", "worker", "video_worker.py")
    # STT 모델 기본값
    default_stt_model = "/Volumes/데이터/project/Decide/models/whisper-large-v3-turbo"
    # TMP_DIR 기본값
    default_tmp_dir = os.path.join(tempfile.gettempdir(), "moai_decide_video")

    # video_cfg 조립 : 설정값이 있으면 쓰고, 없으면 기본값
    video_cfg = {
        # 워커 실행 파일 (venv Python)
        "worker_python": video_section.get("WORKER_PYTHON", default_worker_python),
        # 워커 스크립트 절대 경로
        "worker_script": video_section.get("WORKER_SCRIPT", default_worker_script),
        # whisper 모델 경로
        "stt_model_path": video_section.get("STT_MODEL_PATH", default_stt_model),
        # 작업 폴더 (장면·모자이크·JSON 저장)
        "tmp_dir": video_section.get("TMP_DIR", default_tmp_dir),
        # STT 언어 ("None"=자동감지)
        "stt_language": video_section.get("STT_LANGUAGE", "None"),
        # 장면 추출 파라미터
        "scene_interval_sec": video_section.get("SCENE_INTERVAL_SEC", 1.0),
        "scene_threshold": video_section.get("SCENE_THRESHOLD", 0.6),
        "min_frames": video_section.get("MIN_FRAMES", 6),
        "max_frames": video_section.get("MAX_FRAMES", limits_section.get("MAX_FRAMES", 12)),
        # STT '말 아님' 임계값
        "no_speech_threshold": video_section.get("NO_SPEECH_THRESHOLD", 0.6),
        # 워커 subprocess 최대 대기 시간(초)
        "worker_timeout_sec": video_section.get("WORKER_TIMEOUT_SEC", 600),
        # yt-dlp 형식 문자열 (DOWNLOAD 섹션에서)
        "video_format": download_section.get("VIDEO_FORMAT", "bv*[height<=480][ext=mp4]/b[height<=480]/bv*/b"),
        "audio_format": download_section.get("AUDIO_FORMAT", "ba[abr<=128][ext=m4a]/ba/b"),
        # STT 최대 전사 시간(초) — LIMITS 와 동기화
        "max_audio_sec": limits_section.get("MAX_AUDIO_SEC", 1200),
        # [bong][2026-12-09] URL 다운로드 최대 크기 (MB) => 예전에는 동영상에 크기 제한이 없었다 (M1 · M9)
        "max_download_mb": limits_section.get("MAX_DOWNLOAD_MB", 500),
    }

    # [bong][2026-12-09] 최소 장면 수가 최대 장면 수보다 크지 않게 맞춤
    #   => 요청 옵션으로 max_frames=3 을 주면 min_frames(6) 보다 작아지므로 min 을 max 에 맞춘다.
    if video_cfg["min_frames"] > video_cfg["max_frames"]:
        video_cfg["min_frames"] = video_cfg["max_frames"]

    # worker_script 가 상대 경로면 서버 루트 기준으로 변환
    worker_script = video_cfg["worker_script"]
    if not os.path.isabs(worker_script):
        worker_script = os.path.normpath(os.path.join(base_dir, worker_script))
        video_cfg["worker_script"] = worker_script

    return video_cfg


#------------------------------------------------------------------
# 워커 subprocess 를 실행하고 결과를 읽어온다.
# => video_worker.py 가 <out_dir>/extract_result.json 을 쓰므로,
#    이 함수는 그 파일을 읽어 dict 로 돌려준다.
# -in : source:str = 동영상 경로 또는 URL
# -in : video_cfg:dict = build_worker_config() 결과
# -in : is_url:bool = source 가 URL 인지 (True/False)
# -option : out_dir:str = 작업 폴더 (빈값이면 자동 생성)
# -option : skip_stt:int = 1 이면 STT 건너뜀 (빠른 테스트용, default=0)
# -out: result:dict = extract_result.json 내용 (실패시 error 키 포함)
# -out: error:int = 0=성공, 3001=워커 실패, 3002=타임아웃, 3003=JSON 없음, 3004=JSON 파싱 실패
#------------------------------------------------------------------
def run_worker(source:str, video_cfg:dict, is_url:bool, out_dir:str="", skip_stt:int=0):
    assert source, f'source is empty'
    assert video_cfg, f'video_cfg is empty'

    result:dict = {}
    error:int = 0

    #==============================================================
    # 1) 작업 폴더 준비
    # [bong][2026-12-09] 요청마다 겹치지 않는 폴더를 쓰도록 수정
    #   => 예전에는 소스 이름으로만 폴더를 만들어서
    #      - 유튜브 주소는 전부 'watch' 폴더 (watch?v=... 의 ? 앞부분)
    #      - 긴 로컬 경로는 앞 50글자가 같으면 같은 폴더
    #      가 되었고, 일괄 처리에서 서로 덮어쓰거나 이전 영상 결과를 읽을 수 있었다.
    #   => 사람이 알아보기 쉬운 이름(앞 40자) + 겹치지 않는 고유값(uuid 12자리)으로 만든다.
    #==============================================================
    if not out_dir:
        readable_name = _safe_folder_name(source)[:40]   # 사람이 알아보기 위한 이름 부분
        unique_suffix = uuid.uuid4().hex[:12]            # 요청마다 다른 고유값 (겹치지 않게)
        folder_name = f"{readable_name}_{unique_suffix}"  # 예) 'watch_3f9a1c0b2d4e'
        out_dir = os.path.join(video_cfg["tmp_dir"], folder_name)
    os.makedirs(out_dir, exist_ok=True)

    # [bong][2026-12-09] 이전 실행의 결과 JSON 이 남아 있으면 먼저 지움
    #   => 호출자가 out_dir 을 직접 넘겨 같은 폴더를 다시 쓰는 경우,
    #      이번 워커가 죽어서 새 JSON 을 못 쓰면 옛 JSON 을 이번 결과로 착각하게 된다.
    old_result_path = os.path.join(out_dir, "extract_result.json")
    if os.path.exists(old_result_path):
        os.remove(old_result_path)
        print(f"*이전 결과 JSON 삭제: {old_result_path}")

    # 2) 워커 CLI 인자 조립
    command:list = [
        video_cfg["worker_python"],                 # venv Python
        video_cfg["worker_script"],                 # 워커 스크립트
        "--source", source,                         # 입력 (경로 또는 URL)
        "--is-url", str(1 if is_url else 0),        # URL 여부
        "--out-dir", out_dir,                       # 작업 폴더
        "--stt-model", video_cfg["stt_model_path"], # whisper 모델
        "--max-audio-sec", str(video_cfg["max_audio_sec"]),
        "--stt-language", video_cfg["stt_language"],
        "--interval-sec", str(video_cfg["scene_interval_sec"]),
        "--scene-threshold", str(video_cfg["scene_threshold"]),
        "--max-frames", str(video_cfg["max_frames"]),
        "--min-frames", str(video_cfg["min_frames"]),
        "--video-format", video_cfg["video_format"],
        "--audio-format", video_cfg["audio_format"],
        "--no-speech-threshold", str(video_cfg["no_speech_threshold"]),
        "--skip-stt", str(skip_stt),
        "--max-download-mb", str(video_cfg["max_download_mb"]),   # [bong][2026-12-09] 다운로드 크기 한도
    ]

    print(f"*워커 실행: {video_cfg['worker_python']}")
    print(f"*작업 폴더: {out_dir}")
    print(f"*skip_stt: {skip_stt}")

    # 3) subprocess 실행
    start_time = time.time()
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=video_cfg["worker_timeout_sec"],
        )
    except subprocess.TimeoutExpired:
        print(f"[error]run_worker=>워커 타임아웃({video_cfg['worker_timeout_sec']}초)")
        return {}, ERROR_WORKER_TIMEOUT
    except Exception as e:
        print(f"[error]run_worker=>{e}")
        return {}, ERROR_WORKER_FAILED

    elapsed_time = "{:.2f}".format(time.time() - start_time)
    print(f"*워커 종료 시간: {elapsed_time}초, 종료코드: {completed.returncode}")

    # 워커 stderr 는 로그로 남긴다 (디버그용)
    if completed.stderr:
        print(f"*워커 stderr:\n{completed.stderr[:1000]}")

    # 워커가 비정상 종료했어도 JSON 은 있을 수 있다 (부분 결과)
    # → JSON 이 있으면 읽고, 없으면 종료코드로 판단
    # 4) 결과 JSON 읽기
    result_path = os.path.join(out_dir, "extract_result.json")
    if not os.path.exists(result_path):
        # JSON 파일이 없으면 워커가 시작도 못 한 것
        print(f"[error]run_worker=>결과 JSON 없음: {result_path}")
        print(f"*워커 stdout:\n{completed.stdout[:2000]}")
        return {}, ERROR_JSON_MISSING

    # JSON 파일 읽기
    try:
        with open(result_path, "r", encoding="utf-8") as f:
            result = json.load(f)
    except Exception as e:
        print(f"[error]run_worker=>JSON 파싱 실패: {e}")
        return {}, ERROR_JSON_BAD

    # 5) 워커 내부 에러 확인
    # status 가 "error" 이면 워커가 중간에 실패한 것
    worker_status = result.get("status", "")
    if worker_status == "error":
        worker_error = result.get("error", "")
        print(f"[error]run_worker=>워커 에러: {worker_error}")
        error = ERROR_WORKER_FAILED
    else:
        error = 0

    #==============================================================
    # [bong][2026-12-09] 워커 종료코드도 확인
    #   => 예전에는 종료코드를 보지 않고 JSON 만 있으면 성공으로 봤다.
    #      워커가 0 이 아닌 코드로 끝났으면 JSON 의 status 와 상관없이 실패로 처리한다.
    #==============================================================
    if completed.returncode != 0 and error == 0:
        print(f"[error]run_worker=>워커 비정상 종료 (종료코드={completed.returncode})")
        result["status"] = "error"
        result["error"] = f"워커 비정상 종료 (종료코드={completed.returncode})"
        error = ERROR_WORKER_FAILED

    # [bong][2026-12-09] 작업 폴더 경로를 결과에 담음 => 서버가 분류를 끝낸 뒤 이 폴더를 지울 수 있게 (M9)
    result["work_dir"] = out_dir

    return result, error


#------------------------------------------------------------------
# source 문자열에서 안전한 폴더 이름을 만든다.
# => URL 이나 경로에 있는 특수문자(~, /, :, ? 등)를 제거해서
#    파일시스템에서 쓸 수 있는 폴더 이름으로 변환.
# -in : source:str = '/.../video.mp4' 또는 'https://www.youtube.com/watch?v=abc'
# -out: folder:str = 안전한 폴더 이름 (예: 'video', 'watch')
# [bong][2026-12-09] 주의: 이 이름은 서로 다른 소스끼리 겹칠 수 있다 (유튜브 주소는 전부 'watch').
#   => 작업 폴더로 쓸 때는 반드시 run_worker() 처럼 고유값(uuid)을 붙여서 쓴다.
#------------------------------------------------------------------
def _safe_folder_name(source:str) -> str:
    assert source, f'source is empty'

    # 파일 이름이면 확장자 제거
    name = source

    # URL 이면 마지막 경로 조각 사용
    if name.startswith("http://") or name.startswith("https://"):
        # '?' 뒤 쿼리 스트링 제거
        name = name.split("?")[0]
        # 마지막 '/' 뒤 부분 사용
        name = name.rstrip("/").split("/")[-1]

    # 파일 이름이면 확장자 제거
    name = os.path.splitext(name)[0]

    # 안전한 문자만 남김 (영숫자, _, -)
    safe_chars:list = []
    for char in name:
        if char.isalnum() or char in ("_", "-"):
            safe_chars.append(char)
        else:
            safe_chars.append("_")   # 그 외 문자는 _ 로 대체

    folder = "".join(safe_chars)

    # 너무 길면 앞 50자만
    if len(folder) > 50:
        folder = folder[:50]

    # 빈 이름이면 기본값
    if not folder or folder == "_":
        folder = "video"

    return folder


#------------------------------------------------------------------
# 동영상 추출 메인 함수 : 워커 subprocess 호출 → 결과 dict 반환
# => 서버(app.py)가 부르는 유일한 진입점
# -in : source:str = 동영상 경로 또는 URL
# -in : settings:dict = settings.yaml 전체 dict
# -option : out_dir:str = 작업 폴더 (빈값이면 자동 생성)
# -option : skip_stt:int = 1 이면 STT 건너뜀 (default=0)
# -out: result:dict = extract_result.json 내용
# -out: error:int = 0=성공, 그외=실패
#------------------------------------------------------------------
def extract_video(source:str, settings:dict, out_dir:str="", skip_stt:int=0):
    assert source, f'source is empty'
    assert isinstance(settings, dict), f'settings must be dict'

    result:dict = {}
    error:int = 0

    # 1) URL 인지 판별
    is_url = is_url_source(source)
    print(f"*extract_video=>source:{source}, is_url:{is_url}")

    # 2) 워커 설정 조립
    video_cfg = build_worker_config(settings=settings)

    # 3) 워커 실행 + 결과 읽기
    result, error = run_worker(
        source=source,
        video_cfg=video_cfg,
        is_url=is_url,
        out_dir=out_dir,
        skip_stt=skip_stt,
    )

    return result, error