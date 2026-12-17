#!/bin/zsh
#----------------------------------------------------------------------
# moai_decide 분류 서버(FastAPI) 실행 + API 시험 화면 열기 (더블클릭용)
# - 실행 : Finder 에서 이 파일을 더블클릭 (또는 터미널에서 ./start-moai-decide.command)
# - 하는 일 :
#     1) 모델 서버 확인 → 꺼져 있으면 켬
#        - 8085 : VLM (Qwen4 35B, 이미지 분석·판정) → /Volumes/데이터/model/start-server-qwen4.command 를 새 터미널 창에서 실행
#        - 8082 : LLM (Qwen3.5-4B + C/S/O LoRA, 문서 판정) → mlx_vlm.server 를 뒤에서 실행
#     2) 분류 서버 9100 (uvicorn src.server.app:app) 이 꺼져 있으면 켬
#     3) 준비되면 브라우저로 http://127.0.0.1:9100/docs 를 엶
# - 로그 :
#     분류 서버 9100 → /tmp/moai_decide_server.log
#     LLM 서버 8082  → /tmp/moai_decide_llm_8082.log
# - 끄기 : lsof -tiTCP:9100 -sTCP:LISTEN | xargs kill   (8082 는 포트만 바꿔서 같은 방법)
#----------------------------------------------------------------------

#----------------------------------------------------------------------
# 설정값
#----------------------------------------------------------------------
# [bong][2026-12-15] 폴더를 opencode/cli_decide 에서 project/cli_decide 로 옮김
APP_DIR="/Volumes/데이터/project/cli_decide/moai_decide"   # 분류 서버 폴더 (uvicorn 을 여기서 실행해야 src 를 찾음)
APP_PORT=9100                                                       # 분류 서버 포트 (config/settings.yaml SERVER.PORT 와 같게)
#==============================================================
# [bong][2026-12-17] 분류 서버를 시스템 파이썬 3.9 → 서버 전용 가상환경 .venv (Python 3.12) 로 옮김
# => 3.9 는 2025-10 에 보안 지원이 끝났고(납품 보안 점검에서 걸릴 수 있음), numpy 등이 3.9 용 마지막 판에 묶여 있었다
# => 만들기 : cd moai_decide && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt
# => 시험   : .venv/bin/python -m unittest discover -s tests -p 'test_*.py'   (2026-12-17 407개 통과, 3.9 와 같음)
# => 되돌리기 : 아래 줄을 APP_PYTHON="/usr/bin/python3" 로 바꾸면 예전 3.9 로 돈다
#==============================================================
APP_PYTHON="${APP_DIR}/.venv/bin/python"                            # 분류 서버 전용 가상환경 파이썬 3.12 (fastapi · uvicorn 설치됨)
APP_LOG="/tmp/moai_decide_server.log"                               # 분류 서버 로그
DOCS_URL="http://127.0.0.1:${APP_PORT}/docs"                        # 열 페이지 (FastAPI 자동 API 시험 화면)

VLM_PORT=8085                                                       # VLM (Qwen4) 포트
VLM_START_COMMAND="/Volumes/데이터/model/start-server-qwen4.command" # VLM 시작 파일 (ulimit 등 설정 포함)

LLM_PORT=8082                                                       # LLM (4B LoRA 분류기) 포트
#==============================================================
# [bong][2026-12-09] mlx_lm.server → mlx_vlm.server 로 바꿈
#   => LoRA 는 mlx_vlm 으로 학습해서 어댑터 키가 'language_model.model.layers...' 형식이다.
#      mlx_lm.server 는 이 키를 못 알아보고 오류 없이 무시해서, 어댑터 없는 원본 4B 로 판정하고 있었다.
#      (확인 : 어댑터를 붙인 서버와 안 붙인 서버의 확률이 소수점 넷째 자리까지 똑같았음. 문서 9건 5/9 → mlx_vlm 으로 8/9)
#   => 학습 스크립트(Decide/finetune/train_lora.py) 머리 주석의 서빙 방법도 mlx_vlm.server 다.
#==============================================================
LLM_SERVER_BIN="/Users/bong/mlx/.venv/bin/mlx_vlm.server"           # mlx-vlm 서버 실행 파일 (~/mlx 가상환경)
LLM_TOP_LOGPROBS_K=20                                               # mlx_vlm 은 이 환경변수가 없으면 top_logprobs 를 빈 목록으로 줌
LLM_MODEL="/Volumes/데이터/project/Decide/models/Qwen3.5-4B-MLX-4bit"             # 기본 모델
LLM_ADAPTER="/Volumes/데이터/project/Decide/finetune/out/qwen35-4b-mc-lora"       # C/S/O LoRA 어댑터
LLM_LOG="/tmp/moai_decide_llm_8082.log"                             # LLM 서버 로그

WAIT_STEP_SECONDS=3          # 준비됐는지 확인하는 간격 (초)
VLM_WAIT_MAX_SECONDS=600     # VLM 은 35B 라 로딩이 오래 걸림 (최대 10분 대기)
LLM_WAIT_MAX_SECONDS=180     # 4B 는 금방 뜸 (최대 3분)
APP_WAIT_MAX_SECONDS=60      # 분류 서버 (최대 1분)

#------------------------------------------------------------------
# 포트에서 서버가 듣고 있는지 확인
# -in : $1 = 8085 (포트 번호)
# -out: 0 = 듣고 있음, 1 = 꺼져 있음
#------------------------------------------------------------------
is_port_open() {
    lsof -tiTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

#------------------------------------------------------------------
# 주소가 HTTP 200 을 돌려줄 때까지 기다림
# -in : $1 = 'http://127.0.0.1:8085/v1/models' (확인할 주소)
# -in : $2 = 600 (최대 대기 초)
# -in : $3 = 'VLM 8085' (화면에 보일 이름)
# -out: 0 = 준비됨, 1 = 시간 초과
#------------------------------------------------------------------
wait_until_ready() {
    local check_url="$1"
    local max_seconds="$2"
    local display_name="$3"
    local waited_seconds=0

    while (( waited_seconds < max_seconds )); do
        # -m 3 : 요청 하나에 3초 넘게 걸리면 포기, -w : HTTP 상태코드만 출력
        local http_code=$(curl -s -o /dev/null -m 3 -w "%{http_code}" "$check_url")
        if [[ "$http_code" == "200" ]]; then
            echo "  ✓ ${display_name} 준비 완료 (${waited_seconds}초)"
            return 0
        fi
        sleep $WAIT_STEP_SECONDS
        waited_seconds=$(( waited_seconds + WAIT_STEP_SECONDS ))
        # 30초마다 아직 기다리는 중이라고 알림
        if (( waited_seconds % 30 == 0 )); then
            echo "  … ${display_name} 기다리는 중 (${waited_seconds}초)"
        fi
    done

    echo "  ✗ ${display_name} 이(가) ${max_seconds}초 안에 준비되지 않았습니다."
    return 1
}

echo "================================================================"
echo " moai_decide 분류 서버 시작"
echo "================================================================"

#==============================================================
# 1) VLM 8085 (이미지 분석·판정)
#==============================================================
echo "[1/4] VLM 서버 (${VLM_PORT}) 확인"
if is_port_open $VLM_PORT; then
    echo "  ✓ 이미 켜져 있음"
else
    echo "  → 꺼져 있어서 새 터미널 창에서 켭니다 (35B 로딩에 몇 분 걸림)"
    open -a Terminal "$VLM_START_COMMAND"
fi

#==============================================================
# 2) LLM 8082 (문서 C/S/O 판정, 4B + LoRA)
#==============================================================
echo "[2/4] LLM 서버 (${LLM_PORT}) 확인"
if is_port_open $LLM_PORT; then
    echo "  ✓ 이미 켜져 있음"
else
    echo "  → 꺼져 있어서 뒤에서 켭니다 (로그: ${LLM_LOG})"
    # nohup : 이 창을 닫아도 서버가 계속 돌도록 함
    # [bong][2026-12-09] TOP_LOGPROBS_K 환경변수를 함께 줌 (logits 판정에 후보 토큰 확률이 필요)
    TOP_LOGPROBS_K=$LLM_TOP_LOGPROBS_K nohup "$LLM_SERVER_BIN" --model "$LLM_MODEL" --adapter-path "$LLM_ADAPTER" \
        --host 0.0.0.0 --port $LLM_PORT >> "$LLM_LOG" 2>&1 &   # >> : 기존 로그 뒤에 이어 씀
fi

#==============================================================
# 3) 분류 서버 9100 (FastAPI)
#==============================================================
echo "[3/4] 분류 서버 (${APP_PORT}) 확인"
if is_port_open $APP_PORT; then
    echo "  ✓ 이미 켜져 있음"
else
    echo "  → 꺼져 있어서 뒤에서 켭니다 (로그: ${APP_LOG})"
    cd "$APP_DIR" || { echo "  ✗ 폴더가 없습니다: ${APP_DIR}"; read -k1 "?아무 키나 누르면 닫힙니다…"; exit 1; }
    # [bong][2026-12-17] 서버 가상환경이 없으면 만드는 방법을 알려 주고 멈춤 (새 PC · 폴더를 새로 받은 경우)
    if [[ ! -x "$APP_PYTHON" ]]; then
        echo "  ✗ 서버 파이썬이 없습니다: ${APP_PYTHON}"
        echo "    만들기 : cd \"${APP_DIR}\" && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt"
        read -k1 "?아무 키나 누르면 닫힙니다…"; exit 1
    fi
    nohup "$APP_PYTHON" -m uvicorn src.server.app:app --host 0.0.0.0 --port $APP_PORT >> "$APP_LOG" 2>&1 &   # >> : 기존 로그 뒤에 이어 씀
fi

#==============================================================
# 4) 모두 준비되면 브라우저로 /docs 열기
#==============================================================
echo "[4/4] 준비 기다리는 중"
all_ready=1   # 1 = 모두 준비됨, 0 = 하나라도 실패

wait_until_ready "http://127.0.0.1:${APP_PORT}/health" $APP_WAIT_MAX_SECONDS "분류 서버 ${APP_PORT}" || all_ready=0
wait_until_ready "http://127.0.0.1:${LLM_PORT}/v1/models" $LLM_WAIT_MAX_SECONDS "LLM ${LLM_PORT}" || all_ready=0
wait_until_ready "http://127.0.0.1:${VLM_PORT}/v1/models" $VLM_WAIT_MAX_SECONDS "VLM ${VLM_PORT}" || all_ready=0

# 분류 서버만 떠 있으면 화면은 열 수 있으므로, 결과와 상관없이 /docs 를 엶
if is_port_open $APP_PORT; then
    open "$DOCS_URL"
    echo "  → 브라우저로 ${DOCS_URL} 를 열었습니다."
else
    echo "  ✗ 분류 서버가 뜨지 않았습니다. 로그를 확인하세요: ${APP_LOG}"
    tail -20 "$APP_LOG"
fi

echo "================================================================"
if (( all_ready == 1 )); then
    echo " 준비 완료. 이 창은 닫아도 서버는 계속 돌아갑니다."
else
    echo " 일부 서버가 준비되지 않았습니다. 위 메시지와 로그를 확인하세요."
fi
echo "================================================================"
