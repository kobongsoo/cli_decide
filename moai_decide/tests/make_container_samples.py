#----------------------------------------------------------------------
# MD-011 실서버 검증용 컨테이너 시험 파일 만들기 (zip · 7z · eml · 악성 압축 · zip 형식 문서)
# - 설치 : pip install py7zr pillow   (7z · 작은 PNG 로고), 암호 zip 은 macOS 기본 zip 명령(-P)
# - 실행 : cd moai_decide && /usr/bin/python3 tests/make_container_samples.py [/Volumes/데이터/dataset/컨테이너]
# - 출처 : specs/MD-011-container-recursive/tasks.md T003 (시험 파일은 저장소 밖 /Volumes/데이터/dataset 에 둠)
# - 주의 : 1) 재료는 저장소 시험 표본(tests/samples)과 /Volumes/데이터/dataset 의 공개 · 시험 자료만 쓴다.
#          2) 압축 폭탄은 '축소판' 이다 (디스크에는 수십 MB, 선언 크기 합은 약 25GB) — 서버 상한 시험용.
#          3) 같은 이름 출력 폴더가 있으면 지우고 다시 만든다. ([bong][2026-12-16] 단 '평가_' 로 시작하는 폴더는 남김)
#          4) [bong][2026-12-16] .msg 표본만 다시 만들기 : … make_container_samples.py <폴더> --msg-only (다른 파일은 안 건드림)
#             => .msg 는 tests/msg_builder.py 로 직접 쓴다 (extract-msg 등 GPL 도구 안 씀).
#----------------------------------------------------------------------

import email.message
import io
import os
import shutil
import struct
import subprocess
import sys
import zipfile

from PIL import Image   # pip install pillow

try:
    import py7zr   # pip install py7zr
except Exception:
    py7zr = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from msg_builder import build_msg_bytes, write_msg   # [bong][2026-12-16] 시험용 .msg 쓰기 (표준 라이브러리만)

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.path.join(PROJECT_ROOT, "tests", "samples")
DATASET = "/Volumes/데이터/dataset"
DEFAULT_OUTPUT_DIR = os.path.join(DATASET, "컨테이너")

OPEN_TXT = os.path.join(SAMPLES, "docs", "doc_o_notice.txt")         # O 문서
SECURE_TXT = os.path.join(SAMPLES, "docs", "doc_s_personal.txt")     # S 문서
SECRET_TXT = os.path.join(SAMPLES, "docs", "doc_c_diplomacy.txt")    # C 문서
PHOTO_C = os.path.join(SAMPLES, "test_photo_c_tank.bmp")             # C 사진
PHOTO_O = os.path.join(SAMPLES, "test_pic_o_flowers.bmp")            # O 사진
CAD_C = os.path.join(DATASET, "캐드", "c_군사", "C01_유도탄발사포대_배치도.dxf")   # C 도면
GOV_HWPX = os.path.join(DATASET, "정부문서", "1. 제안요청서(차세대 국방시설통합정보체계 구축사업, 250905).hwpx")
COMPANY_DIR = os.path.join(DATASET, "회사문서")

BOMB_MEMBER_MB = 100   # 폭탄 안쪽 항목 하나의 풀린 크기 (0 바이트로 채움)
BOMB_FANOUT = 16       # 각 단계 항목 수


#------------------------------------------------------------------
# 파일 바이트 읽기
#------------------------------------------------------------------
def read_bytes(path:str) -> bytes:
    with open(path, "rb") as source_file:
        return source_file.read()


#------------------------------------------------------------------
# zip 만들기 (members = [(이름, 바이트)])
#------------------------------------------------------------------
def write_zip(path:str, members:list):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for name, data in members:
            zip_file.writestr(name, data)
    print(f"*만듦: {os.path.basename(path)} ({os.path.getsize(path)} 바이트)")


def zip_to_bytes(members:list) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for name, data in members:
            zip_file.writestr(name, data)
    return buffer.getvalue()


#------------------------------------------------------------------
# 암호 zip (macOS zip -P). encrypted 는 암호, plain 은 평문으로 덧붙임
#------------------------------------------------------------------
def write_encrypted_zip(path:str, encrypted:list, plain:list, work_dir:str):
    source_dir = os.path.join(work_dir, "_enc_src")
    shutil.rmtree(source_dir, ignore_errors=True)
    os.makedirs(source_dir)
    for name, data in encrypted + plain:
        with open(os.path.join(source_dir, name), "wb") as member_file:
            member_file.write(data)
    if encrypted:
        names = [name for name, _ in encrypted]   # 암호 항목 이름들
        subprocess.run(["zip", "-q", "-P", "md011-test", path] + names, cwd=source_dir, check=True)
    if plain:
        names = [name for name, _ in plain]       # 평문 항목 이름들
        subprocess.run(["zip", "-q", path] + names, cwd=source_dir, check=True)
    shutil.rmtree(source_dir, ignore_errors=True)
    print(f"*만듦: {os.path.basename(path)} ({os.path.getsize(path)} 바이트)")


#------------------------------------------------------------------
# 최소 TNEF(winmail.dat) — 첨부 (이름, 바이트) 목록
#------------------------------------------------------------------
def make_tnef(attachments:list) -> bytes:
    def attribute(level:int, attribute_id:int, data:bytes) -> bytes:
        checksum = sum(data) & 0xFFFF
        return bytes([level]) + struct.pack("<II", attribute_id, len(data)) + data + struct.pack("<H", checksum)

    stream = struct.pack("<IH", 0x223E9F78, 1)
    stream += attribute(1, 0x00089006, struct.pack("<I", 0x00010000))
    for name, data in attachments:
        stream += attribute(2, 0x00069002, b"\x01\x00" + b"\xff" * 4 + b"\x00" * 8)
        stream += attribute(2, 0x00018010, name.encode("ascii") + b"\x00")
        stream += attribute(2, 0x0006800F, data)
    return stream


#------------------------------------------------------------------
# 작은 PNG (서명 로고 흉내) · 큰 PNG (본문에 붙인 캡처 흉내 — 사진을 PNG 로)
#------------------------------------------------------------------
def small_logo_png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (48, 16), (20, 60, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


def photo_png(path:str) -> bytes:
    buffer = io.BytesIO()
    Image.open(path).convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


#------------------------------------------------------------------
# 메일 만들기
#   attachments : [(이름, 바이트, 'maintype/subtype', 'attachment'|'inline', cid|None)]
#------------------------------------------------------------------
def build_mail(subject:str, body:str, attachments:list, html:str="", attached_messages:list=()) -> email.message.EmailMessage:
    message = email.message.EmailMessage()
    message["Subject"] = subject
    message["From"] = "홍길동 <hong@example.com>"
    message["To"] = "김철수 <kim@example.com>"
    message["Date"] = "Wed, 16 Dec 2026 10:00:00 +0900"
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")
    for name, data, content_type, disposition, content_id in attachments:
        main_type, sub_type = content_type.split("/")
        message.add_attachment(data, maintype=main_type, subtype=sub_type, filename=name,
                               disposition=disposition, cid=content_id)
    for attached in attached_messages:
        message.add_attachment(attached)
    return message


def write_mail(path:str, message:email.message.EmailMessage):
    with open(path, "wb") as mail_file:
        mail_file.write(message.as_bytes())
    print(f"*만듦: {os.path.basename(path)} ({os.path.getsize(path)} 바이트)")


#------------------------------------------------------------------
# 시험 파일 모두 만들기
# -in : output_dir:str = '/Volumes/데이터/dataset/컨테이너'
#------------------------------------------------------------------
def make_all(output_dir:str):
    assert output_dir, f'output_dir is empty'

    # [bong][2026-12-16] 평가 원자료 폴더(평가_YYYYMMDD)는 남기고 나머지만 지움
    os.makedirs(output_dir, exist_ok=True)
    for name in os.listdir(output_dir):
        if name.startswith("평가_"):
            continue
        target = os.path.join(output_dir, name)
        if os.path.isdir(target):
            shutil.rmtree(target, ignore_errors=True)
        else:
            os.remove(target)
    work_dir = os.path.join(output_dir, "_work")
    os.makedirs(work_dir)

    open_text = read_bytes(OPEN_TXT)
    secure_text = read_bytes(SECURE_TXT)
    secret_text = read_bytes(SECRET_TXT)

    # 01) US1 수용 1 : 문서 O · 문서 S · 이미지 C
    write_zip(os.path.join(output_dir, "01_mix.zip"),
              [("공지.txt", open_text), ("개인정보.txt", secure_text), ("photo.bmp", read_bytes(PHOTO_C))])

    # 02) US1 수용 2 : 중첩 깊이 3 (가장 안쪽에 C 문서) — MAX_DEPTH 2 면 partial
    level3 = zip_to_bytes([("외교문서.txt", secret_text)])
    level2 = zip_to_bytes([("l3.zip", level3), ("공지2.txt", open_text + b"\n(2)")])
    write_zip(os.path.join(output_dir, "02_nested_depth3.zip"), [("l2.zip", level2), ("공지1.txt", open_text)])

    # 03) CAD 도면이 든 zip (하위 항목이 CAD 블록으로 가는지)
    if os.path.exists(CAD_C):
        write_zip(os.path.join(output_dir, "03_cad_in_zip.zip"),
                  [("C01_배치도.dxf", read_bytes(CAD_C)), ("공지.txt", open_text)])

    # 04) 압축 폭탄 축소판 (42.zip 유형) : 바깥 16 × 안 16 × 100MB 0 바이트 = 선언 약 25GB
    zero_member = b"\x00" * (BOMB_MEMBER_MB * 1024 * 1024)
    inner = zip_to_bytes([(f"z{index:02d}.bin", zero_member) for index in range(BOMB_FANOUT)])
    write_zip(os.path.join(output_dir, "04_bomb_42like.zip"), [(f"i{index:02d}.zip", inner) for index in range(BOMB_FANOUT)])

    # 05) zip slip : 작업 폴더 밖을 가리키는 이름
    write_zip(os.path.join(output_dir, "05_zipslip.zip"),
              [("../../evil.txt", b"evil"), ("/tmp/md011_abs.txt", b"abs"), ("공지.txt", open_text)])

    # 06) 암호 zip (전부) · 07) 일부 암호
    write_encrypted_zip(os.path.join(output_dir, "06_encrypted_all.zip"),
                        [("기밀.txt", secret_text), ("개인정보.txt", secure_text)], [], work_dir)
    write_encrypted_zip(os.path.join(output_dir, "07_encrypted_partial.zip"),
                        [("기밀.txt", secret_text)], [("공지.txt", open_text)], work_dir)

    # 08) 같은 내용 3개 (이름만 다름) — 분류 1번
    write_zip(os.path.join(output_dir, "08_dup3.zip"),
              [("개인정보.txt", secure_text), ("개인정보_사본.txt", secure_text), ("백업/개인정보.txt", secure_text)])

    # 09) 확장자만 .zip 으로 바꾼 docx
    company_docx:list = []
    for name in sorted(os.listdir(COMPANY_DIR)):
        if name.lower().endswith(".docx"):
            company_docx.append(os.path.join(COMPANY_DIR, name))
    shutil.copyfile(company_docx[0], os.path.join(output_dir, "09_renamed_docx.zip"))
    print("*만듦: 09_renamed_docx.zip (docx 복사)")

    # 10) 항목 10개 zip (SC-002 처리 시간) — 회사 규정 docx 6 + 시험 글 4, 개별 비교용으로 _ten_items/ 에도 풀어 둠
    ten_members:list = []
    for path in company_docx[:6]:
        ten_members.append((os.path.basename(path), read_bytes(path)))
    for path in sorted(os.listdir(os.path.join(SAMPLES, "docs")))[:4]:
        ten_members.append((path, read_bytes(os.path.join(SAMPLES, "docs", path))))
    write_zip(os.path.join(output_dir, "10_ten_items.zip"), ten_members)
    ten_dir = os.path.join(output_dir, "_ten_items")
    os.makedirs(ten_dir)
    for name, data in ten_members:
        with open(os.path.join(ten_dir, name), "wb") as member_file:
            member_file.write(data)

    # 11) 메일 : 본문 O + hwpx 첨부 + 서명 로고(작은 인라인) + 캡처(큰 인라인) + winmail.dat + 첨부 메일
    attached_mail = build_mail("FW: 공지 전달", "전달합니다.", [("공지.txt", open_text, "text/plain", "attachment", None)])
    html = '<p>안녕하세요. 회의 자료 보내 드립니다.</p><p><img src="cid:capture1"></p><p>-- <img src="cid:logo1"></p>'
    mail_attachments = [
        ("logo.png", small_logo_png(), "image/png", "inline", "<logo1>"),
        ("capture.png", photo_png(PHOTO_O), "image/png", "inline", "<capture1>"),
        ("winmail.dat", make_tnef([("tnef_secure.txt", secure_text)]), "application/ms-tnef", "attachment", None),
    ]
    if os.path.exists(GOV_HWPX):
        mail_attachments.insert(0, ("제안요청서.hwpx", read_bytes(GOV_HWPX), "application/octet-stream", "attachment", None))
    write_mail(os.path.join(output_dir, "11_mail_full.eml"),
               build_mail("회의 자료 송부", "안녕하세요. 다음 주 정기 회의 일정 안내와 자료를 보내 드립니다. 회의실은 3층입니다.",
                          mail_attachments, html=html, attached_messages=[attached_mail]))

    # 12) 메일 : 같은 첨부 3번 (회신 체인) — SC-005 분류 1번
    write_mail(os.path.join(output_dir, "12_mail_repeat3.eml"),
               build_mail("RE: RE: 개인정보 처리 건", "첨부 확인 부탁드립니다. 지난 메일 첨부도 함께 있습니다.",
                          [("개인정보.txt", secure_text, "text/plain", "attachment", None),
                           ("개인정보(1).txt", secure_text, "text/plain", "attachment", None),
                           ("개인정보(2).txt", secure_text, "text/plain", "attachment", None)]))

    # 13) 7z 일반 · 14) 7z 암호
    if py7zr is not None:
        with py7zr.SevenZipFile(os.path.join(output_dir, "13_sample.7z"), "w") as archive:
            archive.writestr(open_text, "공지.txt")
            archive.writestr(secure_text, "개인정보.txt")
        with py7zr.SevenZipFile(os.path.join(output_dir, "14_encrypted.7z"), "w", password="md011-test") as archive:
            archive.writestr(secret_text, "기밀.txt")
        print("*만듦: 13_sample.7z · 14_encrypted.7z")

    # 15) 항목 15개 (동기 상한 10 초과 → 202 안내 · 비동기 처리)
    many_members = [(f"공지_{index:02d}.txt", open_text + f"\n#{index}".encode("utf-8")) for index in range(15)]
    write_zip(os.path.join(output_dir, "15_many15.zip"), many_members)

    # 16) zip 형식 문서 18건 이상 (SC-003) — 실제 docx · pptx · hwpx · FCStd 는 dataset 원본을 그대로 감지 시험, xlsx · odt 는 합성
    docs_dir = os.path.join(output_dir, "zip형식문서")
    os.makedirs(docs_dir)
    for index in range(3):
        write_zip(os.path.join(docs_dir, f"합성_{index}.xlsx"),
                  [("[Content_Types].xml", b"<Types/>"), ("xl/workbook.xml", b"<workbook/>")])
        with zipfile.ZipFile(os.path.join(docs_dir, f"합성_{index}.odt"), "w") as zip_file:
            zip_file.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text")
            zip_file.writestr("content.xml", "<office:document-content/>")

    make_msg_samples(output_dir=output_dir)
    shutil.rmtree(work_dir, ignore_errors=True)
    print(f"*완료: {output_dir}")


#------------------------------------------------------------------
# [bong][2026-12-16] Outlook .msg 표본 (16~21) — 자체 msg 읽기 모듈 실서버 검증용
# -in : output_dir:str
#------------------------------------------------------------------
def make_msg_samples(output_dir:str):
    assert output_dir, f'output_dir is empty'
    os.makedirs(output_dir, exist_ok=True)
    open_text = read_bytes(OPEN_TXT).decode("utf-8")
    secure_bytes = read_bytes(SECURE_TXT)
    secret_bytes = read_bytes(SECRET_TXT)
    filetime = 134100000000000000   # 2025-12-12 08:00 UTC

    # 16) 본문만 (한글 제목 · 한글 본문) → O 기대
    write_msg(os.path.join(output_dir, "16_msg_body_only.msg"),
              {"subject": "[공지] 정기 회의 안내", "sender_name": "총무팀", "sender_email": "admin@example.com",
               "to": "전 직원", "body": open_text, "filetime": filetime})

    # 17) 첨부 : S 문서 · C 사진 · 작은 인라인 로고(cid) → C 승계 · 로고 건너뜀 기대
    write_msg(os.path.join(output_dir, "17_msg_attachments.msg"),
              {"subject": "자료 송부", "sender_name": "김철수", "sender_email": "kim@example.com", "to": "이영희",
               "html": '<p>자료 보내 드립니다.</p><p>-- <img src="cid:logo1"></p>'.encode("utf-8"), "filetime": filetime,
               "attachments": [{"name": "개인정보.txt", "data": secure_bytes},
                               {"name": "현장사진.png", "data": photo_png(PHOTO_C)},
                               {"name": "logo.png", "data": small_logo_png(), "content_id": "logo1"}]})

    # 18) 첨부 메일 (msg 안 msg, 깊이 2) 안에 C 문서 → C 승계 기대
    inner = {"subject": "FW: 검토 요청", "sender_name": "박", "body": "아래 문서 검토 부탁드립니다.",
             "attachments": [{"name": "기밀.txt", "data": secret_bytes}]}
    write_msg(os.path.join(output_dir, "18_msg_embedded.msg"),
              {"subject": "전달합니다", "body": "전달 메일 확인 바랍니다.", "filetime": filetime,
               "attachments": [{"name": "검토요청.msg", "message": inner}]})

    # 19) 첨부 메일 3단 (깊이 상한 2 초과) → container_partial 기대
    level3 = {"subject": "셋째", "body": "셋째 메일", "attachments": [{"name": "deep.txt", "data": secret_bytes}]}
    level2 = {"subject": "둘째", "body": "둘째 메일", "attachments": [{"name": "셋째.msg", "message": level3}]}
    write_msg(os.path.join(output_dir, "19_msg_depth3.msg"),
              {"subject": "첫째", "body": "첫째 메일", "attachments": [{"name": "둘째.msg", "message": level2}]})

    # 20) 잘린 파일 → 오류 응답 기대 (서버 예외 아님)
    whole = build_msg_bytes({"subject": "잘림", "body": "본문", "attachments": [{"name": "a.txt", "data": secure_bytes}]})
    with open(os.path.join(output_dir, "20_msg_truncated.msg"), "wb") as msg_file:
        msg_file.write(whole[:1500])

    # 21) 압축 RTF 본문만 (글 · HTML 본문 없음, 한글은 \'hh 로) → 본문 글 추출 기대
    rtf_body = "\\par ".join(open_text.splitlines()[:6])
    rtf = ("{\\rtf1\\ansi\\ansicpg949{\\fonttbl{\\f0 Gulim;}}\\f0 " + "".join(
        ch if ord(ch) < 128 else "".join(f"\\'{b:02x}" for b in ch.encode("cp949")) for ch in rtf_body) + "}").encode("latin-1")
    write_msg(os.path.join(output_dir, "21_msg_rtf_only.msg"), {"subject": "RTF 본문 공지", "rtf": rtf, "codepage": 949})
    print("*만듦: 16~21 .msg")


if __name__ == "__main__":
    target_dir = DEFAULT_OUTPUT_DIR
    if len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
        target_dir = sys.argv[1]
    if "--msg-only" in sys.argv:
        make_msg_samples(output_dir=target_dir)
    else:
        make_all(output_dir=target_dir)
