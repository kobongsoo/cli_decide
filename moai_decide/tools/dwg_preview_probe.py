#----------------------------------------------------------------------
# DWG 내장 미리보기 사전 확인 도구 (MD-008 T016)
# - 설치 : pip install Pillow (서버 파이썬에 이미 있음)
# - 실행 : cd moai_decide && python3 tools/dwg_preview_probe.py <DWG 파일 또는 폴더> [--out-dir 폴더] [--min-px 300] [--json]
# - 출처 : ODA Open Design Specification for .dwg files (Image data 절)
#----------------------------------------------------------------------
# 고객 DWG 묶음에서 미리보기가 몇 % 들어 있는지 · 얼마나 큰지 미리 본다. (preview 백엔드를 쓸 만한지 판단)
#   - 폴더면 아래 .dwg 를 모두 (하위 폴더 포함)
#   - --out-dir 을 주면 꺼낸 그림을 PNG 로 저장 (눈으로 확인용)
#   - --min-px : 짧은 변이 이보다 작으면 '저해상도'로 셈 (settings CAD.PREVIEW_MIN_PX 와 같은 뜻)
#----------------------------------------------------------------------
# 호출 예시
# python3 tools/dwg_preview_probe.py /Volumes/데이터/dataset/캐드/2d_dwg --out-dir /tmp/prev
# => 파일마다 '판 · 형식 · 크기 · 후보 수' 한 줄, 마지막에 요약 (있음 n/N, 저해상도 n)
#----------------------------------------------------------------------

import argparse
import json
import os
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.cad.dwg_preview import extract_best_preview, dwg_version   # noqa: E402


#------------------------------------------------------------------
# 입력 경로에서 DWG 파일 목록을 만든다.
# -in : target_path:str = 파일 또는 폴더
# -out: dwg_paths:list = 이름순 경로 목록
#------------------------------------------------------------------
def collect_dwg_paths(target_path:str) -> list:
    assert target_path, f'target_path is empty'
    if os.path.isfile(target_path):
        return [target_path]

    dwg_paths:list = []
    for folder, _sub_folders, file_names in os.walk(target_path):
        for file_name in file_names:
            if file_name.lower().endswith(".dwg"):
                dwg_paths.append(os.path.join(folder, file_name))
    dwg_paths.sort()
    return dwg_paths


#------------------------------------------------------------------
# DWG 하나를 확인한다.
# -in : dwg_path:str, out_dir:str = PNG 저장 폴더 ('' 면 임시 폴더에 쓰고 지움)
# -in : min_px:int = 저해상도 기준
# -out: row:dict = {'file', 'version', 'has_preview', 'format', 'width', 'height', 'candidates', 'low_res', 'message'}
#------------------------------------------------------------------
def probe_one(dwg_path:str, out_dir:str, min_px:int) -> dict:
    # 1) 판 문자열 (앞 6바이트)
    with open(dwg_path, "rb") as dwg_file:
        head_bytes = dwg_file.read(6)
    version_text, _version_number = dwg_version(head_bytes)   # ('AC1032', 1032), 아니면 ('', 0)
    version = version_text or "?"

    # 2) PNG 저장 위치
    if out_dir:
        png_path = os.path.join(out_dir, os.path.basename(dwg_path) + ".png")
    else:
        png_path = os.path.join(tempfile.gettempdir(), "dwg_preview_probe.png")

    # 3) 꺼내기
    best, message = extract_best_preview(dwg_path=dwg_path, png_path=png_path)
    row = {"file": dwg_path, "version": version, "has_preview": best is not None, "format": "", "width": 0, "height": 0,
           "candidates": 0, "low_res": False, "message": message}
    if best is not None:
        row.update({"format": best["format"], "width": best["width"], "height": best["height"],
                    "candidates": best["candidates"]})
        row["low_res"] = min(best["width"], best["height"]) < min_px
    if not out_dir and os.path.exists(png_path):
        os.remove(png_path)   # 눈으로 볼 폴더를 안 줬으면 남기지 않음
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description="DWG 내장 미리보기 사전 확인")
    parser.add_argument("target", help="DWG 파일 또는 폴더")
    parser.add_argument("--out-dir", default="", help="꺼낸 그림 PNG 저장 폴더 (없으면 저장 안 함)")
    parser.add_argument("--min-px", type=int, default=300, help="저해상도 기준 짧은 변 px (default=300)")
    parser.add_argument("--json", action="store_true", help="줄마다 JSON 으로 출력")
    args = parser.parse_args()

    dwg_paths = collect_dwg_paths(args.target)
    if not dwg_paths:
        print(f"[error]DWG 파일이 없습니다: {args.target}")
        return 1
    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)

    # 1) 파일마다 확인
    rows:list = []
    for dwg_path in dwg_paths:
        row = probe_one(dwg_path=dwg_path, out_dir=args.out_dir, min_px=args.min_px)
        rows.append(row)
        if args.json:
            print(json.dumps(row, ensure_ascii=False))
        elif row["has_preview"]:
            low_mark = " (저해상도)" if row["low_res"] else ""
            print(f"*{os.path.basename(dwg_path)} {row['version']} {row['format']} {row['width']}x{row['height']}"
                  f" 후보 {row['candidates']}{low_mark}")
        else:
            print(f"*{os.path.basename(dwg_path)} {row['version']} 없음 — {row['message']}")

    # 2) 요약
    with_preview = 0
    low_res_count = 0
    for row in rows:
        if row["has_preview"]:
            with_preview += 1
        if row["low_res"]:
            low_res_count += 1
    print("=" * 60)
    print(f"*미리보기 있음 {with_preview}/{len(rows)} · 저해상도(짧은 변 < {args.min_px}px) {low_res_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
