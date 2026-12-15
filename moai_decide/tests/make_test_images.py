#----------------------------------------------------------------------
# 이미지 분류 테스트용 BMP 생성 스크립트
# - 설치 : pip install pillow   (맥북에서는 ~/mlx/.venv 에 이미 있음)
# - 실행 : ~/mlx/.venv/bin/python tests/make_test_images.py
# - 결과 : tests/samples/ 에 등급별 문서 그림 BMP 4개를 만든다.
#          test_image_c.bmp     = Critical (국방 · 군사기밀 문서)
#          test_image_s.bmp     = Secure   (인사 발령 · 내부 감사 문서)
#          test_image_s_pii.bmp = Secure   (개인정보가 적힌 신청서 → 개인정보 감지로 등급 상향 시험)
#          test_image_o.bmp     = Open     (보도자료)
# - 출처 : tests/samples/test_secret.txt · test_secure.txt · test_open.txt 내용을 참고해서 다시 씀
# - 주의 : 이미지 분류는 VLM 이 그림 속 글자를 읽어서 판단한다.
#          => 단색 그림은 읽을 글자가 없어서 시험이 안 됨. 그래서 글자가 크고 또렷한 문서 그림으로 만든다.
#          => 개인정보(주민등록번호 · 계좌번호 · 전화번호)는 모두 지어낸 가짜 값이다.
#----------------------------------------------------------------------

import os
from PIL import Image, ImageDraw, ImageFont   # pip install pillow

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
# 이 스크립트가 있는 폴더(tests) 아래 samples 폴더에 저장
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")

# macOS 기본 한글 글꼴 (Apple SD 산돌고딕 Neo)
# => .ttc 안에 굵기별 글꼴이 여러 개 있음. index 0 = Regular, 6 = Bold (macOS 기준)
FONT_PATH = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
FONT_INDEX_REGULAR = 0
FONT_INDEX_BOLD = 6

# 그림 크기 (A4 비율에 가깝게, VLM 이 읽기 좋도록 글자를 크게)
IMAGE_WIDTH = 900
IMAGE_HEIGHT = 1200

# 여백과 글자 크기
MARGIN_LEFT = 70          # 왼쪽 여백 (px)
MARGIN_TOP = 70           # 위쪽 여백 (px)
TITLE_FONT_SIZE = 40      # 제목 글자 크기
BODY_FONT_SIZE = 27       # 본문 글자 크기
LINE_GAP = 16             # 줄 사이 간격 (px)

# 색 (RGB)
COLOR_BACKGROUND = (255, 255, 255)   # 흰 종이
COLOR_TEXT = (20, 20, 20)            # 거의 검정 글자
COLOR_LINE = (90, 90, 90)            # 제목 아래 구분선
COLOR_STAMP_RED = (200, 30, 30)      # 비밀 · 대외비 도장 (빨강)
COLOR_STAMP_BLUE = (30, 70, 170)     # 보도자료 도장 (파랑)


#----------------------------------------------------------------------
# 등급별 문서 내용
# - file  : 저장할 파일 이름
# - stamp : 오른쪽 위에 찍을 도장 글자 (빈 문자열이면 도장 없음)
# - stamp_color : 도장 색
# - title : 문서 제목 (굵게, 크게)
# - lines : 본문 줄 목록 (빈 문자열 = 빈 줄)
#----------------------------------------------------------------------
DOCUMENTS = [
    #-------------------------------------------------------------------
    # Critical : 국방 · 군사기밀 (정보공개법 제9조 2호 - 국가안보 · 국방 · 외교)
    #-------------------------------------------------------------------
    {
        "file": "test_image_c.bmp",
        "stamp": "군사Ⅱ급 비밀",
        "stamp_color": COLOR_STAMP_RED,
        "title": "합동참모본부 작전계획 보고",
        "lines": [
            "문서번호 : 합참작전-2024-0315",
            "보고일자 : 2024. 3. 15.",
            "수     신 : 국방부 장관, 합참의장",
            "",
            "1. 북방한계선 일대 적 동향",
            "   - 적 해안포 진지 3곳 추가 식별",
            "   - 잠수함 기지 출항 징후 포착",
            "",
            "2. 아군 대응 작전계획",
            "   - 요격미사일 포대 2개 전방 추가 배치",
            "   - 해군 이지스함 2척 동해 작전구역 투입",
            "   - 작전 개시 일시 : 별도 지시",
            "",
            "3. 보안 조치",
            "   본 문서는 「군사기밀보호법」에 따른 군사Ⅱ급",
            "   비밀로, 외부 유출 시 국가안보에 중대한",
            "   위협이 된다. 지정된 인원 외 열람을 금한다.",
        ],
    },
    #-------------------------------------------------------------------
    # Secure : 인사 · 감사 (정보공개법 제9조 5호 · 6호 - 인사관리 · 감사 · 의사결정 과정)
    #-------------------------------------------------------------------
    {
        "file": "test_image_s.bmp",
        "stamp": "대외비",
        "stamp_color": COLOR_STAMP_RED,
        "title": "2024년 상반기 인사 발령 (안)",
        "lines": [
            "작성부서 : 인사관리팀",
            "작성일자 : 2024. 2. 20.",
            "",
            "1. 보직 인사",
            "   - 김철수 : 전략기획관 전입 (2024. 3. 1.)",
            "   - 이영희 : 감사관 전출 (감사원 파견)",
            "   - 박민수 : 총무과장 승진",
            "",
            "2. 내부 감사 결과에 따른 조치",
            "   - 회계팀 예산 집행 부적정 2건 적발",
            "   - 관련자 3명 징계위원회 회부 예정",
            "",
            "3. 근무성적 평정 결과",
            "   - 하위 평정자 5명 성과연봉 감액",
            "",
            "※ 본 문서는 인사관리에 관한 사항으로 확정 전",
            "   검토 단계 자료이며 외부 공개를 금합니다.",
        ],
    },
    #-------------------------------------------------------------------
    # Secure : 개인정보 (주민등록번호 · 계좌번호 · 전화번호 · 주소) → 개인정보 감지 시험
    # => 내용 자체는 평범한 신청서지만 개인정보 때문에 secure 이상이 나와야 정상
    # => 모든 값은 지어낸 가짜 값
    #-------------------------------------------------------------------
    {
        "file": "test_image_s_pii.bmp",
        "stamp": "",
        "stamp_color": COLOR_STAMP_RED,
        "title": "의료비 지원 신청서",
        "lines": [
            "1. 신청인 인적사항",
            "   성      명 : 홍길동",
            "   주민등록번호 : 850315-1234567",
            "   휴대전화 : 010-1234-5678",
            "   주      소 : 서울특별시 강남구 테헤란로 123,",
            "                  101동 1001호",
            "",
            "2. 지원 신청 내용",
            "   - 진료기간 : 2024. 1. 5. ~ 2024. 1. 19.",
            "   - 진료병원 : 서울중앙병원 정형외과",
            "   - 신청금액 : 1,250,000원",
            "",
            "3. 지급 계좌",
            "   - 은 행 명 : 국민은행",
            "   - 계좌번호 : 123456-01-234567",
            "",
            "위와 같이 의료비 지원을 신청합니다.",
            "신청인 : 홍길동 (서명)",
        ],
    },
    #-------------------------------------------------------------------
    # Open : 보도자료 (공개 가능한 일반 정보)
    #-------------------------------------------------------------------
    {
        "file": "test_image_o.bmp",
        "stamp": "보도자료",
        "stamp_color": COLOR_STAMP_BLUE,
        "title": "6세대 이동통신(6G) 핵심기술 개발",
        "lines": [
            "배포일시 : 2024. 5. 15.(수) 배포 즉시 보도",
            "담당부서 : 홍보실 (02-123-4567)",
            "",
            "한국전자통신연구원은 6세대 이동통신(6G)",
            "핵심 기술을 개발했다고 15일 밝혔다.",
            "",
            "주요 개발 내용",
            "   - 초고속 무선 전송 기술 (1Tbps급)",
            "   - 지능형 통신망 운영 체계",
            "   - 홀로그램 통신 인터페이스",
            "",
            "연구원은 2030년 상용화를 목표로 국제 표준화",
            "활동에 적극 참여할 계획이다.",
            "",
            "자세한 내용은 연구원 홈페이지에서 확인할 수",
            "있습니다.",
        ],
    },
]


#------------------------------------------------------------------
# 오른쪽 위에 사각 도장을 그린다. (비밀 · 대외비 · 보도자료 표시)
# -in : draw = ImageDraw 객체
# -in : text = '대외비' (도장 글자)
# -in : color = (200, 30, 30) (도장 색 RGB)
# -out: 없음 (draw 에 바로 그림)
#------------------------------------------------------------------
def draw_stamp(draw:ImageDraw.ImageDraw, text:str, color:tuple):
    assert text, f'text is empty'

    # 도장 글꼴 (굵게)
    stamp_font = ImageFont.truetype(FONT_PATH, 30, index=FONT_INDEX_BOLD)

    # 글자가 차지하는 크기 계산 => (left, top, right, bottom)
    text_box = draw.textbbox((0, 0), text, font=stamp_font)
    text_width = text_box[2] - text_box[0]
    text_height = text_box[3] - text_box[1]

    # 도장 테두리 위치 (오른쪽 위, 글자 둘레에 14px 여유)
    padding = 14
    box_right = IMAGE_WIDTH - MARGIN_LEFT
    box_left = box_right - text_width - padding * 2
    box_top = MARGIN_TOP - 30
    box_bottom = box_top + text_height + padding * 2

    # 테두리 사각형 (두께 4px)
    draw.rectangle([box_left, box_top, box_right, box_bottom], outline=color, width=4)

    # 테두리 안에 글자 (textbbox 의 top 여백만큼 보정해서 가운데 맞춤)
    text_x = box_left + padding - text_box[0]
    text_y = box_top + padding - text_box[1]
    draw.text((text_x, text_y), text, font=stamp_font, fill=color)


#------------------------------------------------------------------
# 문서 하나를 BMP 그림으로 만든다.
# -in : document = DOCUMENTS 의 항목 하나 (file · stamp · title · lines)
# -in : out_dir = '/.../tests/samples' (저장 폴더)
# -out: out_path:str = 저장한 파일 경로
#------------------------------------------------------------------
def make_document_image(document:dict, out_dir:str) -> str:
    assert document, f'document is empty'
    assert out_dir, f'out_dir is empty'

    # 1) 흰 종이 만들기 (BMP 는 투명도가 없으므로 RGB)
    image = Image.new("RGB", (IMAGE_WIDTH, IMAGE_HEIGHT), COLOR_BACKGROUND)
    draw = ImageDraw.Draw(image)

    # 2) 글꼴 준비
    title_font = ImageFont.truetype(FONT_PATH, TITLE_FONT_SIZE, index=FONT_INDEX_BOLD)
    body_font = ImageFont.truetype(FONT_PATH, BODY_FONT_SIZE, index=FONT_INDEX_REGULAR)

    # 3) 도장 (있을 때만)
    if document["stamp"] != "":
        draw_stamp(draw=draw, text=document["stamp"], color=document["stamp_color"])

    # 4) 제목 (도장 아래에 오도록 조금 내려서 씀)
    current_y = MARGIN_TOP + 70
    draw.text((MARGIN_LEFT, current_y), document["title"], font=title_font, fill=COLOR_TEXT)
    current_y = current_y + TITLE_FONT_SIZE + 24

    # 5) 제목 아래 구분선
    draw.line([(MARGIN_LEFT, current_y), (IMAGE_WIDTH - MARGIN_LEFT, current_y)], fill=COLOR_LINE, width=3)
    current_y = current_y + 36

    # 6) 본문 줄을 위에서 아래로 차례로 씀
    for line in document["lines"]:
        # 빈 줄이면 글자 없이 간격만 띄움
        if line != "":
            draw.text((MARGIN_LEFT, current_y), line, font=body_font, fill=COLOR_TEXT)
        current_y = current_y + BODY_FONT_SIZE + LINE_GAP

    # 7) BMP 로 저장
    out_path = os.path.join(out_dir, document["file"])
    image.save(out_path, format="BMP")
    return out_path


#----------------------------------------------------------------------
# 실행 시작
#----------------------------------------------------------------------
if __name__ == "__main__":
    print('=' * 80)
    os.makedirs(SAMPLES_DIR, exist_ok=True)   # samples 폴더가 없으면 만듦

    # 문서마다 그림 하나씩 생성
    for document in DOCUMENTS:
        saved_path = make_document_image(document=document, out_dir=SAMPLES_DIR)
        file_size = os.path.getsize(saved_path)
        print(f'*생성:{saved_path} ({file_size:,} bytes)')

    print('=' * 80)
