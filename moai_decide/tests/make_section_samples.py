#----------------------------------------------------------------------
# MD-042 구간별 등급 · 가림 사본 시험 표본 — 긴 문서 12건 (txt · docx · hwpx 각 4건, 모두 가짜 정보)
# - 설치 : 없음
# - 실행 : .venv/bin/python tests/make_section_samples.py --out <폴더>
# - 결과 : <폴더>/section_NN.* 와 manifest.json [{path, paragraphs:[{text, code}]}] (code = 문단 정답 등급)
# - 민감한 문단의 글은 tests/make_long_doc_samples.py 의 PLANTS 를 그대로 씀
#----------------------------------------------------------------------

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.make_doc_marking_samples import write_docx, write_hwpx                    # noqa: E402
from tests.make_long_doc_samples import PLANTS, make_public_paragraphs              # noqa: E402

FORMATS = ["txt", "docx", "hwpx"]


#------------------------------------------------------------------
# 문서 하나의 문단들. C · S 글을 두 개씩 앞 · 가운데 · 뒤에 돌려 가며 심는다.
# -in : number:int = 0 , target_chars:int = 4000
# -out: paragraphs:list = [{'text', 'code'}]
#------------------------------------------------------------------
def make_paragraphs(number:int, target_chars:int = 4000) -> list:
    generator = random.Random(42 + number)
    paragraphs = [{"text": text, "code": "O"} for text in make_public_paragraphs(target_chars=target_chars, generator=generator)]
    secrets = [{"text": text, "code": code} for code, text in PLANTS.values()]
    shift = 0 if number < 12 else 2                                              # 12번부터는 S · C 짝을 바꿈 (규칙을 정한 표본과 다른 확인용)
    chosen = [secrets[number % 5], secrets[5 + (number + shift) % 5]]            # S 하나, C 하나
    ratios = [(0.1, 0.5), (0.5, 0.9), (0.9, 0.1), (0.5, 0.52)][number % 4]       # 마지막은 S · C 가 거의 붙은 자리
    placed = sorted(zip(ratios, chosen), key=lambda item: item[0], reverse=True)
    for ratio, paragraph in placed:                                              # 뒤에서부터 넣어 앞자리가 밀리지 않게
        paragraphs.insert(max(int(len(paragraphs) * ratio), 1), paragraph)
    return paragraphs


def write_document(path:str, paragraphs:list):
    lines = "\n".join(paragraph["text"] for paragraph in paragraphs).split("\n")
    if path.endswith("txt"):
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write("\n\n".join(paragraph["text"] for paragraph in paragraphs))
    else:
        {"docx": write_docx, "hwpx": write_hwpx}[path.rsplit(".", 1)[1]](path, "", lines, "")


def make_dataset(out_dir:str, first:int = 0) -> list:
    os.makedirs(out_dir, exist_ok=True)
    rows:list = []
    for number in range(first, first + 12):
        path = os.path.join(out_dir, f"section_{number:02d}.{FORMATS[number % 3]}")
        paragraphs = make_paragraphs(number)
        write_document(path, paragraphs)
        rows.append({"path": path, "paragraphs": paragraphs})
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as json_file:
        json.dump(rows, json_file, ensure_ascii=False, indent=1)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--first", type=int, default=0, help="첫 문서 번호 (12 면 확인용 12건)")
    arguments = parser.parse_args()
    print(f"*표본 {len(make_dataset(arguments.out, first=arguments.first))}건")
