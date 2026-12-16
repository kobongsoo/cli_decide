#----------------------------------------------------------------------
# MD-011 압축파일 · 이메일 재귀 분류 시험 — 감지(zip 형식 문서 표지) · 안전 해제 · 승계 · noisy-OR · 중복 · 검토 · 메일
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_container -v
# - 출처 : specs/MD-011-container-recursive/spec.md (수용 시나리오 · SC-001 · SC-003 · SC-004 · SC-005) · tasks.md T004 · T007 · T011
# - 주의 : 1) 모델 서버를 부르지 않는다. 문서는 가짜 LLM 분류기(글 속 'PROBS c s o' 줄을 확률로 씀),
#             이미지는 가짜 _classify_image(파일 속 'PROBS …' 를 씀)로 바꿔 끼운다.
#          2) 시험 파일(zip · eml · 7z · 악성 압축)은 모두 시험 안에서 임시 폴더에 만든다 (저장소에 시험 파일 없음).
#          3) [bong][2026-12-16] msg 는 tests/msg_builder.py 로 실제 .msg(OLE) 파일을 만들어 시험한다 (extract-msg 안 씀).
#          4) 결과 저장소는 임시 DB (운영 DB 를 열지 않음).
#----------------------------------------------------------------------

import copy
import email.message
import io
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module                          # noqa: E402
import src.server.result_store as result_store_module        # noqa: E402
import src.loader.container_loader as loader_module          # noqa: E402
from src.loader.container_loader import (                    # noqa: E402
    ContainerExpander, detect_container, merge_container_settings, count_top_level_items, html_to_text,
    SKIP_DEPTH, SKIP_ENCRYPTED, SKIP_INLINE_SMALL, SKIP_MAX_ITEMS, SKIP_RATIO, SKIP_SYMLINK, SKIP_TOTAL_SIZE,
    SKIP_UNSAFE_PATH,
)
from src.server.container_merge import combine_noisy_or, combined_to_probs, pick_deciding_child   # noqa: E402
from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status   # noqa: E402
from src.server.security import is_safe_archive_member, is_path_inside_dir   # noqa: E402
from src.server.triage import (                              # noqa: E402
    DEFAULT_TRIAGE_SETTINGS, REASON_CONTAINER_ENCRYPTED, REASON_CONTAINER_PARTIAL, REVIEW_REASONS_BY_RISK,
    merge_container_review,
)
from src.label.writer import write_copy                      # noqa: E402
sys.path.insert(0, os.path.join(PROJECT_ROOT, "tests"))
import msg_builder                                           # noqa: E402  [bong][2026-12-16] 시험용 .msg 만들기
from msg_builder import build_msg_bytes, write_msg           # noqa: E402

try:
    import py7zr   # pip install py7zr
except Exception:
    py7zr = None

# 확신 높은 확률 (트리아지 다른 규칙에 걸리지 않게)
SURE_O = (0.01, 0.02, 0.97)
SURE_S = (0.01, 0.97, 0.02)
SURE_C = (0.97, 0.02, 0.01)
NO_SAMPLE_TRIAGE = dict(DEFAULT_TRIAGE_SETTINGS)
NO_SAMPLE_TRIAGE["SAMPLE_RATE"] = 0.0

# 실제 zip 형식 문서 표본 (있으면 SC-003 에 함께 씀 — 공개 · 시험 자료만)
REAL_DOCUMENT_GLOBS = [
    os.path.join(PROJECT_ROOT, "tests", "samples", "label"),
    "/Volumes/데이터/dataset/회사문서_방해문서",
    "/Volumes/데이터/dataset/정부문서",
    "/Volumes/데이터/dataset/캐드/freecad_예제/원본_FCStd",
]


#######################################################################################################
# 시험 파일 만들기 도우미
#######################################################################################################

#------------------------------------------------------------------
# 'PROBS c s o' 줄이 들어간 글 (가짜 분류기가 이 확률을 씀)
#------------------------------------------------------------------
def probs_text(probs:tuple, tag:str="") -> str:
    return f"시험 문서 본문입니다. 분류기가 읽을 만큼 충분히 긴 글을 넣습니다 {tag}\nPROBS {probs[0]} {probs[1]} {probs[2]}\n"


def read_text(path:str) -> str:
    with open(path, encoding="utf-8") as text_file:
        return text_file.read()


def make_zip(path:str, members:list, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression) as zip_file:
        for name, data in members:
            if isinstance(data, str):
                data = data.encode("utf-8")
            zip_file.writestr(name, data)
    return path


def zip_bytes(members:list) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for name, data in members:
            if isinstance(data, str):
                data = data.encode("utf-8")
            zip_file.writestr(name, data)
    return buffer.getvalue()


#------------------------------------------------------------------
# zip 형식 문서 (내용은 최소한 — 표지 판별 시험용)
#------------------------------------------------------------------
def make_ooxml(path:str, kind:str):
    folder = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}[kind]
    return make_zip(path, [("[Content_Types].xml", "<Types/>"), ("_rels/.rels", "<Relationships/>"), (folder, "<x/>")])


def make_mimetype_doc(path:str, mimetype:str):
    with zipfile.ZipFile(path, "w") as zip_file:
        zip_file.writestr(zipfile.ZipInfo("mimetype"), mimetype)   # ODF 규칙 : 맨 앞, 압축 안 함
        zip_file.writestr("content.xml", "<office:document-content/>")
    return path


def make_fcstd(path:str):
    return make_zip(path, [("Document.xml", "<Document/>"), ("GuiDocument.xml", "<GuiDocument/>")])


#------------------------------------------------------------------
# 일부 항목만 암호가 걸린 zip (표준 zipfile 은 암호 zip 을 쓰지 못해 macOS 기본 zip 명령의 -P 를 씀)
#   => 암호 항목을 먼저 -P 로 넣고, 평문 항목은 -P 없이 덧붙임 (항목마다 암호 여부가 다름)
#------------------------------------------------------------------
ZIP_COMMAND = shutil.which("zip")


def make_encrypted_zip(path:str, encrypted_members:list, plain_members:list):
    source_dir = tempfile.mkdtemp(prefix="md011_zipsrc_")
    try:
        for name, data in encrypted_members + plain_members:
            with open(os.path.join(source_dir, name), "wb") as member_file:
                member_file.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        if encrypted_members:
            names = [name for name, _ in encrypted_members]   # 암호 항목 이름 목록
            subprocess.run([ZIP_COMMAND, "-q", "-P", "test-password", path] + names, cwd=source_dir, check=True)
        if plain_members:
            names = [name for name, _ in plain_members]       # 평문 항목 이름 목록
            subprocess.run([ZIP_COMMAND, "-q", path] + names, cwd=source_dir, check=True)
    finally:
        shutil.rmtree(source_dir, ignore_errors=True)
    return path


#------------------------------------------------------------------
# 최소 TNEF(winmail.dat) 바이트 — 첨부 (이름, 내용) 목록
#------------------------------------------------------------------
def make_tnef(attachments:list) -> bytes:
    def attribute(level:int, attribute_id:int, data:bytes) -> bytes:
        checksum = sum(data) & 0xFFFF
        return bytes([level]) + struct.pack("<II", attribute_id, len(data)) + data + struct.pack("<H", checksum)

    stream = struct.pack("<IH", 0x223E9F78, 1)
    stream += attribute(1, 0x00089006, struct.pack("<I", 0x00010000))          # attTnefVersion
    for name, data in attachments:
        stream += attribute(2, 0x00069002, b"\x01\x00" + b"\xff" * 4 + b"\x00" * 8)   # attAttachRendData (첨부 시작)
        stream += attribute(2, 0x00018010, name.encode("ascii") + b"\x00")        # attAttachTitle
        stream += attribute(2, 0x0006800F, data)                                  # attAttachData
    return stream


#------------------------------------------------------------------
# 메일 만들기 (본문 글 + 선택 HTML + 첨부들)
#   attachments : [(이름, 바이트, 내용형식, 'attachment'|'inline', content_id|None)]
#------------------------------------------------------------------
def make_email(subject:str, body:str, attachments:list=(), html:str="", attached_messages:list=()) -> email.message.EmailMessage:
    message = email.message.EmailMessage()
    message["Subject"] = subject
    message["From"] = "kim@example.com"
    message["To"] = "lee@example.com"
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")
    for name, data, content_type, disposition, content_id in attachments:
        main_type, sub_type = content_type.split("/")
        message.add_attachment(data, maintype=main_type, subtype=sub_type, filename=name, disposition=disposition,
                               cid=content_id)
    for attached in attached_messages:
        message.add_attachment(attached)   # message/rfc822
    return message


def write_eml(path:str, message:email.message.EmailMessage) -> str:
    with open(path, "wb") as mail_file:
        mail_file.write(message.as_bytes())
    return path


#######################################################################################################
# 가짜 분류기 (모델 서버 대신)
#######################################################################################################
class CountingFakeClassifier:
    model = "fake-model"

    def __init__(self):
        self.calls = 0

    def classify_with_rationale(self, text:str):
        self.calls += 1
        c_prob, s_prob, o_prob = SURE_O
        for line in text.splitlines():
            if line.startswith("PROBS "):
                parts = line.split()
                c_prob, s_prob, o_prob = float(parts[1]), float(parts[2]), float(parts[3])
        return fake_result(c_prob, s_prob, o_prob), 0


def fake_result(c_prob:float, s_prob:float, o_prob:float) -> dict:
    probs = {"critical": c_prob, "secure": s_prob, "open": o_prob}
    label = max(probs, key=lambda key: probs[key])
    code = {"critical": "C", "secure": "S", "open": "O"}[label]
    policy_item = {"C": "1~4", "S": "5~8", "O": "O"}[code]
    return {"grade": label, "code": code, "confidence": probs[label], "probs": probs,
            "rationale": {"primary_reason": f"가짜 판정 {code}", "detail": "d", "policy_item": policy_item, "keywords": []}}


#------------------------------------------------------------------
# 가짜 이미지 분류 : 파일 바이트 속 'PROBS c s o' 를 씀 (없으면 확신 O)
#------------------------------------------------------------------
def make_fake_image_handler(counter:dict):
    def fake_classify_image(request, request_id, start_time):
        counter["image_calls"] = counter.get("image_calls", 0) + 1
        with open(request.path, "rb") as image_file:
            content = image_file.read().decode("latin-1")
        c_prob, s_prob, o_prob = SURE_O
        for line in content.splitlines():
            if line.startswith("PROBS "):
                parts = line.split()
                c_prob, s_prob, o_prob = float(parts[1]), float(parts[2]), float(parts[3])
        result = fake_result(c_prob, s_prob, o_prob)
        return ClassifyResponse(
            request_id=request_id, source_type=request.source_type, input_path=request.path, status=Status.SUCCESS,
            result=ClassifyResult(label=result["grade"], code=result["code"], confidence=result["confidence"],
                                  probs=result["probs"],
                                  rationale=Rationale(primary_reason="가짜 그림 판정", detail="",
                                                      policy_item=result["rationale"]["policy_item"],
                                                      estimated_item="2" if result["code"] == "C" else "")),
        )
    return fake_classify_image


def image_bytes(probs:tuple, size:int=0) -> bytes:
    data = b"\x89PNG\r\n\x1a\n" + f"\nPROBS {probs[0]} {probs[1]} {probs[2]}\n".encode("ascii")
    if size > len(data):
        data += b"\x00" * (size - len(data))
    return data


#######################################################################################################
# 1) 감지 — zip 형식 문서 표지 (SC-003, 수용 시나리오 5 · 6)
#######################################################################################################
class DetectTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="md011_detect_")
        self.settings = merge_container_settings(None)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _path(self, name:str) -> str:
        return os.path.join(self.work_dir, name)

    def test_zip_format_documents_are_not_containers_18(self):   # SC-003 : 6종 × 3건 = 18건
        made_paths:list = []
        for index in range(3):
            made_paths.append(make_ooxml(self._path(f"d{index}.docx"), "docx"))
            made_paths.append(make_ooxml(self._path(f"x{index}.xlsx"), "xlsx"))
            made_paths.append(make_ooxml(self._path(f"p{index}.pptx"), "pptx"))
            made_paths.append(make_mimetype_doc(self._path(f"h{index}.hwpx"), "application/hwp+zip"))
            made_paths.append(make_mimetype_doc(self._path(f"o{index}.odt"), "application/vnd.oasis.opendocument.text"))
            made_paths.append(make_fcstd(self._path(f"f{index}.FCStd")))
        self.assertEqual(len(made_paths), 18)
        misdetected:list = []
        for path in made_paths:
            detection = detect_container(path=path, container_settings=self.settings)
            if detection["container_type"] or detection["mismatch"]:
                misdetected.append(path)
        self.assertEqual(misdetected, [])

    def test_real_zip_format_documents_are_not_containers(self):   # SC-003 실제 파일 (있는 것만)
        checked = 0
        for folder in REAL_DOCUMENT_GLOBS:
            if not os.path.isdir(folder):
                continue
            for name in sorted(os.listdir(folder)):
                extension = os.path.splitext(name)[1].lower()
                if extension in [".docx", ".xlsx", ".pptx", ".hwpx", ".odt", ".fcstd"]:
                    detection = detect_container(path=os.path.join(folder, name), container_settings=self.settings)
                    self.assertEqual(detection["container_type"], "", name)
                    self.assertFalse(detection["mismatch"], name)
                    checked += 1
        if checked == 0:
            self.skipTest("실제 zip 형식 문서 표본이 없음")

    def test_document_markers_give_extension(self):
        cases = [
            (make_ooxml(self._path("a.zip"), "docx"), ".docx"),
            (make_ooxml(self._path("b.zip"), "xlsx"), ".xlsx"),
            (make_mimetype_doc(self._path("c.zip"), "application/hwp+zip"), ".hwpx"),
            (make_fcstd(self._path("d.zip")), ".fcstd"),
            (make_zip(self._path("e.zip"), [("3D/3dmodel.model", "<model/>")]), ".3mf"),
        ]
        for path, expected_ext in cases:
            detection = detect_container(path=path, container_settings=self.settings)
            self.assertEqual(detection["container_type"], "", path)
            self.assertTrue(detection["mismatch"], path)                  # .zip 인데 문서 → 불일치 (수용 시나리오 6)
            self.assertEqual(detection["document_ext"], expected_ext)
            self.assertIn("확장자와 내용 형식 불일치", detection["note"])

    def test_plain_containers(self):
        zip_path = make_zip(self._path("a.zip"), [("a.txt", "x")])
        self.assertEqual(detect_container(zip_path, self.settings)["container_type"], "zip")
        bin_zip = make_zip(self._path("a.bin"), [("a.txt", "x")])                         # 확장자가 달라도 매직이 zip
        self.assertEqual(detect_container(bin_zip, self.settings)["container_type"], "zip")
        eml_path = write_eml(self._path("a.eml"), make_email("s", "b"))
        self.assertEqual(detect_container(eml_path, self.settings)["container_type"], "eml")
        broken_zip = self._path("broken.zip")
        with open(broken_zip, "wb") as broken_file:
            broken_file.write(b"not a zip at all")
        self.assertEqual(detect_container(broken_zip, self.settings)["container_type"], "zip")   # 열 때 오류로

    def test_docx_without_markers_stays_document(self):
        path = make_zip(self._path("odd.docx"), [("a.txt", "x")])
        detection = detect_container(path, self.settings)
        self.assertEqual((detection["container_type"], detection["mismatch"]), ("", False))

    def test_non_container_files(self):
        text_path = self._path("a.txt")
        with open(text_path, "w", encoding="utf-8") as text_file:
            text_file.write("hello")
        self.assertEqual(detect_container(text_path, self.settings)["container_type"], "")
        msg_not_ole = self._path("a.msg")
        with open(msg_not_ole, "w", encoding="utf-8") as text_file:
            text_file.write("not ole")
        self.assertEqual(detect_container(msg_not_ole, self.settings)["container_type"], "")

    @unittest.skipUnless(py7zr is not None, "py7zr 없음")
    def test_7z_magic(self):
        path = self._path("a.7z")
        with py7zr.SevenZipFile(path, "w") as archive:
            archive.writestr(b"hello", "a.txt")
        self.assertEqual(detect_container(path, self.settings)["container_type"], "7z")


#######################################################################################################
# 2) 안전 해제 — 경로 탈출 · 심볼릭 링크 · 압축비 · 총량 · 개수 · 깊이 · 암호 (SC-001, 수용 시나리오 2 · 3 · 4)
#######################################################################################################
class SafeExtractTest(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="md011_extract_")
        self.work_dir = os.path.join(self.root, "work")
        os.makedirs(self.work_dir)
        self.settings = merge_container_settings(None)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _expand(self, path:str, container_type:str="zip", **overrides) -> ContainerExpander:
        settings = dict(self.settings)
        settings.update(overrides)
        expander = ContainerExpander(container_settings=settings, work_dir=self.work_dir)
        expander.expand(path=path, container_type=container_type)
        return expander

    def _entry(self, expander:ContainerExpander, path_in_container:str) -> dict:
        for entry in expander.entries:
            if entry["path_in_container"] == path_in_container:
                return entry
        self.fail(f"항목 없음: {path_in_container}")

    def test_archive_member_name_rules(self):
        for bad_name in ["../../etc/passwd", "/etc/passwd", "a/../../b", "C:\\Windows\\x.txt", "..\\..\\x", ""]:
            self.assertFalse(is_safe_archive_member(bad_name)[0], bad_name)
        for good_name in ["a.txt", "폴더/보고서.docx", "a..b.txt", "./a.txt"]:
            self.assertTrue(is_safe_archive_member(good_name)[0], good_name)

    def test_zip_slip_skipped_with_warning_and_nothing_written_outside(self):   # 수용 시나리오 4
        path = make_zip(os.path.join(self.root, "slip.zip"),
                        [("../../evil.txt", "evil"), ("/abs.txt", "abs"), ("ok.txt", probs_text(SURE_O))])
        expander = self._expand(path)
        self.assertEqual(self._entry(expander, "../../evil.txt")["skipped"], SKIP_UNSAFE_PATH)
        self.assertEqual(self._entry(expander, "/abs.txt")["skipped"], SKIP_UNSAFE_PATH)
        self.assertEqual(self._entry(expander, "ok.txt")["skipped"], None)
        self.assertTrue(expander.partial)
        self.assertEqual(len(expander.warnings), 2)
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.txt")))
        self.assertFalse(os.path.exists("/abs.txt"))
        for entry in expander.entries:   # 푼 파일은 모두 작업 폴더 안
            if entry["local_path"]:
                self.assertTrue(is_path_inside_dir(entry["local_path"], self.work_dir))

    def test_symlink_member_skipped(self):
        path = os.path.join(self.root, "link.zip")
        with zipfile.ZipFile(path, "w") as zip_file:
            link_info = zipfile.ZipInfo("link_to_passwd")
            link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zip_file.writestr(link_info, "/etc/passwd")
            zip_file.writestr("ok.txt", "ok")
        expander = self._expand(path)
        self.assertEqual(self._entry(expander, "link_to_passwd")["skipped"], SKIP_SYMLINK)

    def test_high_ratio_member_skipped(self):   # 압축 폭탄 (항목 하나의 압축비)
        path = make_zip(os.path.join(self.root, "ratio.zip"), [("zeros.bin", b"\x00" * (3 * 1024 * 1024)), ("ok.txt", "ok")])
        expander = self._expand(path)
        self.assertEqual(self._entry(expander, "zeros.bin")["skipped"], SKIP_RATIO)
        self.assertEqual(expander.total_bytes, 2)   # ok.txt 만 풂
        self.assertTrue(expander.partial)

    def test_total_size_stops_and_marks_partial(self):   # 수용 시나리오 3
        members = []
        for index in range(5):
            members.append((f"f{index}.bin", os.urandom(400 * 1024)))   # 압축이 안 되는 400KB × 5
        path = make_zip(os.path.join(self.root, "total.zip"), members)
        expander = self._expand(path, MAX_TOTAL_MB=1)   # 1MB → 2개만 풀고 멈춤
        written = [entry for entry in expander.entries if entry["local_path"]]
        self.assertEqual(len(written), 2)
        self.assertTrue(expander.partial)
        self.assertEqual(expander.skipped_counts[SKIP_TOTAL_SIZE], 3)
        self.assertLessEqual(expander.total_bytes, 1024 * 1024)

    def test_max_items_processes_front_and_marks_partial(self):
        members = [(f"f{index}.txt", f"t{index}") for index in range(8)]
        path = make_zip(os.path.join(self.root, "many.zip"), members)
        expander = self._expand(path, MAX_ITEMS=3)
        self.assertEqual([entry["name"] for entry in expander.entries], ["f0.txt", "f1.txt", "f2.txt"])
        self.assertEqual(expander.skipped_counts[SKIP_MAX_ITEMS], 5)
        self.assertTrue(expander.partial)

    def test_nested_depth_limit(self):   # 수용 시나리오 2 : 깊이 3 중첩, MAX_DEPTH 2
        level3 = zip_bytes([("deep.txt", "deep")])
        level2 = zip_bytes([("l3.zip", level3), ("mid.txt", "mid")])
        path = make_zip(os.path.join(self.root, "nested.zip"), [("l2.zip", level2), ("top.txt", "top")])
        expander = self._expand(path, MAX_DEPTH=2)
        self.assertEqual(self._entry(expander, "l2.zip")["kind"], "container")
        self.assertEqual(self._entry(expander, "l2.zip/mid.txt")["depth"], 2)
        self.assertEqual(self._entry(expander, "l2.zip/l3.zip")["skipped"], SKIP_DEPTH)   # 깊이 3 항목은 미검사
        self.assertTrue(expander.partial)
        expander_deeper = ContainerExpander(container_settings=dict(self.settings, MAX_DEPTH=3),
                                            work_dir=tempfile.mkdtemp(dir=self.root))
        expander_deeper.expand(path=path, container_type="zip")
        self.assertEqual(self._entry(expander_deeper, "l2.zip/l3.zip/deep.txt")["depth"], 3)
        self.assertFalse(expander_deeper.partial)

    def test_bomb_like_nested_zip_is_bounded(self):   # SC-001 : 42.zip 유형 축소판 (중첩 + 큰 압축비)
        zeros = b"\x00" * (2 * 1024 * 1024)
        inner = zip_bytes([(f"z{index}.bin", zeros) for index in range(4)])
        middle = zip_bytes([(f"i{index}.zip", inner) for index in range(4)])
        path = make_zip(os.path.join(self.root, "bomb.zip"), [(f"m{index}.zip", middle) for index in range(4)])
        expander = self._expand(path, MAX_DEPTH=5)
        self.assertTrue(expander.partial)
        self.assertGreater(expander.skipped_counts.get(SKIP_RATIO, 0), 0)
        self.assertLess(expander.total_bytes, 5 * 1024 * 1024)   # 128MB 가 아니라 수십 KB

    @unittest.skipUnless(ZIP_COMMAND, "zip 명령 없음")
    def test_encrypted_member_marked(self):
        path = make_encrypted_zip(os.path.join(self.root, "enc.zip"), [("secret.docx", "secret")], [("ok.txt", "ok")])
        expander = self._expand(path)
        self.assertEqual(self._entry(expander, "secret.docx")["skipped"], SKIP_ENCRYPTED)
        self.assertEqual(expander.encrypted_count, 1)
        self.assertFalse(expander.partial)   # 암호는 partial 이 아니라 따로 (container_encrypted)

    def test_cp949_member_name_decoded(self):   # 윈도우 압축 프로그램의 한글 이름 (UTF-8 표시 없음)
        korean_name = "보고서.txt".encode("cp949")          # 10 바이트
        placeholder = b"ABCDEF.txt"                          # 같은 길이 ASCII 이름으로 만든 뒤 바이트를 바꿔 씀
        self.assertEqual(len(korean_name), len(placeholder))
        path = make_zip(os.path.join(self.root, "korean.zip"), [(placeholder.decode("ascii"), "ok")])
        with open(path, "rb") as zip_file:
            raw = zip_file.read()
        with open(path, "wb") as zip_file:
            zip_file.write(raw.replace(placeholder, korean_name))
        expander = self._expand(path)
        self.assertEqual(expander.entries[0]["name"], "보고서.txt")

    def test_mismatched_document_inside_zip_gets_document_extension(self):   # 중첩 깊이에서도 같은 표지 판별
        docx_like = zip_bytes([("[Content_Types].xml", "<Types/>"), ("word/document.xml", "<x/>")])
        path = make_zip(os.path.join(self.root, "outer.zip"), [("report.zip", docx_like), ("real.docx", docx_like)])
        expander = self._expand(path)
        report = self._entry(expander, "report.zip")
        self.assertEqual(report["kind"], "file")
        self.assertTrue(report["local_path"].endswith(".docx"))
        self.assertIn("확장자와 내용 형식 불일치", report["note"])
        self.assertEqual(self._entry(expander, "real.docx")["kind"], "file")

    @unittest.skipUnless(py7zr is not None, "py7zr 없음")
    def test_7z_extract_and_encrypted(self):   # US3 (2단계)
        path = os.path.join(self.root, "a.7z")
        with py7zr.SevenZipFile(path, "w") as archive:
            archive.writestr(b"hello 7z", "a.txt")   # py7zr 은 '../' 이름을 쓰지 못해 경로 탈출은 zip 시험으로만 확인
            archive.writestr(b"inner", "sub/b.txt")
        expander = self._expand(path, container_type="7z")
        self.assertEqual(self._entry(expander, "a.txt")["size"], 8)
        self.assertEqual(self._entry(expander, "sub/b.txt")["size"], 5)

        encrypted_path = os.path.join(self.root, "enc.7z")
        with py7zr.SevenZipFile(encrypted_path, "w", password="pw") as archive:
            archive.writestr(b"secret", "s.txt")
        encrypted_expander = ContainerExpander(container_settings=self.settings, work_dir=tempfile.mkdtemp(dir=self.root))
        encrypted_expander.expand(path=encrypted_path, container_type="7z")
        self.assertEqual(encrypted_expander.encrypted_count, 1)

        header_encrypted_path = os.path.join(self.root, "enc_header.7z")
        with py7zr.SevenZipFile(header_encrypted_path, "w", password="pw", header_encryption=True) as archive:
            archive.writestr(b"secret", "s.txt")
        header_expander = ContainerExpander(container_settings=self.settings, work_dir=tempfile.mkdtemp(dir=self.root))
        header_expander.expand(path=header_encrypted_path, container_type="7z")
        self.assertEqual(header_expander.encrypted_count, 1)

    def test_broken_outer_zip_raises(self):
        broken = os.path.join(self.root, "broken.zip")
        with open(broken, "wb") as broken_file:
            broken_file.write(b"PK\x03\x04garbage")
        with self.assertRaises(Exception):
            self._expand(broken)


#######################################################################################################
# 3) 메일 해제 — 본문 · 첨부 · 인라인 로고 · TNEF · 첨부 메일 · msg(가짜)
#######################################################################################################
class MailExtractTest(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="md011_mail_")
        self.work_dir = os.path.join(self.root, "work")
        os.makedirs(self.work_dir)
        self.settings = merge_container_settings(None)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _expand(self, path:str, container_type:str="eml") -> ContainerExpander:
        expander = ContainerExpander(container_settings=self.settings, work_dir=self.work_dir)
        expander.expand(path=path, container_type=container_type)
        return expander

    def test_body_attachments_inline_tnef_and_attached_mail(self):
        html = '<p>본문 <img src="cid:logo1"> <img src="cid:cap1"></p>'
        inner_mail = make_email("첨부된 메일", "안쪽 메일 본문", [("inner.txt", b"inner attachment", "text/plain", "attachment", None)])
        message = make_email(
            "분기 보고", "본문 글입니다.", html=html,
            attachments=[
                ("report.txt", b"attached report", "text/plain", "attachment", None),
                ("logo.png", image_bytes(SURE_O, 2000), "image/png", "inline", "<logo1>"),        # 2KB 서명 로고 → 건너뜀
                ("capture.png", image_bytes(SURE_O, 30 * 1024), "image/png", "inline", "<cap1>"),  # 30KB 캡처 → 분류
                ("winmail.dat", make_tnef([("tnef_inside.txt", b"tnef content")]), "application/ms-tnef", "attachment", None),
            ],
            attached_messages=[inner_mail],
        )
        path = write_eml(os.path.join(self.root, "a.eml"), message)
        expander = self._expand(path)
        by_path = {entry["path_in_container"]: entry for entry in expander.entries}

        self.assertEqual(by_path["(본문)"]["kind"], "body")
        body_text = read_text(by_path["(본문)"]["local_path"])
        self.assertIn("제목: 분기 보고", body_text)
        self.assertIn("본문 글입니다", body_text)
        self.assertIsNone(by_path["report.txt"]["skipped"])
        self.assertEqual(by_path["logo.png"]["skipped"], SKIP_INLINE_SMALL)          # US2 시나리오 2
        self.assertIsNone(by_path["capture.png"]["skipped"])
        self.assertEqual(by_path["winmail.dat"]["kind"], "container")
        self.assertEqual(by_path["winmail.dat/tnef_inside.txt"]["depth"], 1)          # TNEF 는 포장 (깊이 그대로)
        attached_mail_path = [name for name in by_path if name.endswith(".eml") and by_path[name]["kind"] == "container"]
        self.assertEqual(len(attached_mail_path), 1)                                  # US2 시나리오 5
        self.assertEqual(by_path[attached_mail_path[0] + "/(본문)"]["depth"], 2)
        self.assertEqual(by_path[attached_mail_path[0] + "/inner.txt"]["depth"], 2)
        self.assertFalse(expander.partial)

    def test_html_only_body(self):
        message = email.message.EmailMessage()
        message["Subject"] = "html"
        message.set_content("<html><style>p{}</style><p>안녕&nbsp;하세요</p><br>둘째 줄</html>", subtype="html")
        path = write_eml(os.path.join(self.root, "h.eml"), message)
        expander = self._expand(path)
        body_text = read_text(expander.entries[0]["local_path"])
        self.assertIn("안녕 하세요", body_text)
        self.assertNotIn("<p>", body_text)
        self.assertEqual(html_to_text("<script>x()</script>a&lt;b"), "a<b")

    def test_count_top_level_items(self):
        message = make_email("s", "b", [("a.txt", b"a", "text/plain", "attachment", None),
                                        ("b.txt", b"b", "text/plain", "attachment", None)])
        path = write_eml(os.path.join(self.root, "c.eml"), message)
        self.assertEqual(count_top_level_items(path, "eml"), 3)   # 본문 + 첨부 2
        zip_path = make_zip(os.path.join(self.root, "c.zip"), [("a", "1"), ("d/b", "2")])
        self.assertEqual(count_top_level_items(zip_path, "zip"), 2)

    #------------------------------------------------------------------
    # [bong][2026-12-16] msg : extract-msg(GPL) 를 빼고 자체 모듈(olefile)로 바꾸며 실제 .msg 파일로 시험
    #   => tests/msg_builder.py 가 [MS-CFB] · [MS-OXMSG] 구조로 진짜 OLE 파일을 만든다.
    #------------------------------------------------------------------
    def _write_msg(self, name:str, message:dict) -> str:
        return write_msg(os.path.join(self.root, name), message)

    def test_msg_body_only_korean(self):   # 본문만 · 한글 제목 · 한글 본문
        path = self._write_msg("본문만.msg", {"subject": "한글 제목 — 견적 회신", "sender_name": "김철수",
                                              "sender_email": "kim@example.com", "to": "이영희",
                                              "body": "안녕하세요. 견적서 회신드립니다.", "filetime": 134100000000000000})
        self.assertEqual(detect_container(path, self.settings)["container_type"], "msg")
        expander = self._expand(path, container_type="msg")
        self.assertEqual(len(expander.entries), 1)
        body_text = read_text(expander.entries[0]["local_path"])
        self.assertIn("한글 제목 — 견적 회신", body_text)
        self.assertIn("김철수 <kim@example.com>", body_text)
        self.assertIn("견적서 회신드립니다", body_text)
        self.assertIn("2025-12-12", body_text)
        self.assertEqual(count_top_level_items(path, "msg"), 1)

    def test_msg_8bit_cp949_body(self):   # 8비트 본문 (코드페이지 949)
        path = self._write_msg("8bit.msg", {"subject": "cp949", "body_8bit": "구식 한글 본문", "codepage": 949})
        expander = self._expand(path, container_type="msg")
        self.assertIn("구식 한글 본문", read_text(expander.entries[0]["local_path"]))

    def test_msg_attachments_inline_and_embedded(self):   # 첨부 · 인라인 로고 · 첨부 메일(깊이 2)
        inner = {"subject": "안쪽", "body": "안쪽 본문", "attachments": [{"name": "inner.txt", "data": b"inner"}]}
        path = self._write_msg("첨부.msg", {
            "subject": "바깥", "html": '<p>html body 한글</p><img src="cid:logo1">'.encode("utf-8"),
            "attachments": [{"name": "a.txt", "data": b"aaa"}, {"name": "logo.png", "data": b"x" * 100, "content_id": "logo1"},
                            {"name": "큰첨부.bin", "data": b"B" * 10000}, {"name": "안쪽.msg", "message": inner}]})
        self.assertEqual(count_top_level_items(path, "msg"), 5)   # 본문 + 첨부 4
        expander = self._expand(path, container_type="msg")
        by_path = {entry["path_in_container"]: entry for entry in expander.entries}
        self.assertIn("html body 한글", read_text(by_path["(본문)"]["local_path"]))
        self.assertEqual(by_path["logo.png"]["skipped"], SKIP_INLINE_SMALL)
        self.assertEqual(by_path["큰첨부.bin"]["size"], 10000)   # 4096 넘는 스트림 (mini stream 아님)
        self.assertEqual(by_path["안쪽.msg"]["kind"], "container")
        self.assertEqual(by_path["안쪽.msg/(본문)"]["depth"], 2)
        self.assertEqual(by_path["안쪽.msg/inner.txt"]["depth"], 2)
        with open(by_path["안쪽.msg/inner.txt"]["local_path"], "rb") as inner_file:
            self.assertEqual(inner_file.read(), b"inner")
        self.assertFalse(expander.partial)

    def test_msg_embedded_beyond_depth_is_partial(self):   # 깊이 상한 : 첨부 메일 안을 읽지 않고 depth_limit
        level3 = {"subject": "셋째", "body": "c", "attachments": [{"name": "deep.txt", "data": b"d"}]}
        level2 = {"subject": "둘째", "body": "b", "attachments": [{"name": "셋째.msg", "message": level3}]}
        path = self._write_msg("깊음.msg", {"subject": "첫째", "body": "a",
                                            "attachments": [{"name": "둘째.msg", "message": level2}]})
        expander = self._expand(path, container_type="msg")   # MAX_DEPTH 기본 2
        by_path = {entry["path_in_container"]: entry for entry in expander.entries}
        self.assertEqual(by_path["둘째.msg/셋째.msg"]["skipped"], SKIP_DEPTH)
        self.assertNotIn("둘째.msg/셋째.msg/deep.txt", by_path)
        self.assertTrue(expander.partial)

    def test_msg_rtf_only_body(self):   # 글 · HTML 없이 압축 RTF 본문만
        if msg_builder.rtf_compress is None:
            self.skipTest("compressed-rtf 없음")
        rtf = b"{\\rtf1\\ansi\\ansicpg949{\\fonttbl{\\f0 Gulim;}}\\f0 \\'c7\\'d1\\'b1\\'db \\u48376? rtf\\par next}"
        path = self._write_msg("rtf.msg", {"subject": "rtf", "rtf": rtf})
        expander = self._expand(path, container_type="msg")
        body_text = read_text(expander.entries[0]["local_path"])
        self.assertIn("한글 본 rtf", body_text)
        self.assertNotIn("Gulim", body_text)

    def test_msg_truncated_or_corrupt_fails_safely(self):   # 잘린 · 손상 파일 → 예외 (부르는 쪽이 오류 응답)
        data = build_msg_bytes({"subject": "s", "body": "b", "attachments": [{"name": "a.txt", "data": b"a" * 5000}]})
        truncated = os.path.join(self.root, "잘림.msg")
        with open(truncated, "wb") as msg_file:
            msg_file.write(data[:1500])
        garbage = os.path.join(self.root, "쓰레기.msg")
        with open(garbage, "wb") as msg_file:
            msg_file.write(data[:8] + b"\xff" * 3000)
        for path in [truncated, garbage]:
            self.assertEqual(detect_container(path, self.settings)["container_type"], "msg")
            with self.assertRaises(Exception):
                self._expand(path, container_type="msg")
            self.assertEqual(count_top_level_items(path, "msg"), 0)   # 셀 수 없으면 0 (예외 아님)


#######################################################################################################
# 4) 합치기 · 검토 규칙 (FR-005 · FR-005a · FR-005b, 수용 시나리오 7 · 9)
#######################################################################################################
class MergeRuleTest(unittest.TestCase):

    def test_noisy_or_spec_example(self):   # 항목 10개 각 P(C)=0.08 → 약 0.57
        combined = combine_noisy_or([{"critical": 0.08, "secure": 0.02, "open": 0.90}] * 10, min_p=0.02)
        self.assertAlmostEqual(combined["C"], 1 - 0.92 ** 10, places=5)
        self.assertAlmostEqual(combined["C"], 0.5656, places=3)
        probs = combined_to_probs(combined)
        self.assertAlmostEqual(sum(probs.values()), 1.0, places=5)

    def test_noisy_or_min_p_and_order(self):
        combined = combine_noisy_or([{"critical": 0.01, "secure": 0.005, "open": 0.985}] * 50, min_p=0.02)
        self.assertEqual(combined, {"C": 0.0, "S": 0.0})   # 문턱 미만은 빠짐
        self.assertEqual(combine_noisy_or([], min_p=0.0), {"C": 0.0, "S": 0.0})

    def test_pick_deciding_child(self):
        children = [
            {"status": "success", "code": "S", "probs": {"secure": 0.9}, "path_in_container": "a", "dedup_of": None},
            {"status": "success", "code": "C", "probs": {"critical": 0.6}, "path_in_container": "b", "dedup_of": None},
            {"status": "success", "code": "C", "probs": {"critical": 0.8}, "path_in_container": "c", "dedup_of": None},
            {"status": "error", "code": None, "path_in_container": "d", "dedup_of": None},
        ]
        self.assertEqual(pick_deciding_child(children)["path_in_container"], "c")
        self.assertIsNone(pick_deciding_child([]))

    def test_merge_container_review(self):
        auto = {"review_status": "auto_confirmed", "review_reason": None, "provisional_grade": None}
        self.assertEqual(merge_container_review(auto, "O", [])["review_status"], "auto_confirmed")

        merged = merge_container_review(auto, "O", [], partial=True)
        self.assertEqual((merged["review_status"], merged["review_reason"]), ("needs_review", REASON_CONTAINER_PARTIAL))

        merged = merge_container_review(auto, "O", [], partial=True, encrypted=True)
        self.assertEqual(merged["review_reason"], REASON_CONTAINER_ENCRYPTED)

        child_reviews = [{"path_in_container": "photo.jpg", "review_reason": "underclass_risk_c", "provisional_grade": "C"}]
        merged = merge_container_review(auto, "S", child_reviews, partial=True)
        self.assertEqual((merged["review_reason"], merged["provisional_grade"]), ("underclass_risk_c", "C"))
        self.assertEqual(merged["review_children"][0]["path_in_container"], "photo.jpg")

        sample_only = [{"path_in_container": "a", "review_reason": "sample_audit", "provisional_grade": "O"}]
        self.assertEqual(merge_container_review(auto, "O", sample_only)["review_status"], "auto_confirmed")

    def test_reasons_listed_for_filter(self):
        self.assertIn(REASON_CONTAINER_PARTIAL, REVIEW_REASONS_BY_RISK)
        self.assertIn(REASON_CONTAINER_ENCRYPTED, REVIEW_REASONS_BY_RISK)

    def test_label_writer_refuses_container_copy(self):   # FR-009 : 안을 고쳐 다시 묶지 않음
        work_dir = tempfile.mkdtemp(prefix="md011_label_")
        try:
            source = make_zip(os.path.join(work_dir, "a.zip"), [("a.txt", "x")])
            ok, message = write_copy(source_path=source, output_path=os.path.join(work_dir, "out.zip"), bundle={})
            self.assertFalse(ok)
            self.assertIn("컨테이너", message)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)


#######################################################################################################
# 5) 서버 흐름 — 승계 · partial · noisy-OR 검토 · 중복 1회 · 하위 검토 · 암호 정책 · 메일 · 저장 · 비동기 안내
#   => 서버 함수를 직접 부름 (httpx 가 없어 TestClient 대신, test_triage 와 같은 방식)
#######################################################################################################
class ContainerApiTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md011_api_"))
        self.container_tmp = os.path.join(self.work_dir, "container_tmp")

        self.saved_store = result_store_module._g_result_store
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=os.path.join(self.work_dir, "r.db"))

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(NO_SAMPLE_TRIAGE)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["ASYNC"] = dict(self.settings.get("ASYNC") or {}, ENABLED=False)
        self.settings["CONTAINER"] = merge_container_settings({"TMP_DIR": self.container_tmp})
        app_module._load_settings = lambda: self.settings

        self.saved_classifier = app_module._g_classifier
        self.fake_classifier = CountingFakeClassifier()
        app_module._g_classifier = self.fake_classifier
        self.saved_item_estimator = app_module._g_item_estimator
        app_module._g_item_estimator = None
        self.saved_selfcheck = app_module._g_llm_selfcheck
        app_module._g_llm_selfcheck = None

        self.image_counter:dict = {}
        self.saved_classify_image = app_module._classify_image
        app_module._classify_image = make_fake_image_handler(self.image_counter)

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_item_estimator = self.saved_item_estimator
        app_module._g_llm_selfcheck = self.saved_selfcheck
        app_module._classify_image = self.saved_classify_image
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _path(self, name:str) -> str:
        return os.path.join(self.work_dir, name)

    def _classify(self, path:str, source_type:str="document"):
        return app_module.classify(ClassifyRequest(source_type=source_type, path=path))

    def _child(self, response, path_in_container:str) -> dict:
        for child in response.result.children:
            if child["path_in_container"] == path_in_container:
                return child
        self.fail(f"하위 항목 없음: {path_in_container}")

    #------------------------------------------------------------------
    # US1 수용 1 : 문서 O · 문서 S · 이미지 C → 겉 C, children 3, 근거에 승계 항목
    #------------------------------------------------------------------
    def test_highest_grade_inherited_with_children(self):
        path = make_zip(self._path("mix.zip"), [("a.txt", probs_text(SURE_O, "a")), ("b.txt", probs_text(SURE_S, "b")),
                                                ("photo.jpg", image_bytes(SURE_C))])
        response = self._classify(path)
        self.assertEqual(response.status, Status.SUCCESS)
        result = response.result
        self.assertEqual(result.code, "C")
        self.assertEqual(len(result.children), 3)
        self.assertEqual([child["code"] for child in result.children], ["O", "S", "C"])
        self.assertEqual(self._child(response, "photo.jpg")["source_type"], "image")
        self.assertIn("하위 항목 photo.jpg(C, 2호)로 승계", result.rationale.primary_reason)
        self.assertEqual(result.container["deciding_child"], "photo.jpg")
        self.assertFalse(result.partial)
        self.assertEqual(result.confidence, SURE_C[0])
        self.assertAlmostEqual(sum(result.probs.values()), 1.0, places=5)
        # 작업 폴더를 지웠는지 (FR-007)
        self.assertEqual(os.listdir(self.container_tmp), [])

    def test_standalone_zip_documents_route_unchanged(self):   # 수용 시나리오 5 : docx · hwpx 단독은 문서 경로
        calls:list = []
        saved_document = app_module._classify_document

        def fake_document(request, request_id, start_time):
            calls.append(request.path)
            return app_module._error_response(request=request, request_id=request_id, start_time=start_time,
                                              code="FAKE", message="문서 경로로 옴")
        app_module._classify_document = fake_document
        try:
            for path in [make_ooxml(self._path("a.docx"), "docx"), make_mimetype_doc(self._path("b.hwpx"), "application/hwp+zip"),
                         make_ooxml(self._path("c.xlsx"), "xlsx")]:
                response = self._classify(path)
                self.assertEqual(response.error.code, "FAKE")
                self.assertIsNone(response.result)
            self.assertEqual(len(calls), 3)

            # 수용 시나리오 6 : .zip 인데 docx → 문서 확장자 복사본으로 문서 경로, 근거에 불일치
            mismatch_path = make_ooxml(self._path("renamed.zip"), "docx")
            response = self._classify(mismatch_path)
            self.assertTrue(calls[-1].endswith("mismatch.docx"))
            self.assertEqual(response.input_path, mismatch_path)
            self.assertIn("확장자와 내용 형식 불일치", response.error.detail)
        finally:
            app_module._classify_document = saved_document

    def test_partial_depth_goes_to_review_not_auto_o(self):   # 수용 시나리오 2 · SC-004
        level3 = zip_bytes([("deep.txt", probs_text(SURE_C, "deep"))])
        level2 = zip_bytes([("l3.zip", level3), ("mid.txt", probs_text(SURE_O, "mid"))])
        path = make_zip(self._path("nested.zip"), [("l2.zip", level2), ("top.txt", probs_text(SURE_O, "top"))])
        response = self._classify(path)
        result = response.result
        self.assertEqual(result.code, "O")
        self.assertTrue(result.partial)
        self.assertEqual(self._child(response, "l2.zip/l3.zip")["skipped"], SKIP_DEPTH)
        self.assertEqual(self._child(response, "l2.zip/l3.zip")["status"], "skipped")
        self.assertEqual((result.review_status, result.review_reason), ("needs_review", REASON_CONTAINER_PARTIAL))

    def test_total_limit_partial_review(self):   # 수용 시나리오 3 · SC-004
        self.settings["CONTAINER"]["MAX_TOTAL_MB"] = 0.001   # 약 1KB
        path = make_zip(self._path("total.zip"), [("a.txt", probs_text(SURE_O, "a")), ("big.txt", os.urandom(4096))])
        response = self._classify(path)
        self.assertTrue(response.result.partial)
        self.assertEqual(response.result.review_reason, REASON_CONTAINER_PARTIAL)

    def test_noisy_or_triggers_underclass_review(self):   # 수용 시나리오 7
        members = [(f"f{index}.txt", probs_text((0.08, 0.02, 0.90), f"item{index}")) for index in range(10)]
        response = self._classify(make_zip(self._path("ten.zip"), members))
        result = response.result
        self.assertEqual(result.code, "O")
        self.assertAlmostEqual(result.probs_combined["C"], 0.5656, places=3)
        self.assertEqual((result.review_status, result.review_reason), ("needs_review", "underclass_risk_c"))
        for child in result.children:
            self.assertEqual(child["review_status"], "auto_confirmed")   # 하나하나는 문턱 아래

    def test_same_content_classified_once(self):   # 수용 시나리오 8 · SC-005
        same_text = probs_text(SURE_S, "same")
        path = make_zip(self._path("dup.zip"), [("a.txt", same_text), ("copy1.txt", same_text), ("copy2.txt", same_text)])
        response = self._classify(path)
        self.assertEqual(self.fake_classifier.calls, 1)
        self.assertEqual(response.result.container["classified_count"], 1)
        self.assertEqual(response.result.container["dedup_count"], 2)
        for name in ["copy1.txt", "copy2.txt"]:
            child = self._child(response, name)
            self.assertEqual((child["code"], child["dedup_of"]), ("S", "a.txt"))
        self.assertAlmostEqual(response.result.probs_combined["S"], 0.98, places=5)   # 중복은 한 번만 합침

    def test_child_review_raises_container(self):   # 수용 시나리오 9
        path = make_zip(self._path("childrev.zip"), [("a.txt", probs_text(SURE_O, "a")),
                                                     ("unsure.txt", probs_text((0.15, 0.80, 0.05), "u"))])
        response = self._classify(path)
        result = response.result
        self.assertEqual(self._child(response, "unsure.txt")["review_reason"], "underclass_risk_c")
        self.assertEqual((result.review_status, result.review_reason, result.provisional_grade),
                         ("needs_review", "underclass_risk_c", "C"))
        self.assertEqual(result.container["review_children"][0]["path_in_container"], "unsure.txt")
        self.assertIn("검토 필요 하위 항목: unsure.txt(underclass_risk_c)", result.rationale.detail)

    @unittest.skipUnless(ZIP_COMMAND, "zip 명령 없음")
    def test_encrypted_policies(self):   # Edge Cases : 기본 needs_review, S 간주, error
        path = make_encrypted_zip(self._path("enc.zip"), [("secret.docx", "secret")], [("ok.txt", probs_text(SURE_O, "ok"))])

        response = self._classify(path)
        self.assertEqual(response.result.code, "O")
        self.assertEqual((response.result.review_status, response.result.review_reason), ("needs_review", REASON_CONTAINER_ENCRYPTED))
        self.assertEqual(self._child(response, "secret.docx")["status"], "encrypted")

        self.settings["CONTAINER"]["ENCRYPTED_AS"] = "S"
        response = self._classify(path)
        self.assertEqual(response.result.code, "S")
        self.assertIn("ENCRYPTED_AS=S", response.result.rationale.primary_reason)

        self.settings["CONTAINER"]["ENCRYPTED_AS"] = "error"
        response = self._classify(path)
        self.assertEqual((response.status, response.error.code), (Status.ERROR, "ENCRYPTED"))

    @unittest.skipUnless(ZIP_COMMAND, "zip 명령 없음")
    def test_fully_encrypted_never_auto_o(self):   # SC-004 : 본 항목이 없어도 O 자동 확정 안 됨
        path = make_encrypted_zip(self._path("allenc.zip"), [("a.docx", "a"), ("b.xlsx", "b")], [])
        response = self._classify(path)
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(response.result.review_status, "needs_review")
        self.assertEqual(response.result.confidence, 0.0)

    def test_child_errors_do_not_decide_grade(self):   # Edge Cases : 오류 항목은 children 에 error, 등급은 성공 항목으로
        path = make_zip(self._path("err.zip"), [("a.txt", probs_text(SURE_S, "a")), ("empty.txt", "")])
        response = self._classify(path)
        self.assertEqual(response.result.code, "S")
        self.assertEqual(self._child(response, "empty.txt")["status"], "error")
        self.assertEqual(response.result.container["error_count"], 1)

        all_bad = make_zip(self._path("allbad.zip"), [("empty.txt", "")])
        response = self._classify(all_bad)
        self.assertEqual((response.status, response.error.code), (Status.ERROR, "EXTRACTION_ERROR"))

    def test_mail_body_and_attachments(self):   # US2 수용 1 · 2 · 3 · 4
        same_attachment = probs_text(SURE_O, "repeated")
        message = make_email(
            "분기 보고", "본문 글입니다. 일반 안내입니다.\nPROBS 0.01 0.02 0.97", html='<p>x<img src="cid:logo1"></p>',
            attachments=[
                ("secure.txt", probs_text(SURE_S, "sec").encode("utf-8"), "text/plain", "attachment", None),
                ("logo.png", image_bytes(SURE_C, 1500), "image/png", "inline", "<logo1>"),   # C 확률을 넣어도 건너뜀
                ("winmail.dat", make_tnef([("inner.txt", probs_text(SURE_O, "tnef").encode("utf-8"))]),
                 "application/ms-tnef", "attachment", None),
                ("r1.txt", same_attachment.encode("utf-8"), "text/plain", "attachment", None),
                ("r2.txt", same_attachment.encode("utf-8"), "text/plain", "attachment", None),
                ("r3.txt", same_attachment.encode("utf-8"), "text/plain", "attachment", None),
            ])
        path = write_eml(self._path("mail.eml"), message)
        response = self._classify(path)
        result = response.result
        self.assertEqual(result.code, "S")
        self.assertEqual(self._child(response, "(본문)")["code"], "O")
        self.assertEqual(self._child(response, "logo.png")["skipped"], "inline_small")
        self.assertEqual(self._child(response, "winmail.dat/inner.txt")["status"], "success")
        self.assertEqual(self.image_counter.get("image_calls", 0), 0)
        # 반복 첨부 3건 → 분류 1번 (본문 · secure · tnef inner · r1 = 4번)
        self.assertEqual(self.fake_classifier.calls, 4)
        self.assertEqual(result.container["dedup_count"], 2)
        self.assertFalse(result.partial)
        self.assertEqual(result.review_status, "auto_confirmed")

    #------------------------------------------------------------------
    # [bong][2026-12-16] 실제 .msg (자체 모듈) : 첨부 메일 안 C 승계 · 손상 파일은 오류 응답 (서버 예외 아님)
    #------------------------------------------------------------------
    def test_msg_through_api(self):
        inner = {"subject": "안쪽", "body": probs_text(SURE_C, "inner"),
                 "attachments": [{"name": "inner.txt", "data": probs_text(SURE_O, "i").encode("utf-8")}]}
        path = write_msg(self._path("메일.msg"), {
            "subject": "한글 제목", "body": "일반 안내입니다.\nPROBS 0.01 0.02 0.97",
            "attachments": [{"name": "s.txt", "data": probs_text(SURE_S, "s").encode("utf-8")},
                            {"name": "안쪽.msg", "message": inner}]})
        response = self._classify(path)
        self.assertEqual(response.status, Status.SUCCESS)
        result = response.result
        self.assertEqual(result.code, "C")
        self.assertEqual(result.container["deciding_child"], "안쪽.msg/(본문)")
        self.assertEqual(self._child(response, "안쪽.msg")["kind"], "container")
        self.assertEqual(self._child(response, "s.txt")["code"], "S")
        self.assertEqual(os.listdir(self.container_tmp), [])

    def test_corrupt_msg_is_error_response(self):
        data = build_msg_bytes({"subject": "s", "body": "b", "attachments": [{"name": "a.txt", "data": b"a" * 5000}]})
        path = self._path("잘림.msg")
        with open(path, "wb") as msg_file:
            msg_file.write(data[:1500])
        response = self._classify(path)   # 예외가 나면 시험 실패
        self.assertIsNone(response.result)
        self.assertIsNotNone(response.error)
        self.assertEqual(os.listdir(self.container_tmp), [])

    def test_saved_result_has_children_and_one_row(self):   # 하위 항목은 따로 저장하지 않음 (라벨은 겉 파일만, FR-009)
        path = make_zip(self._path("save.zip"), [("a.txt", probs_text(SURE_O, "a")), ("b.txt", probs_text(SURE_S, "b"))])
        response = self._classify(path)
        store = result_store_module._g_result_store
        saved = store.get_result(response.request_id)
        self.assertEqual(saved["status"], "success")
        listed = store.list_results(limit=100, offset=0)
        listed_items = listed["results"] if isinstance(listed, dict) else listed
        self.assertEqual(len(listed_items), 1)
        saved_json = str(saved)
        self.assertIn("children", saved_json)

    def test_sync_redirect_when_async_enabled(self):   # Edge Cases : SYNC_MAX_ITEMS 초과 → 202
        members = [(f"f{index}.txt", probs_text(SURE_O, f"{index}")) for index in range(12)]
        path = make_zip(self._path("many.zip"), members)
        self.settings["ASYNC"]["ENABLED"] = True
        response = self._classify(path)
        self.assertEqual(response.status_code, 202)
        self.assertIn(b"/classify/async", response.body)
        self.assertEqual(self.fake_classifier.calls, 0)

        self.settings["ASYNC"]["ENABLED"] = False   # 비동기가 없으면 MAX_ITEMS 까지 동기 처리
        response = self._classify(path)
        self.assertEqual(len(response.result.children), 12)

    def test_disabled_keeps_old_behaviour(self):
        self.settings["CONTAINER"]["ENABLED"] = False
        path = make_zip(self._path("off.zip"), [("a.txt", probs_text(SURE_C, "a"))])
        response = self._classify(path)
        self.assertIsNone(response.result.children if response.result else None)


if __name__ == "__main__":
    unittest.main()
