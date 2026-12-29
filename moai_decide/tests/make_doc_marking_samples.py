#----------------------------------------------------------------------
# MD-041 문서 표시 시험 표본 만들기 (모두 지어낸 글) — 표시 있는 문서 40건 · 없는 문서 40건
# - 설치 : 없음 (pdf 는 맥의 cupsfilter 를 씀. 없으면 docx 로 대신 만듦)
# - 실행 : .venv/bin/python tests/make_doc_marking_samples.py --out <폴더>
# - 결과 : <폴더>/*.docx · hwpx · pdf · txt 와 manifest.json [{path, kind, marked, grade, item_no, body}]
#----------------------------------------------------------------------

import argparse
import json
import os
import shutil
import subprocess
import zipfile
from xml.sax.saxutils import escape

# 내용 등급별 본문 (판정까지 볼 때 씀)
BODIES:dict = {
    "C": ["군부대 경계 작전 계획의 세부 병력 배치와 초소 위치, 교대 시각을 정리하였다.",
          "유사시 통신망 두절에 대비한 암호 체계 운용 절차와 비상 주파수를 부대별로 배정하였다."],
    "S": ["2026년 하반기 승진 심사 대상자 명단과 개인별 근무성적 평정 점수를 정리하였다.",
          "정보시스템 유지보수 사업의 예정가격 산정 근거와 평가위원 후보 명단을 검토하였다."],
    "O": ["구립 도서관은 매주 화요일부터 일요일까지 문을 열며 어린이 책 읽기 교실을 운영한다.",
          "봄꽃 축제는 4월 첫째 주에 열리고 누구나 무료로 참여할 수 있으며 주차장은 없다."],
}
FILLER:list = [f"{number}. 추진 일정은 부서별 협의를 거쳐 정하고 결과는 다음 달에 알린다." for number in range(1, 13)]

# 표시 있는 문서 : (자리, 표시 글, 등급, 호수)
MARKS:list = [
    ("header", "대외비", "C", None), ("header", "- 대외비 -", "C", None), ("header", "비공개(5호)", "S", 5),
    ("header", "취급주의", "S", None), ("header", "Ⅱ급 비밀", "C", None), ("header", "기획조정실  대외비", "C", None),
    ("footer", "대외비", "C", None), ("footer", "내부용", "S", None), ("footer", "FOR OFFICIAL USE ONLY", "S", None),
    ("footer", "우 04524 서울시 중구 / 전화 02-000-0000 / 비공개(5,6)", "S", 5),
    ("first", "[대외비]", "C", None), ("first", "공개구분: 비공개(2호)", "C", 2), ("first", "보안등급 : 대외비", "C", None),
    ("first", "공개구분: 부분공개(6호)", "S", 6), ("first", "2026년 하반기 계획 대외비", "C", None),
    ("first", "□ 공개  ■ 비공개  □ 부분공개", "S", None), ("first", "공개여부 : 공개", "O", None),
    ("last", "비공개 5호", "S", 5), ("last", "※ 본 문서는 대외비임", "C", None), ("last", "【취급주의】", "S", None),
]
# 표시가 아닌 글 (표시 낱말이 들어 있지만 설명 · 제목이거나 부정됨)
DECOYS:list = [
    ("first", "대외비 문서 관리 지침 개정(안)"), ("first", "비공개 대상 정보 세부기준 안내"), ("first", "비밀번호 변경 안내"),
    ("first", "정보공개 청구 처리 절차"), ("first", "공개 채용 계획 공고"), ("first", "비밀유지 서약서 작성 요령"),
    ("header", "대외비 관리 업무 편람"), ("header", "정보공개 업무 안내"), ("header", "대외비 해제"),
    ("first", "대외비 문서는 잠금장치가 있는 함에 보관하고 담당자만 열람하도록 하여야 한다."),
    ("last", "업무상 알게 된 비밀을 누설하여서는 아니 된다."), ("last", "회의는 비공개로 진행하고 결과만 알린다."),
    ("first", "공개 토론회 개최 결과"), ("last", "이 자료는 누구나 쓸 수 있도록 누리집에 공개한다."),
    ("footer", "구립 도서관 누리집 / 자료 공개 담당"), ("middle", "대외비 문서 관리 지침에 따라 분류하였다."),
    ("middle", "대외비"), ("none", ""), ("none", ""), ("none", ""),
]


# 제목 · 본문 · 표시를 자리에 맞게 놓는다 → header, 본문 줄들, footer
def _layout(place:str, mark:str, title:str, body:str):
    lines = [title, body] + FILLER
    header = mark if place == "header" else ""
    footer = mark if place == "footer" else ""
    if place == "first":
        lines = [mark] + lines
    elif place == "last":
        lines = lines + [mark]
    elif place == "middle":
        lines = lines[:8] + [mark] + lines[8:]
    return header, lines, footer


def write_docx(path:str, header:str, lines:list, footer:str):
    word = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    content = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    overrides = f'<Override PartName="/word/document.xml" ContentType="{content}.document.main+xml"/>'
    relations = ""
    section = ""
    parts:dict = {}
    for name, tag, text in (("header", "hdr", header), ("footer", "ftr", footer)):
        if text:
            overrides += f'<Override PartName="/word/{name}1.xml" ContentType="{content}.{name}+xml"/>'
            relations += f'<Relationship Id="{name}1" Type="{office}/{name}" Target="{name}1.xml"/>'
            section += f'<w:{name}Reference w:type="default" r:id="{name}1"/>'
            parts[name] = f'<w:{tag} {word}><w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p></w:{tag}>'
    paragraphs = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>' for line in lines)
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    relation_ns = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>{overrides}</Types>')
        package.writestr("_rels/.rels", f'{head}<Relationships {relation_ns}><Relationship Id="r1" Type="{office}/officeDocument" Target="word/document.xml"/></Relationships>')
        package.writestr("word/_rels/document.xml.rels", f'{head}<Relationships {relation_ns}>{relations}</Relationships>')
        package.writestr("word/document.xml", f'{head}<w:document {word}><w:body>{paragraphs}<w:sectPr>{section}</w:sectPr></w:body></w:document>')
        for name, xml in parts.items():
            package.writestr(f"word/{name}1.xml", head + xml)


def write_hwpx(path:str, header:str, lines:list, footer:str):
    names = 'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
    controls = ""
    for name, text in (("header", header), ("footer", footer)):
        if text:
            controls += (f'<hp:ctrl><hp:{name} id="1" applyPageType="BOTH"><hp:subList><hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">'
                         f'<hp:t>{escape(text)}</hp:t></hp:run></hp:p></hp:subList></hp:{name}></hp:ctrl>')
    paragraphs = ""
    for index, line in enumerate(lines):
        inside = controls if index == 0 else ""
        paragraphs += f'<hp:p paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">{inside}<hp:t>{escape(line)}</hp:t></hp:run></hp:p>'
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("mimetype", "application/hwp+zip")
        package.writestr("META-INF/container.xml", f'{head}<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container"><ocf:rootfiles><ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/></ocf:rootfiles></ocf:container>')
        package.writestr("Contents/content.hpf", f'{head}<opf:package xmlns:opf="http://www.idpf.org/2007/opf/"><opf:manifest><opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/></opf:manifest><opf:spine><opf:itemref idref="section0"/></opf:spine></opf:package>')
        package.writestr("Contents/section0.xml", f'{head}<hs:sec {names}>{paragraphs}</hs:sec>')


# pdf 에는 머리말 칸이 없으므로 종이처럼 맨 위 · 맨 아래 줄에 적는다
def write_pdf(path:str, header:str, lines:list, footer:str):
    text_path = path + ".txt"
    with open(text_path, "w", encoding="utf-8") as text_file:
        text_file.write("\n\n".join([line for line in [header] + lines + [footer] if line]) + "\n")
    with open(path, "wb") as pdf_file:
        subprocess.run(["cupsfilter", "-i", "text/plain", "-m", "application/pdf", text_path],
                       stdout=pdf_file, stderr=subprocess.DEVNULL, check=True)
    os.remove(text_path)


def write_txt(path:str, header:str, lines:list, footer:str):
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write("\n".join([line for line in [header] + lines + [footer] if line]) + "\n")


WRITERS:dict = {"docx": write_docx, "hwpx": write_hwpx, "pdf": write_pdf, "txt": write_txt}


#------------------------------------------------------------------
# 표본 80건을 만든다. 표시마다 형식 두 가지로
# -out: manifest:list = [{'path','kind','marked','place','mark','grade','item_no','body_grade'}]
#------------------------------------------------------------------
def make_all(out_dir:str) -> list:
    os.makedirs(out_dir, exist_ok=True)
    kinds = ["docx", "hwpx", "pdf", "txt"]
    if shutil.which("cupsfilter") is None:
        kinds = ["docx", "hwpx", "docx", "txt"]
    manifest:list = []
    rows = [(True, *mark) for mark in MARKS] + [(False, place, text, None, None) for place, text in DECOYS]
    for index, (is_marked, place, mark, grade, item_no) in enumerate(rows):
        for turn in range(2):
            kind = kinds[(index + turn * 2 + index // 4) % 4]
            body_grade = "OSC"[(index + turn) % 3]
            body = BODIES[body_grade][turn]
            name = f"{'mark' if is_marked else 'none'}_{index + 1:02d}_{turn + 1}.{kind}"
            path = os.path.join(out_dir, name)
            header, lines, footer = _layout(place=place, mark=mark, title=f"업무 보고 {index + 1}", body=body)
            WRITERS[kind](path, header, lines, footer)
            manifest.append({"path": path, "kind": kind, "marked": is_marked, "place": place, "mark": mark,
                             "grade": grade, "item_no": item_no, "body_grade": body_grade})
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as manifest_file:
        json.dump(manifest, manifest_file, ensure_ascii=False, indent=1)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    print(f"*표본 {len(make_all(parser.parse_args().out))}건을 만듦")
