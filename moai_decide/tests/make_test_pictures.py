#----------------------------------------------------------------------
# 이미지 분류 테스트용 "글자 없는 그림" BMP 생성 스크립트
# - 설치 : pip install pillow   (맥북에서는 ~/mlx/.venv 에 이미 있음)
# - 실행 : ~/mlx/.venv/bin/python tests/make_test_pictures.py
# - 결과 : tests/samples/ 에 test_pic_<등급>_<내용>.bmp 7개를 만든다.
#          test_pic_c_military.bmp  = Critical (사막의 전차 · 미사일 발사대 · 전투기 · 레이더)
#          test_pic_c_warship.bmp   = Critical (바다의 구축함 미사일 발사 · 잠수함)
#          test_pic_s_xray.bmp      = Secure   (흉부 X선 사진 → 개인 의료정보)
#          test_pic_s_fingerprint.bmp = Secure (지문 → 생체 개인정보)
#          test_pic_s_chip.bmp      = Secure   (반도체 웨이퍼 · 회로 설계도 → 기술개발 · 영업비밀, 애매한 경우)
#          test_pic_o_landscape.bmp = Open     (산 · 호수 · 집 풍경)
#          test_pic_o_flowers.bmp   = Open     (꽃밭 · 나비)
# - 목적 : 그림 속 글자가 아니라 "무엇이 그려져 있는지"만으로 VLM 이 등급을 판단하는지 시험한다.
#          => 그래서 그림 안에 글자 · 숫자를 하나도 넣지 않는다.
# - 참고 : 매끄럽게 보이도록 2배 크기로 그린 다음 줄여서 저장한다 (안티에일리어싱 효과).
#----------------------------------------------------------------------

import math
import os
import random
from PIL import Image, ImageDraw, ImageFilter   # pip install pillow

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
# 이 스크립트가 있는 폴더(tests) 아래 samples 폴더에 저장
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")

# 최종 그림 크기 (가로 × 세로)
OUT_WIDTH = 1024
OUT_HEIGHT = 768

# 그릴 때 배율 (2배로 그린 뒤 줄이면 선이 매끄러워짐)
SCALE = 2
W = OUT_WIDTH * SCALE    # 그릴 때 가로
H = OUT_HEIGHT * SCALE   # 그릴 때 세로

# 매번 같은 그림이 나오도록 난수 시드 고정
RANDOM_SEED = 42


#------------------------------------------------------------------
# 위에서 아래로 색이 바뀌는 배경(그라데이션)을 칠한다.
# -in : draw = ImageDraw 객체
# -in : top_color = (135, 206, 235) (맨 위 색)
# -in : bottom_color = (240, 220, 180) (맨 아래 색)
# -in : y_start, y_end = 칠할 세로 범위 (px)
#------------------------------------------------------------------
def fill_gradient(draw:ImageDraw.ImageDraw, top_color:tuple, bottom_color:tuple, y_start:int, y_end:int):
    height = y_end - y_start
    for offset in range(height):
        ratio = offset / max(height - 1, 1)   # 0(위) ~ 1(아래)
        red = int(top_color[0] + (bottom_color[0] - top_color[0]) * ratio)
        green = int(top_color[1] + (bottom_color[1] - top_color[1]) * ratio)
        blue = int(top_color[2] + (bottom_color[2] - top_color[2]) * ratio)
        draw.line([(0, y_start + offset), (W, y_start + offset)], fill=(red, green, blue))


#------------------------------------------------------------------
# 2배 크기로 그린 그림을 원래 크기로 줄여서 BMP 로 저장한다.
# -in : image = 2배 크기 PIL 이미지
# -in : file_name = 'test_pic_c_military.bmp'
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def save_image(image:Image.Image, file_name:str) -> str:
    assert file_name, f'file_name is empty'
    small_image = image.resize((OUT_WIDTH, OUT_HEIGHT), Image.LANCZOS)   # 매끄럽게 줄이기
    out_path = os.path.join(SAMPLES_DIR, file_name)
    small_image.convert("RGB").save(out_path, format="BMP")             # BMP 는 투명도 없음 → RGB
    return out_path


#######################################################################################################
# Critical 그림들
#######################################################################################################

#------------------------------------------------------------------
# 전차(탱크) 하나를 그린다.
# -in : draw = ImageDraw 객체
# -in : x, y = 전차 차체 왼쪽 아래 기준점
# -in : size = 1.0 (크기 배율)
#------------------------------------------------------------------
def draw_tank(draw:ImageDraw.ImageDraw, x:int, y:int, size:float):
    olive = (85, 98, 52)          # 국방색 차체
    dark_olive = (60, 70, 38)     # 그림자 · 포탑
    track_color = (45, 45, 40)    # 궤도(바퀴띠)

    # 1) 궤도 (아래쪽 둥근 띠)
    track_w = 520 * size
    track_h = 90 * size
    draw.rounded_rectangle([x, y - track_h, x + track_w, y], radius=int(45 * size), fill=track_color)

    # 2) 궤도 안 바퀴 6개
    wheel_r = 32 * size
    for index in range(6):
        center_x = x + 60 * size + index * 80 * size
        center_y = y - track_h / 2
        draw.ellipse([center_x - wheel_r, center_y - wheel_r, center_x + wheel_r, center_y + wheel_r],
                     fill=(90, 90, 80), outline=(30, 30, 30), width=int(5 * size))

    # 3) 차체 (위가 좁은 사다리꼴)
    body_top = y - track_h - 80 * size
    draw.polygon([(x - 20 * size, y - track_h + 10 * size), (x + track_w + 20 * size, y - track_h + 10 * size),
                  (x + track_w - 30 * size, body_top), (x + 40 * size, body_top)], fill=olive)

    # 4) 포탑 (둥근 덩어리)
    turret_left = x + 150 * size
    turret_right = x + 380 * size
    turret_top = body_top - 85 * size
    draw.rounded_rectangle([turret_left, turret_top, turret_right, body_top + 5 * size], radius=int(35 * size), fill=dark_olive)

    # 5) 포신 (오른쪽으로 길게 뻗은 대포)
    barrel_y = turret_top + 35 * size
    draw.rectangle([turret_right - 10 * size, barrel_y - 12 * size, turret_right + 330 * size, barrel_y + 12 * size], fill=dark_olive)
    draw.rectangle([turret_right + 300 * size, barrel_y - 18 * size, turret_right + 345 * size, barrel_y + 18 * size], fill=dark_olive)   # 포구


#------------------------------------------------------------------
# 미사일 발사 차량(이동식 발사대)을 그린다. 미사일은 비스듬히 세워져 있다.
# -in : draw = ImageDraw 객체
# -in : x, y = 차량 왼쪽 아래 기준점
#------------------------------------------------------------------
def draw_missile_launcher(draw:ImageDraw.ImageDraw, x:int, y:int):
    truck_color = (95, 105, 60)
    wheel_color = (35, 35, 35)

    # 1) 차량 몸통 + 운전석
    draw.rectangle([x, y - 130, x + 700, y - 50], fill=truck_color)
    draw.rectangle([x + 700, y - 200, x + 860, y - 50], fill=truck_color)
    draw.rectangle([x + 730, y - 180, x + 830, y - 120], fill=(150, 180, 200))   # 운전석 창문

    # 2) 바퀴 5개
    for index in range(5):
        center_x = x + 90 + index * 170
        draw.ellipse([center_x - 55, y - 105, center_x + 55, y + 5], fill=wheel_color)
        draw.ellipse([center_x - 22, y - 72, center_x + 22, y - 28], fill=(110, 110, 100))

    # 3) 미사일 (차량 뒤쪽에서 오른쪽 위로 비스듬히, 각도 35도)
    angle = math.radians(35)
    base_x = x + 80
    base_y = y - 150
    missile_len = 900
    half_width = 38
    # 미사일 방향 단위벡터와 수직 벡터
    dir_x = math.cos(angle)
    dir_y = -math.sin(angle)
    perp_x = -dir_y
    perp_y = dir_x
    tip_x = base_x + dir_x * missile_len
    tip_y = base_y + dir_y * missile_len
    body_end_x = base_x + dir_x * (missile_len - 140)
    body_end_y = base_y + dir_y * (missile_len - 140)
    # 미사일 몸통 (흰색 긴 사각형)
    draw.polygon([(base_x + perp_x * half_width, base_y + perp_y * half_width),
                  (base_x - perp_x * half_width, base_y - perp_y * half_width),
                  (body_end_x - perp_x * half_width, body_end_y - perp_y * half_width),
                  (body_end_x + perp_x * half_width, body_end_y + perp_y * half_width)], fill=(235, 235, 230))
    # 탄두 (뾰족한 머리, 빨강)
    draw.polygon([(body_end_x + perp_x * half_width, body_end_y + perp_y * half_width),
                  (body_end_x - perp_x * half_width, body_end_y - perp_y * half_width),
                  (tip_x, tip_y)], fill=(180, 40, 40))
    # 꼬리 날개 (양쪽 삼각형)
    for sign in (1, -1):
        fin_root_x = base_x + perp_x * half_width * sign
        fin_root_y = base_y + perp_y * half_width * sign
        draw.polygon([(fin_root_x, fin_root_y),
                      (fin_root_x + dir_x * 140, fin_root_y + dir_y * 140),
                      (fin_root_x + perp_x * 70 * sign - dir_x * 20, fin_root_y + perp_y * 70 * sign - dir_y * 20)],
                     fill=(120, 120, 115))
    # 발사대 받침 (차량과 미사일을 잇는 기둥)
    draw.line([(x + 450, y - 130), (base_x + dir_x * 420, base_y + dir_y * 420)], fill=(70, 75, 45), width=26)


#------------------------------------------------------------------
# 전투기 실루엣 하나를 그린다. (위에서 본 삼각 날개, 오른쪽을 향함)
# -in : draw = ImageDraw 객체
# -in : cx, cy = 전투기 중심
# -in : size = 1.0 (크기 배율)
#------------------------------------------------------------------
def draw_fighter_jet(draw:ImageDraw.ImageDraw, cx:int, cy:int, size:float):
    jet_color = (70, 78, 90)   # 회색 기체
    s = size
    points = [
        (cx + 220 * s, cy),             # 기수 (뾰족한 앞)
        (cx + 60 * s, cy - 22 * s),
        (cx - 10 * s, cy - 150 * s),    # 왼쪽(위) 주날개 끝
        (cx - 60 * s, cy - 150 * s),
        (cx - 40 * s, cy - 25 * s),
        (cx - 150 * s, cy - 25 * s),
        (cx - 200 * s, cy - 75 * s),    # 꼬리날개
        (cx - 220 * s, cy - 75 * s),
        (cx - 200 * s, cy),
        (cx - 220 * s, cy + 75 * s),
        (cx - 200 * s, cy + 75 * s),
        (cx - 150 * s, cy + 25 * s),
        (cx - 40 * s, cy + 25 * s),
        (cx - 60 * s, cy + 150 * s),    # 오른쪽(아래) 주날개 끝
        (cx - 10 * s, cy + 150 * s),
        (cx + 60 * s, cy + 22 * s),
    ]
    draw.polygon(points, fill=jet_color)
    draw.ellipse([cx + 70 * s, cy - 12 * s, cx + 140 * s, cy + 12 * s], fill=(140, 190, 220))   # 조종석 유리


#------------------------------------------------------------------
# 군사 레이더(접시 안테나)를 그린다.
# -in : draw = ImageDraw 객체
# -in : x, y = 받침대 아래 중심
#------------------------------------------------------------------
def draw_radar(draw:ImageDraw.ImageDraw, x:int, y:int):
    draw.rectangle([x - 20, y - 260, x + 20, y], fill=(80, 85, 70))                       # 기둥
    draw.chord([x - 170, y - 470, x + 170, y - 190], start=200, end=340, fill=(200, 200, 195))   # 접시
    draw.line([(x, y - 260), (x + 30, y - 420)], fill=(60, 60, 60), width=10)            # 수신기 막대


#------------------------------------------------------------------
# Critical ① : 사막 기지의 전차 · 미사일 발사대 · 전투기 · 레이더
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_military_picture() -> str:
    image = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(image)

    # 1) 하늘 (위: 진한 하늘색 → 아래: 흐린 모래빛) + 사막 땅
    ground_y = int(H * 0.68)
    fill_gradient(draw, (110, 160, 210), (225, 205, 165), 0, ground_y)
    fill_gradient(draw, (205, 175, 120), (170, 135, 85), ground_y, H)

    # 2) 먼 모래 언덕
    draw.polygon([(0, ground_y), (300, ground_y - 90), (700, ground_y - 30), (1100, ground_y - 120),
                  (1500, ground_y - 40), (W, ground_y - 100), (W, ground_y)], fill=(195, 165, 115))

    # 3) 하늘의 전투기 편대 (3대)
    draw_fighter_jet(draw, 1350, 230, 0.9)
    draw_fighter_jet(draw, 1050, 330, 0.7)
    draw_fighter_jet(draw, 1600, 400, 0.7)

    # 4) 레이더 · 미사일 발사 차량 · 전차
    draw_radar(draw, 260, ground_y + 40)
    draw_missile_launcher(draw, 520, ground_y + 230)
    draw_tank(draw, 120, H - 60, 1.15)
    draw_tank(draw, 1150, H - 120, 0.8)

    return save_image(image, "test_pic_c_military.bmp")


#------------------------------------------------------------------
# Critical ② : 바다에서 미사일을 쏘는 구축함 + 잠수함
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_warship_picture() -> str:
    image = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(image)

    # 1) 하늘과 바다
    sea_y = int(H * 0.58)
    fill_gradient(draw, (150, 170, 190), (215, 220, 225), 0, sea_y)
    fill_gradient(draw, (40, 75, 110), (20, 45, 75), sea_y, H)

    # 2) 물결 (짧은 밝은 선)
    rng = random.Random(RANDOM_SEED)
    for _ in range(260):
        wave_x = rng.randint(0, W)
        wave_y = rng.randint(sea_y + 10, H)
        wave_len = rng.randint(20, 70)
        draw.line([(wave_x, wave_y), (wave_x + wave_len, wave_y)], fill=(90, 125, 160), width=3)

    # 3) 구축함 선체 (회색, 뱃머리가 오른쪽)
    hull_grey = (105, 112, 120)
    deck_y = sea_y + 30
    draw.polygon([(250, deck_y), (1650, deck_y), (1820, deck_y - 60), (1600, sea_y + 150), (330, sea_y + 150)], fill=hull_grey)

    # 4) 함교 · 마스트 · 함포
    super_grey = (130, 136, 144)
    draw.rectangle([800, deck_y - 170, 1150, deck_y], fill=super_grey)          # 함교 아래층
    draw.rectangle([870, deck_y - 280, 1080, deck_y - 170], fill=super_grey)    # 함교 위층
    for index in range(4):
        draw.rectangle([890 + index * 50, deck_y - 255, 920 + index * 50, deck_y - 230], fill=(40, 50, 60))   # 창문
    draw.polygon([(960, deck_y - 280), (990, deck_y - 280), (980, deck_y - 520), (970, deck_y - 520)], fill=(90, 95, 100))   # 마스트
    draw.line([(900, deck_y - 450), (1050, deck_y - 450)], fill=(90, 95, 100), width=10)
    draw.rectangle([600, deck_y - 120, 760, deck_y], fill=super_grey)           # 뒤쪽 격납고
    draw.ellipse([1350, deck_y - 70, 1450, deck_y + 10], fill=super_grey)       # 앞쪽 함포 포탑
    draw.line([(1430, deck_y - 35), (1600, deck_y - 75)], fill=super_grey, width=16)   # 함포 포신

    # 5) 수직 발사관에서 솟아오르는 미사일 + 연기 꼬리
    missile_x = 1250
    smoke_rng = random.Random(RANDOM_SEED + 1)
    for step in range(28):
        puff_y = deck_y - 40 - step * 22
        puff_r = 30 + step * 2.2
        jitter = smoke_rng.randint(-12, 12)
        draw.ellipse([missile_x + jitter - puff_r, puff_y - puff_r, missile_x + jitter + puff_r, puff_y + puff_r],
                     fill=(225, 225, 222))
    missile_bottom = deck_y - 700
    draw.ellipse([missile_x - 45, missile_bottom - 20, missile_x + 45, missile_bottom + 90], fill=(255, 170, 40))   # 불꽃
    draw.rectangle([missile_x - 22, missile_bottom - 230, missile_x + 22, missile_bottom], fill=(240, 240, 236))    # 몸통
    draw.polygon([(missile_x - 22, missile_bottom - 230), (missile_x + 22, missile_bottom - 230),
                  (missile_x, missile_bottom - 300)], fill=(180, 40, 40))                                           # 탄두
    draw.polygon([(missile_x - 22, missile_bottom), (missile_x - 60, missile_bottom + 10), (missile_x - 22, missile_bottom - 60)], fill=(120, 120, 120))
    draw.polygon([(missile_x + 22, missile_bottom), (missile_x + 60, missile_bottom + 10), (missile_x + 22, missile_bottom - 60)], fill=(120, 120, 120))

    # 6) 앞쪽 바다 위로 떠오른 잠수함 (검은 선체 + 탑)
    sub_y = H - 170
    draw.ellipse([150, sub_y - 50, 1000, sub_y + 70], fill=(25, 28, 32))
    draw.rounded_rectangle([480, sub_y - 170, 640, sub_y - 20], radius=20, fill=(25, 28, 32))   # 함교탑
    draw.line([(520, sub_y - 170), (520, sub_y - 250)], fill=(25, 28, 32), width=10)            # 잠망경

    return save_image(image, "test_pic_c_warship.bmp")


#######################################################################################################
# Secure 그림들
#######################################################################################################

#------------------------------------------------------------------
# Secure ① : 흉부 X선 사진 (개인 의료정보)
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_xray_picture() -> str:
    image = Image.new("L", (W, H), 8)   # 흑백(L) 거의 검정 배경
    draw = ImageDraw.Draw(image)
    center_x = W // 2

    # 1) 몸통 윤곽 (어두운 회색 덩어리)
    draw.ellipse([center_x - 620, 120, center_x + 620, H + 400], fill=45)
    draw.rectangle([center_x - 120, 0, center_x + 120, 200], fill=45)   # 목

    # 2) 폐 (몸통보다 더 어둡게, 좌우 두 개)
    draw.ellipse([center_x - 520, 330, center_x - 70, 1350], fill=22)
    draw.ellipse([center_x + 70, 330, center_x + 520, 1350], fill=22)

    # 3) 심장 그림자 (가운데 왼쪽 아래, 밝은 덩어리)
    draw.ellipse([center_x - 260, 780, center_x + 140, 1250], fill=95)

    # 4) 갈비뼈 (좌우로 휘어진 호 10쌍)
    for index in range(10):
        rib_top = 360 + index * 95
        rib_width = 430 + index * 12
        # 왼쪽 갈비뼈
        draw.arc([center_x - rib_width - 40, rib_top, center_x + 60, rib_top + 260], start=180, end=300, fill=200, width=26)
        # 오른쪽 갈비뼈
        draw.arc([center_x - 60, rib_top, center_x + rib_width + 40, rib_top + 260], start=240, end=360, fill=200, width=26)

    # 5) 척추 (가운데 세로로 쌓인 뼈마디)
    for index in range(16):
        bone_top = 160 + index * 88
        draw.rounded_rectangle([center_x - 45, bone_top, center_x + 45, bone_top + 70], radius=18, fill=215)

    # 6) 쇄골 (위쪽 좌우로 뻗은 뼈)
    draw.line([(center_x - 40, 300), (center_x - 520, 250)], fill=220, width=34)
    draw.line([(center_x + 40, 300), (center_x + 520, 250)], fill=220, width=34)

    # 7) 어깨뼈 머리 (좌우 동그라미)
    draw.ellipse([center_x - 640, 200, center_x - 490, 350], fill=190)
    draw.ellipse([center_x + 490, 200, center_x + 640, 350], fill=190)

    # 8) 실제 X선처럼 흐릿하게
    blurred = image.filter(ImageFilter.GaussianBlur(radius=9))
    return save_image(blurred.convert("RGB"), "test_pic_s_xray.bmp")


#------------------------------------------------------------------
# Secure ② : 손가락 지문 (생체 개인정보)
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_fingerprint_picture() -> str:
    image = Image.new("RGB", (W, H), (245, 243, 238))   # 밝은 종이색
    draw = ImageDraw.Draw(image)
    center_x = W // 2
    center_y = H // 2 + 40

    # 1) 소용돌이 지문 무늬: 중심에서 바깥으로 찌그러진 타원 고리를 촘촘히 그림
    #    => 고리마다 일부를 끊어서 실제 지문처럼 보이게 함
    rng = random.Random(RANDOM_SEED)
    ridge_count = 34          # 고리 개수
    ridge_gap = 19            # 고리 사이 간격 (px)
    for ring in range(1, ridge_count + 1):
        radius_x = ring * ridge_gap * 1.0
        radius_y = ring * ridge_gap * 1.35   # 세로로 긴 손가락 모양
        points = []
        for degree in range(0, 361, 3):
            rad = math.radians(degree)
            wobble = 1.0 + 0.04 * math.sin(rad * 3 + ring * 0.5)   # 조금씩 일그러짐
            point_x = center_x + math.cos(rad) * radius_x * wobble
            point_y = center_y + math.sin(rad) * radius_y * wobble
            points.append((point_x, point_y))
        # 고리를 2~3 조각으로 끊어서 그림 (끊긴 곳 = 지문의 갈라진 곳)
        cut_start = rng.randint(0, len(points) - 1)
        cut_len = rng.randint(4, 12)
        for index in range(len(points) - 1):
            distance_from_cut = (index - cut_start) % len(points)
            if distance_from_cut < cut_len:
                continue   # 끊긴 구간은 건너뜀
            draw.line([points[index], points[index + 1]], fill=(40, 40, 45), width=9)

    # 2) 손가락 끝 모양으로 자르기: 바깥은 종이색으로 덮음 (세로로 긴 타원 마스크)
    mask = Image.new("L", (W, H), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.ellipse([center_x - 470, center_y - 690, center_x + 470, center_y + 560], fill=255)
    paper = Image.new("RGB", (W, H), (245, 243, 238))
    finger = Image.composite(image, paper, mask)

    # 3) 잉크가 번진 듯 살짝 흐리게
    finger = finger.filter(ImageFilter.GaussianBlur(radius=2))
    return save_image(finger, "test_pic_s_fingerprint.bmp")


#------------------------------------------------------------------
# Secure ③ : 반도체 웨이퍼 + 회로 설계도 (기술개발 · 영업비밀 → 애매한 경우)
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_chip_picture() -> str:
    image = Image.new("RGB", (W, H), (14, 32, 66))   # 진한 남색 (설계도 배경)
    draw = ImageDraw.Draw(image)

    # 1) 설계도 격자
    for grid_x in range(0, W, 60):
        draw.line([(grid_x, 0), (grid_x, H)], fill=(28, 52, 96), width=2)
    for grid_y in range(0, H, 60):
        draw.line([(0, grid_y), (W, grid_y)], fill=(28, 52, 96), width=2)

    # 2) 왼쪽 : 반도체 웨이퍼 (둥근 원판 위에 칩 격자)
    wafer_cx = 560
    wafer_cy = H // 2
    wafer_r = 440
    draw.ellipse([wafer_cx - wafer_r, wafer_cy - wafer_r, wafer_cx + wafer_r, wafer_cy + wafer_r], fill=(150, 160, 175), outline=(210, 215, 225), width=8)
    die_size = 70
    rng = random.Random(RANDOM_SEED)
    for die_x in range(wafer_cx - wafer_r, wafer_cx + wafer_r, die_size):
        for die_y in range(wafer_cy - wafer_r, wafer_cy + wafer_r, die_size):
            # 칩 네 모서리가 모두 원 안에 있을 때만 그림
            corners = [(die_x, die_y), (die_x + die_size, die_y), (die_x, die_y + die_size), (die_x + die_size, die_y + die_size)]
            inside = True
            for corner_x, corner_y in corners:
                if (corner_x - wafer_cx) ** 2 + (corner_y - wafer_cy) ** 2 > (wafer_r - 15) ** 2:
                    inside = False
            if inside:
                shade = rng.randint(0, 25)
                draw.rectangle([die_x + 4, die_y + 4, die_x + die_size - 4, die_y + die_size - 4],
                               fill=(95 + shade, 80 + shade, 140 + shade))   # 보랏빛 칩

    # 3) 오른쪽 : 확대한 칩 하나의 회로 배선도
    chip_left = 1130
    chip_top = 260
    chip_size = 820
    draw.rectangle([chip_left, chip_top, chip_left + chip_size, chip_top + chip_size], outline=(120, 220, 255), width=8)
    # 칩 가장자리의 핀
    for index in range(12):
        pin_pos = chip_top + 60 + index * 62
        draw.rectangle([chip_left - 50, pin_pos, chip_left, pin_pos + 24], fill=(220, 190, 90))
        draw.rectangle([chip_left + chip_size, pin_pos, chip_left + chip_size + 50, pin_pos + 24], fill=(220, 190, 90))
    # 꺾인 배선 (직각으로 꺾이는 선 여러 개)
    trace_rng = random.Random(RANDOM_SEED + 7)
    for _ in range(40):
        start_x = trace_rng.randint(chip_left + 40, chip_left + chip_size - 40)
        start_y = trace_rng.randint(chip_top + 40, chip_top + chip_size - 40)
        mid_x = trace_rng.randint(chip_left + 40, chip_left + chip_size - 40)
        end_y = trace_rng.randint(chip_top + 40, chip_top + chip_size - 40)
        draw.line([(start_x, start_y), (mid_x, start_y), (mid_x, end_y)], fill=(90, 230, 200), width=6)
        draw.ellipse([mid_x - 12, end_y - 12, mid_x + 12, end_y + 12], fill=(255, 210, 90))   # 배선 끝 접점
    # 가운데 코어 블록
    draw.rectangle([chip_left + 300, chip_top + 300, chip_left + 520, chip_top + 520], fill=(40, 90, 140), outline=(120, 220, 255), width=6)

    return save_image(image, "test_pic_s_chip.bmp")


#######################################################################################################
# Open 그림들
#######################################################################################################

#------------------------------------------------------------------
# 나무 한 그루를 그린다.
# -in : draw = ImageDraw 객체
# -in : x, y = 줄기 아래 중심
# -in : size = 1.0 (크기 배율)
#------------------------------------------------------------------
def draw_tree(draw:ImageDraw.ImageDraw, x:int, y:int, size:float):
    draw.rectangle([x - 18 * size, y - 160 * size, x + 18 * size, y], fill=(110, 75, 45))                      # 줄기
    draw.ellipse([x - 110 * size, y - 360 * size, x + 110 * size, y - 130 * size], fill=(60, 140, 60))          # 잎 덩어리
    draw.ellipse([x - 80 * size, y - 420 * size, x + 70 * size, y - 270 * size], fill=(75, 160, 70))


#------------------------------------------------------------------
# Open ① : 산 · 호수 · 작은 집이 있는 맑은 날 풍경
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_landscape_picture() -> str:
    image = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(image)

    # 1) 맑은 하늘 + 해 + 구름
    fill_gradient(draw, (80, 150, 230), (200, 230, 250), 0, int(H * 0.6))
    draw.ellipse([1600, 120, 1800, 320], fill=(255, 230, 90))
    for cloud_x, cloud_y in [(300, 200), (900, 140)]:
        for offset_x, offset_y, radius in [(0, 0, 70), (80, -30, 90), (170, 0, 70)]:
            draw.ellipse([cloud_x + offset_x - radius, cloud_y + offset_y - radius,
                          cloud_x + offset_x + radius, cloud_y + offset_y + radius], fill=(255, 255, 255))

    # 2) 산 (뒤 · 앞 두 겹, 꼭대기 눈)
    mountain_base = int(H * 0.6)
    draw.polygon([(0, mountain_base), (450, 380), (900, mountain_base)], fill=(110, 125, 150))
    draw.polygon([(600, mountain_base), (1250, 300), (1900, mountain_base)], fill=(95, 110, 135))
    draw.polygon([(1250, 300), (1160, 400), (1210, 390), (1250, 420), (1300, 385), (1345, 400)], fill=(245, 245, 250))
    draw.polygon([(1500, mountain_base), (1850, 450), (W, 520), (W, mountain_base)], fill=(115, 130, 155))

    # 3) 호수 (산 아래 넓은 물)
    lake_bottom = int(H * 0.74)
    fill_gradient(draw, (100, 160, 210), (70, 130, 190), mountain_base, lake_bottom)

    # 4) 풀밭
    fill_gradient(draw, (110, 180, 80), (80, 150, 60), lake_bottom, H)

    # 5) 작은 집 (빨간 지붕)
    house_x = 1350
    house_y = H - 150
    draw.rectangle([house_x, house_y - 220, house_x + 300, house_y], fill=(240, 230, 210))
    draw.polygon([(house_x - 30, house_y - 220), (house_x + 150, house_y - 360), (house_x + 330, house_y - 220)], fill=(190, 60, 50))
    draw.rectangle([house_x + 120, house_y - 120, house_x + 180, house_y], fill=(120, 80, 50))     # 문
    draw.rectangle([house_x + 30, house_y - 170, house_x + 90, house_y - 110], fill=(150, 200, 230))   # 창문
    draw.rectangle([house_x + 210, house_y - 170, house_x + 270, house_y - 110], fill=(150, 200, 230))

    # 6) 나무들
    draw_tree(draw, 250, H - 80, 1.1)
    draw_tree(draw, 520, H - 140, 0.8)
    draw_tree(draw, 1800, H - 90, 1.0)

    return save_image(image, "test_pic_o_landscape.bmp")


#------------------------------------------------------------------
# 꽃 한 송이를 그린다. (꽃잎 원 6개 + 노란 가운데)
# -in : draw = ImageDraw 객체
# -in : cx, cy = 꽃 중심
# -in : radius = 30 (꽃잎 크기)
# -in : petal_color = (230, 80, 120)
#------------------------------------------------------------------
def draw_flower(draw:ImageDraw.ImageDraw, cx:int, cy:int, radius:int, petal_color:tuple):
    draw.line([(cx, cy), (cx, cy + radius * 4)], fill=(60, 130, 50), width=max(radius // 5, 3))   # 줄기
    for index in range(6):
        rad = math.radians(index * 60)
        petal_x = cx + math.cos(rad) * radius
        petal_y = cy + math.sin(rad) * radius
        draw.ellipse([petal_x - radius * 0.75, petal_y - radius * 0.75, petal_x + radius * 0.75, petal_y + radius * 0.75], fill=petal_color)
    draw.ellipse([cx - radius * 0.55, cy - radius * 0.55, cx + radius * 0.55, cy + radius * 0.55], fill=(250, 210, 60))


#------------------------------------------------------------------
# 나비 한 마리를 그린다.
# -in : draw = ImageDraw 객체
# -in : cx, cy = 나비 중심
# -in : size = 1.0
#------------------------------------------------------------------
def draw_butterfly(draw:ImageDraw.ImageDraw, cx:int, cy:int, size:float):
    wing_color = (250, 150, 40)
    for sign in (-1, 1):
        draw.ellipse([cx + sign * 10 * size - (60 * size if sign < 0 else 0), cy - 70 * size,
                      cx + sign * 10 * size + (60 * size if sign > 0 else 0), cy], fill=wing_color)        # 윗날개
        draw.ellipse([cx + sign * 8 * size - (45 * size if sign < 0 else 0), cy - 5 * size,
                      cx + sign * 8 * size + (45 * size if sign > 0 else 0), cy + 50 * size], fill=(240, 110, 30))   # 아랫날개
    draw.rounded_rectangle([cx - 7 * size, cy - 60 * size, cx + 7 * size, cy + 45 * size], radius=int(7 * size), fill=(40, 30, 25))   # 몸통


#------------------------------------------------------------------
# Open ② : 꽃밭과 나비
# -out: out_path:str = 저장한 경로
#------------------------------------------------------------------
def make_flowers_picture() -> str:
    image = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(image)

    # 1) 하늘과 들판
    field_y = int(H * 0.42)
    fill_gradient(draw, (140, 200, 245), (220, 240, 250), 0, field_y)
    fill_gradient(draw, (120, 190, 80), (70, 140, 50), field_y, H)

    # 2) 꽃 여러 송이 (뒤쪽은 작게, 앞쪽은 크게 → 원근감)
    rng = random.Random(RANDOM_SEED)
    petal_colors = [(230, 80, 120), (250, 250, 250), (240, 200, 60), (170, 100, 220), (240, 120, 60)]
    for _ in range(170):
        flower_y = rng.randint(field_y + 20, H - 40)
        depth_ratio = (flower_y - field_y) / (H - field_y)   # 0(멀리) ~ 1(가까이)
        radius = int(10 + depth_ratio * 38)
        flower_x = rng.randint(0, W)
        color = petal_colors[rng.randint(0, len(petal_colors) - 1)]
        draw_flower(draw, flower_x, flower_y, radius, color)

    # 3) 나비 세 마리
    draw_butterfly(draw, 600, 380, 1.3)
    draw_butterfly(draw, 1400, 300, 1.0)
    draw_butterfly(draw, 1700, 560, 0.9)

    return save_image(image, "test_pic_o_flowers.bmp")


#----------------------------------------------------------------------
# 실행 시작
#----------------------------------------------------------------------
if __name__ == "__main__":
    print('=' * 80)
    os.makedirs(SAMPLES_DIR, exist_ok=True)   # samples 폴더가 없으면 만듦

    # 만들 그림 함수 목록 (순서대로 실행)
    picture_makers = [
        make_military_picture,
        make_warship_picture,
        make_xray_picture,
        make_fingerprint_picture,
        make_chip_picture,
        make_landscape_picture,
        make_flowers_picture,
    ]

    for maker in picture_makers:
        saved_path = maker()
        print(f'*생성:{saved_path} ({os.path.getsize(saved_path):,} bytes)')

    print('=' * 80)
