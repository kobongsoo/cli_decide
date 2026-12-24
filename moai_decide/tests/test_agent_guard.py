#----------------------------------------------------------------------
# moai_decide 에이전트 등급 가드 시험 (MD-029, 서버 쪽) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_agent_guard -v
# - 출처 : specs/MD-029-agent-grade-guard (US1~US3 수락 시나리오 · SC-003 · SC-005)
#----------------------------------------------------------------------
# 확인하는 것 :
#   AgentContextTest — validate_agent_context (빈 값 · 길이 · 글자 · 방향)
#   DecideGuardTest  — decide_guard (observe 판단 · 실패 동작), 설정 검사 (mask · block 거부)
#   GuardStoreTest   — 기록 · 거르기 · 집계 · 보관 기간 정리 · 기간 해석
#   GuardApiTest     — /classify/text 의 guard 칸 · 기록, /agent-guard/events · stats, 원문 없음, 기존 응답 불변
#----------------------------------------------------------------------

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module
from src.classifier.llm_classifier import ERROR_TIMEOUT
from src.server.agent_guard import (AgentGuardStore, decide_guard, merge_agent_guard_settings, parse_period_time,
                                    status_for_error)
from src.server.security import validate_agent_context
import tests.test_text_api as text_api_tests   # 모듈째 가져옴 (TestCase 를 이름으로 가져오면 그 시험이 여기서 또 돎)

SECRET_TEXT = "이 자료는 국방 작전계획 대외비 문서입니다. 외부 유출 금지."
AGENT = {"name": "deepagent", "tool_name": "mpower_save", "direction": "save"}


#######################################################################################################
# agent 칸 검사 (T005)
#######################################################################################################
class AgentContextTest(unittest.TestCase):

    # 정상 이름 (영숫자 · _ - . : /) 통과
    def test_valid(self):
        ok, code, _ = validate_agent_context(agent={"name": "claude-code/1.0", "tool_name": "mcp__a:b.c", "direction": "save"})
        self.assertEqual((ok, code), (True, ""))

    # 없는 값 · 빈 값은 거부하지 않음 (기록할 때 unknown)
    def test_missing_is_ok(self):
        self.assertTrue(validate_agent_context(agent={})[0])
        self.assertTrue(validate_agent_context(agent={"name": "", "tool_name": None, "direction": ""})[0])

    # 64자 초과 · 허용 밖 글자(공백 · 한글 · 줄바꿈) · 모르는 방향 → AGENT_INVALID, 메시지에 받은 값을 넣지 않음
    def test_invalid(self):
        self.assertTrue(validate_agent_context(agent={"name": "a" * 64})[0])
        for agent in [{"name": "a" * 65}, {"tool_name": "작전계획"}, {"name": "a b"}, {"name": "abc\n"}, {"direction": "upload"}]:
            ok, code, message = validate_agent_context(agent=agent)
            self.assertEqual((ok, code), (False, "AGENT_INVALID"), agent)
            self.assertNotIn("작전계획", message)


#######################################################################################################
# 가드 판단 · 설정 (T006)
#######################################################################################################
class DecideGuardTest(unittest.TestCase):

    def setUp(self):
        self.settings = merge_agent_guard_settings({})

    # observe : 늘 allow, 막혔을지(would_block)만 표시
    def test_observe(self):
        self.assertEqual(decide_guard(code="C", status="ok", guard_settings=self.settings),
                         {"mode": "observe", "would_block": True, "decision": "allow", "status": "ok"})
        for code in ["S", "O"]:
            self.assertFalse(decide_guard(code=code, status="ok", guard_settings=self.settings)["would_block"])
        self.settings["BLOCK_GRADES"] = ["C", "S"]
        self.assertTrue(decide_guard(code="S", status="ok", guard_settings=self.settings)["would_block"])

    # 판정 못 함 : open → allow, closed → deny_unverified
    def test_fail_mode(self):
        for status in ["busy", "unavailable", "error"]:
            guard = decide_guard(code=None, status=status, guard_settings=self.settings)
            self.assertEqual((guard["decision"], guard["status"], guard["would_block"]), ("allow", status, False))
        self.settings["FAIL_MODE"] = "closed"
        self.assertEqual(decide_guard(code=None, status="busy", guard_settings=self.settings)["decision"], "deny_unverified")
        self.assertEqual(decide_guard(code="C", status="ok", guard_settings=self.settings)["decision"], "allow")

    # 잘못된 설정은 시작할 때 거부 (mask · block 은 2단계)
    def test_settings(self):
        for section in [{"MODE": "mask"}, {"MODE": "block"}, {"MODE": "x"}, {"FAIL_MODE": "x"}, {"BLOCK_GRADES": ["X"]},
                        {"BLOCK_GRADES": "C"}, {"KEEP_DAYS": -1}]:
            with self.assertRaises(ValueError, msg=str(section)):
                merge_agent_guard_settings({"AGENT_GUARD": section})
        with self.assertRaisesRegex(ValueError, "2단계"):
            merge_agent_guard_settings({"AGENT_GUARD": {"MODE": "block"}})
        merged = merge_agent_guard_settings(None)
        self.assertEqual((merged["MODE"], merged["BLOCK_GRADES"], merged["FAIL_MODE"], merged["KEEP_DAYS"]),
                         ("observe", ["C"], "open", 90))

    # 서버 오류 코드 → 가드 상태
    def test_status_for_error(self):
        cases = {"": "ok", "BUSY": "busy", "MODEL_ERROR": "unavailable", "MODEL_TIMEOUT": "unavailable",
                 "TEXT_API_DISABLED": "unavailable", "TEXT_EMPTY": "error", "INTERNAL_ERROR": "error"}
        for error_code, expected in cases.items():
            self.assertEqual(status_for_error(error_code), expected, error_code)


#######################################################################################################
# 기록 저장소 (T016 · T017)
#######################################################################################################
class GuardStoreTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="moai_guard_")
        self.db_path = os.path.join(self.temp_dir.name, "guard.db")
        self.store = AgentGuardStore(db_path=self.db_path, keep_days=90)

    def tearDown(self):
        self.temp_dir.cleanup()

    # 시험용 기록 한 줄
    def _event(self, **changes) -> dict:
        event = {"agent": "a1", "tool_name": "t1", "direction": "save", "mode": "observe", "code": "O", "confidence": 0.9,
                 "would_block": False, "decision": "allow", "status": "ok", "error_code": "", "text_sha12": "0" * 12,
                 "text_len": 10, "cached": False, "policy_version": "sha256:a", "request_id": "r", "client_ref": None,
                 "elapsed_ms": 5}
        event.update(changes)
        return event

    # 쓰기 → 거르기 → 집계
    def test_list_and_stats(self):
        self.store.save_event(self._event(code="C", would_block=True))
        self.store.save_event(self._event(agent="a2", tool_name="t2"))
        self.store.save_event(self._event(code=None, confidence=None, status="busy", error_code="BUSY"))
        self.assertEqual(len(self.store.list_events(limit=100)), 3)
        self.assertEqual(self.store.list_events(limit=100)[0]["status"], "busy")   # 최근 것이 먼저
        self.assertEqual(len(self.store.list_events(limit=2)), 2)
        self.assertEqual(len(self.store.list_events(limit=100, agent="a2")), 1)
        self.assertEqual(len(self.store.list_events(limit=100, tool_name="t1")), 2)
        blocked = self.store.list_events(limit=100, code="C", would_block=True)
        self.assertEqual((len(blocked), blocked[0]["would_block"], blocked[0]["cached"]), (1, True, False))

        stats = self.store.get_stats()
        self.assertEqual((stats["total"], stats["would_block"], stats["busy"]), (3, 1, 1))
        self.assertEqual(stats["by_code"], {"C": 1, "S": 0, "O": 1})
        self.assertEqual(stats["by_agent_tool"], {"a1": {"t1": 2}, "a2": {"t2": 1}})
        self.assertEqual(stats["errors_by_code"], {"BUSY": 1})

    # 기간 거르기 · KEEP_DAYS 지난 행 삭제 (0 이면 안 지움)
    def test_period_and_cleanup(self):
        now = datetime.now(timezone.utc)
        self.store.save_event(self._event(request_id="old"), created_at=now - timedelta(days=91))
        self.store.save_event(self._event(request_id="mid"), created_at=now - timedelta(days=89))
        self.store.save_event(self._event(request_id="new"), created_at=now)
        self.assertEqual(self.store.get_stats(since=now - timedelta(days=1))["total"], 1)
        self.assertEqual(self.store.get_stats(until=now - timedelta(days=90))["total"], 1)

        AgentGuardStore(db_path=self.db_path, keep_days=0)
        self.assertEqual(self.store.get_stats()["total"], 3)
        self.assertEqual(self.store.delete_old_events(), 1)
        ids = [event["request_id"] for event in self.store.list_events(limit=10)]   # 남은 기록
        self.assertEqual(ids, ["new", "mid"])

    # 날짜만 주면 이 컴퓨터 시간대의 하루, until 은 그날 끝까지
    def test_parse_period(self):
        since = parse_period_time(text="2026-12-23", is_until=False)
        until = parse_period_time(text="2026-12-23", is_until=True)
        self.assertEqual(until - since, timedelta(days=1))
        self.assertEqual(since, datetime(2026, 12, 23).astimezone())
        self.assertEqual(parse_period_time(text="2026-12-23T01:00:00+00:00", is_until=True),
                         datetime(2026, 12, 23, 1, tzinfo=timezone.utc))
        self.assertIsNone(parse_period_time(text="", is_until=False))
        with self.assertRaises(ValueError):
            parse_period_time(text="어제", is_until=False)


#######################################################################################################
# /classify/text · /agent-guard/* (T011 · T016 · T019, SC-003 · SC-005)
#######################################################################################################
class GuardApiTest(text_api_tests.TextApiTestBase):

    def setUp(self):
        super().setUp()
        self.settings["AGENT_GUARD"] = {"ENABLED": True}
        app_module._reset_agent_guard_state()

    def tearDown(self):
        app_module._reset_agent_guard_state()
        super().tearDown()

    # 조회 도우미
    def _events(self, **filters) -> list:
        return app_module.list_agent_guard_events(**filters).items

    # US1-1 · US2-1 : agent 칸 → guard 칸 + 기록 한 줄
    def test_guard_and_event(self):
        status_code, body, _ = self._post(SECRET_TEXT + "\nPROBS 0.95 0.04 0.01", agent=AGENT, client_ref="run_1")
        self.assertEqual(status_code, 200)
        self.assertEqual(body["guard"], {"mode": "observe", "would_block": True, "decision": "allow", "status": "ok"})
        event = self._events()[0]
        self.assertEqual((event.agent, event.tool_name, event.direction), ("deepagent", "mpower_save", "save"))
        self.assertEqual((event.code, event.would_block, event.decision, event.status), ("C", True, "allow", "ok"))
        self.assertEqual((event.confidence, event.request_id, event.client_ref), (0.95, body["request_id"], "run_1"))
        self.assertEqual((len(event.text_sha12), event.policy_version), (12, self.registry.version))

    # 캐시 적중도 호출마다 기록 (cached=true)
    def test_cached_event(self):
        self._post("같은 글", agent=AGENT)
        self._post("같은 글", agent=AGENT)
        flags = [event.cached for event in self._events()]   # 최근 것부터
        self.assertEqual(flags, [True, False])

    # SC-005 : agent 칸이 없으면 응답에 guard 키 자체가 없고 기록도 없음
    def test_without_agent(self):
        body = self._post("일반 호출")[1]
        self.assertNotIn("guard", body)
        self.assertEqual(self._events(), [])

    # 꺼짐 : agent 칸 무시 (값이 틀려도), 조회는 503
    def test_disabled(self):
        self.settings["AGENT_GUARD"] = {"ENABLED": False}
        app_module._reset_agent_guard_state()
        status_code, body, _ = self._post("꺼짐", agent={"name": "틀린 이름"})
        self.assertEqual((status_code, "guard" in body), (200, False))
        for endpoint in [app_module.list_agent_guard_events, app_module.get_agent_guard_stats]:
            with self.assertRaises(app_module.HTTPException) as context:
                endpoint()
            self.assertEqual(context.exception.status_code, 503)

    # agent 칸 빈 값 → unknown, 잘못된 값 → 400 (모델 안 부름)
    def test_agent_values(self):
        self._post("이름 없음", agent={})
        event = self._events()[0]
        self.assertEqual((event.agent, event.tool_name, event.direction), ("unknown", "unknown", "other"))
        calls_before = len(self.fake.calls)
        status_code, body, _ = self._post("글", agent={"name": "틀린 이름"})
        self.assertEqual((status_code, body["error"]["code"]), (400, "AGENT_INVALID"))
        self.assertEqual(len(self.fake.calls), calls_before)

    # BUSY · 시간 초과 · 입력 오류도 기록 (code 없음)
    def test_failures_recorded(self):
        app_module._g_classifier = text_api_tests.TextFakeClassifier(error_code=ERROR_TIMEOUT)
        body = self._post("시간 초과", agent=AGENT)[1]
        self.assertEqual((body["guard"]["status"], body["guard"]["decision"]), ("unavailable", "allow"))

        self.settings["TEXT_API"]["QUEUE_WAIT_MS"] = 10
        gate = app_module._text_api_state(text_settings=self.settings["TEXT_API"])[1]
        gate.acquire(wait_ms=0)
        gate.acquire(wait_ms=0)
        status_code, body, headers = self._post("몰림", agent=AGENT)
        self.assertEqual((status_code, body["guard"]["status"], headers["Retry-After"]), (503, "busy", "1"))
        self._post("  ", agent=AGENT)

        stats = app_module.get_agent_guard_stats()
        self.assertEqual((stats.total, stats.busy), (3, 1))
        self.assertEqual(stats.errors_by_code, {"MODEL_TIMEOUT": 1, "BUSY": 1, "TEXT_EMPTY": 1})
        self.assertIsNone(self._events()[0].code)

    # SC-003 : DB 파일 · 서버 출력 어디에도 원문 조각이 없음. client_ref 에 글을 넣어도 남기지 않음
    def test_no_original_text(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self._post(SECRET_TEXT, agent=AGENT, client_ref=SECRET_TEXT)
        with sqlite3.connect(self.db_path) as conn:
            dumped = "\n".join(conn.iterdump())
        self.assertIn("deepagent", dumped)
        for start in range(0, len(SECRET_TEXT) - 8 + 1):
            piece = SECRET_TEXT[start:start + 8]   # 원문 8자 조각
            self.assertNotIn(piece, dumped)
            self.assertNotIn(piece, output.getvalue())

    # 기록 실패는 응답을 바꾸지 않음
    def test_save_failure(self):
        store = app_module._agent_guard_state()[1]
        store.db_path = os.path.join(self.work_dir, "없는폴더", "x.db")
        status_code, body, _ = self._post("기록 실패", agent=AGENT)
        self.assertEqual((status_code, body["guard"]["status"]), (200, "ok"))

    # 조회 인자 : 잘못된 날짜 400, limit 상한
    def test_query_arguments(self):
        for index in range(3):
            self._post(f"글 {index}", agent=AGENT)
        self.assertEqual(len(self._events(limit=2)), 2)
        self.settings["AGENT_GUARD"]["EVENTS_LIMIT"] = 1
        app_module._reset_agent_guard_state()
        self.assertEqual(len(self._events(limit=100)), 1)
        with self.assertRaises(app_module.HTTPException) as context:
            self._events(since="어제")
        self.assertEqual(context.exception.status_code, 400)
        today = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(app_module.get_agent_guard_stats(since=today, until=today).total, 3)


if __name__ == "__main__":
    unittest.main()
