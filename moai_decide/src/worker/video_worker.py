#----------------------------------------------------------------------
# moai_decide 동영상 추출 워커 (Phase 3)
# - 설치 : pip install yt-dlp opencv-python imageio-ffmpeg mlx-whisper numpy
#          (이 스크립트는 Decide/samples/.venv 의 Python 3.12 에서 실행된다.
#           그 venv 에 이미 위 패키지가 다 설치되어 있음)
# - 실행 : /Volumes/데이터/project/Decide/samples/.venv/bin/python video_worker.py \
#            --source <경로또는URL> --is-url 0 --out-dir <작업폴더> --stt-model <whisper경로>
# - 출처 : cli_decide/doc/design.md Phase 3
#          Decide/samples/youtube_av_classify.ipynb (장면 추출·STT 로직 이식)
#----------------------------------------------------------------------
# 이 워커는 moai_decide 서버(Python 3.9)가 subprocess 로 띄워 실행한다.
# 서버(3.9)에는 cv2/yt-dlp/mlx-whisper 가 없기 때문에, 무거운 추출 작업은
# 전부 이 워커(venv 3.12)가 하고 결과를 JSON 파일로 돌려준다.
#
# 처리 단계:
#   1) yt-dlp 다운로드 (URL인 경우) 또는 로컬 파일 확인
#   2) OpenCV 장면 추출 (1초마다 히스토그램 비교 → 6~12장) + 모자이크 1장
#   3) ffmpeg 음성 변환 (m4a/mp4 → 16kHz 모노 PCM)
#   4) mlx-whisper STT (구간별 전사 + 말하는 비율·분당 글자 수)
#   5) 결과를 <out-dir>/extract_result.json 으로 저장
#
# ※ 이 파일은 venv Python(3.12) 전용이다. 서버(3.9)에서 import 하지 않는다.
#----------------------------------------------------------------------

import os
import sys
import json
import time
import argparse
import subprocess

import numpy as np               # (opencv 설치시 같이 설치됨) 이미지 배열 처리
import cv2                       # pip install opencv-python  (동영상에서 프레임 읽기)

# 전역 상수들 선언
# ──────────────────────────────────────────────────────────────────────
SAMPLE_RATE:int = 16000          # Whisper 가 받는 음성 형식 : 16kHz (1초 = 숫자 16000개)
DEFAULT_FPS:float = 30.0         # 일부 파일은 fps 를 못 읽음 → 이 값으로 가정


#==============================================================
# 1) yt-dlp 다운로드 (design.md 태스크 3-1)
#==============================================================

#------------------------------------------------------------------
# 유튜브에서 원하는 형식 하나를 받아서 파일 경로와 영상 정보를 돌려줌
# => 화면용(소리 없는 mp4)과 소리용(m4a)을 따로 받기 위해 형식·파일 이름만 바꿔서 두 번 호출
#    (유튜브는 화면·소리를 원래 따로 저장해서, 합친 파일을 받으면 ffmpeg 로 나누는 과정이 더 필요함)
# -in : url = 'https://www.youtube.com/watch?v=gXuolDIhuYM'
# -in : save_dir = '/.../downloads'           (파일할 폴더)
# -in : format_text = yt-dlp 형식 선택 문자열 (예: 'bv*[height<=480][ext=mp4]/b[height<=480]/bv*/b')
# -in : name_suffix = 파일 이름 뒤에 붙일 글 ('' → 영상id.mp4 / '_audio' → 영상id_audio.m4a)
# -in : ffmpeg_path = 형식 변환에 쓸 ffmpeg 실행파일 경로
# -out: file_path:str = 받은 파일 경로 (실패시 '')
# -out: info:dict = {'id','title','duration','uploader'} (실패시 {})
# -option : max_bytes = 최대 파일 크기 bytes (0=제한 없음, [bong][2026-12-09] 추가)
# -out: error:int = 0=성공, 1001=다운로드 실패, 1002=파일 없음(크기 한도 초과 등)
#------------------------------------------------------------------
# [bong][2026-12-09] max_bytes 추가 : 이 크기를 넘는 파일은 받지 않음 (0 이면 제한 없음)
def download_media(url:str, save_dir:str, format_text:str, name_suffix:str, ffmpeg_path:str, max_bytes:int=0):
    assert url, f'url is empty'
    assert save_dir, f'save_dir is empty'

    file_path:str = ""
    info:dict = {}
    error:int = 0

    # yt-dlp 는 이 함수 안에서만 쓴다 (로컬 파일이면 안 불러와도 됨)
    import yt_dlp                # pip install yt-dlp

    # yt-dlp 옵션 설정
    ydl_options = {
        "format": format_text,                                       # 받을 형식 (화면/소리 선택 문자열)
        "outtmpl": os.path.join(save_dir, f"%(id)s{name_suffix}.%(ext)s"),  # 파일 이름 = 영상id + 접미사
        "ffmpeg_location": ffmpeg_path,                              # 형식 변환이 필요할 때 쓸 ffmpeg
        "noplaylist": True,                                          # 재생목록 링크가 들어와도 그 영상 하나만
        "quiet": True,                                                # yt-dlp 진행 로그 숨김
        "no_warnings": True,                                         # 경고 메시지 숨김
        "noprogress": True,                                          # 다운로드 진행률(%) 줄 숨김
    }
    # [bong][2026-12-09] 크기 한도 (yt-dlp 의 max_filesize : 이보다 큰 파일은 받지 않고 넘어감)
    if max_bytes > 0:
        ydl_options["max_filesize"] = max_bytes

    try:
        start_time = time.time()
        with yt_dlp.YoutubeDL(ydl_options) as ydl:
            raw_info = ydl.extract_info(url, download=True)          # 정보 가져오기 + 실제 파일 받기
            file_path = ydl.prepare_filename(raw_info)               # 실제로 저장된 파일 경로

        # [bong][2026-12-09] 크기 한도 때문에 yt-dlp 가 받지 않고 넘어간 경우 => 파일이 없음
        if not file_path or not os.path.exists(file_path):
            print(f"[error]download_media=>파일을 받지 못함 (크기 한도 {max_bytes} bytes 초과 또는 형식 없음): {url}")
            return "", {}, 1002

        info = {
            "id": raw_info.get("id", ""),
            "title": raw_info.get("title", ""),
            "duration": raw_info.get("duration", 0),                 # 영상 길이(초)
            "uploader": raw_info.get("uploader", ""),
        }
        elapsed_time = "{:.2f}".format(time.time() - start_time)
        print(f"*다운로드 완료:{file_path} ({elapsed_time}초)")

    except Exception as e:
        print(f"[error]download_media=>{e}")
        error = 1001

    return file_path, info, error


#==============================================================
# 2) OpenCV 장면 추출 + 모자이크 (design.md 태스크 3-3)
#==============================================================

#------------------------------------------------------------------
# 한 프레임(이미지)의 색 분포 히스토그램을 구함 => 두 장면이 비슷한지 비교할 때 사용
# -in : frame = OpenCV 로 읽은 BGR 이미지 (numpy 배열)
# -out: hist = 정규화된 HSV 히스토그램 (색상 50칸 x 채도 60칸)
#------------------------------------------------------------------
def frame_histogram(frame):
    # BGR → HSV : 밝기 변화보다 '색 구성' 변화에 민감하게 비교하기 위해서
    hsv_image = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    # 채널 0(색상 H), 1(채도 S) 로 2차원 히스토그램 계산
    hist = cv2.calcHist([hsv_image], [0, 1], None, [50, 60], [0, 180, 0, 256])
    # 이미지 크기와 상관없이 비교되도록 0~1 로 정규화
    cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)
    return hist


#------------------------------------------------------------------
# 리스트에서 개수만큼 '고르게 띄엄띄엄' 골라냄
# -in : items = [a, b, c, d, e, f]
# -in : count = 3
# -out: picked:list = [a, c, e] 처럼 처음~끝까지 고르게 고른 결과
#------------------------------------------------------------------
def pick_evenly(items:list, count:int):
    if len(items) <= count:       # 원래 개수가 적으면 전부 사용
        return list(items)

    picked:list = []
    step = len(items) / count     # 몇 개마다 하나씩 고를지 (소수 가능)
    for i in range(count):
        index = int(i * step)     # i 번째로 고를 위치
        picked.append(items[index])
    return picked


#------------------------------------------------------------------
# 동영상에서 장면 전환을 찾아 대표 프레임들을 뽑음
# => 1) interval_sec 마다 프레임을 읽고
#    2) 바로 앞 '장면'의 히스토그램과 비교해 유사도가 threshold 보다 낮으면 새 장면으로 기록
#    3) 장면이 너무 많으면 고르게 max_frames 개만, 너무 적으면 전체 구간에서 고르게 min_frames 개를 보충
# -in : video_path = '/.../downloads/gXuolDIhuYM.mp4'
# -option : interval_sec = 검사 간격(초) (default=1.0)
# -option : threshold = 장면 전환 기준 유사도 0~1 (default=0.6)
# -option : max_frames / min_frames = 최대 / 최소 장면 수 (default=12 / 6)
# -out: scenes:list = [{'time':초, 'frame':BGR이미지}, ...] 시간순 정렬
# -out: error:int = 0=성공, 1001=영상 열기 실패, 1002=프레임 없음
#------------------------------------------------------------------
def extract_scenes(video_path:str, interval_sec:float=1.0, threshold:float=0.6, max_frames:int=12, min_frames:int=6):
    assert video_path, f'video_path is empty'
    assert interval_sec > 0, f'interval_sec is wrong'

    scenes:list = []
    error:int = 0

    # 1) 동영상 열기
    capture = cv2.VideoCapture(video_path)
    if not capture.isOpened():
        print(f"[error]extract_scenes=>영상을 열 수 없음:{video_path}")
        return scenes, 1001

    fps = capture.get(cv2.CAP_PROP_FPS)                     # 초당 프레임 수
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    if fps <= 0:                                            # 일부 파일은 fps 를 못 읽음 → 기본값 사용
        fps = DEFAULT_FPS
    duration_sec = total_frames / fps
    print(f"*fps:{fps:.1f}, 전체프레임:{total_frames}, 길이:{duration_sec:.1f}초")

    # 2) interval_sec 마다 프레임을 읽으며 장면 전환 찾기
    all_samples:list = []         # 검사한 모든 프레임 (장면이 부족할 때 보충용)
    scene_samples:list = []       # 장면 전환으로 잡힌 프레임
    last_scene_hist = None        # 마지막으로 잡힌 장면의 히스토그램

    current_sec:float = 0.0
    while current_sec < duration_sec:
        # 원하는 시간(밀리초)으로 이동 후 프레임 1장 읽기
        capture.set(cv2.CAP_PROP_POS_MSEC, current_sec * 1000)
        is_read, frame = capture.read()
        if not is_read:
            break

        sample = {"time": round(current_sec, 1), "frame": frame}
        all_samples.append(sample)

        hist = frame_histogram(frame)
        if last_scene_hist is None:
            # 첫 프레임은 무조건 첫 장면
            scene_samples.append(sample)
            last_scene_hist = hist
        else:
            # 상관계수 비교 : 1 = 똑같음, 0 이하 = 전혀 다름
            similarity = cv2.compareHist(last_scene_hist, hist, cv2.HISTCMP_CORREL)
            if similarity < threshold:       # 앞 장면과 많이 다르면 새 장면
                scene_samples.append(sample)
                last_scene_hist = hist

        current_sec = current_sec + interval_sec

    capture.release()

    if len(all_samples) == 0:
        print(f"[error]extract_scenes=>읽은 프레임이 없음")
        return scenes, 1002

    print(f"*검사한 프레임:{len(all_samples)}개, 장면 전환:{len(scene_samples)}개")

    # 3) 장면 개수 맞추기
    if len(scene_samples) > max_frames:
        # 장면이 너무 많음 → 처음~끝까지 고르게 max_frames 개만
        scenes = pick_evenly(items=scene_samples, count=max_frames)
    elif len(scene_samples) < min_frames:
        # 장면이 너무 적음 (한 장면이 오래 가는 영상) → 전체 구간에서 고르게 뽑아서 보충
        extra_samples = pick_evenly(items=all_samples, count=min_frames)
        merged:dict = {}                       # 같은 시간이 두 번 들어가지 않도록 time 을 키로 합침
        for sample in scene_samples:
            merged[sample["time"]] = sample
        for sample in extra_samples:
            merged[sample["time"]] = sample
        scenes = sorted(merged.values(), key=lambda sample: sample["time"])
        scenes = pick_evenly(items=scenes, count=max_frames)
    else:
        scenes = scene_samples

    print(f"*최종 사용할 장면:{len(scenes)}개")
    return scenes, error


#------------------------------------------------------------------
# 뽑은 장면들을 JPEG 파일로 저장하고, 시간 정보와 함께 목록을 돌려줌
# => 서버가 나중에만 VLM 에 보낼 수 있게 파일로 남기는 것
# -in : scenes = extract_scenes() 결과 [{'time','frame'}, ...]
# -in : out_dir = 장면을 저장할 폴더 (자동 생성됨)
# -out: scene_list:list = [{'index':1, 'time':0.0, 'path':'/.../scene_01.jpg'}, ...]
# -out: frames:list = 저장에 쓴 BGR 프레임 목록 (모자이크 만드는 데 재사용)
#------------------------------------------------------------------
def save_scenes(scenes:list, out_dir:str):
    scene_list:list = []
    frames:list = []

    # 장면을 저장할 하위 폴더 준비
    scenes_dir = os.path.join(out_dir, "scenes")
    os.makedirs(scenes_dir, exist_ok=True)

    for index, scene in enumerate(scenes):
        # 파일 이름 : scene_01.jpg, scene_02.jpg ... (번호를 채워서 정렬되게)
        file_name = f"scene_{index + 1:02d}.jpg"
        file_path = os.path.join(scenes_dir, file_name)

        # BGR 프레임 → JPEG 저장 (cv2.imwrite 는 BGR 을 그대로 받아 JPEG 로 인코딩)
        is_written = cv2.imwrite(file_path, scene["frame"], [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not is_written:
            print(f"[error]save_scenes=>저장 실패:{file_path}")
            continue

        scene_list.append({
            "index": index + 1,
            "time": scene["time"],
            "path": file_path,
        })
        frames.append(scene["frame"])

    return scene_list, frames


#------------------------------------------------------------------
# 여러 장면을 격자로 이어 붙여 한 장의 모자이크 이미지를 만들고 저장
# => 판정 때 '영상 전체 흐름'을 한 번에 보여 주기 위해 사용 (이미지 여러 장 보내는 것보다 빠름)
# => cv2 로만 처리 (PIL 의존 없이) — 칸 하나씩 리사이즈해서 캔버스에 붙임
# -in : frames = [BGR이미지, ...]
# -in : out_path = 모자이크를 저장할 파일 경로 (예: '/.../mosaic.jpg')
# -option : columns = 한 줄에 몇 장 (default=4) / cell_width = 칸 하나의 가로(px) (default=320)
# -out: mosaic_path:str = 저장된 모자이크 경로 (실패시 '')
#------------------------------------------------------------------
def make_mosaic(frames:list, out_path:str, columns:int=4, cell_width:int=320):
    assert len(frames) > 0, f'frames is empty'

    mosaic_path:str = ""

    # 첫 장면 비율로 칸 높이 결정
    first_height, first_width = frames[0].shape[:2]
    cell_height = int(cell_width * first_height / first_width)

    rows = (len(frames) + columns - 1) // columns      # 필요한 줄 수 (올림)

    # 검정 캔버스 생성 (rows x columns 칸)
    canvas = np.zeros((rows * cell_height, columns * cell_width, 3), dtype=np.uint8)

    for index, frame in enumerate(frames):
        # 칸 크기에 맞춰 리사이즈
        cell_image = cv2.resize(frame, (cell_width, cell_height))
        # 붙일 위치 계산 (왼쪽→오른쪽, 위→아래)
        left = (index % columns) * cell_width
        top = (index // columns) * cell_height
        # 캔버스에 붙여넣기
        canvas[top:top + cell_height, left:left + cell_width] = cell_image

    # JPEG 로 저장
    is_written = cv2.imwrite(out_path, canvas, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if is_written:
        mosaic_path = out_path
        print(f"*모자이크 저장:{out_path} ({len(frames)}장, {columns}열)")
    else:
        print(f"[error]make_mosaic=>저장 실패:{out_path}")

    return mosaic_path


#==============================================================
# 3) ffmpeg 음성 변환 (design.md 태스크 3-2)
#==============================================================

#------------------------------------------------------------------
# imageio-ffmpeg 가 주는 ffmpeg 실행파일 경로를 돌려줌
# => 이 맥에는 ffmpeg 가 별도 설치되어 있지 않으므로 imageio-ffmpeg 에 번들된 것을 사용
# -out: ffmpeg_path:str = ffmpeg 실행파일 경로
#------------------------------------------------------------------
def get_ffmpeg_path() -> str:
    import imageio_ffmpeg        # pip install imageio-ffmpeg  (ffmpeg 실행파일 제공)
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    return ffmpeg_path


#------------------------------------------------------------------
# 음성 파일을 Whisper 입력 형식(16kHz, 모노, -1~1 실수 배열)으로 읽음
# => ffmpeg 로 m4a(또는 mp4 안의 음성 트랙)를 16비트 정수 PCM 으로 변환해 numpy 배열로 전달
# -in : audio_path = '/.../downloads/gXuolDIhuYM_audio.m4a' (로컬 영상이면 영상 파일 자체)
# -in : ffmpeg_path = ffmpeg 실행파일 경로
# -option : max_sec = 앞에서부터 몇 초까지만 읽을지 (default=0, 0=전체)
# -option : sample_rate = 목표 샘플링 레이트 (default=16000)
# -out: audio:np.ndarray = float32 배열 (길이 = 초 x 16000) (실패시 빈 배열)
# -out: error:int = 0=성공, 1001=변환 실패
#------------------------------------------------------------------
def load_audio(audio_path:str, ffmpeg_path:str, max_sec:int=0, sample_rate:int=SAMPLE_RATE):
    assert audio_path, f'audio_path is empty'

    audio = np.zeros(0, dtype=np.float32)
    error:int = 0

    # ffmpeg 명령 만들기 : 입력 파일 → 16비트 정수 PCM, 모노, sample_rate Hz 로 표준출력(-)에 내보냄
    command:list = [ffmpeg_path, "-nostdin", "-i", audio_path]
    if max_sec > 0:
        command = command + ["-t", str(max_sec)]          # 앞 max_sec 초만 자름
    command = command + ["-f", "s16le", "-ac", "1", "-ar", str(sample_rate), "-"]

    try:
        completed = subprocess.run(command, capture_output=True, check=True)
        pcm_int16 = np.frombuffer(completed.stdout, dtype=np.int16)   # 바이트 → 16비트 정수 배열
        audio = pcm_int16.astype(np.float32) / 32768.0                # -32768~32767 → -1.0~1.0
    except subprocess.CalledProcessError as e:
        # [bong][2026-12-08] ffmpeg exit code 234 = "Output file does not contain any stream"
        #   => 영상에 음성 트랙이 없는 경우 (yt-dlp video-only 파일)
        #   => 에러가 아니라 '음성 없음'으로 처리 (빈 배열 반환, error=0)
        stderr_text = e.stderr.decode('utf-8', 'replace') if e.stderr else ""
        if "does not contain any stream" in stderr_text or e.returncode == 234:
            print(f"*load_audio=>음성 트랙 없음 (영상만 있는 파일)")
            audio = np.zeros(0, dtype=np.float32)
            error = 0   # 에러가 아니라 '음성 없음'
        else:
            print(f"[error]load_audio=>{e}")
            error = 1001
    except Exception as e:
        print(f"[error]load_audio=>{e}")
        error = 1001

    return audio, error


#==============================================================
# 4) mlx-whisper STT (design.md 태스크 3-4)
#==============================================================

#------------------------------------------------------------------
# 음성 배열을 Whisper 로 받아써서 구간(segment) 목록을 돌려줌
# => 음악/잡음 구간에서 Whisper 가 말을 지어내는(환각) 경우가 있어서,
#    '말이 아닐 확률(no_speech_prob)'이 높고 '자신감(avg_logprob)'이 낮은 구간은 버림
# -in : audio = load_audio() 결과 배열
# -in : model_path = '/Volumes/데이터/project/Decide/models/whisper-large-v3-turbo'
# -option : language = None=자동감지, 'ko', 'en' ... (default=None)
# -option : no_speech_threshold = 이보다 '말 아님' 확률이 높으면 버림 (default=0.6)
# -out: segments:list = [{'start','end','text'}, ...] 시간순
# -out: language_code:str = 감지된 언어 코드 ('ko', 'en' ...)
# -out: error:int = 0=성공, 1001=받아쓰기 실패
#------------------------------------------------------------------
def transcribe_audio(audio, model_path:str, language=None, no_speech_threshold:float=0.6):
    assert len(audio) > 0, f'audio is empty'
    assert model_path, f'model_path is empty'

    segments:list = []
    language_code:str = ""
    error:int = 0

    # mlx-whisper 는 이 함수 안에서만 불러온다 (--skip-stt 인 경우 안 불러와도 됨)
    import mlx_whisper           # pip install mlx-whisper  (애플 실리콘용 Whisper)

    try:
        start_time = time.time()
        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=model_path,         # 로컬 모델 경로 (HuggingFace 다운로드 안 함)
            language=language,                  # None 이면 앞 30초로 언어를 자동 감지
            temperature=0.0,                    # 0 = 가장 확률 높은 글만 (무작위성 없음)
            condition_on_previous_text=False,   # 앞 구간 글을 다음 구간 힌트로 안 씀 → 반복 환각 줄임
            verbose=None,                       # 진행 상황을 화면에 안 찍음
        )
        elapsed_time = "{:.2f}".format(time.time() - start_time)
        language_code = result.get("language", "")
        print(f"*받아쓰기 완료 : {elapsed_time}초, 언어:{language_code}, 원본 구간:{len(result['segments'])}개")

        # 구간별로 걸러서 담기
        dropped_count:int = 0
        for segment in result["segments"]:
            text = segment["text"].strip()
            is_empty = text == ""
            # '말이 아닌데 지어낸 것 같은' 구간 : no_speech 확률이 높고 평균 logprob 가 낮음
            is_not_speech = segment.get("no_speech_prob", 0) > no_speech_threshold and segment.get("avg_logprob", 0) < -1.0
            if is_empty or is_not_speech:
                dropped_count = dropped_count + 1
                continue
            segments.append({
                "start": round(segment["start"], 1),   # 구간 시작(초)
                "end": round(segment["end"], 1),       # 구간 끝(초)
                "text": text,
            })
        print(f"*사용할 구간:{len(segments)}개 (버린 구간:{dropped_count}개)")

    except Exception as e:
        print(f"[error]transcribe_audio=>{e}")
        error = 1001

    return segments, language_code, error


#------------------------------------------------------------------
# 받아쓰기 결과로 '말이 얼마나 많은 영상인지' 특징을 계산
# => 말이 거의 없으면 음악·게임 플레이·ASMR, 말이 빽빽하면 강의·뉴스·토크 쪽일 가능성이 높음
# -in : segments = transcribe_audio() 결과
# -in : audio_sec = 분석한 음성 길이(초)
# -out: features:dict = {'speech_sec','speech_ratio','chars_per_min','segment_count'}
#------------------------------------------------------------------
def compute_speech_features(segments:list, audio_sec:float):
    assert audio_sec > 0, f'audio_sec is wrong'

    # 1) 말하는 시간 · 글자 수 합계
    speech_sec:float = 0.0
    total_chars:int = 0
    for segment in segments:
        speech_sec = speech_sec + (segment["end"] - segment["start"])
        total_chars = total_chars + len(segment["text"].replace(" ", ""))   # 띄어쓰기 빼고 글자 수

    # 2) 비율 · 속도 계산
    speech_ratio = min(speech_sec / audio_sec, 1.0)          # 0~1 : 전체 중 말하는 구간 비율
    chars_per_min = total_chars / (audio_sec / 60.0)         # 분당 글자 수 (말의 빽빽함)

    features = {
        "speech_sec": round(speech_sec, 1),
        "speech_ratio": round(speech_ratio, 2),
        "chars_per_min": round(chars_per_min, 1),
        "segment_count": len(segments),
    }
    return features


#==============================================================
# 5) 메인 오케스트레이션
#==============================================================

#------------------------------------------------------------------
# 로컬 영상 파일에서 기본 영상 정보(id·title·duration)를 뽑음
# => URL 이 아닐 때 yt-dlp info 가 없으므로 파일 이름과 cv2 로 채움
# -in : video_path = '/.../downloads/jNQXAC9IVRw.mp4'
# -out: info:dict = {'id','title','duration','uploader'}
#------------------------------------------------------------------
def get_local_video_info(video_path:str):
    # id · title : 파일 이름 (확장자 제외)
    base_name = os.path.splitext(os.path.basename(video_path))[0]

    # duration : cv2 로 프레임 수 / fps 계산
    duration = 0
    capture = cv2.VideoCapture(video_path)
    if capture.isOpened():
        fps = capture.get(cv2.CAP_PROP_FPS)
        total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if fps <= 0:
            fps = DEFAULT_FPS
        duration = int(total_frames / fps)
    capture.release()

    info = {
        "id": base_name,
        "title": base_name,
        "duration": duration,
        "uploader": "",
    }
    return info


#------------------------------------------------------------------
# CLI 인자를 파싱한다
# -out: args = 파싱된 인자 객체
#------------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(description="moai_decide 동영상 추출 워커")
    parser.add_argument("--source", required=True, help="동영상 경로 또는 URL")
    parser.add_argument("--is-url", type=int, default=0, help="1=URL, 0=로컬 파일")
    parser.add_argument("--out-dir", required=True, help="장면·모자이크·JSON을 저장할 작업 폴더")
    parser.add_argument("--stt-model", default="", help="whisper 모델 경로 (빈값=STT 건너뜀)")
    parser.add_argument("--max-audio-sec", type=int, default=1200, help="STT 최대 전사 시간(초)")
    parser.add_argument("--stt-language", default="None", help="STT 언어 (None=자동감지, ko, en)")
    parser.add_argument("--interval-sec", type=float, default=1.0, help="장면 검사 간격(초)")
    parser.add_argument("--scene-threshold", type=float, default=0.6, help="장면 전환 기준 유사도")
    parser.add_argument("--max-frames", type=int, default=12, help="최대 장면 수")
    parser.add_argument("--min-frames", type=int, default=6, help="최소 장면 수")
    parser.add_argument("--video-format", default="bv*[height<=480][ext=mp4]/b[height<=480]/bv*/b", help="yt-dlp 화면 형식")
    parser.add_argument("--audio-format", default="ba[abr<=128][ext=m4a]/ba/b", help="yt-dlp 소리 형식")
    parser.add_argument("--no-speech-threshold", type=float, default=0.6, help="STT '말 아님' 임계값")
    parser.add_argument("--skip-stt", type=int, default=0, help="1=STT 건너뜀 (빠른 테스트용)")
    # [bong][2026-12-09] URL 다운로드 최대 크기 (MB, 0=제한 없음) => settings 의 LIMITS.MAX_DOWNLOAD_MB
    parser.add_argument("--max-download-mb", type=int, default=0, help="URL 다운로드 최대 크기 MB (0=제한 없음)")
    return parser.parse_args()


#------------------------------------------------------------------
# 워커 메인 : 다운로드 → 장면 → 음성 → STT → JSON 저장
# -in : args = parse_args() 결과
# -out: error:int = 0=성공, 그외=실패 (JSON 에도 기록됨)
#------------------------------------------------------------------
def main(args):
    start_time = time.time()

    # 작업 폴더 준비
    out_dir = args.out_dir
    os.makedirs(out_dir, exist_ok=True)

    # 결과 JSON 에 담을 기본 구조
    result:dict = {
        "status": "success",
        "error": None,
        "source": args.source,
        "is_url": bool(args.is_url),
        "video": {},
        "video_path": "",
        "audio_path": "",
        "scenes": [],
        "mosaic_path": "",
        "transcript": [],
        "language": "",
        "audio_sec": 0.0,
        "speech_features": {},
        "timing": {},
    }

    # STT 언어 : "None" 문자열은 자동감지(None)로 변환
    stt_language = None
    if args.stt_language and args.stt_language != "None":
        stt_language = args.stt_language

    # ffmpeg 경로 (이미지 io-ffmpeg 번들)
    ffmpeg_path = get_ffmpeg_path()
    print(f"*ffmpeg:{ffmpeg_path}")

    #----------------------------------------------------------
    # 1) 다운로드 (URL) 또는 로컬 파일 확인
    #----------------------------------------------------------
    download_sec:float = 0.0
    if args.is_url:
        # URL → yt-dlp 로 화면·소리 따로 받기
        # save_dir = 작업 폴더 아래 downloads
        save_dir = os.path.join(out_dir, "downloads")
        os.makedirs(save_dir, exist_ok=True)

        t0 = time.time()
        video_path, video_info, error = download_media(
            url=args.source, save_dir=save_dir,
            format_text=args.video_format, name_suffix="", ffmpeg_path=ffmpeg_path,
            max_bytes=args.max_download_mb * 1024 * 1024,   # [bong][2026-12-09] 크기 한도 전달
        )
        if error != 0:
            result["status"] = "error"
            result["error"] = "영상 다운로드 실패"
            write_result(result, out_dir)
            return 1
        audio_path, _, error = download_media(
            url=args.source, save_dir=save_dir,
            format_text=args.audio_format, name_suffix="_audio", ffmpeg_path=ffmpeg_path,
            max_bytes=args.max_download_mb * 1024 * 1024,   # [bong][2026-12-09] 크기 한도 전달
        )
        if error != 0:
            result["status"] = "error"
            result["error"] = "음성 다운로드 실패"
            write_result(result, out_dir)
            return 1
        download_sec = time.time() - t0
    else:
        # 로컬 파일 → 그대로 사용
        video_path = args.source
        if not os.path.exists(video_path):
            result["status"] = "error"
            result["error"] = f"파일을 찾을 수 없음: {video_path}"
            write_result(result, out_dir)
            return 1

        # 로컬 영상 정보 (id·title·duration)
        video_info = get_local_video_info(video_path)

        # [bong][2026-12-08] 로컬 파일 옆에 별도 음성 파일이 있으면 사용
        #   => yt-dlp가 video-only(mp4)와 audio-only(m4a)를 따로 받은 경우
        #   => 예: gXuolDIhuYM.mp4 + gXuolDIhuYM_audio.m4a
        #   => 영상 파일 이름에서 _audio.m4a 를 찾아 voice 소스로 사용
        video_dir = os.path.dirname(video_path)
        video_stem = os.path.splitext(os.path.basename(video_path))[0]
        candidate_audio = os.path.join(video_dir, f"{video_stem}_audio.m4a")
        if os.path.exists(candidate_audio):
            # 별도 음성 파일이 있으면 사용 (영상에서 음성 추출 불필요)
            audio_path = candidate_audio
            print(f"*별도 음성 파일 발견: {candidate_audio}")
        else:
            # 별도 음성 파일이 없으면 영상 파일 자체에서 음성 추출 시도
            # (영상에 음성 트랙이 있으면 ffmpeg 가 추출, 없으면 빈 배열 → STT 스킵)
            audio_path = video_path

    result["video"] = video_info
    result["video_path"] = video_path
    result["audio_path"] = audio_path
    print(f"*영상:{video_path}")
    print(f"*제목:{video_info.get('title','')} / 길이:{video_info.get('duration',0)}초")

    #----------------------------------------------------------
    # 2) 장면 추출 + 모자이크
    #----------------------------------------------------------
    scene_sec:float = 0.0
    t0 = time.time()
    scenes, error = extract_scenes(
        video_path=video_path,
        interval_sec=args.interval_sec,
        threshold=args.scene_threshold,
        max_frames=args.max_frames,
        min_frames=args.min_frames,
    )
    if error != 0:
        result["status"] = "error"
        result["error"] = f"장면 추출 실패 (code={error})"
        write_result(result, out_dir)
        return 1

    # 장면을 JPEG 로 저장 + 모자이크 생성
    scene_list, frames = save_scenes(scenes=scenes, out_dir=out_dir)
    mosaic_path = make_mosaic(frames=frames, out_path=os.path.join(out_dir, "mosaic.jpg"))
    scene_sec = time.time() - t0

    result["scenes"] = scene_list
    result["mosaic_path"] = mosaic_path
    print(f"*장면 저장:{len(scene_list)}장, 모자이크:{'OK' if mosaic_path else '실패'}")

    #----------------------------------------------------------
    # 3) 음성 변환 + 4) STT
    #----------------------------------------------------------
    stt_sec:float = 0.0
    if args.skip_stt or not args.stt_model:
        # STT 건너뜀 (빠른 테스트 또는 모델 미설정)
        print("*STT:건너뜀 (--skip-stt 또는 stt-model 미설정)")
        result["transcript"] = []
        result["language"] = ""
        result["audio_sec"] = 0.0
        result["speech_features"] = {}
    else:
        t0 = time.time()
        # 음성 읽기 (16kHz 모노 PCM)
        audio, error = load_audio(audio_path=audio_path, ffmpeg_path=ffmpeg_path, max_sec=args.max_audio_sec)
        if error != 0:
            result["status"] = "error"
            result["error"] = "음성 변환 실패"
            write_result(result, out_dir)
            return 1

        # [bong][2026-12-08] 음성 트랙이 없는 경우 (영상만 있는 파일)
        #   => 빈 배열이면 STT 건너뜀 (에러가 아니라 '음성 없음')
        audio_sec = len(audio) / SAMPLE_RATE
        if len(audio) == 0:
            print(f"*STT:음성 트랙 없음 → 건너뜀")
            result["transcript"] = []
            result["language"] = ""
            result["audio_sec"] = 0.0
            result["speech_features"] = {}
        else:
            result["audio_sec"] = round(audio_sec, 1)
            print(f"*읽은 음성 길이:{audio_sec:.1f}초")

            # 받아쓰기
            segments, detected_language, error = transcribe_audio(
                audio=audio,
                model_path=args.stt_model,
                language=stt_language,
                no_speech_threshold=args.no_speech_threshold,
            )
            if error != 0:
                result["status"] = "error"
                result["error"] = "STT 받아쓰기 실패"
                write_result(result, out_dir)
                return 1

            # 음성 특징 계산
            speech_features = compute_speech_features(segments=segments, audio_sec=audio_sec)
            stt_sec = time.time() - t0

            result["transcript"] = segments
            result["language"] = detected_language
            result["speech_features"] = speech_features
            print(f"*말하는 비율:{speech_features['speech_ratio']} / 분당 글자 수:{speech_features['chars_per_min']}")

    #----------------------------------------------------------
    # 5) 타이밍 기록 + JSON 저장
    #----------------------------------------------------------
    total_sec = time.time() - start_time
    result["timing"] = {
        "download_sec": round(download_sec, 2),
        "scene_sec": round(scene_sec, 2),
        "stt_sec": round(stt_sec, 2),
        "total_sec": round(total_sec, 2),
    }

    write_result(result, out_dir)
    print(f"*전체 완료:{total_sec:.2f}초")
    return 0


#------------------------------------------------------------------
# 결과를 JSON 파일로 저장한다
# -in : result = 저장할 결과 dict
# -in : out_dir = 저장할 폴더
# -out: result_path:str = 저장된 JSON 경로
#------------------------------------------------------------------
def write_result(result:dict, out_dir:str):
    result_path = os.path.join(out_dir, "extract_result.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"*결과 저장:{result_path}")
    # 서버가 경로를 찾을 수 있게 stdout 에도 찍음
    print(f"*RESULT_JSON:{result_path}")
    return result_path


#------------------------------------------------------------------
# 엔트리 포인트
#------------------------------------------------------------------
if __name__ == "__main__":
    args = parse_args()
    exit_code = main(args)
    sys.exit(exit_code)