#----------------------------------------------------------------------
# 원본 지문 계산 (MD-027) — 글 → 정규화 → 7글자 조각(shingle) → 키 있는 해시 표본(스케치) → 겹침 비율
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.policy.fingerprint import make_sketch, FingerprintIndex
# - 출처 : cli_decide/specs/MD-027-source-fingerprint (plan Phase 0 결정 1 ~ 3)
#          참고 : Broder 1997 "On the resemblance and containment of documents" 의 'mod m' 표본 (조각 해시 중 m 의 배수만 남김)
#----------------------------------------------------------------------
# 왜 MinHash · LSH 가 아닌가 (plan 에서 바꾼 점) :
#   => 발췌본(원본 12,000자 중 1,000자)은 Jaccard 가 0.08 쯤이라 MinHash 서명 128개 중 겹치는 칸이 10개뿐이고,
#      LSH 밴드(4칸이 모두 같아야 후보)에는 거의 걸리지 않는다. 우리가 꼭 잡아야 할 문서를 놓친다.
#   => 여기서는 조각마다 '표본에 넣을지'를 조각 글만 보고 정한다(1/SAMPLE_MODULUS). 원본과 새 문서가 같은 조각을 가지면
#      둘 다 넣거나 둘 다 빼므로, 두 문서 길이가 많이 달라도 표본끼리의 겹침이 전체의 겹침과 같은 비율이 된다.
#
# 왜 키 있는 해시인가 :
#   => 짧은 글자 조각은 가짓수가 적어 그냥 sha256 이면 후보 글을 넣어 보며 맞힐 수 있다(사전 대입).
#   => blake2b 키 해시를 쓰고 키는 DB 밖(환경변수)에 둔다. DB 만 유출되면 조각을 맞혀 볼 수 없다.
#      (키까지 함께 유출되면 사전 대입이 가능하다 — 사용설명서에 적음)
#
# 이 모듈은 글을 저장 · 출력하지 않는다. 밖으로 나가는 것은 해시 숫자와 개수뿐이다.
#----------------------------------------------------------------------
# 호출 예시
# key = derive_key("env 에서 읽은 비밀값")
# source = make_sketch(text=원본글, key=key)
# index = FingerprintIndex()
# index.add("fp_1", source.hashes); index.build()
# matches = index.query(make_sketch(text=새글, key=key).hashes)
# => [{"id": "fp_1", "containment": 0.71, "jaccard": 0.48}]
#----------------------------------------------------------------------

import hashlib
import hmac
import os
import re
import sys
import unicodedata
import zlib
from array import array
from bisect import bisect_left
from collections import Counter
from typing import Dict, List, NamedTuple, Tuple

import yaml   # pip install PyYAML

# 전역 변수들 선언
#----------------------------------------------------------------------
NORMALIZE_VERSION = 1          # 정규화 규칙 판 (규칙을 바꾸면 올림 → 옛 지문은 다시 등록해야 함)
DEFAULT_SHINGLE_CHARS = 7      # 조각 하나의 글자 수 (5 는 무관한 글끼리도 우연히 많이 겹쳐 7 로 — plan Phase 0 결정 1)
DEFAULT_SAMPLE_MODULUS = 4     # 조각 4개 중 1개꼴로 표본에 넣음 (작을수록 정확 · 느림 · 저장 큼)
HASH_BYTES = 6                 # 저장하는 해시 크기 (48비트 — 아래 색인을 만들 때 지문 번호 16비트와 한 숫자로 묶어 정렬하려고)
INDEX_DOC_BITS = 16            # 색인에서 지문 번호가 쓰는 비트 수
MAX_INDEX_DOCS = 1 << INDEX_DOC_BITS   # 색인에 넣을 수 있는 지문 수 (65,536)
INDEX_DOC_MASK = MAX_INDEX_DOCS - 1
BYTES_PER_CHAR = 4             # utf-32 한 글자 바이트 수 (글자 위치 = 바이트 위치 / 4 로 바로 계산하려고 utf-32 를 씀)
MIN_SECRET_LENGTH = 16         # 해시 비밀값 최소 글자 수
KEY_CONTEXT = b"moai-decide/MD-027/fingerprint-key/v1"      # 같은 비밀값을 다른 곳에 써도 키가 달라지게
KEY_CHECK_CONTEXT = b"moai-decide/MD-027/key-check/v1"      # 키가 바뀌었는지 확인할 값 만들 때

# 글자(한글 · 영문 · 한자 …)와 숫자가 아닌 것 모두 : 공백 · 줄바꿈 · 표 선(|) · 글머리표 · 문장부호 · 밑줄
_NON_TEXT_PATTERN = re.compile(r"[\W_]+")


#------------------------------------------------------------------
# 글 하나의 지문 (해시 숫자와 개수만)
#------------------------------------------------------------------
class Sketch(NamedTuple):
    hashes:array         # 표본 해시 (array('Q'), 작은 순, 중복 없음)
    shingle_count:int    # 공통 문구를 뺀 서로 다른 조각 수 (표본이 아닌 전체)
    char_count:int       # 정규화한 글자 수 (공통 문구 포함)
    body_count:int       # 공통 문구를 뺀 조각 자리 수 (≒ 공통 문구를 뺀 글자 수)


#------------------------------------------------------------------
# 비밀값 → 해시 키 32바이트
# -in : secret:str = 환경변수 MOAI_FINGERPRINT_KEY 값 (16자 이상, 권장 openssl rand -hex 32)
#------------------------------------------------------------------
def derive_key(secret:str) -> bytes:
    assert secret, f'secret is empty'
    assert len(secret) >= MIN_SECRET_LENGTH, f'secret is too short'
    return hmac.new(secret.encode("utf-8"), KEY_CONTEXT, hashlib.sha256).digest()


#------------------------------------------------------------------
# DB 에 적어 둘 '키 확인값' => 키가 바뀌면 옛 지문과 하나도 안 맞으므로, 조용히 놓치지 않고 알아채려고
# -out: check:str = 16진수 32자 (이 값으로 키를 거꾸로 알 수는 없음)
#------------------------------------------------------------------
def key_check_value(key:bytes) -> str:
    return hmac.new(key, KEY_CHECK_CONTEXT, hashlib.sha256).hexdigest()[:32]


#------------------------------------------------------------------
# 정규화 : 띄어쓰기 · 줄바꿈 · 표 선 · 문장부호가 달라도 같은 글로 보이게
#   1) NFKC : 자모가 풀린 한글(맥 NFD) · 전각 숫자를 보통 글자로   2) 소문자   3) 글자 · 숫자만 남김 (숫자는 그대로)
# -in : text:str = '제1조 (목적)\n| 단가 | 1,000 |'
# -out: normalized:str = '제1조목적단가1000'
#------------------------------------------------------------------
def normalize_text(text:str) -> str:
    composed_text = unicodedata.normalize("NFKC", text or "")
    lowered_text = composed_text.lower()
    return _NON_TEXT_PATTERN.sub("", lowered_text)


#------------------------------------------------------------------
# 정규화한 글을 한 글자씩 밀며 자른 조각 목록 (자리마다 하나, 중복 있음)
#   => 조각은 utf-32 바이트로 자른다 : 조각마다 다시 인코딩하지 않아 3만 자에서 빠르다
# -in : normalized:str = 'abcdefgh', shingle_chars:int = 7
# -out: pieces:list = [b'abcdefg', b'bcdefgh'] (utf-32 바이트)
#------------------------------------------------------------------
def shingle_list(normalized:str, shingle_chars:int = DEFAULT_SHINGLE_CHARS) -> list:
    assert shingle_chars > 0, f'shingle_chars is wrong'
    encoded = normalized.encode("utf-32-le", "surrogatepass")   # 깨진 글자(짝 없는 서로게이트)가 있어도 멈추지 않게
    piece_bytes = shingle_chars * BYTES_PER_CHAR
    last_start = len(encoded) - piece_bytes
    pieces:list = []
    for start in range(0, last_start + 1, BYTES_PER_CHAR):
        pieces.append(encoded[start:start + piece_bytes])
    return pieces


#------------------------------------------------------------------
# 공통 문구 목록 → 뺄 조각 집합 (문구마다 따로 자름 — 문구 사이를 잇는 조각은 만들지 않음)
# -in : phrases:list = ['귀 기관의 무궁한 발전을 기원합니다.', …]
#------------------------------------------------------------------
def boilerplate_shingles(phrases:list, shingle_chars:int = DEFAULT_SHINGLE_CHARS) -> frozenset:
    collected:set = set()
    for phrase in phrases or []:
        collected.update(shingle_list(normalized=normalize_text(str(phrase)), shingle_chars=shingle_chars))
    return frozenset(collected)


#------------------------------------------------------------------
# 공통 문구 파일(YAML)을 읽는다.
# -in : path:str = 'config/fingerprint_boilerplate.yaml' ({PHRASES: [문장, …]})
# -out: phrases:list · error:str ('' 이면 성공)
#------------------------------------------------------------------
def load_boilerplate(path:str) -> Tuple[list, str]:
    if not path or not os.path.isfile(path):
        return [], f"공통 문구 파일 없음: {path}"
    try:
        with open(path, "r", encoding="utf-8") as yaml_file:
            data = yaml.safe_load(yaml_file) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        return [], f"공통 문구 파일을 읽지 못함: {type(e).__name__}"
    phrases = data.get("PHRASES") if isinstance(data, dict) else None
    if not isinstance(phrases, list):
        return [], "공통 문구 파일에 PHRASES 목록이 없음"
    return [str(phrase) for phrase in phrases if phrase], ""


#------------------------------------------------------------------
# 글 하나의 지문을 만든다.
# -in : text:str = 전체 글 (자르지 않은 글)
# -in : key:bytes = derive_key() 결과
# -option : boilerplate:frozenset = boilerplate_shingles() 결과 (등록 · 조회 모두 같은 것을 뺌)
# -option : shingle_chars · sample_modulus = 설정값 (등록 때와 조회 때가 같아야 함)
# -out: sketch:Sketch
#------------------------------------------------------------------
def make_sketch(text:str, key:bytes, boilerplate:frozenset = frozenset(),
                shingle_chars:int = DEFAULT_SHINGLE_CHARS, sample_modulus:int = DEFAULT_SAMPLE_MODULUS) -> Sketch:
    assert key, f'key is empty'
    assert sample_modulus > 0, f'sample_modulus is wrong'

    # 1) 정규화 → 조각 → 공통 문구 빼기
    normalized = normalize_text(text)
    pieces = shingle_list(normalized=normalized, shingle_chars=shingle_chars)
    unique_pieces = set(pieces)
    body_count = len(pieces)
    if boilerplate:
        unique_pieces -= boilerplate
        body_count = 0
        for piece in pieces:
            if piece in unique_pieces:
                body_count += 1

    # 2) 표본 조각만 키 있는 해시로 (느린 해시를 1/SAMPLE_MODULUS 만 계산)
    #   => 표본에 넣을지는 조각 글만 보고 정하므로 어느 문서에서든 답이 같다 (겹침 추정이 맞는 까닭)
    #   => crc32 는 '고르기'에만 쓰는 빠른 값이고 저장하지 않는다. 저장하는 값은 키 있는 해시(blake2b)다.
    hash_values:set = set()
    crc32 = zlib.crc32                  # 반복문 안 이름 찾기를 줄이려고 지역 변수로
    blake2b = hashlib.blake2b
    for piece in unique_pieces:
        if crc32(piece) % sample_modulus == 0:
            digest = blake2b(piece, digest_size=HASH_BYTES, key=key).digest()
            hash_values.add(int.from_bytes(digest, "little"))

    return Sketch(hashes=array("Q", sorted(hash_values)), shingle_count=len(unique_pieces),
                  char_count=len(normalized), body_count=body_count)


#------------------------------------------------------------------
# 표본 해시 두 묶음의 포함률 · Jaccard 추정
#   포함률(containment) = 새 문서 조각 중 원본에도 있는 비율   → 판정에 씀 (발췌본도 높음)
#   Jaccard            = 겹치는 조각 / 둘 중 하나에라도 있는 조각 → 참고
# -in : new_count · source_count:int = 새 문서 · 원본의 표본 해시 수, matched:int = 겹친 표본 수
# -out: (containment, jaccard) = (0.71, 0.48)
#------------------------------------------------------------------
def overlap_ratios(new_count:int, source_count:int, matched:int) -> Tuple[float, float]:
    if new_count <= 0:
        return 0.0, 0.0
    containment = matched / new_count
    union_count = new_count + source_count - matched
    jaccard = matched / union_count if union_count > 0 else 0.0
    return containment, jaccard


def compare_sketches(new_sketch:Sketch, source_hashes) -> Tuple[float, float]:
    matched = len(set(new_sketch.hashes).intersection(source_hashes))
    return overlap_ratios(new_count=len(new_sketch.hashes), source_count=len(source_hashes), matched=matched)


#------------------------------------------------------------------
# 표본 없이 정확히 계산한 포함률 · Jaccard (시험 · 측정에서 추정 오차를 재는 기준값)
#------------------------------------------------------------------
def exact_ratios(new_text:str, source_text:str, boilerplate:frozenset = frozenset(),
                 shingle_chars:int = DEFAULT_SHINGLE_CHARS) -> Tuple[float, float]:
    new_pieces = set(shingle_list(normalize_text(new_text), shingle_chars)) - boilerplate
    source_pieces = set(shingle_list(normalize_text(source_text), shingle_chars)) - boilerplate
    matched = len(new_pieces & source_pieces)
    return overlap_ratios(new_count=len(new_pieces), source_count=len(source_pieces), matched=matched)


#------------------------------------------------------------------
# DB 칸(BLOB) ↔ 해시 배열 (8바이트 작은 끝 순서 정수의 나열)
#------------------------------------------------------------------
def hashes_to_blob(hashes:array) -> bytes:
    stored = array("Q", hashes)
    if sys.byteorder != "little":
        stored.byteswap()   # 다른 컴퓨터로 DB 를 옮겨도 같은 값이 되게
    return stored.tobytes()


def blob_to_hashes(blob:bytes) -> array:
    hashes = array("Q")
    hashes.frombytes(blob)   # 길이가 8의 배수가 아니면 ValueError (깨진 DB → 부르는 쪽이 기능을 끔)
    if sys.byteorder != "little":
        hashes.byteswap()
    return hashes


#######################################################################################################
# 메모리 색인 : 해시마다 '그 해시를 가진 지문 번호들'을 이어 붙여 둔 배열 (책 뒤의 찾아보기와 같은 모양)
#   => 새 문서의 표본 해시마다 이진 탐색 → 지문별로 겹친 수를 센다. 후보를 추리는 단계(LSH)가 없어 놓치지 않는다.
#   => 지문 1,000개 × 12,000자면 약 190만 항목 = 25MB 안쪽. 만든 뒤에는 고치지 않는다(바뀌면 새로 만들어 통째로 바꿔 끼움).
#######################################################################################################
class FingerprintIndex:

    def __init__(self):
        self.ids:List[str] = []            # 지문 번호 → 지문 ID
        self.source_counts:List[int] = []  # 지문 번호 → 표본 해시 수
        self.pending = array("Q")          # build 전 모으는 곳 (해시 << 16 | 지문 번호)
        self.hashes = array("Q")           # 서로 다른 해시 (작은 순)
        self.starts = array("L", [0])      # hashes[i] 의 지문 번호들은 doc_numbers[starts[i]:starts[i+1]]
        self.doc_numbers = array("H")      # 지문 번호 (16비트)

    #------------------------------------------------------------------
    # 지문 하나를 더한다. (모두 더한 뒤 build 를 한 번 부름)
    #------------------------------------------------------------------
    def add(self, fingerprint_id:str, hashes):
        doc_number = len(self.ids)
        assert doc_number < MAX_INDEX_DOCS, f'too many fingerprints'
        self.ids.append(fingerprint_id)
        self.source_counts.append(len(hashes))
        for hash_value in hashes:
            self.pending.append((hash_value << INDEX_DOC_BITS) | doc_number)

    #------------------------------------------------------------------
    # 모은 것을 해시 순으로 정렬해 세 배열로 나눈다.
    #------------------------------------------------------------------
    def build(self):
        self.hashes = array("Q")
        self.starts = array("L")
        self.doc_numbers = array("H")
        previous_hash = None
        for entry in sorted(self.pending):
            hash_value = entry >> INDEX_DOC_BITS
            if hash_value != previous_hash:   # 새 해시가 시작되는 자리
                self.hashes.append(hash_value)
                self.starts.append(len(self.doc_numbers))
                previous_hash = hash_value
            self.doc_numbers.append(entry & INDEX_DOC_MASK)
        self.starts.append(len(self.doc_numbers))   # 마지막 해시의 끝
        self.pending = array("Q")

    def __len__(self) -> int:
        return len(self.ids)

    #------------------------------------------------------------------
    # 새 문서와 겹치는 지문을 모두 찾는다.
    # -in : new_hashes = 새 문서 Sketch.hashes (작은 순)
    # -option : min_containment:float = 이 포함률 이상만 (0 이면 하나라도 겹친 것 모두)
    # -out: matches:list = [{'id', 'containment', 'jaccard'}] 포함률 큰 순
    #------------------------------------------------------------------
    def query(self, new_hashes, min_containment:float = 0.0) -> List[Dict]:
        hashes = self.hashes
        hash_count = len(hashes)
        matched_counts = Counter()   # 지문 번호 → 겹친 표본 수 (배열 조각째 세어 빠름)
        position = 0
        for hash_value in new_hashes:   # 작은 순이라 앞에서 찾은 자리 뒤만 보면 됨
            position = bisect_left(hashes, hash_value, position)
            if position == hash_count:
                break
            if hashes[position] == hash_value:
                matched_counts.update(self.doc_numbers[self.starts[position]:self.starts[position + 1]])

        matches:list = []
        for doc_number, matched in matched_counts.items():
            containment, jaccard = overlap_ratios(new_count=len(new_hashes), matched=matched,
                                                  source_count=self.source_counts[doc_number])
            if containment >= min_containment:
                matches.append({"id": self.ids[doc_number], "containment": containment, "jaccard": jaccard})
        return sorted(matches, key=lambda match: (-match["containment"], match["id"]))
