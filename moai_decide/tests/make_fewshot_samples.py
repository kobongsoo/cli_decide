#----------------------------------------------------------------------
# MD-022 이미지 유형 few-shot 시험용 합성 이미지 만들기 (원문 · 실사진 없음)
# - 설치 : pip install pillow
# - 실행 : cd moai_decide && .venv/bin/python tests/make_fewshot_samples.py
# - 결과 :
#     tests/samples/image_examples/시험유형/positive/pos_1~5.png   — 세로 줄무늬 + 왼쪽 아래 밝은 상자 (조금씩 어긋나게)
#     tests/samples/image_examples/시험유형/negative/neg_1~3.png   — 가로 줄무늬 (헷갈리는 사진 역할)
#     tests/samples/image_examples/시험유형/meta.yaml               — NAME · DEFAULT_GRADE S · DESCRIPTION
#     tests/samples/image_fewshot_queries/similar.png               — 양성과 비슷한 새 사진 (예시에 없는 변형)
#     tests/samples/image_fewshot_queries/unrelated_1~2.png         — 무관한 사진 (하늘 그라데이션 · 가운데 원)
# - 시험 전용 thumb8 임베더(8x8 흑백 배치)로 양성 · 음성 · 무관이 확실히 갈리도록 모양을 골랐다.
#----------------------------------------------------------------------

import os

from PIL import Image, ImageDraw   # pip install pillow

# 전역 변수들 선언
#----------------------------------------------------------------------
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "image_examples")
QUERIES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "image_fewshot_queries")
TYPE_DIR_NAME = "시험유형"
IMAGE_SIZE = 64          # 한 변 픽셀 (작게 — 저장소 용량)
STRIPE_WIDTH = 8         # 줄무늬 한 줄 두께

META_TEXT = """# MD-022 시험용 예시 유형 (합성 이미지)
NAME: 시험유형
DEFAULT_GRADE: S
DESCRIPTION: "세로 줄무늬 장비 외관 (시험용 합성 이미지)"
"""


#------------------------------------------------------------------
# 세로 줄무늬 + 왼쪽 아래 밝은 상자 (양성 모양)
# -in : shift:int = 줄무늬를 오른쪽으로 민 픽셀 수, tint:tuple = 밝은 부분 색
#------------------------------------------------------------------
def draw_positive(shift:int, tint:tuple) -> Image.Image:
    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), (30, 30, 30))
    draw = ImageDraw.Draw(image)
    for left in range(-STRIPE_WIDTH * 2, IMAGE_SIZE, STRIPE_WIDTH * 2):
        draw.rectangle([left + shift, 0, left + shift + STRIPE_WIDTH - 1, IMAGE_SIZE], fill=tint)
    draw.rectangle([2, 44, 22, 62], fill=(250, 250, 250))
    return image


#------------------------------------------------------------------
# 가로 줄무늬 (음성 모양 — 줄무늬라는 점은 같지만 방향이 다름)
#------------------------------------------------------------------
def draw_negative(shift:int, tint:tuple) -> Image.Image:
    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), (30, 30, 30))
    draw = ImageDraw.Draw(image)
    for top in range(-STRIPE_WIDTH * 2, IMAGE_SIZE, STRIPE_WIDTH * 2):
        draw.rectangle([0, top + shift, IMAGE_SIZE, top + shift + STRIPE_WIDTH - 1], fill=tint)
    return image


#------------------------------------------------------------------
# 무관한 사진 1 : 위가 밝고 아래가 어두운 하늘 그라데이션
#------------------------------------------------------------------
def draw_sky() -> Image.Image:
    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE))
    draw = ImageDraw.Draw(image)
    for row in range(IMAGE_SIZE):
        brightness = 255 - row * 3
        draw.line([0, row, IMAGE_SIZE, row], fill=(brightness // 2, brightness // 2, brightness))
    return image


#------------------------------------------------------------------
# 무관한 사진 2 : 어두운 바탕 가운데 밝은 원
#------------------------------------------------------------------
def draw_circle() -> Image.Image:
    image = Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), (20, 40, 20))
    draw = ImageDraw.Draw(image)
    draw.ellipse([16, 16, 48, 48], fill=(240, 220, 120))
    return image


#------------------------------------------------------------------
# 전부 만들기
#------------------------------------------------------------------
def main():
    positive_dir = os.path.join(EXAMPLES_DIR, TYPE_DIR_NAME, "positive")
    negative_dir = os.path.join(EXAMPLES_DIR, TYPE_DIR_NAME, "negative")
    os.makedirs(positive_dir, exist_ok=True)
    os.makedirs(negative_dir, exist_ok=True)
    os.makedirs(QUERIES_DIR, exist_ok=True)

    # 1) 양성 5장 : 줄무늬 위치 · 색만 조금씩 다르게
    positive_variants = [(0, (200, 200, 200)), (1, (210, 190, 180)), (2, (190, 200, 220)),
                         (0, (230, 230, 210)), (1, (180, 180, 180))]
    for number, (shift, tint) in enumerate(positive_variants, start=1):
        draw_positive(shift=shift, tint=tint).save(os.path.join(positive_dir, f"pos_{number}.png"))

    # 2) 음성 3장
    negative_variants = [(0, (200, 200, 200)), (2, (220, 210, 190)), (4, (190, 190, 230))]
    for number, (shift, tint) in enumerate(negative_variants, start=1):
        draw_negative(shift=shift, tint=tint).save(os.path.join(negative_dir, f"neg_{number}.png"))

    # 3) meta.yaml
    with open(os.path.join(EXAMPLES_DIR, TYPE_DIR_NAME, "meta.yaml"), "w", encoding="utf-8") as meta_file:
        meta_file.write(META_TEXT)

    # 4) 질의 사진 : 비슷한 것 1 (예시에 없는 변형) · 무관 2
    draw_positive(shift=1, tint=(240, 220, 200)).save(os.path.join(QUERIES_DIR, "similar.png"))
    draw_sky().save(os.path.join(QUERIES_DIR, "unrelated_1.png"))
    draw_circle().save(os.path.join(QUERIES_DIR, "unrelated_2.png"))
    print(f"*만든 폴더: {EXAMPLES_DIR}, {QUERIES_DIR}")


if __name__ == "__main__":
    main()
