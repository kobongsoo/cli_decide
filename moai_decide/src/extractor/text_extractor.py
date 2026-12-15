#----------------------------------------------------------------------
# 텍스트 추출 로직 — Struct-DocParse-OCR-rust 파싱 결과에서 텍스트 수집
# - 실행 : from src.extractor.text_extractor import extract_text
# - 출처 : cli_decide/doc/design.md 5-1절 (문서 처리)
#----------------------------------------------------------------------
# 동작 흐름:
#   1) 파싱 결과(dict)에서 블록 단위로 텍스트를 수집한다.
#   2) 블록 type별로 라벨을 붙여 모은다 (heading, paragraph, list_item 등).
#   3) legacy 형식(format="legacy")이면 raw_text를 그대로 사용한다.
#   4) 스캔 PDF(OCR 블록)인 경우 OCR 결과를 텍스트로 사용한다.
#----------------------------------------------------------------------
# 블록 type 목록 (Struct-DocParse-OCR-rust README 참조):
#   heading      — 제목
#   paragraph    — 문단
#   list_item    — 목록 항목
#   table        — 표
#   caption      — 그림/표 설명
#   code         — 코드 블록
#   header       — 머리글
#   footer       — 꼬리말
#   page_number  — 쪽 번호
#   toc          — 목차
#   note         — 메모/주석
#----------------------------------------------------------------------

from typing import Dict, List, Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# LLM 입력에 포함할 블록 type 목록
# (header, footer, page_number, toc 같은 장식 요소는 제외)
_INCLUDE_BLOCK_TYPES = {
    "heading",       # 제목 — 문서 구조 파악에 중요
    "paragraph",     # 문단 — 핵심 내용
    "list_item",     # 목록 항목 — 핵심 내용
    "table",         # 표 — 데이터 포함 가능
    "caption",       # 그림/표 설명 — 문맥 파악에 도움
    "code",          # 코드 블록 — 기술 문서일 수 있음
    "note",          # 메모/주석 — 추가 문맥
}

# 제외할 블록 type 목록 (장식 요소)
_EXCLUDE_BLOCK_TYPES = {
    "header",        # 머리글 — 반복되는 장식
    "footer",        # 꼬리말 — 반복되는 장식
    "page_number",   # 쪽 번호 — 장식
    "toc",           # 목차 — 구조만, 내용 없음
}


#------------------------------------------------------------------
# 파싱 결과에서 텍스트를 추출한다.
# -in : doc = Struct-DocParse-OCR-rust 파싱 결과 dict
# -in : max_chars = 최대 글자 수 (LLM 입력 제한, 0이면 제한 없음)
# -option : max_pages = 앞에서부터 이 쪽 수까지만 사용 (0이면 제한 없음, [bong][2026-12-09] 추가)
#           => 블록의 'page' 값(0부터 시작)이 max_pages 이상이면 건너뜀. legacy 형식은 쪽 구분이 없어 적용 안 됨.
# -out: Tuple[str, Dict] = (추출된 텍스트, 추출 통계 dict)
#
# 추출 통계 dict:
#   {
#     "total_blocks": 전체 블록 수,
#     "included_blocks": 텍스트로 포함된 블록 수,
#     "excluded_blocks": 제외된 블록 수,
#     "format": "structured" | "legacy",
#     "title": "문서 제목",
#     "char_count": 추출된 글자 수,
#     "truncated": True면 max_chars로 잘림
#   }
#----------------------------------------------------------------------
def extract_text(
    doc:dict,
    max_chars:int = 1500,
    max_pages:int = 0,
) -> Tuple[str, Dict]:
    """파싱 결과에서 텍스트를 추출한다."""
    assert doc is not None, "doc is None"

    # 파싱 결과에서 기본 정보 추출
    doc_format:str = doc.get("format", "unknown")     # "structured" 또는 "legacy"
    title:str = doc.get("title", "")                   # 문서 제목
    blocks:list = doc.get("blocks", [])                # 블록 목록
    raw_text:str = doc.get("raw_text", "")             # legacy 형식의 평문

    # 통계 변수 초기화
    total_blocks:int = len(blocks)
    included_blocks:int = 0
    excluded_blocks:int = 0
    text_parts:List[str] = []  # 수집한 텍스트 조각들
    used_pages:set = set()     # [bong][2026-12-09] 실제로 글을 가져온 쪽 번호 모음 (pages_processed 계산용)
    skipped_page_blocks:int = 0   # [bong][2026-12-09] max_pages 를 넘어서 건너뛴 블록 수

    #==============================================================
    # 1) legacy 형식이면 raw_text를 그대로 사용
    #    (hwp, ppt, xls, txt, csv 등 — 블록 구조 없는 평문)
    #==============================================================
    if doc_format == "legacy":
        text = raw_text.strip()
        if max_chars > 0 and len(text) > max_chars:
            text = text[:max_chars]
            truncated = True
        else:
            truncated = False

        stats = {
            "total_blocks": 0,           # legacy는 블록 없음
            "included_blocks": 0,
            "excluded_blocks": 0,
            "format": "legacy",
            "title": title,
            "char_count": len(text),
            "truncated": truncated,
        }
        return text, stats

    #==============================================================
    # 2) structured 형식이면 블록 단위로 텍스트 수집
    #==============================================================
    for block in blocks:
        block_type:str = block.get("type", "paragraph")  # 블록 종류
        block_text:str = block.get("text", "").strip()    # 블록 텍스트
        block_page:int = block.get("page", 0)             # 블록이 있는 쪽 번호 (0부터)

        # [bong][2026-12-09] max_pages 적용 (M1) => 예전에는 요청 옵션 max_pages 를 받기만 하고 쓰지 않았다.
        if max_pages > 0 and block_page >= max_pages:
            skipped_page_blocks += 1
            continue

        # 텍스트가 없으면 건너뜀
        if not block_text:
            excluded_blocks += 1
            continue

        # 포함할 type인지 확인
        is_included = block_type in _INCLUDE_BLOCK_TYPES

        # 제외할 type인지 확인
        is_excluded = block_type in _EXCLUDE_BLOCK_TYPES

        if is_included:
            # 포함: 텍스트를 수집 목록에 추가
            # 제목 블록은 대문자로 감싸서 구분 (LLM이 구조를 잘 파악하도록)
            if block_type == "heading":
                text_parts.append(f"\n## {block_text}\n")
            else:
                text_parts.append(block_text)

            included_blocks += 1
            used_pages.add(block_page)

        elif is_excluded:
            # 제외: 장식 요소는 건너뜀
            excluded_blocks += 1

        else:
            # 알 수 없는 type도 포함 (안전하게)
            text_parts.append(block_text)
            included_blocks += 1
            used_pages.add(block_page)

    # 수집한 텍스트 조각들을 합침
    full_text = "\n".join(text_parts).strip()

    #==============================================================
    # 3) 스캔 PDF인 경우 (블록에 source="ocr" 또는 "ocr_fix"가 있음)
    #    OCR 결과가 텍스트로 Already 포함되어 있으므로 추가 처리 불필요.
    #    단, OCR 결과가 비어 있으면 빈 텍스트 반환 (VLM으로 처리해야 함)
    #==============================================================
    has_ocr_blocks = any(
        block.get("source") in ("ocr", "ocr_fix")
        for block in blocks
    )

    # max_chars 제한 적용
    truncated = False
    if max_chars > 0 and len(full_text) > max_chars:
        full_text = full_text[:max_chars]
        truncated = True

    # 통계 반환
    stats = {
        "total_blocks": total_blocks,
        "included_blocks": included_blocks,
        "excluded_blocks": excluded_blocks,
        "format": doc_format,
        "title": title,
        "char_count": len(full_text),
        "truncated": truncated,
        "has_ocr_blocks": has_ocr_blocks,  # OCR 블록이 있는지 (스캔 PDF 판단)
        "pages": len(used_pages),                      # [bong][2026-12-09] 글을 가져온 쪽 수 (응답 pages_processed 에 쓰임, 예전에는 항상 0)
        "skipped_page_blocks": skipped_page_blocks,    # [bong][2026-12-09] max_pages 로 건너뛴 블록 수
    }

    return full_text, stats


#------------------------------------------------------------------
# 파싱 결과에서 텍스트가 충분히 추출되었는지 판단한다.
# (스캔 PDF는 텍스트 블록이 거의 없어서 VLM으로 처리해야 함)
# -in : doc = 파싱 결과 dict
# -out: bool = True면 텍스트 충분, False면 VLM 처리 필요
#----------------------------------------------------------------------
def has_sufficient_text(doc:dict, min_chars:int = 100) -> bool:
    """텍스트가 충분히 추출되었는지 판단한다."""
    assert doc is not None, "doc is None"

    # legacy 형식이면 raw_text 확인
    if doc.get("format") == "legacy":
        raw_text = doc.get("raw_text", "").strip()
        return len(raw_text) >= min_chars

    # structured 형식이면 블록 텍스트 확인
    blocks = doc.get("blocks", [])
    total_chars = 0
    for block in blocks:
        block_type = block.get("type", "")
        # 포함할 type의 텍스트만 집계
        if block_type in _INCLUDE_BLOCK_TYPES:
            total_chars += len(block.get("text", "").strip())

    return total_chars >= min_chars