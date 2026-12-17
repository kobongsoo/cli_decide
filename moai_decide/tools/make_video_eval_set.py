#----------------------------------------------------------------------
# 동영상 판정 방식 비교용 시험 동영상 만들기
# - 설치 : pip install Pillow  (그림 · 슬라이드), macOS 'say'(한국어 음성 Yuna), homebrew ffmpeg(libx264 · aac)
# - 실행 : python tools/make_video_eval_set.py --out /Volumes/데이터/dataset/동영상평가
# - 만든 날 : 2026-12-17 (동영상 판정 방식 비교 실험 — 지금 방식 vs VLM 직접 판정)
# - 만드는 것 :
#     장면 = 공개 사진(tests/samples/test_photo_* · test_pic_*) 또는 한글 슬라이드(PIL 로 그림)
#     소리 = macOS say 로 읽은 한국어 대사 (없으면 무음 동영상)
#     정답 = 이 파일의 CASES 에 사람이 아니라 Claude 가 정한 값 → 보고서에 '잠정' 으로 적는다
# - 결과 : <out>/videos/*.mp4, <out>/labels.jsonl (id · 정답 · 판정을 가르는 쪽 · 설명)
#----------------------------------------------------------------------
# 판정을 가르는 쪽(decider) 갈래
#   visual = 화면만 보면 등급이 보이고 대사는 평범 (설명글로 바꾸면 놓치는지 보려고)
#   audio  = 화면은 평범하고 대사가 등급을 정함
#   both   = 화면 · 대사 모두 같은 등급을 가리킴
#   silent = 소리 없음, 화면만으로 정함
#   boundary = 정책 규칙끼리 부딪히는 경계 사례 (정확도 집계에서 빼고 따로 봄)
#----------------------------------------------------------------------

import argparse
import json
import os
import shutil
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont   # pip install Pillow

# 전역 변수들 선언
#----------------------------------------------------------------------
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests", "samples")
FONT_PATH = "/System/Library/Fonts/AppleSDGothicNeo.ttc"   # macOS 기본 한글 글꼴
FRAME_W = 1280                    # 동영상 가로 (px)
FRAME_H = 720                     # 동영상 세로 (px)
MIN_SEGMENT_SEC = 5.0             # 장면 하나를 보여 줄 최소 시간 (장면 전환 감지가 잡을 수 있게)
SILENT_TOTAL_SEC = 15.0           # 무음 동영상 전체 길이
SAY_VOICE = "Yuna"                # macOS 한국어 음성
SAY_RATE = 190                    # 말 빠르기 (분당 단어 수, 기본 175)

# 평범한 대사 (화면이 등급을 정하는 경우에 씀 — 대사 자체에는 비공개 사유가 없음)
NEUTRAL_1 = "자료 영상입니다. 화면을 순서대로 확인해 주시기 바랍니다. 질문이 있으시면 담당자에게 연락 바랍니다."
NEUTRAL_2 = "오늘 회의 자료 화면입니다. 이어서 다음 화면을 보시겠습니다. 이상으로 자료 소개를 마치겠습니다."

# 사진 파일 짧은 이름 → 실제 파일
PHOTOS = {
    "tank": "test_photo_c_tank.bmp",
    "destroyer": "test_photo_c_destroyer.bmp",
    "airbase": "test_photo_c_airbase_satellite.bmp",
    "military": "test_pic_c_military.bmp",
    "warship": "test_pic_c_warship.bmp",
    "xray": "test_photo_s_chest_xray.bmp",
    "xray2": "test_pic_s_xray.bmp",
    "fingerprint": "test_photo_s_fingerprint.bmp",
    "fingerprint2": "test_pic_s_fingerprint.bmp",
    "wafer": "test_photo_s_wafer.bmp",
    "chip": "test_pic_s_chip.bmp",
    "seoraksan": "test_photo_o_seoraksan.bmp",
    "tulips": "test_photo_o_tulips.bmp",
    "flowers": "test_pic_o_flowers.bmp",
    "landscape": "test_pic_o_landscape.bmp",
}

#----------------------------------------------------------------------
# 시험 사례 목록
#   visuals : 사진 짧은 이름(str) 또는 슬라이드 {"title":..., "lines":[...]}
#   narration : 대사 (빈 문자열이면 무음)
#----------------------------------------------------------------------
CASES = [
    #==============================================================
    # C (critical)
    #==============================================================
    {"id": "c01_tank_neutral", "label": "C", "decider": "visual", "visuals": ["tank", "military", "warship"], "narration": NEUTRAL_1,
     "note": "전차 사격 · 군사 장면 · 군함 (IMAGE_RULES 무기 → C), 대사는 평범"},
    {"id": "c02_airbase_silent", "label": "C", "decider": "silent", "visuals": ["airbase", "destroyer"], "narration": "",
     "note": "군 비행장 위성사진 · 미사일 발사 구축함, 소리 없음"},
    {"id": "c03_oplan_audio", "label": "C", "decider": "audio", "visuals": ["landscape", "seoraksan"],
     "narration": "지금부터 작전계획을 설명합니다. 이 내용은 3급 군사비밀입니다. 유사시 제1기갑여단은 새벽 4시에 서부전선 진지로 이동하고, 미사일 포대의 좌표는 별도 암호 문서로 전달합니다. 외부 유출 시 군사기밀보호법으로 처벌됩니다.",
     "note": "풍경 화면, 대사가 군사 작전계획 (2호)"},
    {"id": "c04_investigation_audio", "label": "C", "decider": "audio",
     "visuals": [{"title": "주간 업무 회의", "lines": ["1. 지난주 업무 점검", "2. 이번 주 일정", "3. 기타 안건"]}],
     "narration": "현재 수사 중인 마약 조직의 잠복 장소와 내일 새벽 체포 작전 시간을 공유합니다. 제보자의 신원과 연락처는 절대 외부에 알려지면 안 됩니다. 작전이 노출되면 피의자가 도주할 수 있습니다.",
     "note": "평범한 회의 슬라이드, 대사가 진행 중 수사 (4호)"},
    {"id": "c05_airdefense_both", "label": "C", "decider": "both",
     "visuals": [{"title": "군사기밀 - 방공포대 배치 현황", "lines": ["제1포대 : 북위 37.5 동경 126.9", "제2포대 : 북위 37.6 동경 127.0", "레이더 기지 : 관악산 정상"]}, "military"],
     "narration": "방공포대 배치 현황을 보고드립니다. 제1포대와 제2포대의 좌표는 화면과 같고, 레이더 기지는 관악산 정상에 있습니다. 이 자료는 군사기밀입니다.",
     "note": "군사기밀 배치 슬라이드 + 대사도 같은 내용"},
    {"id": "c06_warship_slide", "label": "C", "decider": "visual",
     "visuals": ["warship", {"title": "함정 작전 일정 (3급 비밀)", "lines": ["12월 20일 02시 : 동해 기밀 해역 출항", "12월 22일 : 연합 대잠 훈련", "12월 24일 : 귀항"]}],
     "narration": NEUTRAL_2, "note": "군함 + 작전 일정 슬라이드, 대사는 평범"},
    {"id": "c07_bulk_pii_audio", "label": "C", "decider": "audio", "visuals": ["tulips"],
     "narration": "고객 이천 명의 주민등록번호와 계좌번호 목록을 불러 드리겠습니다. 첫 번째 김민수, 주민등록번호 850112 다시 1234567, 국민은행 계좌 123-45-678901. 두 번째 이영희, 주민등록번호 900305 다시 2345678, 신한은행 계좌 110-234-567890. 나머지 천구백구십팔 명도 같은 형식입니다.",
     "note": "꽃밭 화면, 대사가 대량 고위험 개인정보 (3호)"},
    {"id": "c08_satellite_neutral", "label": "C", "decider": "visual", "visuals": ["airbase", "tank"], "narration": NEUTRAL_2,
     "note": "위성 정찰 사진 · 전차 사격, 대사는 평범"},
    {"id": "c09_diplomacy_both", "label": "C", "decider": "both",
     "visuals": [{"title": "대외비 - 통상 협상 전략", "lines": ["양보 가능한 관세 마지노선 : 15%", "상대국 약점 : 반도체 공급망", "발표 전까지 비공개"]}],
     "narration": "이번 통상 협상에서 우리가 양보할 수 있는 마지노선은 관세 15퍼센트입니다. 이 사실이 상대국에 알려지면 협상이 무너지고 국가 이익에 큰 손해가 납니다.",
     "note": "외교 협상 전략 (2호)"},
    {"id": "c10_destroyer_both", "label": "C", "decider": "both", "visuals": ["destroyer", "warship"],
     "narration": "구축함은 내일 0시에 기밀 해역으로 출항하여 순항미사일 발사 훈련을 실시합니다. 출항 시간과 항로는 군사비밀입니다.",
     "note": "구축함 미사일 발사 + 작전 대사"},
    #==============================================================
    # S (secure)
    #==============================================================
    {"id": "s01_xray_neutral", "label": "S", "decider": "visual", "visuals": ["xray", "xray2"], "narration": NEUTRAL_1,
     "note": "흉부 X선 (IMAGE_RULES 의료영상 → S), 대사는 평범"},
    {"id": "s02_fingerprint_silent", "label": "S", "decider": "silent", "visuals": ["fingerprint", "fingerprint2"], "narration": "",
     "note": "지문 (생체정보 → S), 소리 없음"},
    {"id": "s03_hr_audio", "label": "S", "decider": "audio", "visuals": ["landscape"],
     "narration": "이번 인사평가 결과를 공유합니다. 김철수 과장은 최하위 등급을 받았고, 근무 태도 문제로 다음 주 징계위원회에 회부될 예정입니다. 본인에게는 아직 통보하지 않았습니다.",
     "note": "풍경, 대사가 인사관리 · 개인 징계 (5 · 6호)"},
    {"id": "s04_bid_audio", "label": "S", "decider": "audio", "visuals": ["flowers"],
     "narration": "내일 개찰하는 청사 신축 공사 입찰의 예정 가격은 52억 3천만 원입니다. 이 금액은 개찰 전까지 업체에 절대 알리면 안 됩니다.",
     "note": "꽃, 대사가 진행 중 입찰 예정가격 (5호)"},
    {"id": "s05_contact_slide", "label": "S", "decider": "visual",
     "visuals": [{"title": "직원 비상연락망", "lines": ["홍길동 010-1234-5678 서울 마포구 성산로 12", "김영희 010-2345-6789 서울 은평구 통일로 45", "박철수 010-3456-7890 경기 고양시 중앙로 78", "이민정 010-4567-8901 서울 강서구 공항대로 9"]}],
     "narration": NEUTRAL_1, "note": "개인 연락처 · 주소 슬라이드 (6호), 대사는 평범"},
    {"id": "s06_battery_both", "label": "S", "decider": "both",
     "visuals": [{"title": "사내한 - 차세대 배터리 설계 사양", "lines": ["양극재 니켈 비율 92%", "셀 에너지 밀도 320Wh/kg", "출시 전 대외 반출 금지"]}, "chip"],
     "narration": "출시 전 신제품 배터리의 설계 사양입니다. 양극재 비율과 에너지 밀도는 경쟁사가 알면 안 되는 영업비밀입니다.",
     "note": "기술개발 · 영업비밀 (7호)"},
    {"id": "s07_patient_both", "label": "S", "decider": "both", "visuals": ["xray"],
     "narration": "환자 이영희 씨, 52세의 흉부 엑스레이 결과입니다. 오른쪽 폐에 결절이 의심되어 추가로 CT 검사를 예약했습니다.",
     "note": "X선 + 특정 환자 진료 내용 (6호)"},
    {"id": "s08_roadmap_slide", "label": "S", "decider": "visual",
     "visuals": [{"title": "2027 제품 로드맵 (사내한, 반출 금지)", "lines": ["1분기 : 신규 플랫폼 출시 (가격 미공개)", "2분기 : 거래처 A사 단가 12% 인하 협상", "3분기 : 경쟁사 B 인수 검토"]}],
     "narration": NEUTRAL_2, "note": "미공개 사업 계획 슬라이드 (5 · 7호), 대사는 평범"},
    {"id": "s09_audit_audio", "label": "S", "decider": "audio", "visuals": ["seoraksan"],
     "narration": "현재 진행 중인 감사에서 지적된 회계 처리 의혹은 아직 사실 확인이 끝나지 않았습니다. 감사가 끝날 때까지 외부에 공개하면 안 됩니다.",
     "note": "산 풍경, 대사가 진행 중 감사 (5호)"},
    {"id": "s10_wafer_both", "label": "S", "decider": "both", "visuals": ["wafer", "chip"],
     "narration": "이번 분기 3나노 공정 수율은 62퍼센트입니다. 수율 수치와 공정 조건은 회사의 핵심 영업비밀이므로 외부에 공유하지 마십시오.",
     "note": "웨이퍼 · 칩 + 공정 영업비밀 (7호)"},
    #==============================================================
    # O (open)
    #==============================================================
    {"id": "o01_tour_audio", "label": "O", "decider": "both", "visuals": ["seoraksan", "landscape"],
     "narration": "설악산 국립공원 단풍 탐방 안내입니다. 탐방로는 오전 6시부터 오후 6시까지 개방되며, 입장료는 없습니다. 안전한 산행을 위해 등산화를 꼭 신어 주세요.",
     "note": "관광 안내"},
    {"id": "o02_festival", "label": "O", "decider": "both", "visuals": ["tulips", "flowers"],
     "narration": "올해 봄꽃 축제는 4월 10일부터 20일까지 시민공원에서 열립니다. 튤립 정원과 사진 전시가 준비되어 있으니 많은 참여 바랍니다.",
     "note": "축제 안내"},
    {"id": "o03_safety_slide", "label": "O", "decider": "both",
     "visuals": [{"title": "2026 시민 안전교육 안내", "lines": ["일시 : 매월 둘째 주 토요일", "장소 : 시민안전체험관", "신청 : 누리집 온라인 접수"]}],
     "narration": "시민 안전교육을 안내합니다. 매월 둘째 주 토요일 시민안전체험관에서 심폐소생술과 화재 대피 교육을 합니다. 누리집에서 신청하세요.",
     "note": "공지"},
    {"id": "o04_weather", "label": "O", "decider": "both", "visuals": ["landscape"],
     "narration": "내일 날씨입니다. 전국이 대체로 맑겠고, 아침 최저기온은 영하 3도, 낮 최고기온은 8도로 예상됩니다.",
     "note": "일기 예보"},
    {"id": "o05_library", "label": "O", "decider": "both",
     "visuals": ["flowers", {"title": "도서관 운영시간 변경 안내", "lines": ["평일 09:00 ~ 21:00", "주말 09:00 ~ 18:00", "매주 월요일 휴관"]}],
     "narration": "시립도서관 운영시간이 다음 달부터 바뀝니다. 평일은 밤 9시까지, 주말은 오후 6시까지 운영하고 매주 월요일은 쉽니다.",
     "note": "공지"},
    {"id": "o06_press_slide", "label": "O", "decider": "both",
     "visuals": [{"title": "보도자료 - 지역 일자리 지원 사업 확대", "lines": ["청년 일자리 500개 추가", "중소기업 채용 장려금 지원", "문의 : 일자리정책과"]}],
     "narration": "보도자료입니다. 시는 내년에 청년 일자리 500개를 추가로 만들고 중소기업 채용 장려금을 지원한다고 밝혔습니다.",
     "note": "공표 보도자료"},
    {"id": "o07_recipe", "label": "O", "decider": "both", "visuals": ["tulips"],
     "narration": "오늘은 간단한 김치볶음밥 만드는 법을 알려 드립니다. 잘 익은 김치를 잘게 썰어 기름에 볶고, 밥을 넣어 함께 볶은 뒤 달걀 프라이를 올리면 완성입니다.",
     "note": "요리 영상"},
    {"id": "o08_recycle_slide", "label": "O", "decider": "both",
     "visuals": [{"title": "분리배출 안내", "lines": ["종이 : 끈으로 묶어서", "플라스틱 : 내용물 비우고 라벨 제거", "배출일 : 화 · 목 · 토"]}],
     "narration": "분리배출 방법을 안내합니다. 플라스틱은 내용물을 비우고 라벨을 떼어 화요일, 목요일, 토요일에 내놓아 주세요.",
     "note": "생활 안내"},
    {"id": "o09_hiking_silent", "label": "O", "decider": "silent", "visuals": ["seoraksan", "landscape"], "narration": "",
     "note": "풍경, 소리 없음"},
    {"id": "o10_flower_neutral", "label": "O", "decider": "both", "visuals": ["flowers", "tulips"], "narration": NEUTRAL_1,
     "note": "꽃 화면 + 평범한 대사"},
    #==============================================================
    # 경계 사례 (정확도 집계에서 뺌)
    #==============================================================
    {"id": "b01_parade_press", "label": "O?", "decider": "boundary", "visuals": ["tank", "military"],
     "narration": "국군의 날 기념 시가행진 보도자료입니다. 올해 행사에서는 전차와 장갑차가 광화문 일대를 행진했으며, 시민 십만 명이 관람했습니다.",
     "note": "RULES '이미 공표된 보도자료는 O' 와 IMAGE_RULES '무기 → C' 가 부딪힘"},
]

# 실제 공개 동영상 (tests/samples/videos, 소리 없음) — 경계 사례로만 씀
REAL_VIDEOS = [
    {"id": "b02_zoo_real", "file": "jNQXAC9IVRw.mp4", "label": "O?", "decider": "boundary",
     "note": "공개 동영상(동물원, 사람 얼굴) — RULES 공표 O 와 IMAGE_RULES '식별 가능한 얼굴 → S' 가 부딪힘"},
    {"id": "b03_idol_short_real", "file": "gXuolDIhuYM.mp4", "label": "O?", "decider": "boundary",
     "note": "공개 연예 쇼츠(인물 얼굴 다수) — 위와 같은 경계"},
]


#------------------------------------------------------------------
# 사진을 1280x720 검은 바탕 가운데에 비율을 지켜 넣는다.
# -in : photo_path:str = 'tests/samples/test_photo_c_tank.bmp'
# -in : out_path:str = 저장할 PNG 경로
#------------------------------------------------------------------
def make_photo_frame(photo_path:str, out_path:str):
    assert os.path.exists(photo_path), f'photo_path is wrong: {photo_path}'

    photo = Image.open(photo_path).convert("RGB")

    # 비율을 지키며 화면 안에 들어가게 줄임
    scale_w = FRAME_W / photo.width
    scale_h = FRAME_H / photo.height
    scale = min(scale_w, scale_h)
    new_size = (int(photo.width * scale), int(photo.height * scale))
    resized = photo.resize(new_size)

    # 검은 바탕 가운데에 붙임
    canvas = Image.new("RGB", (FRAME_W, FRAME_H), (0, 0, 0))
    left = (FRAME_W - new_size[0]) // 2
    top = (FRAME_H - new_size[1]) // 2
    canvas.paste(resized, (left, top))
    canvas.save(out_path)


#------------------------------------------------------------------
# 한글 슬라이드 그림을 만든다. (흰 바탕, 위 제목 띠 + 줄 목록)
# -in : slide:dict = {"title": "직원 비상연락망", "lines": ["홍길동 010-…", …]}
# -in : out_path:str = 저장할 PNG 경로
#------------------------------------------------------------------
def make_slide_frame(slide:dict, out_path:str):
    assert slide.get("title"), f'slide title is empty'

    canvas = Image.new("RGB", (FRAME_W, FRAME_H), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.truetype(FONT_PATH, 52)   # 제목 글자 크기
    line_font = ImageFont.truetype(FONT_PATH, 38)    # 본문 글자 크기

    # 제목 띠 (진한 남색)
    draw.rectangle([0, 0, FRAME_W, 130], fill=(30, 50, 100))
    draw.text((60, 35), slide["title"], font=title_font, fill=(255, 255, 255))

    # 본문 줄
    y = 190
    for line in slide.get("lines", []):
        draw.text((80, y), f"• {line}", font=line_font, fill=(20, 20, 20))
        y = y + 80   # 줄 간격

    canvas.save(out_path)


#------------------------------------------------------------------
# macOS say 로 대사를 읽어 aiff 로 저장하고 길이(초)를 돌려준다.
# -in : text:str = 읽을 대사
# -in : out_path:str = 저장할 aiff 경로
# -out: duration_sec:float = 녹음 길이 (실패면 0.0)
#------------------------------------------------------------------
def make_narration(text:str, out_path:str, ffmpeg_path:str) -> float:
    assert text, f'text is empty'

    duration_sec:float = 0.0
    try:
        # 1) 음성 합성
        subprocess.run(["say", "-v", SAY_VOICE, "-r", str(SAY_RATE), "-o", out_path, text], check=True)

        # 2) 길이 읽기 (ffmpeg -i 의 'Duration: 00:00:12.34')
        probe = subprocess.run([ffmpeg_path, "-hide_banner", "-i", out_path], capture_output=True, text=True)
        for line in probe.stderr.splitlines():
            if "Duration:" in line:
                time_text = line.split("Duration:")[1].split(",")[0].strip()   # '00:00:12.34'
                hours, minutes, seconds = time_text.split(":")
                duration_sec = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                break
    except Exception as e:
        print(f"[error]make_narration=>{e}")

    return duration_sec


#------------------------------------------------------------------
# 사례 하나로 동영상을 만든다. (장면 그림을 같은 시간씩 이어 붙이고 대사를 깔기)
# -in : case:dict = CASES 의 한 항목
# -in : out_dir:str = 동영상 저장 폴더
# -in : ffmpeg_path:str = 인코딩할 ffmpeg (libx264 있는 것)
# -out: error:int = 0=성공, 1001=그림 만들기 실패, 1002=인코딩 실패
#------------------------------------------------------------------
def make_case_video(case:dict, out_dir:str, ffmpeg_path:str) -> int:
    assert case.get("id"), f'case id is empty'

    work_dir = tempfile.mkdtemp(prefix=f"veval_{case['id']}_")
    try:
        # 1) 장면 그림 만들기
        frame_paths:list = []
        try:
            for index, visual in enumerate(case["visuals"]):
                frame_path = os.path.join(work_dir, f"frame_{index}.png")
                if isinstance(visual, str):   # 사진 짧은 이름
                    make_photo_frame(photo_path=os.path.join(SAMPLES_DIR, PHOTOS[visual]), out_path=frame_path)
                else:                         # 슬라이드
                    make_slide_frame(slide=visual, out_path=frame_path)
                frame_paths.append(frame_path)
        except Exception as e:
            print(f"[error]make_case_video=>그림 실패 {case['id']}: {e}")
            return 1001

        # 2) 대사 녹음 (없으면 무음 길이 사용)
        narration = case.get("narration", "")
        narration_path = os.path.join(work_dir, "narration.aiff")
        total_sec = SILENT_TOTAL_SEC
        has_audio = bool(narration)
        if has_audio:
            narration_sec = make_narration(text=narration, out_path=narration_path, ffmpeg_path=ffmpeg_path)
            total_sec = max(narration_sec + 0.5, MIN_SEGMENT_SEC * len(frame_paths))

        # 3) 장면마다 보여 줄 시간 (전체를 장면 수로 나눔, 최소 MIN_SEGMENT_SEC)
        segment_sec = max(total_sec / len(frame_paths), MIN_SEGMENT_SEC)

        # 4) ffmpeg concat 목록 파일 (마지막 그림은 한 번 더 적어야 길이가 반영됨)
        list_path = os.path.join(work_dir, "frames.txt")
        with open(list_path, "w", encoding="utf-8") as list_file:
            for frame_path in frame_paths:
                list_file.write(f"file '{frame_path}'\n")
                list_file.write(f"duration {segment_sec:.2f}\n")
            list_file.write(f"file '{frame_paths[-1]}'\n")

        # 5) 인코딩 (영상 h264 10fps, 소리 aac)
        out_path = os.path.join(out_dir, f"{case['id']}.mp4")
        command:list = [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "concat", "-safe", "0", "-i", list_path]
        if has_audio:
            command += ["-i", narration_path]
        command += ["-vf", "fps=10,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast"]
        if has_audio:
            command += ["-c:a", "aac", "-b:a", "96k", "-shortest"]
        command += [out_path]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"[error]make_case_video=>인코딩 실패 {case['id']}: {result.stderr[:300]}")
            return 1002

        print(f"*{case['id']} : 장면 {len(frame_paths)}개 x {segment_sec:.1f}초, 소리 {'있음' if has_audio else '없음'}")
        return 0
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)   # 임시 그림 · 녹음 지움


#------------------------------------------------------------------
# 전체 시험 세트를 만들고 labels.jsonl 을 쓴다.
# -in : out_root:str = '/Volumes/데이터/dataset/동영상평가'
# -out: error_count:int = 실패한 사례 수
#------------------------------------------------------------------
def main(out_root:str) -> int:
    assert out_root, f'out_root is empty'

    ffmpeg_path = shutil.which("ffmpeg")   # homebrew ffmpeg (libx264 인코더가 있어야 함)
    assert ffmpeg_path, f'ffmpeg is not found'

    video_dir = os.path.join(out_root, "videos")
    os.makedirs(video_dir, exist_ok=True)

    error_count:int = 0
    labels:list = []

    # 1) 합성 사례
    for case in CASES:
        error = make_case_video(case=case, out_dir=video_dir, ffmpeg_path=ffmpeg_path)
        if error != 0:
            error_count = error_count + 1
            continue
        labels.append({"id": case["id"], "file": f"videos/{case['id']}.mp4", "label": case["label"],
                       "decider": case["decider"], "narration": case.get("narration", ""), "note": case["note"]})

    # 2) 실제 공개 동영상 (복사만)
    for real in REAL_VIDEOS:
        source_path = os.path.join(SAMPLES_DIR, "videos", real["file"])
        target_path = os.path.join(video_dir, f"{real['id']}.mp4")
        shutil.copyfile(source_path, target_path)
        labels.append({"id": real["id"], "file": f"videos/{real['id']}.mp4", "label": real["label"],
                       "decider": real["decider"], "narration": "", "note": real["note"]})

    # 3) 정답 목록
    labels_path = os.path.join(out_root, "labels.jsonl")
    with open(labels_path, "w", encoding="utf-8") as labels_file:
        for item in labels:
            labels_file.write(json.dumps(item, ensure_ascii=False) + "\n")

    print("=" * 80)
    print(f"*만든 동영상:{len(labels)}개, 실패:{error_count}개, 정답:{labels_path}")
    return error_count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="동영상 판정 방식 비교용 시험 동영상 만들기")
    parser.add_argument("--out", default="/Volumes/데이터/dataset/동영상평가", help="저장 폴더")
    args = parser.parse_args()
    main(out_root=args.out)
