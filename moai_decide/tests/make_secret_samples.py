#----------------------------------------------------------------------
# MD-044 비밀값 탐지 시험 표본 만들기 — 비밀값이 든 글 200건 · 없는 글 300건
# - 설치 : 없음
# - 실행 : .venv/bin/python tests/make_secret_samples.py --out <저장소 밖 폴더>
# - 결과 : <폴더>/*.txt · docx · hwpx, manifest.json [{path, name, positive, type}], values.txt (지어낸 값 목록 — 누출 검사용)
# - 주의 : 값은 돌릴 때마다 무작위로 지어낸다. 실제 키 · 공식 예시 키를 이 파일에 적지 말 것. 만든 표본도 저장소에 넣지 않는다.
#----------------------------------------------------------------------

import argparse
import base64
import json
import os
import random
import string
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.make_doc_marking_samples import write_docx, write_hwpx   # noqa: E402

TYPE_COUNTS:dict = {"password_assignment": 50, "private_key_pem": 30, "aws_access_key": 30, "gcp_api_key": 30,
                    "gcp_service_account": 30, "jwt": 30}
FILLER:list = ["1. 이관 작업은 토요일 22시에 시작하고 담당자는 사전에 백업을 확인한다.",
               "2. 작업 결과는 다음 날 오전까지 게시판에 올린다.", "3. 장애가 나면 이전 서버로 되돌린다."]


def _letters(rng:random.Random, letters:str, count:int) -> str:
    return "".join(rng.choice(letters) for _ in range(count))


def _segment(data) -> str:
    raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _pem_body(rng:random.Random, line_mark:str) -> str:
    body = base64.b64encode(rng.randbytes(600)).decode("ascii")
    return line_mark.join(body[start:start + 64] for start in range(0, len(body), 64))


#------------------------------------------------------------------
# 비밀값 하나를 지어낸다.
# -in : kind:str = 'jwt', number:int = 0 (모양을 돌려 가며 바꿈)
# -out: text:str = 문서에 넣을 글, value:str = 그 안의 비밀값
#------------------------------------------------------------------
def make_secret(rng:random.Random, kind:str, number:int):
    if kind == "password_assignment":
        value = _letters(rng, string.ascii_letters, 5) + _letters(rng, string.digits, 3) + rng.choice(["!", "@", "#", "$", ""]) + _letters(rng, string.ascii_lowercase, 2)
        forms = ["DB 비밀번호: {}", "password={}", "관리자 암호 : {}", 'passwd = "{}"', "계정 admin / pwd: {}", "패스워드 = {}",
                 "초기 비밀번호：{} 로 접속한다.", 'DB_PASSWORD="{}"', "\"password\": \"{}\",", "spring.datasource.password={}"]
        return forms[number % len(forms)].format(value), value
    if kind == "private_key_pem":
        name = ["RSA ", "", "EC ", "OPENSSH ", "ENCRYPTED "][number % 5]
        header = "Proc-Type: 4,ENCRYPTED\nDEK-Info: AES-256-CBC,00FF\n\n" if number % 10 == 0 else ""
        value = f"-----BEGIN {name}PRIVATE KEY-----\n{header}{_pem_body(rng, chr(10))}\n-----END {name}PRIVATE KEY-----"
        return f"접속용 개인키\n{value}", value
    if kind == "aws_access_key":
        upper = string.ascii_uppercase + string.digits
        if number % 3 == 0:
            value = _letters(rng, string.ascii_letters + string.digits + "/+", 40)
            return f"aws_secret_access_key = {value}", value
        value = ["AKIA", "ASIA"][number % 2] + _letters(rng, upper, 16)
        return ["AWS 키는 {}입니다.", "aws_access_key_id = {}", "AccessKeyId: {}"][number % 3].format(value), value
    if kind == "gcp_api_key":
        value = "AIza" + _letters(rng, string.ascii_letters + string.digits + "_-", 35)
        return ["지도 API 키 {}", "https://maps.example.test/js?key={}", 'apiKey: "{}"'][number % 3].format(value), value
    if kind == "gcp_service_account":
        value = f"-----BEGIN PRIVATE KEY-----\\n{_pem_body(rng, chr(92) + 'n')}\\n-----END PRIVATE KEY-----"
        return f'{{"type": "service_account", "project_id": "demo", "private_key": "{value}\\n", "client_email": "a@demo.test"}}', value
    assert kind == "jwt", f"kind is wrong: {kind}"
    header = {"alg": ["HS256", "RS256"][number % 2], "typ": "JWT"}
    value = f"{_segment(header)}.{_segment({'sub': _letters(rng, string.digits, 10), 'exp': 1900000000})}.{_segment(rng.randbytes(32))}"
    return ["이 토큰으로 호출해 줘: {}", "Authorization: Bearer {}", "access_token={}"][number % 3].format(value), value


#------------------------------------------------------------------
# 비밀값이 없는 글 (설명 · 가린 값 · 자리표시 · 예시 키 · 헷갈리는 모양)
#------------------------------------------------------------------
def make_negative(rng:random.Random, number:int) -> str:
    upper = string.ascii_uppercase + string.digits
    forms = [
        "비밀번호를 변경하세요. 6자 이상으로 정합니다.", "비밀번호: 사내 규정에 따름", "비밀번호 : 별도 문의", "password: ********", "암호 = ●●●●●●●●",
        "비밀번호: P****word", "password=<비밀번호>", "pwd: xxxxxxxx", "password: changeme", "password=${DB_PASSWORD}", "password: {{ db_password }}",
        "password = your_password_here", "비밀번호: 영문+숫자 조합 9자 이상", "비밀번호: 1234", "Password: required", "password: string",
        "암호: AES-256 을 쓴다.", "암호 = SHA-256 해시", "암호 : ARIA-256-CBC 운용 방식", "비밀번호 변경일: 2026-12-29", "비밀번호 문의: 02-0000-0000",
        "password = os.environ['DB_PASSWORD']", "password=getPassword()", "비밀번호 문의처: help@example.test", "비밀번호 = https://wiki.example.test/pw 참고",
        "AWS 접근키는 AKIA 로 시작하는 20자이다.", f"예시: AKIA{_letters(rng, upper, 9)}EXAMPLE", f"부품 번호 {_letters(rng, upper, 20)}",
        "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----", f"-----BEGIN CERTIFICATE-----\n{_pem_body(rng, chr(10))}\n-----END CERTIFICATE-----",
        f"-----BEGIN PUBLIC KEY-----\n{_pem_body(rng, chr(10))}\n-----END PUBLIC KEY-----", "data:image/png;base64," + base64.b64encode(rng.randbytes(900)).decode("ascii"),
        f"sha256: {_letters(rng, '0123456789abcdef', 64)}", f"문서 번호 {_letters(rng, '0123456789abcdef', 8)}-{_letters(rng, '0123456789abcdef', 4)}",
        "JWT 는 머리.본문.서명 세 조각을 점으로 잇는다.", f"eyJ{_letters(rng, string.ascii_letters, 20)}.{_letters(rng, string.ascii_letters, 20)}.{_letters(rng, string.ascii_letters, 20)}",
        '"private_key": "여기에 키를 붙여 넣으세요"', "암호화 방식: 서버에서 정함", "비밀번호 유효기간: 90일", "비밀번호 오류 횟수 = 5회",
    ]
    return forms[number % len(forms)]


#------------------------------------------------------------------
# 표본 500건
# -out: samples:list = [{'text', 'value'(없으면 ''), 'type'(없으면 ''), 'format': 'txt'|'docx'|'hwpx'|'short'}]
#------------------------------------------------------------------
def make_samples(seed=None) -> list:
    rng = random.Random(seed)
    formats = ["txt", "docx", "hwpx", "short"]
    samples:list = []
    for kind, count in TYPE_COUNTS.items():
        for number in range(count):
            text, value = make_secret(rng, kind=kind, number=number)
            samples.append({"text": text, "value": value, "type": kind, "format": formats[number % 4]})
    for number in range(300):
        samples.append({"text": make_negative(rng, number=number), "value": "", "type": "", "format": formats[(number + number // 40) % 4]})
    return samples


def lines_of(sample:dict) -> list:
    if sample["format"] == "short":
        return [sample["text"]]
    return ["서버 이관 작업 메모"] + FILLER + sample["text"].split("\n") + ["끝."]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="표본을 만들 폴더 (저장소 밖)")
    out_dir = parser.parse_args().out
    os.makedirs(out_dir, exist_ok=True)
    manifest:list = []
    all_samples = make_samples()
    for index, sample in enumerate(all_samples):
        extension = "txt" if sample["format"] == "short" else sample["format"]
        path = os.path.join(out_dir, f"{index:03d}.{extension}")
        lines = lines_of(sample)
        if extension == "txt":
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write("\n".join(lines))
        else:
            {"docx": write_docx, "hwpx": write_hwpx}[extension](path, "", lines, "")
        manifest.append({"path": path, "format": sample["format"], "positive": bool(sample["value"]), "type": sample["type"]})
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as json_file:
        json.dump(manifest, json_file, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "values.txt"), "w", encoding="utf-8") as value_file:
        value_file.write("\0".join(sample["value"] for sample in all_samples if sample["value"]))
    print(f"*표본 {len(manifest)}건: {out_dir}")
