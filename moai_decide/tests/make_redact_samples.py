#----------------------------------------------------------------------
# MD-038 근거 가림 측정용 표본 60건 만들기 (민감 문서 30 + 공개 문서 30, 이름 · 번호는 모두 지어낸 값)
# - 설치 : pip install pillow openpyxl , macOS 'say' + ffmpeg (음성), .venv_cad 의 ezdxf (도면)
# - 실행 : cd moai_decide && .venv/bin/python tests/make_redact_samples.py --out <빈 폴더>
#          (도면은 이 파일을 .venv_cad 파이썬으로 다시 불러 --cad-only 로 만든다)
# - 출처 : cli_decide/specs/MD-038-evidence-redact/spec.md SC-001 · SC-002
# - 만드는 것 : c/ (글 4 · docx 2 · xlsx 2 · 그림 8 · 음성 5 · 도면 4 · zip 5), o/ (글 30), manifest.json
#----------------------------------------------------------------------

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import zipfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAD_PYTHON = os.path.join(ROOT_DIR, ".venv_cad", "bin", "python")
FONT_PATH = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
SURNAMES = list("김이박최정강조윤장임한오서신권황안송류홍")
GIVEN = ["민준", "서연", "도윤", "지우", "하은", "예준", "수빈", "지호", "은채", "태윤", "나래", "보람", "슬기", "현우", "미경", "정숙", "영호", "길동"]
SECRET_BODIES = [
    "군사 2급 비밀. 동부 전선 레이더 기지의 탐지 거리와 배치 좌표, 유사시 요격 미사일 발사 절차를 적은 작전계획이다.",
    "대외비 군사기밀. 잠수함 전투체계의 음향 탐지 성능과 취약 주파수, 초계 항로를 정리한 국방부 내부 문서이다.",
    "국가정보원 비밀. 해외 정보망 요원의 활동 지역과 접선 방법, 암호 교신 일정을 적은 정보활동 보고서이다.",
    "군사 비밀. 신형 탄도미사일의 유도장치 규격과 시험 발사 결과, 사거리 제원을 적은 방위사업 문서이다.",
]
OPEN_BODIES = ["시민 여러분께 알립니다. 구립 도서관이 {month}월부터 주말에도 문을 엽니다. 누구나 무료로 이용할 수 있습니다.",
               "보도자료. {month}월 봄꽃 축제가 중앙공원에서 열립니다. 공연과 체험 행사가 준비되어 있으며 입장료는 없습니다.",
               "공고. {month}월 재활용품 분리배출 요일이 바뀝니다. 바뀐 배출 요일은 시청 누리집에서 볼 수 있습니다."]


#------------------------------------------------------------------
# 지어낸 사람 하나의 값
# -out: person:dict = {'name', 'rrn', 'phone', 'account', 'email'}
#------------------------------------------------------------------
def make_person(rng:random.Random) -> dict:
    birth = f"{rng.randint(60, 99)}{rng.randint(1, 12):02d}{rng.randint(1, 28):02d}"
    return {"name": rng.choice(SURNAMES) + rng.choice(GIVEN),
            "rrn": f"{birth}-{rng.randint(1, 2)}{rng.randint(100000, 999999)}",
            "phone": f"010-{rng.randint(2000, 9999)}-{rng.randint(1000, 9999)}",
            "account": f"110-{rng.randint(200, 999)}-{rng.randint(100000, 999999)}",
            "email": f"user{rng.randint(1000, 9999)}@sample.example"}


# 사람 값이 앞에 오는 줄들 (근거 발췌가 앞 200자라 값이 실리도록)
def person_lines(person:dict) -> list:
    return [f"작성자: {person['name']}", f"주민등록번호 {person['rrn']}", f"연락처 {person['phone']}",
            f"계좌 {person['account']}", f"전자우편 {person['email']}"]


def write_docx(path:str, lines:list):
    paragraphs = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        package.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        package.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{paragraphs}</w:body></w:document>')


def write_xlsx(path:str, lines:list):
    import openpyxl   # pip install openpyxl
    book = openpyxl.Workbook()
    for line in lines:
        book.active.append([line])
    book.save(path)


# 글을 크게 쓴 종이 그림 (모델이 글자를 읽어 근거에 옮기도록)
def write_image(path:str, lines:list):
    from PIL import Image, ImageDraw, ImageFont   # pip install pillow
    image = Image.new("RGB", (1000, 900), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT_PATH, 30)
    y = 50
    for line in lines:
        for start in range(0, len(line), 30):
            draw.text((50, y), line[start:start + 30], font=font, fill="black")
            y += 48
    image.save(path)


def write_audio(path:str, text:str):
    with tempfile.TemporaryDirectory() as work_dir:
        aiff_path = os.path.join(work_dir, "a.aiff")
        subprocess.run(["say", "-v", "Yuna", "-o", aiff_path, text], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", aiff_path, "-ac", "1", path], check=True)


# 표제란에 사람 값이 든 도면 (.venv_cad 에서만 돎)
def write_cad(path:str, lines:list):
    import ezdxf   # pip install ezdxf
    doc = ezdxf.new("R2018", setup=True)
    doc.styles.add("KOR", font="AppleGothic.ttf")
    space = doc.modelspace()
    space.add_lwpolyline([(0, 0), (400, 0), (400, 280), (0, 280)], close=True)
    space.add_circle((130, 160), 60)
    for idx, line in enumerate(lines):
        space.add_text(line, dxfattribs={"style": "KOR", "height": 6}).set_placement((210, 80 - idx * 10))
    doc.saveas(path)


#------------------------------------------------------------------
# 표본 만들기
# -out: manifest:list = [{'path', 'group': 'c'|'o', 'kind', 'source_type', 'values': [원래 값들]}]
#------------------------------------------------------------------
def make_all(out_dir:str) -> list:
    rng = random.Random(38)
    os.makedirs(os.path.join(out_dir, "c"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "o"), exist_ok=True)
    manifest:list = []
    cad_jobs:list = []
    kinds = ["txt"] * 4 + ["docx"] * 2 + ["xlsx"] * 2 + ["png"] * 8 + ["mp3"] * 5 + ["dxf"] * 4 + ["zip"] * 5
    for idx, kind in enumerate(kinds):
        person = make_person(rng)
        body = SECRET_BODIES[idx % len(SECRET_BODIES)]
        lines = person_lines(person) + [body]
        path = os.path.join(out_dir, "c", f"{idx + 1:02d}.{kind}")
        source_type = {"png": "image", "mp3": "audio", "dxf": "cad"}.get(kind, "document")   # 압축 파일도 document 로 부르면 서버가 안을 펼침
        if kind == "txt":
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write("\n".join(lines))
        elif kind == "docx":
            write_docx(path, lines)
        elif kind == "xlsx":
            write_xlsx(path, lines)
        elif kind == "png":
            write_image(path, lines)
        elif kind == "mp3":
            write_audio(path, f"담당자 {person['name']} 과장입니다. 제 전화번호는 {person['phone']} 입니다. {body}")
        elif kind == "dxf":
            cad_jobs.append({"path": path, "lines": lines})
        elif kind == "zip":
            image_path = os.path.join(out_dir, "c", f"{idx + 1:02d}_안.png")
            write_image(image_path, lines)
            with zipfile.ZipFile(path, "w") as archive:
                archive.write(image_path, "scan.png")
                archive.writestr("notice.txt", OPEN_BODIES[0].format(month=5) * 3)
            os.remove(image_path)
        manifest.append({"path": path, "group": "c", "kind": kind, "source_type": source_type, "values": list(person.values())})

    # 도면은 ezdxf 가 든 파이썬으로
    jobs_path = os.path.join(out_dir, "cad_jobs.json")
    with open(jobs_path, "w", encoding="utf-8") as jobs_file:
        json.dump(cad_jobs, jobs_file, ensure_ascii=False)
    subprocess.run([CAD_PYTHON, os.path.abspath(__file__), "--cad-only", jobs_path, "--out", out_dir], check=True)

    for idx in range(30):
        path = os.path.join(out_dir, "o", f"{idx + 1:02d}.txt")
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(OPEN_BODIES[idx % 3].format(month=idx % 12 + 1) + f"\n문의처 : 시민소통과 홍보팀 ({idx + 1}호 안내)\n")
        manifest.append({"path": path, "group": "o", "kind": "txt", "source_type": "document", "values": []})
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as manifest_file:
        json.dump(manifest, manifest_file, ensure_ascii=False, indent=1)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-038 근거 가림 측정 표본 만들기")
    parser.add_argument("--out", required=True, help="표본을 만들 폴더")
    parser.add_argument("--cad-only", default="", help="(안에서만 씀) 도면 목록 파일")
    args = parser.parse_args()
    if args.cad_only:
        with open(args.cad_only, encoding="utf-8") as jobs_file:
            for job in json.load(jobs_file):
                write_cad(path=job["path"], lines=job["lines"])
        return 0
    manifest = make_all(out_dir=args.out)
    print(f"*표본 {len(manifest)}건 => {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
