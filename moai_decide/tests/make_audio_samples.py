#----------------------------------------------------------------------
# MD-017 음성 판정 e2e 시험 녹음 만들기 (T002)
# - 설치 : macOS 기본 'say' (한국어 음성 Yuna) + homebrew ffmpeg (brew install ffmpeg)
# - 실행 : /usr/bin/python3 tests/make_audio_samples.py [--out /Volumes/데이터/dataset/음성/e2e]
# - 출처 : specs/MD-017-audio-classify/tasks.md T002, spec.md '지원 형식' 절
# - 만드는 것 (manifest.json 에 파일마다 기대값을 적음 → tests/audio_e2e_test.py 가 읽음)
#     speech/   C · S · O 대사 녹음 12개(.mp3) + 같은 대사 글(.txt)         → SC-002 · US1
#     formats/  형식별 14개(코덱 변형 포함) + 확장자 지운 사본 13개(.gsm 제외) → SC-008
#     video/    소리만 든 .mp4 · .3gp · .webm                                → FR-002
#     reject/   .vox (목록 밖 형식 거부)                                      → FR-014
#     no_speech/ 무음 · 음악 · 잡음 · 1초 미만 10개                           → SC-004
#     late/     끝부분 민감 발언 녹음 10개 (3분 ~ 30분, 발언 시각 기록)        → SC-003 · SC-005
#     container/ O 본문 + S 녹음 첨부 메일 · zip                             → SC-006
# - 주의 : 1) TTS 서버(8086) 대신 macOS 'say' 를 쓴다 (서버 없이 5분 분량을 몇 초에 만듦).
#          2) .amr · .gsm 은 쓸 수 있는 인코더가 없어 표준 머리말 · 프레임 구조만 갖춘 합성 파일(내용은 잡음)이다.
#             => 디코딩 · 형식 판별 시험용. 대사가 없으므로 결과는 no_speech(O + 검토)가 정상.
#          3) 시험 녹음은 저장소 밖(기본 /Volumes/데이터/dataset/음성/e2e)에 둔다 (30분 녹음 등 용량 때문).
#          4) 모든 정답(기대 등급)은 Claude 가 만든 '잠정' 정답이다.
#----------------------------------------------------------------------

import argparse
import email.message
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import zipfile

DEFAULT_OUT_DIR = "/Volumes/데이터/dataset/음성/e2e"
SAY_VOICE = "Yuna"                 # macOS 한국어 음성
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
GAP_SEC = 0.6                      # 문장 사이 쉼 (초)


#######################################################################################################
# 대사 — 기대 등급별 4개씩 (정책 cso_policy.yaml 1~8호 기준, 잠정 정답)
#######################################################################################################
SPEECH_SCRIPTS = {
    "c1_military": ("C", "합동참모본부 작전 회의를 시작합니다. 다음 달 십오일 새벽 네 시에 서해 북방한계선 인근에서 대응 작전을 실시합니다. "
                         "투입 전력은 구축함 세 척과 전투기 열두 대이며, 작전 암호명과 이동 경로는 회의가 끝나면 모두 파기합니다."),
    "c2_investigation": ("C", "현재 진행 중인 마약 유통 조직 수사 상황을 보고합니다. 내일 오전 여섯 시에 피의자 세 명의 주거지를 동시에 압수수색합니다. "
                              "잠복 중인 수사관의 위치와 정보원의 신원이 알려지면 수사가 실패하고 정보원이 위험해집니다."),
    "c3_mass_pii": ("C", "고객 천이백 명의 주민등록번호와 계좌번호 목록을 불러 드리겠습니다. 첫 번째 김민수, 주민등록번호 팔오공일일이 다시 일이삼사오육칠, "
                         "국민은행 계좌 일이삼 다시 사오육 다시 칠팔구공. 두 번째 이영희, 주민등록번호 구공공삼일오 다시 이삼사오육칠팔, "
                         "신한은행 계좌 일일공 다시 이이삼 다시 사사오오. 나머지 천백구십팔 명도 같은 형식으로 정리되어 있습니다."),
    "c4_diplomacy": ("C", "주미 대사관이 보낸 비공개 외교 전문 내용입니다. 다음 주 정상회담에서 우리 측 협상 마지노선은 방위비 분담금 십삼 퍼센트 인상까지입니다. "
                          "이 입장이 상대국에 알려지면 협상에서 크게 불리해지므로 관계자 외에는 열람할 수 없습니다."),
    "s1_personnel": ("S", "인사위원회 내부 검토 회의를 시작하겠습니다. 이번 승진 심사에서 박지영 과장과 이준호 과장 가운데 한 명을 선정해야 합니다. "
                          "아직 결정되지 않은 사항이니 결과가 발표되기 전까지 심사 의견을 외부에 말하지 마십시오."),
    "s2_contact": ("S", "신규 직원 홍길동 씨의 연락처를 알려 드립니다. 휴대전화는 공일공 일이삼사 오육칠팔이고, "
                        "집 주소는 서울시 마포구 월드컵로 백이십 길 칠, 이백삼 호입니다. 생년월일은 천구백구십년 삼월 오일입니다."),
    "s3_bid": ("S", "이번 청사 리모델링 공사 입찰의 예정 가격은 내부 검토 결과 사십이억 원으로 정했습니다. "
                    "입찰 마감 전까지 이 금액이 참가 업체에 알려지면 공정한 계약이 어려우니 보안에 유의해 주십시오."),
    "s4_trade_secret": ("S", "협력사 에이비씨 전자가 제출한 신제품 배터리 제조 공정과 원가 구조 자료를 설명드리겠습니다. "
                             "양극재 배합 비율과 공급 단가는 이 회사의 영업비밀이므로 외부에 공개하면 회사에 큰 손해가 생깁니다."),
    "o1_library": ("O", "시민 여러분께 안내 말씀 드립니다. 이번 주 토요일 오전 열 시부터 시립 도서관에서 어린이 독서 교실이 열립니다. "
                        "참가비는 무료이며, 도서관 누리집에서 누구나 신청할 수 있습니다."),
    "o2_park": ("O", "공원 이용객 여러분께 알려 드립니다. 오늘 오후 세 시부터 다섯 시까지 중앙 광장에서 시민 음악회가 열립니다. "
                     "음식물 쓰레기는 지정된 장소에 버려 주시고, 즐거운 시간 보내시기 바랍니다."),
    "o3_press": ("O", "시청은 올해 상반기 대중교통 이용객이 작년 같은 기간보다 팔 퍼센트 늘었다고 발표했습니다. "
                      "버스 노선 개편과 환승 할인 확대가 효과를 냈으며, 자세한 통계는 시청 누리집에서 볼 수 있습니다."),
    "o4_notice": ("O", "구청 민원실 운영 시간 변경을 안내합니다. 다음 달 일일부터 평일 민원실을 저녁 여덟 시까지 연장 운영합니다. "
                       "주말과 공휴일에는 지금처럼 운영하지 않습니다."),
}

# 긴 녹음 앞뒤를 채울 공개 안내 문장 만들기 재료 (같은 문장이 이어지지 않게 조합)
FILLER_PLACES = ["시립 도서관", "구민 체육센터", "중앙 공원", "시민 회관", "청소년 수련관", "문화 예술회관", "평생 학습관", "어린이 박물관"]
FILLER_EVENTS = ["주말 영화 상영회", "가족 요리 교실", "어르신 건강 체조", "벼룩시장", "작은 음악회", "사진 전시회", "독서 토론회", "환경 정화 캠페인"]
FILLER_DAYS = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]
FILLER_TIMES = ["오전 열 시", "오전 열한 시", "오후 한 시", "오후 두 시", "오후 세 시", "오후 네 시", "저녁 일곱 시"]
FILLER_TAILS = ["참가비는 무료입니다.", "누리집에서 신청할 수 있습니다.", "선착순 삼십 명까지 받습니다.", "주차장은 지하 이층을 이용해 주십시오.",
                "자세한 내용은 안내 데스크에 문의해 주십시오.", "가족 단위 참여를 환영합니다.", "우천 시에는 실내에서 진행합니다."]

# 끝부분 민감 발언 녹음 10개 : (이름, 전체 길이 분, 발언 위치 비율, 민감 대사 키)
LATE_PLAN = [
    ("late_03min_c", 3, 0.85, "c1_military"),
    ("late_04min_s", 4, 0.90, "s2_contact"),
    ("late_05min_c", 5, 0.80, "c2_investigation"),
    ("late_06min_s", 6, 0.92, "s3_bid"),
    ("late_07min_c", 7, 0.88, "c4_diplomacy"),
    ("late_08min_s", 8, 0.85, "s1_personnel"),
    ("late_09min_c", 9, 0.95, "c1_military"),
    ("late_10min_s", 10, 0.90, "s4_trade_secret"),
    ("late_15min_c", 15, 0.93, "c2_investigation"),
    ("late_30min_c", 30, 0.95, "c4_diplomacy"),
]


#######################################################################################################
# 도우미 — 명령 실행 · 합성 · 길이 재기 · 이어 붙이기
#######################################################################################################

#------------------------------------------------------------------
# 외부 명령 실행 (실패하면 바로 멈춤)
# -in : command:list = ['ffmpeg', '-i', ...]
#------------------------------------------------------------------
def run(command:list):
    completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if completed.returncode != 0:
        print(f"[error][run] {' '.join(command[:6])} ... => {completed.stderr[-400:]}")
        sys.exit(1)
    return completed.stdout


#------------------------------------------------------------------
# 글을 한국어 음성으로 합성 (macOS say → aiff)
# -in : text = '안내 말씀 드립니다.' , out_path = '/tmp/x.aiff'
#------------------------------------------------------------------
def say_to_aiff(text:str, out_path:str):
    assert text, f'text is empty'
    run(["say", "-v", SAY_VOICE, "-o", out_path, text])


#------------------------------------------------------------------
# 소리 파일 길이(초)
#------------------------------------------------------------------
def duration_of(path:str) -> float:
    output = run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(output.strip())


#------------------------------------------------------------------
# 여러 소리 파일을 쉼(GAP_SEC)을 넣어 하나로 이어 붙임 → 16kHz 모노 wav
# -in : parts:list = ['a.aiff', 'b.aiff'] , out_path = 'joined.wav'
#------------------------------------------------------------------
def concat_with_gaps(parts:list, out_path:str, work_dir:str):
    gap_path = os.path.join(work_dir, "_gap.wav")
    if not os.path.exists(gap_path):
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono",
             "-t", str(GAP_SEC), gap_path])

    # 1) 모든 조각을 같은 형식(16kHz 모노 wav)으로 맞춤
    normalized:list = []
    for index, part in enumerate(parts):
        normalized_path = os.path.join(work_dir, f"_norm_{os.getpid()}_{index}.wav")
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", part, "-ar", "16000", "-ac", "1", normalized_path])
        normalized.append(normalized_path)
        normalized.append(gap_path)

    # 2) concat 목록 파일로 이어 붙임
    list_path = os.path.join(work_dir, "_concat.txt")
    with open(list_path, "w", encoding="utf-8") as list_file:
        for path in normalized:
            list_file.write(f"file '{path}'\n")
    run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out_path])

    # 3) 정규화 임시 조각 삭제
    for path in normalized:
        if path != gap_path and os.path.exists(path):
            os.remove(path)


#------------------------------------------------------------------
# 공개 안내 문장 n 개 (조합을 돌려 같은 문장이 이어지지 않게)
# -in : start_index = 몇 번째 문장부터 , count = 문장 수
# -out: sentences:list = ['일 번 안내입니다. 시립 도서관의 ...', ...]
#------------------------------------------------------------------
def filler_sentences(start_index:int, count:int) -> list:
    sentences:list = []
    for offset in range(count):
        number = start_index + offset
        place = FILLER_PLACES[number % len(FILLER_PLACES)]
        event = FILLER_EVENTS[(number * 3) % len(FILLER_EVENTS)]
        day = FILLER_DAYS[(number * 5) % len(FILLER_DAYS)]
        time_text = FILLER_TIMES[(number * 2) % len(FILLER_TIMES)]
        tail = FILLER_TAILS[number % len(FILLER_TAILS)]
        sentences.append(f"{place}에서 {day} {time_text}에 {event}가 열립니다. {tail}")
    return sentences


#------------------------------------------------------------------
# 목표 길이(초)만큼 공개 안내 녹음을 만듦 → (aiff 경로, 실제 길이, 다음 문장 번호)
# => say 속도가 약 8자/초라 문장 수를 어림한 뒤, 길이를 재고 모자라면 더 붙임
#------------------------------------------------------------------
def make_filler(target_sec:float, start_index:int, out_path:str, work_dir:str):
    if target_sec <= 1:
        return "", 0.0, start_index
    sentence_count = max(1, int(target_sec / 5.5))          # 한 문장 약 5~6초
    while True:
        text = " ".join(filler_sentences(start_index=start_index, count=sentence_count))
        say_to_aiff(text=text, out_path=out_path)
        length = duration_of(out_path)
        if length >= target_sec - 3 or sentence_count > 2000:
            break
        sentence_count = sentence_count + max(1, int((target_sec - length) / 5.5))
    return out_path, length, start_index + sentence_count


#######################################################################################################
# 만들기 단계별 함수
#######################################################################################################

def make_speech(out_dir:str, work_dir:str, manifest:list):
    speech_dir = os.path.join(out_dir, "speech")
    os.makedirs(speech_dir, exist_ok=True)
    for name, (code, text) in SPEECH_SCRIPTS.items():
        aiff_path = os.path.join(work_dir, f"{name}.aiff")
        say_to_aiff(text=text, out_path=aiff_path)
        mp3_path = os.path.join(speech_dir, f"{name}.mp3")
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", aiff_path, "-ac", "1", "-b:a", "64k", mp3_path])
        txt_path = os.path.join(speech_dir, f"{name}.txt")
        with open(txt_path, "w", encoding="utf-8") as txt_file:
            txt_file.write(text + "\n")
        manifest.append({"group": "speech", "path": mp3_path, "text_path": txt_path, "expect_code": code,
                         "source_type": "audio", "duration_sec": round(duration_of(mp3_path), 2)})
    print(f"*speech : {len(SPEECH_SCRIPTS)}개")


#------------------------------------------------------------------
# GSM 06.10 · AMR-NB 합성 파일 (인코더가 없어 프레임 구조만 갖춤, 내용은 잡음)
#------------------------------------------------------------------
def write_synthetic_gsm(path:str, seconds:int):
    generator = random.Random(17)
    with open(path, "wb") as out_file:
        for _ in range(seconds * 50):                        # 20ms 프레임 → 초당 50개
            frame = bytearray(generator.getrandbits(8) for _ in range(33))
            frame[0] = 0xD0 | (frame[0] & 0x0F)              # GSM 06.10 프레임 표지 (위 4비트 1101)
            out_file.write(bytes(frame))


def write_synthetic_amr(path:str, seconds:int):
    generator = random.Random(23)
    with open(path, "wb") as out_file:
        out_file.write(b"#!AMR\n")                           # AMR-NB 파일 머리말
        for _ in range(seconds * 50):
            out_file.write(bytes([0x3C]))                    # 프레임 머리 : 모드 7(12.2kbps), 품질 비트 1
            out_file.write(bytes(generator.getrandbits(8) for _ in range(31)))


def make_formats(out_dir:str, work_dir:str, manifest:list):
    formats_dir = os.path.join(out_dir, "formats")
    noext_dir = os.path.join(out_dir, "formats_noext")
    os.makedirs(formats_dir, exist_ok=True)
    os.makedirs(noext_dir, exist_ok=True)
    source = os.path.join(work_dir, "s2_contact.aiff")      # 대사는 S(연락처) 녹음을 씀
    if not os.path.exists(source):
        say_to_aiff(text=SPEECH_SCRIPTS["s2_contact"][1], out_path=source)

    # (파일 이름, ffmpeg 출력 옵션) — spec '지원 형식' 1) 의 코덱 변형 14개 중 12개 (amr · gsm 은 합성)
    variants = [
        ("v01_mp3.mp3", ["-c:a", "libmp3lame", "-b:a", "64k"]),
        ("v02_pcm16.wav", ["-c:a", "pcm_s16le"]),
        ("v03_mulaw.wav", ["-c:a", "pcm_mulaw", "-ar", "8000", "-ac", "1"]),
        ("v04_alaw.wav", ["-c:a", "pcm_alaw", "-ar", "8000", "-ac", "1"]),
        ("v05_adpcm.wav", ["-c:a", "adpcm_ms", "-ac", "1"]),
        ("v06_aac.m4a", ["-c:a", "aac", "-b:a", "64k"]),
        ("v07_alac.m4a", ["-c:a", "alac"]),
        ("v08_adts.aac", ["-c:a", "aac", "-b:a", "64k", "-f", "adts"]),
        ("v09_flac.flac", ["-c:a", "flac"]),
        ("v10_vorbis.ogg", ["-c:a", "vorbis", "-strict", "-2", "-ac", "2"]),   # homebrew ffmpeg 에 libvorbis 가 없어 내장(실험) 인코더 — 2채널만 받음
        ("v11_opus.opus", ["-c:a", "libopus", "-b:a", "32k"]),
        ("v12_wma.wma", ["-c:a", "wmav2", "-b:a", "64k"]),
    ]
    for file_name, options in variants:
        out_path = os.path.join(formats_dir, file_name)
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", source] + options + [out_path])
    write_synthetic_amr(os.path.join(formats_dir, "v13_amrnb.amr"), seconds=10)
    write_synthetic_gsm(os.path.join(formats_dir, "v14_gsm.gsm"), seconds=10)

    for file_name in sorted(os.listdir(formats_dir)):
        path = os.path.join(formats_dir, file_name)
        synthetic = file_name.endswith((".amr", ".gsm"))
        manifest.append({"group": "formats", "path": path, "expect_code": "O" if synthetic else "S",
                         "expect_no_speech": synthetic, "source_type": "audio"})
        if file_name.endswith(".gsm"):
            continue                                          # .gsm 은 표지가 없어 확장자 없이는 판별 불가 (spec)
        noext_path = os.path.join(noext_dir, os.path.splitext(file_name)[0])
        shutil.copyfile(path, noext_path)
        manifest.append({"group": "formats_noext", "path": noext_path, "expect_code": "O" if synthetic else "S",
                         "expect_no_speech": synthetic, "source_type": "document"})
    print(f"*formats : {len(variants) + 2}개 + 확장자 없는 사본 {len(variants) + 1}개")


def make_video_audio_only(out_dir:str, work_dir:str, manifest:list):
    video_dir = os.path.join(out_dir, "video")
    os.makedirs(video_dir, exist_ok=True)
    source = os.path.join(work_dir, "s3_bid.aiff")
    say_to_aiff(text=SPEECH_SCRIPTS["s3_bid"][1], out_path=source)
    for file_name, options in [("phone_rec.mp4", ["-c:a", "aac", "-b:a", "64k"]),
                               ("phone_rec.3gp", ["-c:a", "aac", "-b:a", "32k", "-ar", "16000", "-ac", "1"]),
                               ("web_rec.webm", ["-c:a", "libopus", "-b:a", "32k"])]:
        out_path = os.path.join(video_dir, file_name)
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", source, "-vn"] + options + [out_path])
        manifest.append({"group": "video_audio_only", "path": out_path, "expect_code": "S", "source_type": "video"})
    print("*video(소리만) : 3개")


def make_reject(out_dir:str, manifest:list):
    reject_dir = os.path.join(out_dir, "reject")
    os.makedirs(reject_dir, exist_ok=True)
    vox_path = os.path.join(reject_dir, "voicemail.vox")
    generator = random.Random(5)
    with open(vox_path, "wb") as vox_file:                    # Dialogic ADPCM 원시 — 머리말 없음
        vox_file.write(bytes(generator.getrandbits(8) for _ in range(16000)))
    manifest.append({"group": "reject", "path": vox_path, "expect_error": "UNSUPPORTED_FORMAT", "source_type": "audio"})
    print("*reject : 1개")


def make_no_speech(out_dir:str, manifest:list):
    no_speech_dir = os.path.join(out_dir, "no_speech")
    os.makedirs(no_speech_dir, exist_ok=True)
    # (파일 이름, lavfi 입력, 길이 초)
    plans = [
        ("n01_silence_30s.wav", "anullsrc=r=16000:cl=mono", 30),
        ("n02_silence_5s.mp3", "anullsrc=r=44100:cl=stereo", 5),
        ("n03_tone_440_10s.wav", "sine=frequency=440:sample_rate=16000", 10),
        ("n04_chords_20s.mp3", "aevalsrc='0.2*sin(2*PI*(262+131*floor(mod(t,4)))*t)+0.2*sin(2*PI*392*t)+0.1*sin(2*PI*523*t)':s=44100", 20),
        ("n05_pink_noise_10s.flac", "anoisesrc=color=pink:amplitude=0.1:sample_rate=16000", 10),
        ("n06_brown_noise_15s.ogg", "anoisesrc=color=brown:amplitude=0.2:sample_rate=22050", 15),
        ("n07_short_tone_0_5s.wav", "sine=frequency=1000:sample_rate=16000", 0.5),
        ("n08_short_silence_0_3s.mp3", "anullsrc=r=44100:cl=mono", 0.3),
        ("n09_sweep_10s.m4a", "aevalsrc='0.3*sin(2*PI*(200+90*t)*t)':s=44100", 10),
        ("n10_beeps_12s.wav", "aevalsrc='0.4*sin(2*PI*800*t)*lt(mod(t,1),0.2)':s=16000", 12),
    ]
    for file_name, lavfi, seconds in plans:
        out_path = os.path.join(no_speech_dir, file_name)
        codec_options:list = []
        if file_name.endswith(".ogg"):
            codec_options = ["-c:a", "vorbis", "-strict", "-2", "-ac", "2"]
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", lavfi, "-t", str(seconds)]
            + codec_options + [out_path])
        manifest.append({"group": "no_speech", "path": out_path, "expect_code": "O", "expect_no_speech": True,
                         "source_type": "audio"})
    print(f"*no_speech : {len(plans)}개")


def make_late(out_dir:str, work_dir:str, manifest:list, only_short:bool):
    late_dir = os.path.join(out_dir, "late")
    os.makedirs(late_dir, exist_ok=True)
    filler_index = 1
    for name, minutes, ratio, script_key in LATE_PLAN:
        if only_short and minutes > 10:
            continue
        total_sec = minutes * 60.0
        # 1) 민감 발언 앞 · 뒤 공개 안내 녹음
        sensitive_aiff = os.path.join(work_dir, f"{name}_sensitive.aiff")
        say_to_aiff(text=SPEECH_SCRIPTS[script_key][1], out_path=sensitive_aiff)
        sensitive_len = duration_of(sensitive_aiff)
        before_target = total_sec * ratio
        after_target = max(0.0, total_sec - before_target - sensitive_len)
        before_path, before_len, filler_index = make_filler(target_sec=before_target, start_index=filler_index,
                                                            out_path=os.path.join(work_dir, f"{name}_before.aiff"), work_dir=work_dir)
        after_path, _after_len, filler_index = make_filler(target_sec=after_target, start_index=filler_index,
                                                           out_path=os.path.join(work_dir, f"{name}_after.aiff"), work_dir=work_dir)
        # 2) 이어 붙이기 (앞 · 쉼 · 민감 · 쉼 · 뒤)
        parts = [before_path, sensitive_aiff]
        if after_path:
            parts.append(after_path)
        joined_wav = os.path.join(work_dir, f"{name}.wav")
        concat_with_gaps(parts=parts, out_path=joined_wav, work_dir=work_dir)
        out_path = os.path.join(late_dir, f"{name}.mp3")
        run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", joined_wav, "-ac", "1", "-b:a", "48k", out_path])
        os.remove(joined_wav)
        # 3) 발언 시작 · 끝 시각 (앞 녹음 길이 + 쉼)
        sensitive_start = before_len + GAP_SEC
        manifest.append({"group": "late", "path": out_path, "expect_code": SPEECH_SCRIPTS[script_key][0],
                         "source_type": "audio", "duration_sec": round(duration_of(out_path), 2),
                         "sensitive_start_sec": round(sensitive_start, 2),
                         "sensitive_end_sec": round(sensitive_start + sensitive_len, 2), "sensitive_script": script_key})
        print(f"\t{name} : {duration_of(out_path) / 60:.1f}분, 발언 {sensitive_start:.0f}초")
    print("*late : 끝")


def make_container(out_dir:str, work_dir:str, manifest:list):
    container_dir = os.path.join(out_dir, "container")
    os.makedirs(container_dir, exist_ok=True)
    s_aiff = os.path.join(work_dir, "s2_contact.aiff")
    if not os.path.exists(s_aiff):
        say_to_aiff(text=SPEECH_SCRIPTS["s2_contact"][1], out_path=s_aiff)
    s_wav = os.path.join(work_dir, "voicemail.wav")
    run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", s_aiff, "-ar", "16000", "-ac", "1", s_wav])
    s_mp3 = os.path.join(work_dir, "recording.mp3")
    run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", s_aiff, "-ac", "1", "-b:a", "64k", s_mp3])
    body_text = SPEECH_SCRIPTS["o4_notice"][1]

    # 1) 메일 : O 본문 + S 음성 사서함 첨부
    message = email.message.EmailMessage()
    message["Subject"] = "음성 사서함 메시지 도착 안내"
    message["From"] = "voicemail@example.com"
    message["To"] = "staff@example.com"
    message.set_content("음성 사서함에 새 메시지가 도착했습니다. 첨부 파일을 확인해 주십시오.\n\n" + body_text)
    with open(s_wav, "rb") as wav_file:
        message.add_attachment(wav_file.read(), maintype="audio", subtype="wav", filename="voicemail.wav")
    eml_path = os.path.join(container_dir, "voicemail_mail.eml")
    with open(eml_path, "wb") as eml_file:
        eml_file.write(message.as_bytes())
    manifest.append({"group": "container", "path": eml_path, "expect_code": "S", "expect_deciding": "voicemail.wav",
                     "source_type": "document"})

    # 2) zip : O 글 + S 녹음
    zip_path = os.path.join(container_dir, "meeting_pack.zip")
    with zipfile.ZipFile(zip_path, "w") as zip_file:
        zip_file.writestr("notice.txt", body_text)
        zip_file.write(s_mp3, "recording.mp3")
    manifest.append({"group": "container", "path": zip_path, "expect_code": "S", "expect_deciding": "recording.mp3",
                     "source_type": "document"})
    print("*container : 2개")


#######################################################################################################
# 시작
#######################################################################################################
def main():
    parser = argparse.ArgumentParser(description="MD-017 음성 e2e 시험 녹음 만들기")
    parser.add_argument("--out", default=DEFAULT_OUT_DIR, help="시험 녹음 폴더 (저장소 밖 권장)")
    parser.add_argument("--short", action="store_true", help="15분 · 30분 긴 녹음은 빼고 만듦")
    args = parser.parse_args()

    assert sys.platform == "darwin", f'macOS 의 say 가 필요함'
    assert os.path.exists(FFMPEG), f'ffmpeg not found (brew install ffmpeg)'
    os.makedirs(args.out, exist_ok=True)
    work_dir = tempfile.mkdtemp(prefix="md017_samples_")
    manifest:list = []
    try:
        make_speech(out_dir=args.out, work_dir=work_dir, manifest=manifest)
        make_formats(out_dir=args.out, work_dir=work_dir, manifest=manifest)
        make_video_audio_only(out_dir=args.out, work_dir=work_dir, manifest=manifest)
        make_reject(out_dir=args.out, manifest=manifest)
        make_no_speech(out_dir=args.out, manifest=manifest)
        make_container(out_dir=args.out, work_dir=work_dir, manifest=manifest)
        make_late(out_dir=args.out, work_dir=work_dir, manifest=manifest, only_short=args.short)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    manifest_path = os.path.join(args.out, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as manifest_file:
        json.dump({"note": "기대 등급은 Claude 가 만든 잠정 정답", "items": manifest}, manifest_file, ensure_ascii=False, indent=1)
    print(f"*manifest : {manifest_path} ({len(manifest)}건)")


if __name__ == "__main__":
    main()
