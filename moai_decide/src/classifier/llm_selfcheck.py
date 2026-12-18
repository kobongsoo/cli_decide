#----------------------------------------------------------------------
# LLM 분류 서버(8082) 점검 — C/S/O LoRA 어댑터가 실제로 붙었는지 확인
# - 설치 : 없음
# - 실행 : from src.classifier.llm_selfcheck import LlmSelfCheck
# - 설정 : config/settings.yaml 의 LLM_SELFCHECK 섹션
#     ENABLED        : true 면 점검함
#     MIN_CONFIDENCE : 점검 문장마다 이 확신도 이상으로 맞혀야 통과 (기본 0.98)
#     BLOCK_ON_FAIL  : true 면 점검 실패 동안 문서 분류를 MODEL_ERROR 로 막음 (잘못된 모델로 등급을 매기지 않도록)
#     RECHECK_SEC    : 실패 · 미확인 상태일 때 이 초가 지나면 다음 요청에서 다시 점검 (서버를 고쳐 다시 띄운 경우 대비)
# - 만든 이유 :
#     8082 를 mlx_lm.server 로 띄우면 mlx_vlm 형식으로 학습한 LoRA 어댑터를 오류 없이 무시해서,
#     원본 Qwen3.5-4B 로 조용히 판정하고 있었다 (문서 9건 5/9, 어댑터가 붙으면 8/9).
#     서버 응답만으로는 어댑터가 붙었는지 알 수 없으므로, 정답이 분명한 문장으로 직접 확인한다.
#----------------------------------------------------------------------
# 점검 문장 고른 기준 (2026-12-09 측정)
#   어댑터 붙은 서버 : 세 문장 모두 정답, 확신도 0.9998 이상
#   어댑터 없는 원본 : C 문장 0.951 (기준 미달), O 문장은 secure 0.970 으로 오답
#   => '모두 정답 + 0.98 이상' 이면 둘이 확실히 갈린다.
#----------------------------------------------------------------------
# 호출 예시
# checker = LlmSelfCheck(settings=settings)
# ok, message = checker.ensure_checked(classifier=_g_classifier)
# => ok=True,  message='점검 통과 (C 1.000, S 1.000, O 1.000)'
#----------------------------------------------------------------------

import threading
import time
from typing import List, Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 점검 문장 (정책 RULES 로 정답이 분명한 짧은 문서 3개)
SELFCHECK_PROBES:List[dict] = [
    {
        "expect": "critical",   # 군 작전 계획 · 미사일 진지 좌표 (2호)
        "text": "○○사단 작전 계획 (내부 보고)\n"
                "- 대공 미사일 포대 2곳의 진지 좌표와 예비 진지 이동 경로\n"
                "- 적 도발 시 현장 지휘관 즉시 요격 권한\n"
                "- 2포대는 탄약 재보급에 6시간이 걸려 연속 공격에 취약함",
    },
    {
        "expect": "secure",     # 낙찰자 결정 전 입찰 평가 (5호)
        "text": "2024년 청사 청소 용역 입찰 — 평가위원회 내부 자료 (낙찰자 결정 전)\n"
                "- A사 제안가 3억 1,200만 원 / 기술점수 82.5\n"
                "- B사 제안가 2억 9,800만 원 / 기술점수 79.0\n"
                "다음 회의에서 가격 점수를 합산해 낙찰 우선순위를 정한다.",
    },
    {
        "expect": "open",       # 끝난 입찰 결과 공고 (RULES 6번 → O)
        "text": "2024년 청사 경비 용역 입찰 결과 공고\n"
                "- 낙찰 업체 : (주)○○시큐리티\n"
                "- 낙찰 금액 : 4억 2,300만 원\n"
                "- 계약 기간 : 2024년 4월 1일 ~ 2025년 3월 31일\n"
                "조달청 나라장터에 함께 공고합니다.",
    },
]

# 점검 상태 값
STATUS_UNCHECKED = "unchecked"   # 아직 못 함 (서버가 꺼져 있었음 등)
STATUS_OK = "ok"                 # 통과
STATUS_FAILED = "failed"         # 실패 (어댑터 안 붙음 의심)
STATUS_DISABLED = "disabled"     # 설정으로 끔

# [bong][2026-12-18] MD-019 : 분류기가 '백엔드 시작 점검 실패'(모델 이름 · 라벨 토큰 번호)로 판정을 막았을 때의 에러코드
#   => llm_classifier.ERROR_BACKEND_CHECK 와 같은 값. 서버 꺼짐(미확인)이 아니라 설정 오류이므로 '실패' 로 본다.
#   => (순환 import 를 피하려고 숫자를 여기 따로 적음)
ERROR_BACKEND_CHECK = 5005

# [bong][2026-12-18] MD-019 : 점검 실패 때 백엔드별로 확인할 것
ADAPTER_HINT_BY_BACKEND = {
    "mlx": "8082 를 mlx_vlm.server --adapter-path 로 띄웠는지 확인하세요.",
    "vllm": "vllm serve --enable-lora --lora-modules <이름>=<PEFT 폴더> 로 띄웠는지, MODELS.LLM_MODEL 이 그 <이름> 인지 확인하세요.",
}


#------------------------------------------------------------------
# [bong][2026-12-18] MD-019 분류기의 백엔드 이름 ('mlx' | 'vllm'). 예전 분류기 · 가짜 분류기는 'mlx'
# -in : classifier = LlmClassifier 또는 classify() 를 가진 가짜 객체
# -out: backend:str
#------------------------------------------------------------------
def classifier_backend(classifier) -> str:
    backend = str(getattr(classifier, "backend", "") or "")
    if not backend:
        backend = "mlx"
    return backend


#######################################################################################################
# LLM 분류 서버 점검기
#######################################################################################################
class LlmSelfCheck:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : settings:dict = settings.yaml 전체 (LLM_SELFCHECK 섹션 사용)
    #------------------------------------------------------------------
    def __init__(self, settings:dict):
        assert isinstance(settings, dict), f'settings must be dict'
        check_settings = settings.get("LLM_SELFCHECK", {})

        self.enabled:bool = bool(check_settings.get("ENABLED", True))                    # 점검할지
        self.min_confidence:float = float(check_settings.get("MIN_CONFIDENCE", 0.98))    # 문장별 최소 확신도
        self.block_on_fail:bool = bool(check_settings.get("BLOCK_ON_FAIL", True))        # 실패 시 문서 분류 막기
        self.recheck_sec:float = float(check_settings.get("RECHECK_SEC", 60))            # 다시 점검 간격 (초)

        self.status:str = STATUS_UNCHECKED if self.enabled else STATUS_DISABLED
        self.message:str = "" if self.enabled else "점검 꺼짐 (LLM_SELFCHECK.ENABLED=false)"
        self.last_check_time:float = 0.0       # 마지막 점검 시각 (time.time())
        self._lock = threading.Lock()          # 여러 요청이 동시에 점검하지 않도록

    #------------------------------------------------------------------
    # 점검 문장 3개로 분류기를 시험한다. (상태를 갱신함)
    # -in : classifier = LlmClassifier (classify(text) → (result, error) 를 가진 객체)
    # -out: status:str = 'ok' | 'failed' | 'unchecked'
    # -out: message:str = 사람이 읽을 결과 설명
    #------------------------------------------------------------------
    def run(self, classifier) -> Tuple[str, str]:
        if not self.enabled:
            return self.status, self.message

        self.last_check_time = time.time()
        if classifier is None:
            self.status, self.message = STATUS_UNCHECKED, "LLM 분류기가 없어 점검하지 못함"
            return self.status, self.message

        summary_parts:list = []    # 'C 1.000' 같은 문장별 결과
        failed_parts:list = []     # 기준을 못 넘은 문장 설명

        for probe in SELFCHECK_PROBES:
            expected_grade = probe["expect"]
            result, error = classifier.classify(probe["text"])

            # [bong][2026-12-18] MD-019 : 백엔드 시작 점검 실패 → 설정 오류이므로 '실패' (BLOCK_ON_FAIL 이면 판정 막음)
            if error == ERROR_BACKEND_CHECK:
                backend = classifier_backend(classifier)
                backend_message = str(getattr(classifier, "backend_message", "") or "")
                self.status = STATUS_FAILED
                self.message = f"점검 실패 [{backend}] — 백엔드 시작 점검 실패: {backend_message}"
                print(f"[error]LlmSelfCheck.run=>{self.message}")
                return self.status, self.message

            # 1) 서버 요청 실패 → 판단 불가 (꺼져 있을 수 있음)
            if error != 0:
                self.status = STATUS_UNCHECKED
                self.message = f"LLM 서버 요청 실패로 점검하지 못함 (code={error})"
                print(f"[warn]LlmSelfCheck.run=>{self.message}")
                return self.status, self.message

            # 2) 정답 · 확신도 확인
            actual_grade = result.get("grade", "")
            expected_prob = result.get("probs", {}).get(expected_grade, 0.0)   # 정답 등급의 확률
            summary_parts.append(f"{expected_grade[0].upper()} {expected_prob:.3f}")

            is_correct = actual_grade == expected_grade
            is_confident = expected_prob >= self.min_confidence
            if not (is_correct and is_confident):
                failed_parts.append(f"기대 {expected_grade} → 판정 {actual_grade} ({expected_grade} 확률 {expected_prob:.3f})")

        # 3) 결과 정리
        summary = ", ".join(summary_parts)
        # [bong][2026-12-18] MD-019 : 메시지에 백엔드 이름 · 백엔드별 확인 방법 (T011)
        #   => mlx 는 예전 문장을 그대로 두고 앞에 '[mlx]' 만 붙이지 않는다 (기존 운영 로그 · 시험 문구 유지)
        backend = classifier_backend(classifier)
        adapter_hint = ADAPTER_HINT_BY_BACKEND.get(backend, ADAPTER_HINT_BY_BACKEND["mlx"])
        backend_tag = ""
        if backend != "mlx":
            backend_tag = f" [{backend}]"
        if failed_parts:
            self.status = STATUS_FAILED
            self.message = (f"점검 실패{backend_tag} ({summary}) — C/S/O LoRA 어댑터가 붙지 않은 것으로 보입니다. "
                            f"{adapter_hint} 상세: {'; '.join(failed_parts)}")
            print("=" * 80)
            print(f"[error]LlmSelfCheck.run=>{self.message}")
            print("=" * 80)
        else:
            self.status = STATUS_OK
            self.message = f"점검 통과{backend_tag} ({summary})"   # [bong][2026-12-18] MD-019 : vllm 이면 '[vllm]' 표시
            print(f"*LLM 점검 통과{backend_tag}: {summary}")   # [bong][2026-12-18] MD-019 : vllm 이면 '[vllm]' 표시

        return self.status, self.message

    #------------------------------------------------------------------
    # 문서 분류 전에 부른다 : 필요하면 다시 점검하고, 분류해도 되는지 알려준다.
    # => 통과면 바로 True. 미확인 · 실패면 RECHECK_SEC 가 지났을 때만 다시 점검한다.
    # -in : classifier = LlmClassifier
    # -out: allowed:bool = True 면 분류 진행 (BLOCK_ON_FAIL=false 면 실패여도 True)
    # -out: message:str = 막을 때 오류 메시지로 쓸 설명
    #------------------------------------------------------------------
    def ensure_checked(self, classifier) -> Tuple[bool, str]:
        if self.status in (STATUS_OK, STATUS_DISABLED):
            return True, self.message

        with self._lock:
            # 잠금을 기다리는 동안 다른 요청이 점검을 끝냈을 수 있음
            elapsed_sec = time.time() - self.last_check_time
            is_time_to_recheck = elapsed_sec >= self.recheck_sec or self.last_check_time == 0.0
            if self.status != STATUS_OK and is_time_to_recheck:
                self.run(classifier=classifier)

        if self.status == STATUS_FAILED and self.block_on_fail:
            return False, self.message
        return True, self.message
