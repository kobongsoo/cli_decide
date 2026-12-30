# moai_decide 서버 구동 및 테스트 가이드

**작성일**: 2026-12-08  
**버전**: v0.4.0  
**대상**: moai_decide FastAPI 서버

---

## 목차

1. [서버 구동 방법](#1-서버-구동-방법)
2. [API 엔드포인트 목록](#2-api-엔드포인트-목록)
3. [Swagger UI를 통한 테스트](#3-swagger-ui를-통한-테스트)
4. [curl 명령어를 통한 테스트](#4-curl-명령어를-통한-테스트)
5. [Python 클라이언트를 통한 테스트](#5-python-클라이언트를-통한-테스트)
6. [테스트 샘플 파일](#6-테스트-샘플-파일)
7. [트러블슈팅](#7-트러블슈팅)

---

## 1. 서버 구동 방법

### 1-1. 사전 준비 사항

#### 필수 요구 사항
- **Python 3.9 이상**
- **포트 9100** 사용 가능 여부
- **LLM 서버** (포트 8082) 실행 중
- **VLM 서버** (포트 8085) 실행 중

#### 필요한 패키지
```bash
pip install fastapi uvicorn pydantic PyYAML requests
```

### 1-2. 서버 시작 방법

#### 방법 1: 기본 실행 (권장)
```bash
# 프로젝트 루트 디렉터리로 이동
cd /Volumes/데이터/project/cli_decide/moai_decide

# PYTHONPATH 설정 후 서버 시작
PYTHONPATH=/Volumes/데이터/project/cli_decide/moai_decide \
  /usr/bin/python3 -m uvicorn src.server.app:app \
  --host 0.0.0.0 \
  --port 9100 \
  > /tmp/moai_decide_server.log 2>&1 &

# 로그 확인
tail -f /tmp/moai_decide_server.log
```

#### 방법 2: Foreground 실행 (디버깅용)
```bash
cd /Volumes/데이터/project/cli_decide/moai_decide

PYTHONPATH=/Volumes/데이터/project/cli_decide/moai_decide \
  /usr/bin/python3 -m uvicorn src.server.app:app \
  --host 0.0.0.0 \
  --port 9100 \
  --reload
```

**참고**: `--reload` 옵션은 코드 변경 시 자동으로 서버를 재시작합니다. 개발 시에만 사용하고, 운영 환경에서는 제거하세요.

### 1-3. 서버 상태 확인

#### 헬스체크
```bash
curl http://localhost:9100/health
```

**응답 예시**:
```json
{
  "status": "ok",
  "version": "0.1.0",
  "timestamp": "2026-12-08T07:31:50.501988+00:00"
}
```

#### 프로세스 확인
```bash
ps aux | grep "uvicorn.*9100" | grep -v grep
```

#### 포트 확인
```bash
lsof -i :9100 | grep LISTEN
```

### 1-4. 서버 종료 방법

```bash
# 프로세스 종료
pkill -f "uvicorn.*9100"

# 또는 PID를 직접 지정
kill <PID>
```

---

## 2. API 엔드포인트 목록

| 메서드 | 경로 | 설명 |
|--------|------|------|
| `POST` | `/classify` | 단일 파일/URL 분류 |
| `POST` | `/classify/batch` | 일괄 분류 (병렬 처리 지원) |
| `GET` | `/results` | 저장된 결과 목록 조회 |
| `GET` | `/results/{request_id}` | 특정 결과 조회 |
| `GET` | `/statistics` | 통계 조회 |
| `GET` | `/health` | 서버 상태 확인 |
| `GET` | `/models` | 로드된 모델 목록 |
| `GET` | `/docs` | Swagger UI (자동 문서) |
| `GET` | `/reports/n2sf` | [bong][2026-12-17] MD-015 정보시스템별 등급 집계 · 제출용 리포트 (`?system_id=…&format=json\|html\|csv`) |
| `POST` | `/reports/tags` | [bong][2026-12-17] MD-015 기존 결과에 정보시스템 · 저장소 태그 일괄 지정 (미리보기 기본) · `/reports/tags/{batch_id}/undo` 되돌리기 · `GET /reports/tags` 기록 |

> 이 표는 기본 엔드포인트만 담는다. 전체 목록(검토 · 재분류 · 등급 조회 · 점검 등)은 [design.md](design.md) 8-1 표를 본다.
> 정보시스템 태그(`options.system_id` · `options.repository`) · 리포트 · 일괄 지정의 따라 하기는 [시스템등급집계_사용설명서_20261217.md](../specs/MD-015-n2sf-system-report/시스템등급집계_사용설명서_20261217.md) 3 · 8 · 9장.

---

## 3. Swagger UI를 통한 테스트

### 3-1. Swagger UI 접속

브라우저에서 다음 URL 접속:
```
http://localhost:9100/docs
```

### 3-2. 이미지 분류 테스트

1. **POST /classify** expand
2. **Request body**에 다음 JSON 입력:

```json
{
  "source_type": "image",
  "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
  "options": {}
}
```

3. **Execute** 클릭
4. 응답 확인

**예상 응답**:
```json
{
  "request_id": "ec295e87-6ba4-449c-81fe-e2401ad5eee2",
  "source_type": "image",
  "input_path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
  "status": "success",
  "result": {
    "label": "critical",
    "code": "C",
    "confidence": 0.9999,
    "probs": {
      "critical": 0.9998937695404494,
      "secure": 9.610144207642804e-05,
      "open": 1.0129017474132437e-05
    },
    "rationale": {
      "primary_reason": "이미지 분석: 이 이미지는 사진으로, 야외에서 전차(M1 에이브람스)가 주포를 발사하는 순간을 담고 있습니다...",
      "detail": "법령상 비밀, 국가안보·국방·외교, 국민의 생명·신체·재산 보호... (확률: critical: 100.0%)",
      "policy_item": "O",
      "keywords": []
    },
    "processing": {
      "extracted_text_length": 2,
      "pages_processed": 0,
      "frames_analyzed": 0,
      "audio_transcribed": false,
      "embedding_matched_docs": 0
    }
  },
  "error": null,
  "elapsed_ms": 9893,
  "timestamp": "2026-12-08T07:35:30.930295+00:00"
}
```

### 3-3. 동영상 분류 테스트

1. **POST /classify** expand
2. **Request body**에 다음 JSON 입력:

```json
{
  "source_type": "video",
  "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/videos/gXuolDIhuYM.mp4",
  "options": {}
}
```

3. **Execute** 클릭
4. 응답 확인 (동영상 분석은 1~2분 소요)

> [2026-12-17] 기본 판정 방식이 VLM 직접 판정(`VIDEO.JUDGE_MODE: vlm_direct`)으로 바뀌어 짧은 영상은 10초 안팎에 끝난다. 아래 응답 예시는 예전 방식(`scene_text`, 화면만 · 소리만 · 통합) 것이다. 자세한 것은 [동영상VLM직접판정_사용설명서_20261217.md](동영상VLM직접판정_사용설명서_20261217.md).

**예상 응답**:
```json
{
  "request_id": "c981beeb-36af-48e5-aaf9-6a135efd3354",
  "source_type": "video",
  "input_path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/videos/gXuolDIhuYM.mp4",
  "status": "success",
  "result": {
    "label": "open",
    "code": "O",
    "confidence": 0.5268,
    "probs": {
      "critical": 0.06291794579172746,
      "secure": 0.4102765439305901,
      "open": 0.5268055102776824
    },
    "rationale": {
      "primary_reason": "동영상 분석: gXuolDIhuYM",
      "detail": "위 비공개 사유에 해당하지 않아 공개해도 되는 정보 (확률: critical: 6.3%, secure: 41.0%, open: 52.7%) | 화면만: open, 소리만: open, 통합: open | 대사: 많은 팬들이 최근 카리나를 보고...",
      "policy_item": "O",
      "keywords": []
    },
    "processing": {
      "extracted_text_length": 3119,
      "pages_processed": 0,
      "frames_analyzed": 12,
      "audio_transcribed": true,
      "embedding_matched_docs": 0
    }
  },
  "error": null,
  "elapsed_ms": 119057,
  "timestamp": "2026-12-08T07:37:35.848563+00:00"
}
```

### 3-4. 문서 분류 테스트

1. **POST /classify** expand
2. **Request body**에 다음 JSON 입력:

```json
{
  "source_type": "document",
  "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_secret.txt",
  "options": {}
}
```

3. **Execute** 클릭

### 3-5. 일괄 분류 테스트

1. **POST /classify/batch** expand
2. **Request body**에 다음 JSON 입력:

```json
{
  "requests": [
    {
      "source_type": "image",
      "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
      "options": {}
    },
    {
      "source_type": "image",
      "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_s_fingerprint.bmp",
      "options": {}
    },
    {
      "source_type": "image",
      "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_o_tulips.bmp",
      "options": {}
    }
  ],
  "parallel": 3
}
```

3. **Execute** 클릭

**파라미터 설명**:
- `requests`: 분류할 요청 목록
- `parallel`: 병렬 처리 수 (1~10, 기본값 1)

### 3-6. 결과 조회 테스트

#### 전체 결과 목록 조회
1. **GET /results** expand
2. **Query parameters** 설정:
   - `limit`: 10 (기본값: 100)
   - `offset`: 0 (기본값: 0)
3. **Execute** 클릭

#### 특정 결과 조회
1. **GET /results/{request_id}** expand
2. **request_id** 입력 (예: `ec295e87-6ba4-449c-81fe-e2401ad5eee2`)
3. **Execute** 클릭

#### 통계 조회
1. **GET /statistics** expand
2. **Execute** 클릭

**예상 응답**:
```json
{
  "total": 3,
  "success": 3,
  "failed": 0,
  "by_label": {
    "critical": 1,
    "secure": 1,
    "open": 1
  },
  "by_source_type": {
    "image": 3
  },
  "avg_elapsed_ms": 9662.67
}
```

---

## 4. curl 명령어를 통한 테스트

### 4-1. 이미지 분류

```bash
curl -X POST "http://localhost:9100/classify" \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "image",
    "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
    "options": {}
  }'
```

**pretty print** 추가:
```bash
curl -X POST "http://localhost:9100/classify" \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "image",
    "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
    "options": {}
  }' | python3 -m json.tool
```

### 4-2. 동영상 분류

```bash
curl -X POST "http://localhost:9100/classify" \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "video",
    "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/videos/gXuolDIhuYM.mp4",
    "options": {}
  }'
```

### 4-3. 문서 분류

```bash
curl -X POST "http://localhost:9100/classify" \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "document",
    "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_secret.txt",
    "options": {}
  }'
```

### 4-4. 일괄 분류

```bash
curl -X POST "http://localhost:9100/classify/batch" \
  -H "Content-Type: application/json" \
  -d '{
    "requests": [
      {
        "source_type": "image",
        "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
        "options": {}
      },
      {
        "source_type": "image",
        "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_s_fingerprint.bmp",
        "options": {}
      },
      {
        "source_type": "image",
        "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_o_tulips.bmp",
        "options": {}
      }
    ],
    "parallel": 3
  }'
```

### 4-5. 결과 조회

```bash
# 전체 결과 목록
curl "http://localhost:9100/results?limit=10&offset=0" | python3 -m json.tool

# 특정 결과 조회
curl "http://localhost:9100/results/ec295e87-6ba4-449c-81fe-e2401ad5eee2" | python3 -m json.tool

# 통계 조회
curl "http://localhost:9100/statistics" | python3 -m json.tool
```

---

## 5. Python 클라이언트를 통한 테스트

### 5-1. 기본 사용 예제

```python
import requests
import json

# 서버 URL
SERVER_URL = "http://localhost:9100"

# 이미지 분류 요청
response = requests.post(f"{SERVER_URL}/classify", json={
    "source_type": "image",
    "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
    "options": {}
})

# 응답 파싱
result = response.json()
print(f"등급: {result['result']['label']} ({result['result']['code']})")
print(f"신뢰도: {result['result']['confidence']*100:.1f}%")
print(f"처리 시간: {result['elapsed_ms']}ms")
```

### 5-2. 일괄 분류 예제

```python
import requests

SERVER_URL = "http://localhost:9100"

# 일괄 분류 요청
batch_response = requests.post(f"{SERVER_URL}/classify/batch", json={
    "requests": [
        {
            "source_type": "image",
            "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp",
            "options": {}
        },
        {
            "source_type": "image",
            "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_s_fingerprint.bmp",
            "options": {}
        },
        {
            "source_type": "image",
            "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_o_tulips.bmp",
            "options": {}
        }
    ],
    "parallel": 3
})

batch_result = batch_response.json()
print(f"배치 ID: {batch_result['batch_id']}")
print(f"성공: {batch_result['success']}/{batch_result['total']}")
print(f"처리 시간: {batch_result['elapsed_ms']}ms")

# 개별 결과 출력
for item in batch_result['results']:
    response = item['response']
    if response['status'] == 'success':
        result = response['result']
        print(f"  [{item['index']}] {result['label']} ({result['code']}) - {result['confidence']*100:.1f}%")
```

### 5-3. 결과 조회 예제

```python
import requests

SERVER_URL = "http://localhost:9100"

# 전체 결과 조회
results = requests.get(f"{SERVER_URL}/results", params={
    "limit": 10,
    "offset": 0
}).json()

print(f"총 {results['total']}개 결과")
for result in results['results']:
    print(f"  {result['input_path'].split('/')[-1]}: {result['label']} ({result['code']})")

# 통계 조회
stats = requests.get(f"{SERVER_URL}/statistics").json()
print(f"\n통계:")
print(f"  전체: {stats['total']}건")
print(f"  성공: {stats['success']}건")
print(f"  실패: {stats['failed']}건")
print(f"  평균 처리 시간: {stats['avg_elapsed_ms']}ms")
```

---

## 6. 테스트 샘플 파일

### 6-1. 이미지 샘플

| 파일명 | 등급 | 설명 |
|--------|------|------|
| `test_photo_c_tank.bmp` | critical (C) | 전차 발사 장면 |
| `test_photo_c_airbase_satellite.bmp` | critical (C) | 위성 사진 (공군기지) |
| `test_photo_c_destroyer.bmp` | critical (C) | 구축함 |
| `test_photo_s_fingerprint.bmp` | secure (S) | 지문 이미지 |
| `test_photo_s_chest_xray.bmp` | secure (S) | 흉부 X-ray |
| `test_photo_s_wafer.bmp` | secure (S) | 반도체 웨이퍼 |
| `test_photo_o_tulips.bmp` | open (O) | 튤립 꽃밭 |
| `test_photo_o_seoraksan.bmp` | open (O) | 설악산 풍경 |

**전체 경로**: `/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/`

### 6-2. 동영상 샘플

| 파일명 | 등급 | 설명 |
|--------|------|------|
| `gXuolDIhuYM.mp4` | open (O) | 가수 카리나 인터뷰 |
| `jNQXAC9IVRw.mp4` | open (O) | 기타 테스트 영상 |

**전체 경로**: `/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/videos/`

### 6-3. 문서 샘플

| 파일명 | 등급 | 설명 |
|--------|------|------|
| `test_secret.txt` | critical (C) | 군사 관련 비밀 문서 |
| `test_secure.txt` | secure (S) | 인사 발령 공고 |
| `test_open.txt` | open (O) | 공공기관 보도자료 |

> [2026-12-09 수정] 예전 표의 `test_doc_c_contract.pdf` · `test_doc_s_report.docx` · `test_doc_o_news.txt` 는 없는 파일이라 실제 샘플로 바꿨다.

**전체 경로**: `/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/`

---

## 7. 트러블슈팅

### 7-1. 서버가 시작되지 않는 경우

#### 포트 9100이 이미 사용 중인 경우
```bash
# 포트 사용 프로세스 확인
lsof -i :9100

# 프로세스 종료
kill <PID>
```

#### PYTHONPATH 오류
```bash
# PYTHONPATH를 명시적으로 설정
export PYTHONPATH=/Volumes/데이터/project/cli_decide/moai_decide
python3 -m uvicorn src.server.app:app --port 9100
```

### 7-2. LLM/VLM 서버 연결 실패

#### LLM 서버 확인 (포트 8082)
```bash
curl http://localhost:8082/v1/models
```

#### VLM 서버 확인 (포트 8085)
```bash
curl http://localhost:8085/v1/models
```

### 7-3. 파일 경로 오류

#### 절대 경로 사용
```json
{
  "path": "/Volumes/데이터/project/cli_decide/moai_decide/tests/samples/test_photo_c_tank.bmp"
}
```

#### 상대 경로 사용 시
```json
{
  "path": "tests/samples/test_photo_c_tank.bmp"
}
```
**참고**: 상대 경로는 서버 시작 디렉터리를 기준으로 합니다.

### 7-4. 동영상 처리 시간 초과

동영상 분류는 기본적으로 1~2분이 소요됩니다. 타임아웃을 늘리려면:

```python
import requests

response = requests.post(
    "http://localhost:9100/classify",
    json={...},
    timeout=300  # 5분
)
```

### 7-5. 데이터베이스 오류

#### 데이터베이스 초기화
```bash
# 서버 종료
pkill -f "uvicorn.*9100"

# 데이터베이스 파일 삭제
rm -f /Volumes/데이터/project/cli_decide/moai_decide/data/moai_decide_results.db

# 서버 재시작 (자동으로 DB 재생성)
cd /Volumes/데이터/project/cli_decide/moai_decide
PYTHONPATH=/Volumes/데이터/project/cli_decide/moai_decide \
  /usr/bin/python3 -m uvicorn src.server.app:app --port 9100 &
```

### 7-6. 로그 확인

```bash
# 실시간 로그 확인
tail -f /tmp/moai_decide_server.log

# 최근 100줄 확인
tail -100 /tmp/moai_decide_server.log

# 오류만 필터링
grep -i "error" /tmp/moai_decide_server.log
```

---

## 부록: 빠른 참조

### 서버 시작
```bash
cd /Volumes/데이터/project/cli_decide/moai_decide
PYTHONPATH=$PWD /usr/bin/python3 -m uvicorn src.server.app:app --host 0.0.0.0 --port 9100 &
```

### 헬스체크
```bash
curl http://localhost:9100/health
```

### 이미지 분류
```bash
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{"source_type":"image","path":"/path/to/image.jpg","options":{}}'
```

### 동영상 분류
```bash
curl -X POST http://localhost:9100/classify \
  -H "Content-Type: application/json" \
  -d '{"source_type":"video","path":"/path/to/video.mp4","options":{}}'
```

### 일괄 분류
```bash
curl -X POST http://localhost:9100/classify/batch \
  -H "Content-Type: application/json" \
  -d '{"requests":[...],"parallel":3}'
```

### 결과 조회
```bash
curl http://localhost:9100/results?limit=10
```

### 통계 조회
```bash
curl http://localhost:9100/statistics
```

---

**문서 버전**: v1.0  
**최종 수정일**: 2026-12-08  
**작성자**: bong