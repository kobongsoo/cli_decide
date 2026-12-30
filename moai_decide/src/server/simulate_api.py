#----------------------------------------------------------------------
# 정책 · 모델 변경 영향 시뮬레이션 API 와 작업 실행 (MD-045)
# - 실행 : app.py 가 SimulationService 를 만들고 register_simulate_routes 로 경로를 붙임
# - 설정 : config/settings.yaml 의 RECLASSIFY_SIMULATE (기본 꺼짐), ASYNC.ENABLED 도 켜져 있어야 함
#----------------------------------------------------------------------
# 흐름 :
#   1) POST /reclassify/simulate  : 후보 검사 → 모집단 → 층화 표본 → 원본 확인 → 작업 큐에 낮은 우선순위로 넣음
#   2) 작업 하나 = 문서 하나      : 후보 기준으로 판정 (baseline=rerun 이면 지금 기준으로도) → 항목만 simulations.db 에 씀
#   3) GET /reclassify/simulate/… : 항목에서 이동 행렬 · 하향 목록을 계산 (JSON · md)
# 결과 DB · 등급 이력 · 검토 이력 · 군집 벡터 · 망 경보에는 아무것도 쓰지 않는다.
#   => 저장은 app._classify_and_save 가 하고, 여기서는 저장 앞까지인 judge_fn(_classify_pipeline) 만 부른다.
#----------------------------------------------------------------------

import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from fastapi import HTTPException
from fastapi.responses import PlainTextResponse

from src.server.job_queue import compute_source_hash
from src.server.reclassify import SIMULATE_MARK_KEY, select_targets, validate_criteria
from src.server.reclassify_simulate import (REASON_ERROR, REASON_UNSUPPORTED_SOURCE, REASON_UNSUPPORTED_TYPE, STATUS_JUDGED, STATUS_PENDING,
                                            STATUS_UNJUDGEABLE, build_report, candidate_bundle_version, check_simulate_settings,
                                            draw_stratified_sample, evidence_of, final_grade_of, load_candidate_policy,
                                            merge_simulate_settings, precheck_item, report_markdown, unsupported_reason)
from src.server.schemas import (ClassifyOptions, ClassifyRequest, ClassifyResponse, ErrorInfo, SimulateRequest, Status)
from src.server.simulate_store import ACTIVE_STATUSES, SimulationStore, utc_now_text

# 전역 변수들 선언
#----------------------------------------------------------------------
QUEUE_KEEP_FREE:float = 0.3   # 시뮬레이션을 넣은 뒤에도 실시간 요청용으로 비워 둘 대기열 비율 (꽉 차면 실시간 접수가 429 로 거절됨)
MODEL_NAMES:tuple = ("llm", "lora", "llm_backend")   # 문서 판정에 쓰는 모델 (VLM 은 후보로 바꾸지 않음)


#######################################################################################################
# SimulationService 클래스
#######################################################################################################
class SimulationService:

    #------------------------------------------------------------------
    # 클래스 초기화 (app 의 전역은 시험에서 바뀌므로 모두 함수로 받음)
    # -in : settings_fn = 지금 설정, base_dir:str = moai_decide 폴더 (상대 경로 기준)
    # -in : result_store_fn · job_store_fn · wake_fn = 결과 저장소 · 작업 저장소(꺼져 있으면 None) · 워커 깨우기
    # -in : fingerprints_fn = 지금 정책 구성 요소 지문, models_fn = 지금 모델 이름들, policy_fn = 지금 정책
    # -in : classifier_fn(policy, model_entry) = 후보 판정기 만들기, check_model_fn(classifier) = (통과 여부, 설명)
    # -in : model_names_fn(classifier, model_entry) = 후보 모델의 {llm, lora, llm_backend}
    # -in : judge_fn(request, request_id, doc_id, content_sha256, simulation) = 저장 없이 판정한 응답 dict
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, base_dir:str, result_store_fn:Callable, job_store_fn:Callable, wake_fn:Callable,
                 fingerprints_fn:Callable, models_fn:Callable, policy_fn:Callable, classifier_fn:Callable, check_model_fn:Callable,
                 model_names_fn:Callable, judge_fn:Callable):
        self.settings_fn = settings_fn
        self.base_dir = base_dir
        self.result_store_fn = result_store_fn
        self.job_store_fn = job_store_fn
        self.wake_fn = wake_fn
        self.fingerprints_fn = fingerprints_fn
        self.models_fn = models_fn
        self.policy_fn = policy_fn
        self.classifier_fn = classifier_fn
        self.check_model_fn = check_model_fn
        self.model_names_fn = model_names_fn
        self.judge_fn = judge_fn
        self.store:Optional[SimulationStore] = None
        self.store_path:str = ""
        self.prepared:dict = {}                        # {simulation_id: 후보 판정기} — 작업마다 다시 만들지 않게 하나만 둠

    def settings(self) -> dict:
        return merge_simulate_settings(self.settings_fn())

    # 상대 경로 → moai_decide 기준 절대 경로
    def path_of(self, path:str) -> str:
        return path if os.path.isabs(path) else os.path.join(self.base_dir, path)

    # 저장소 (처음 쓸 때 만듦)
    def get_store(self) -> SimulationStore:
        path = self.path_of(self.settings()["DB_PATH"])
        if self.store is None or self.store_path != path:
            self.store = SimulationStore(db_path=path)
            self.store_path = path
        return self.store

    # 지금 문서 판정에 쓰는 모델 이름만
    def current_models(self) -> dict:
        models = self.models_fn()
        return {name: models[name] for name in MODEL_NAMES if models.get(name)}

    #------------------------------------------------------------------
    # 켜져 있고 쓸 수 있는지 (아니면 503)
    #------------------------------------------------------------------
    def require_ready(self) -> dict:
        settings = self.settings()
        if not settings["ENABLED"]:
            raise HTTPException(status_code=503, detail="등급 이동 시뮬레이션이 꺼져 있습니다. settings.yaml 의 RECLASSIFY_SIMULATE.ENABLED 를 true 로 바꾸세요.")
        message = check_simulate_settings(settings)
        if message:
            raise HTTPException(status_code=503, detail=f"RECLASSIFY_SIMULATE 설정 오류: {message}")
        return settings

    #------------------------------------------------------------------
    # 후보 정책 · 모델 검사
    # -out: (candidate:dict, classifier, notes:list)
    #------------------------------------------------------------------
    def _open_candidate(self, policy_file:Optional[str], model_name:Optional[str], settings:dict):
        if not policy_file and not model_name:
            raise HTTPException(status_code=400, detail="candidate_policy 나 candidate_model 중 하나는 있어야 합니다.")
        fingerprints = self.fingerprints_fn()
        current_policy = self.policy_fn()
        policy, policy_sha256 = current_policy, ""
        notes:list = []

        # 1) 후보 정책
        if policy_file:
            profile = str((self.settings_fn().get("POLICY") or {}).get("PROFILE") or "").strip()
            policy, policy_sha256, message = load_candidate_policy(policy_file, self.path_of(settings["CANDIDATE_DIR"]), profile)
            if message:
                raise HTTPException(status_code=400, detail=message)
            if policy_sha256 == fingerprints.get("cso_policy") and not model_name:
                raise HTTPException(status_code=400, detail="지금 정책과 같습니다. 바꾼 후보 파일을 넣으세요.")
            if policy.secret_rules != getattr(current_policy, "secret_rules", None):
                notes.append("후보 정책의 SECRET_RULES(비밀값 규칙) 변경은 이 결과에 반영되지 않았습니다. 지금 규칙으로 판정했습니다.")

        # 2) 후보 모델 (이름만 받음 — 주소를 요청으로 받으면 서버가 아무 데나 접속하게 됨)
        model_entry = None
        if model_name:
            model_entry = settings["CANDIDATE_MODELS"].get(model_name)
            if model_entry is None:
                raise HTTPException(status_code=400, detail="candidate_model 은 RECLASSIFY_SIMULATE.CANDIDATE_MODELS 에 등록한 이름이어야 합니다.")
        classifier = self._make_classifier(policy, model_entry)
        models = self.model_names_fn(classifier, model_entry) if model_entry else self.current_models()
        candidate = {"policy_file": policy_file or None, "policy_sha256": policy_sha256 or None,
                     "candidate_policy_version": candidate_bundle_version(fingerprints, policy_sha256),
                     "model": model_name or None, "models": models, "current_models": self.current_models()}
        return candidate, classifier, notes

    def _make_classifier(self, policy, model_entry:Optional[dict]):
        try:
            classifier = self.classifier_fn(policy, model_entry)
        except Exception as e:
            print(f"[error]SimulationService._make_classifier=>{type(e).__name__}: {e}")
            classifier = None
        if classifier is None:
            raise HTTPException(status_code=503, detail="판정 모델을 준비하지 못했습니다. LLM 서버가 켜져 있는지 확인하세요.")
        if model_entry:
            passed, message = self.check_model_fn(classifier)
            if not passed:
                raise HTTPException(status_code=503, detail=f"후보 모델 점검에 실패했습니다: {message}")
        return classifier

    #------------------------------------------------------------------
    # 모집단 고르기 : 조건이 없으면 문서마다 최신 성공 결과 전부
    # -out: (rows:list, excluded:dict) = 1단계에서 다시 판정할 수 없는 종류는 빼고 수만 셈
    #------------------------------------------------------------------
    def _population(self, criteria:dict):
        rows = self.result_store_fn().list_latest_results()
        if criteria:
            message = validate_criteria(criteria)
            if message:
                raise HTTPException(status_code=400, detail=message)
            rows = select_targets(rows=rows, criteria=criteria, current_components=self.fingerprints_fn(),
                                  current_models=self.models_fn())["targets"]
        excluded = {REASON_UNSUPPORTED_SOURCE: 0, REASON_UNSUPPORTED_TYPE: 0}
        population:list = []
        for row in rows:
            reason = unsupported_reason(row)
            if reason:
                excluded[reason] += 1
            else:
                population.append(row)
        return population, excluded

    #------------------------------------------------------------------
    # POST /reclassify/simulate
    #------------------------------------------------------------------
    def create(self, request:SimulateRequest) -> dict:
        settings = self.require_ready()
        job_store = self.job_store_fn()
        if job_store is None:
            raise HTTPException(status_code=503, detail="비동기 분류가 꺼져 있습니다. settings.yaml 의 ASYNC.ENABLED 를 true 로 바꾸고 서버를 다시 시작하세요.")
        sample_size = request.sample_size if request.sample_size is not None else settings["SAMPLE_SIZE"]
        if not 1 <= sample_size <= settings["MAX_SAMPLE"]:
            raise HTTPException(status_code=400, detail=f"sample_size 는 1 ~ {settings['MAX_SAMPLE']} 이어야 합니다.")
        store = self.get_store()
        store.purge(keep_days=int(settings["KEEP_DAYS"]))
        if store.active_id():
            raise HTTPException(status_code=409, detail="다른 시뮬레이션이 돌고 있습니다. 끝나거나 취소한 뒤 다시 하세요.")

        # 1) 후보 · 모집단 · 표본
        candidate, classifier, notes = self._open_candidate(request.candidate_policy, request.candidate_model, settings)
        criteria = request.criteria.model_dump(exclude_none=True) if request.criteria else {}
        criteria.pop("simulation_id", None)
        population, excluded = self._population(criteria)
        if not population:
            raise HTTPException(status_code=400, detail="다시 판정할 문서가 없습니다. 조건을 확인하세요.")
        seed = request.seed if request.seed is not None else secrets.randbelow(2 ** 31)
        sample, strata = draw_stratified_sample(rows=population, size=sample_size, min_per_stratum=settings["MIN_PER_STRATUM"], seed=seed)

        # 2) 대기열 여유 확인 (원본을 다 읽기 전에)
        async_settings = self.settings_fn().get("ASYNC") or {}
        max_queue = int(async_settings.get("MAX_QUEUE", 1000))
        room = int(max_queue * (1 - QUEUE_KEEP_FREE)) - job_store.count_queued()
        if len(sample) > room:
            raise HTTPException(status_code=429, detail=f"작업 대기열에 지금 {max(0, room)}건까지만 넣을 수 있습니다. 표본을 줄이거나 나중에 다시 하세요.")

        # 3) 항목 만들기 (원본 확인 · 지금 판정 값)
        current_version = candidate_bundle_version(self.fingerprints_fn(), "")
        items:list = []
        jobs:list = []
        version_differs:int = 0
        no_hash:int = 0
        for row in sample:
            reason, file_hash = precheck_item(row=row, hash_func=compute_source_hash)
            saved = self.result_store_fn().get_result(row["request_id"]) or {}
            items.append({"source_request_id": row["request_id"], "doc_key": row["doc_key"], "key_weak": int(row["key_weak"]),
                          "stratum": row["stratum"], "status": STATUS_UNJUDGEABLE if reason else STATUS_PENDING, "unjudgeable_reason": reason or None,
                          "from_grade": row["grade"], "from_code": saved.get("code"), "from_probs": saved.get("probs"),
                          "from_evidence": evidence_of(saved)})
            if row.get("policy_version") != current_version:
                version_differs += 1
            if not reason:
                jobs.append((row, file_hash))
                if not row.get("content_sha256"):
                    no_hash += 1
        if version_differs and request.baseline == "stored":
            notes.append(f"표본 {version_differs}건은 지금과 다른 기준으로 판정한 결과입니다. 다른 변경이 섞일 수 있으니 baseline=rerun 을 권합니다.")
        if no_hash:
            notes.append(f"표본 {no_hash}건은 예전 결과에 본문 해시가 없어, 그 뒤 내용이 바뀌었는지 알 수 없습니다.")

        # 4) 저장 → 작업 등록 (항목을 모두 넣은 뒤에 등록해야 워커가 먼저 끝내도 집계가 맞음)
        simulation_id = "sim_" + uuid.uuid4().hex
        simulation = {"simulation_id": simulation_id, "status": "queued", "candidate": candidate, "current_policy_version": current_version,
                      "criteria": criteria, "seed": seed, "baseline": request.baseline, "population": len(population), "sample": len(sample),
                      "stored_version_differs": version_differs, "strata": strata, "excluded": excluded, "notes": notes,
                      "created_by": request.requested_by, "created_at": utc_now_text()}
        if not store.create(simulation, items):
            raise HTTPException(status_code=409, detail="다른 시뮬레이션이 돌고 있습니다. 끝나거나 취소한 뒤 다시 하세요.")
        self.prepared = {simulation_id: classifier}
        queued = self._enqueue(simulation_id, jobs, job_store, int(settings["PRIORITY"]), max_queue)
        store.finish_if_complete(simulation_id)   # 판정할 것이 하나도 없으면 바로 끝
        self.wake_fn()
        print(f"*시뮬레이션 {simulation_id}: 모집단 {len(population)} · 표본 {len(sample)} · 작업 {queued}")

        report = build_report(store.get(simulation_id), store.list_items(simulation_id), settings["LIST_LIMIT"])
        names = ("simulation_id", "status", "dry_run", "candidate", "current_policy_version", "population", "sample", "seed", "strata",
                 "unjudgeable", "excluded", "notes")
        return {**{name: report[name] for name in names}, "queued": queued}

    # 작업 큐에 넣기 (실패한 것은 판정 실패로)
    def _enqueue(self, simulation_id:str, jobs:list, job_store, priority:int, max_queue:int) -> int:
        queued:int = 0
        for row, file_hash in jobs:
            options = dict(row.get("options") or {})
            options[SIMULATE_MARK_KEY] = {"simulation_id": simulation_id, "source_request_id": row["request_id"], "key_weak": bool(row["key_weak"])}
            _job, _deduplicated, error = job_store.enqueue(
                doc_id=row.get("doc_id") or row["doc_key"], source_type=row["source_type"], path=row["input_path"], file_hash=file_hash,
                options=options, callback_url=None, priority=priority, max_queue=max_queue, policy_hash=f"simulate:{simulation_id}", allow_dedup=False)
            if error != 0:
                self.get_store().update_item(simulation_id, row["request_id"], status=STATUS_UNJUDGEABLE, unjudgeable_reason=REASON_ERROR)
                continue
            queued += 1
        return queued

    #------------------------------------------------------------------
    # 작업 하나에 쓸 후보 판정기. 만든 뒤 후보 파일 · 지금 기준이 바뀌었으면 None (다른 기준이 섞이지 않게 stale 로 끝냄)
    #------------------------------------------------------------------
    def _classifier_of(self, simulation:dict):
        candidate = simulation["candidate"]
        if candidate_bundle_version(self.fingerprints_fn(), "") != simulation["current_policy_version"]:
            return None
        if self.current_models() != candidate["current_models"]:
            return None
        settings = self.settings()
        policy = self.policy_fn()
        if candidate["policy_file"]:
            profile = str((self.settings_fn().get("POLICY") or {}).get("PROFILE") or "").strip()
            policy, sha256, message = load_candidate_policy(candidate["policy_file"], self.path_of(settings["CANDIDATE_DIR"]), profile)
            if message or sha256 != candidate["policy_sha256"]:
                return None
        classifier = self.prepared.get(simulation["simulation_id"])
        if classifier is None:   # 서버를 다시 시작한 뒤
            model_entry = None
            if candidate["model"]:
                model_entry = settings["CANDIDATE_MODELS"].get(candidate["model"])
                if model_entry is None:
                    return None
            classifier = self._make_classifier(policy, model_entry)
            if model_entry and self.model_names_fn(classifier, model_entry) != candidate["models"]:
                return None
            self.prepared = {simulation["simulation_id"]: classifier}
        return classifier

    #------------------------------------------------------------------
    # 작업 하나 실행 (워커 → app._run_async_job → 여기)
    # -in : job:dict = JobStore 의 작업, options:dict = 표시를 뗀 분류 옵션, mark:dict = {simulation_id, source_request_id, key_weak}
    # -out: ClassifyResponse = 판정 결과를 뺀 얇은 응답 (작업 표에 판정 결과가 남지 않게)
    #------------------------------------------------------------------
    def run_job(self, job:dict, options:dict, mark:dict) -> ClassifyResponse:
        simulation_id, source_request_id = mark["simulation_id"], mark["source_request_id"]
        store = self.get_store()
        simulation = store.get(simulation_id)
        if simulation is None or simulation["status"] not in ACTIVE_STATUSES:   # 취소 · 만료 → 판정하지 않고 넘김
            return self._thin_response(job, simulation_id)
        store.mark_running(simulation_id)

        error_code:str = ""
        try:
            classifier = self._classifier_of(simulation)
            if classifier is None:
                store.close(simulation_id, "stale")
                return self._thin_response(job, simulation_id)
            error_code = self._judge_item(job=job, options=options, mark=mark, simulation=simulation, classifier=classifier)
        except HTTPException:
            error_code = "MODEL_ERROR"              # 후보 모델 서버가 꺼짐
        except Exception as e:
            print(f"[error]SimulationService.run_job=>{type(e).__name__}: {e}")
            error_code = "INTERNAL_ERROR"
        if not error_code:
            return self._thin_response(job, simulation_id)

        # 다시 시도할 오류면 그대로 돌려줘 작업 큐가 다시 넣게 하고, 마지막이면 판정 실패로 셈 (JobWorker.process_one 과 같은 규칙)
        async_settings = self.settings_fn().get("ASYNC") or {}
        retry_codes = async_settings.get("RETRY_ERROR_CODES", ["MODEL_ERROR", "INTERNAL_ERROR"]) or []
        will_retry = error_code in retry_codes and job["attempts"] < int(async_settings.get("MAX_ATTEMPTS", 2))
        if not will_retry:
            store.update_item(simulation_id, source_request_id, status=STATUS_UNJUDGEABLE, unjudgeable_reason=REASON_ERROR)
        return self._thin_response(job, simulation_id, error_code=error_code)

    # 판정하고 항목에 씀  -out: 오류 코드 ('' 이면 성공)
    def _judge_item(self, job:dict, options:dict, mark:dict, simulation:dict, classifier) -> str:
        store = self.get_store()
        source_request_id = mark["source_request_id"]

        # 1) 기다리는 사이 원본이 바뀌거나 없어졌는지 (대기열이 길면 몇 시간 뒤일 수 있음)
        reason, _file_hash = precheck_item(row={"input_path": job["path"], "content_sha256": job["file_hash"].removeprefix("sha256:")},
                                           hash_func=compute_source_hash)
        if reason:
            store.update_item(simulation["simulation_id"], source_request_id, status=STATUS_UNJUDGEABLE, unjudgeable_reason=reason)
            return ""

        # 2) 판정 (request_id 를 원래 것으로 줘야 표본 검토 추첨이 원래와 같게 나옴)
        def judge(judge_classifier, is_new_model:bool):
            return self.judge_fn(request=ClassifyRequest(source_type=job["source_type"], path=job["path"], options=ClassifyOptions(**options)),
                                 request_id=source_request_id, doc_id=None if mark["key_weak"] else job["doc_id"],
                                 content_sha256=job["file_hash"].removeprefix("sha256:"),
                                 simulation={"simulation_id": simulation["simulation_id"], "classifier": judge_classifier, "is_new_model": is_new_model})

        values:dict = {}
        if simulation["baseline"] == "rerun":
            before = judge(self.classifier_fn(self.policy_fn(), None), False)
            if before.get("status") != "success":
                return (before.get("error") or {}).get("code") or "UNKNOWN_ERROR"
            values.update({"from_grade": final_grade_of(before["result"]), "from_code": before["result"]["code"],
                           "from_probs": before["result"]["probs"], "from_evidence": evidence_of(before["result"])})
        after = judge(classifier, bool(simulation["candidate"]["model"]))
        if after.get("status") != "success":
            return (after.get("error") or {}).get("code") or "UNKNOWN_ERROR"
        result = after["result"]
        store.update_item(simulation["simulation_id"], source_request_id, status=STATUS_JUDGED, to_grade=final_grade_of(result), to_code=result["code"],
                          to_probs=result["probs"], to_evidence=evidence_of(result), manual_kept=int(bool(result.get("manual_override"))), **values)
        return ""

    def _thin_response(self, job:dict, simulation_id:str, error_code:str="") -> ClassifyResponse:
        error = ErrorInfo(code=error_code, message="시뮬레이션 판정 실패") if error_code else None
        return ClassifyResponse(request_id=simulation_id, source_type=job["source_type"], input_path=job["path"],
                                status=Status.ERROR if error_code else Status.SUCCESS, result=None, error=error, elapsed_ms=0)

    #------------------------------------------------------------------
    # 조회 · 취소
    #------------------------------------------------------------------
    def report(self, simulation_id:str, list_limit:Optional[int]=None) -> dict:
        settings = self.require_ready()
        simulation = self.get_store().get(simulation_id)
        if simulation is None:
            raise HTTPException(status_code=404, detail="그 시뮬레이션이 없습니다.")
        limit = settings["LIST_LIMIT"]
        if list_limit is not None:
            limit = max(0, min(list_limit, limit))
        return build_report(simulation, self.get_store().list_items(simulation_id), limit)

    def list_recent(self) -> dict:
        self.require_ready()
        rows:list = []
        for simulation in self.get_store().list_recent(limit=50):
            rows.append({name: simulation[name] for name in ("simulation_id", "status", "candidate", "baseline", "population", "sample",
                                                             "created_by", "created_at", "finished_at")})
        return {"simulations": rows}

    def cancel(self, simulation_id:str) -> dict:
        report = self.report(simulation_id, list_limit=0)
        if not self.get_store().close(simulation_id, "cancelled"):
            raise HTTPException(status_code=409, detail=f"이미 끝난 시뮬레이션입니다 ({report['status']}).")
        return self.report(simulation_id)

    #------------------------------------------------------------------
    # 재분류(POST /reclassify) 앞의 승인 확인 (REQUIRE_FOR_RECLASSIFY 가 켜져 있을 때만)
    #------------------------------------------------------------------
    def check_approval(self, simulation_id:Optional[str]):
        settings = self.settings()
        if not settings["REQUIRE_FOR_RECLASSIFY"]:
            return
        self.require_ready()
        if not simulation_id:
            raise HTTPException(status_code=400, detail="먼저 POST /reclassify/simulate 로 영향을 확인하고 simulation_id 를 넣으세요.")
        simulation = self.get_store().get(simulation_id)
        if simulation is None:
            raise HTTPException(status_code=409, detail="그 시뮬레이션이 없습니다. 다시 시뮬레이션하세요.")
        if simulation["status"] != "done":
            raise HTTPException(status_code=409, detail=f"끝까지 마친 시뮬레이션이 아닙니다 ({simulation['status']}).")
        finished_at = datetime.fromisoformat(simulation["finished_at"])
        if datetime.now(timezone.utc) - finished_at > timedelta(hours=float(settings["APPROVAL_TTL_HOURS"])):
            raise HTTPException(status_code=409, detail="시뮬레이션이 오래됐습니다. 다시 시뮬레이션하세요.")
        candidate = simulation["candidate"]
        is_same_policy = candidate["candidate_policy_version"] == candidate_bundle_version(self.fingerprints_fn(), "")
        if not is_same_policy or candidate["models"] != self.current_models():
            raise HTTPException(status_code=409, detail="지금 서버의 기준이 시뮬레이션한 후보와 다릅니다. 후보를 반영했는지 확인하거나 다시 시뮬레이션하세요.")


#------------------------------------------------------------------
# 경로 붙이기 (GET /reclassify/{batch_id} 보다 먼저 불러야 'simulate' 가 배치 ID 로 읽히지 않음)
#------------------------------------------------------------------
def register_simulate_routes(fastapi_app, service:SimulationService):

    @fastapi_app.post("/reclassify/simulate", status_code=202)
    def create_simulation(request:SimulateRequest):
        return service.create(request)

    @fastapi_app.get("/reclassify/simulate")
    def list_simulations():
        return service.list_recent()

    @fastapi_app.get("/reclassify/simulate/{simulation_id}")
    def get_simulation(simulation_id:str, format:str="json", items:Optional[int]=None):
        if format not in ("json", "md"):
            raise HTTPException(status_code=400, detail="format 은 json 이나 md 입니다.")
        report = service.report(simulation_id, list_limit=items)
        if format == "md":
            return PlainTextResponse(report_markdown(report), media_type="text/markdown; charset=utf-8")
        return report

    @fastapi_app.post("/reclassify/simulate/{simulation_id}/cancel")
    def cancel_simulation(simulation_id:str):
        return service.cancel(simulation_id)
