"""The scheduled review measures what a person checks when asked to go through the run (run 20261121-140755: it said
ok five times while the bot looped, starved for plates, left the labs idle and 22 of 62 sites stood still)."""

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "stream"))


def test_watchdog_copilot_default_is_mai_code_2_flash():
    import watchdog as w

    assert w.COPILOT_WATCHDOG_MODEL == "mai-code-2-flash"


def test_fix_sessions_have_a_bounded_tool_budget():
    import watchdog as w

    assert hasattr(w, "COPILOT_FIX_TOOL_CALLS")
    assert w.COPILOT_FIX_TOOL_CALLS <= 32
    assert w.COPILOT_FIX_TURNS <= 64


def test_fix_session_reuses_one_persistent_copilot_session(tmp_path, monkeypatch):
    import watchdog as w
    from bots import openai_bot
    from types import SimpleNamespace

    (tmp_path / "bots").mkdir()

    class Client:
        def __init__(self):
            self.opened = []
            self.sent = []
            self.closed = 0
            self.api_calls = 0
            self.prompt_tokens = 0
            self.completion_tokens = 0

        def open_session(self, model, system_message, tools, parallel_tool_calls=False):
            self.opened.append((model, system_message, tools, parallel_tool_calls))

        def send_session(self, prompt, timeout):
            self.sent.append((prompt, timeout))
            self.api_calls += 1
            self.prompt_tokens += 100
            self.completion_tokens += 20
            if len(self.sent) == 1:
                call = SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(
                        name="search_code",
                        arguments='{"query":"needle","path":"bots"}',
                    ),
                )
                message = SimpleNamespace(content="", tool_calls=[call])
            else:
                message = SimpleNamespace(
                    content=json.dumps({
                        "fixed": True,
                        "restart": False,
                        "restart_reason": "The fix is localized.",
                        "needs_approval": None,
                        "summary": "Applied a bounded fix.",
                        "report": "Tests pass.",
                    }),
                    tool_calls=None,
                )
            return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)

        def close_session(self):
            self.closed += 1

        def usage_summary(self):
            return {
                "api_calls": self.api_calls,
                "credits": None,
                "models": {},
                "requested_model": "mai-code-2-flash",
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
            }

        def close(self):
            pass

    client = Client()
    monkeypatch.setattr(openai_bot, "make_client", lambda *_args: client)
    state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}

    out = w.run_copilot(
        "Fix", "mai-code-2-flash", True, root=tmp_path, state=state,
        max_turns=w.COPILOT_FIX_TURNS,
    )

    assert out["fixed"] is True
    assert len(client.opened) == 1
    assert len(client.sent) == 2
    assert client.closed == 1
    assert state["usage"]["api_calls"] == 2
    assert len(state["usage_turns"]) == 2


def test_fix_sessions_stop_after_the_tool_budget(tmp_path, monkeypatch):
    import watchdog as w
    from bots import openai_bot
    from types import SimpleNamespace

    (tmp_path / "bots").mkdir()

    class Completions:
        calls = 0

        def create(self, **kwargs):
            self.calls += 1
            if kwargs["tools"]:
                call = SimpleNamespace(
                    id=f"call-{self.calls}",
                    function=SimpleNamespace(
                        name="search_code",
                        arguments='{"query":"needle","path":"bots"}',
                    ),
                )
                message = SimpleNamespace(content="", tool_calls=[call])
            else:
                message = SimpleNamespace(
                    content=json.dumps({
                        "fixed": True,
                        "restart": False,
                        "restart_reason": "The fix is localized.",
                        "needs_approval": None,
                        "summary": "Applied a bounded fix.",
                        "report": "Tests pass.",
                    }),
                    tool_calls=None,
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message)],
                usage=None,
            )

    completions = Completions()

    class Client:
        chat = SimpleNamespace(completions=completions)

        def usage_summary(self):
            return {"api_calls": completions.calls, "credits": None, "models": {}}

        def close(self):
            pass

    monkeypatch.setattr(openai_bot, "make_client", lambda *_args: Client())
    state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}
    out = w.run_copilot(
        "Fix", "fusion", True, root=tmp_path, state=state, max_turns=w.COPILOT_FIX_TURNS
    )

    assert out["fixed"] is True
    assert completions.calls == w.COPILOT_FIX_TOOL_CALLS + 1


def test_copilot_history_keeps_only_recent_tool_results():
    import watchdog as w

    messages = [{"role": "system", "content": "system"}]
    messages += [{"role": "tool", "tool_call_id": f"call-{number}", "content": "x" * 1000}
                 for number in range(6)]

    w._compact_copilot_history(messages)

    tool_messages = [message for message in messages if message["role"] == "tool"]
    assert all("omitted" in tool_messages[number]["content"] for number in range(2))
    assert all(tool_messages[number]["content"] == "x" * 1000 for number in range(2, 6))


def test_copilot_request_retries_one_idle_timeout():
    import watchdog as w

    class Completions:
        attempts = 0

        def create(self, **kwargs):
            self.attempts += 1
            if self.attempts == 1:
                raise TimeoutError("session idle")
            return {"ok": True}

    class Client:
        chat = type("Chat", (), {"completions": Completions()})()

    result = w._create_copilot_response(
        Client(),
        "mai-code-2-flash",
        [{"role": "user", "content": "Fix"}],
        [],
        600.0,
    )
    assert result == {"ok": True}
    assert Client.chat.completions.attempts == 2


def _run(tmp_path, events, live):
    d = tmp_path / "20261121-140755-c977a4"
    d.mkdir()
    (d / "bot_events.jsonl").write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
    (d / "bot_live.json").write_text(json.dumps(live), encoding="utf-8")
    (d / "meta.json").write_text("{}", encoding="utf-8")
    (d / "actions.jsonl").write_text("", encoding="utf-8")
    return d


def test_the_review_packet_lists_every_problem_a_person_would_find(tmp_path):
    import watchdog as w
    now = time.time()
    ev = [{"t": now - 600, "kind": "milestone", "minute": 100.0, "ids": ["oil"]},
          {"t": now - 500, "kind": "goal_end", "goal": "build workshop {'item': 'plastic-bar'}", "ok": False,
           "result": "could not get 801 iron-plate in time", "game_minutes": 18.8},
          {"t": now - 400, "kind": "goal_end", "goal": "relink {'site': 56, 'item': 'iron-plate'}", "ok": True,
           "result": "1/1 fed", "game_minutes": 2},
          {"t": now - 300, "kind": "goal_end", "goal": "relink {'site': 56, 'item': 'iron-plate'}", "ok": True,
           "result": "1/1 fed", "game_minutes": 2},
          {"t": now - 200, "kind": "aged", "goal": "build pumpjack", "waited_min": 25.5},
          {"t": now - 100, "kind": "pumps", "note": "site 81: its 441-tile pipe line overextends"}]
    sites = [{"id": i, "kind": "electric_mine", "resource": "iron-ore",
              "health": {"waiting_for_space_in_destination": 2}} for i in range(5)]
    live = {"updated": now, "game_minute": 220.0, "research": {"progress": 0, "queue": {}},
            "foreman": {"problems": ["labs were idle: queued plastics"]}, "base": sites}
    d = _run(tmp_path, ev, live)
    keys = {f["key"] for f in w.packet(d, 3600, None)["findings"]}
    assert {"gathering", "slow-goals", "repeated-repairs", "plan-starved", "research-idle", "idle-sites",
            "fluid", "no-milestone"} <= keys


def test_the_packet_says_where_game_time_went(tmp_path):
    """Real goal_end events carry no duration: it comes from the goal's start and end minutes, and a long goal is a
    finding even then (the blue-science build that spent 15 minutes on power before failing on its water)."""
    import watchdog as w
    now = time.time()
    blue = "build workshop {'item': 'chemical-science-pack', 'per_minute': 12}"
    ev = [{"t": now - 900, "kind": "milestone", "minute": 630.0, "ids": ["x"]},
          {"t": now - 800, "kind": "goal_start", "goal": blue, "minute": 635.0},
          {"t": now - 700, "kind": "goal_end", "goal": blue, "ok": False, "minute": 650.3,
           "result": "chemical-science-pack needs water and the nearest shore is 407 tiles"},
          {"t": now - 600, "kind": "goal_start", "goal": "relink {'site': 22}", "minute": 650.3},
          {"t": now - 500, "kind": "goal_end", "goal": "relink {'site': 22}", "ok": True, "minute": 653.3}]
    live = {"updated": now, "game_minute": 660.0, "research": {"current": "x", "queue": ["y"]},
            "foreman": {"problems": []}, "base": []}
    d = _run(tmp_path, ev, live)
    (d / "resume-1.log").write_text("[crew] power first: 4490 kW more would leave -1535 kW spare\n", encoding="utf-8")
    p = w.packet(d, 3600, None)
    assert p["window"]["time_by_kind"] == {"build": 15.3, "relink": 3.0}
    assert p["window"]["longest_goals"][0]["goal"].startswith("build workshop")
    assert any("power first" in x for x in p["process_log_tail"])
    assert "slow-goals" in {f["key"] for f in p["findings"]}


def test_full_run_packet_includes_events_and_actions_outside_the_recent_window(tmp_path):
    import watchdog as w
    now = time.time()
    goal = "build workshop {'item': 'iron-plate'}"
    events = [
        {"t": now - 7200, "kind": "goal_start", "goal": goal, "minute": 1.0},
        {"t": now - 7100, "kind": "goal_end", "goal": goal, "ok": False, "minute": 11.0,
         "result": "could not get iron-plate in time"},
        {"t": now - 60, "kind": "goal_end", "goal": "research automation", "ok": True, "minute": 40.0},
    ]
    d = _run(tmp_path, events, {"game_minute": 40.0, "base": []})
    actions = [{"t": now - 7200, "ok": True, "action": {"type": "place", "entity": "transport-belt",
                                                            "x": 1, "y": 2}}] * 4
    actions += [{"t": now - 7100, "ok": True, "action": {"type": "pickup", "x": 1, "y": 2}}] * 3
    (d / "actions.jsonl").write_text("\n".join(json.dumps(a) for a in actions), encoding="utf-8")

    p = w.packet(d, 60, None, full_run=True)
    recent = w.packet(d, 60, None)

    assert p["review_scope"] == "entire_game"
    assert p["window"]["goals_failed"] == 1
    assert p["window"]["time_by_kind"] == {"build": 10.0}
    assert p["window"]["rebuilt_spots"]["spots"] == 1
    assert "gathering" in {f["key"] for f in p["findings"]}
    assert recent["window"]["goals_failed"] == 0
    assert recent["window"]["rebuilt_spots"]["spots"] == 0


def test_a_clean_hour_has_no_findings(tmp_path):
    import watchdog as w
    now = time.time()
    ev = [{"t": now - 600, "kind": "milestone", "minute": 200.0, "ids": ["oil"]},
          {"t": now - 500, "kind": "goal_end", "goal": "build factory {'item': 'x'}", "ok": True,
           "result": "built", "game_minutes": 4}]
    live = {"updated": now, "game_minute": 220.0, "research": {"current": "plastics", "queue": ["engine"]},
            "foreman": {"problems": []}, "base": [{"id": 1, "kind": "factory", "health": {"working": 4}}]}
    d = _run(tmp_path, ev, live)
    assert w.packet(d, 3600, None)["findings"] == []


def test_postmortem_markdown_is_readable_and_ordered(tmp_path):
    import watchdog as w

    d = tmp_path / "20261128-145600-c977a4"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"task": "freeplay-open", "map": "seed-1"}), encoding="utf-8")
    (d / "result.json").write_text(json.dumps({"end_reason": "stopped"}), encoding="utf-8")
    out = {
        "verdict": "problems",
        "certain": True,
        "title": "Coal routing blocked progress",
        "summary": "A coal trunk failed repeatedly.",
        "analysis": "## 1. Executive summary\n\nThe run lost 60 minutes.",
        "improvements": ["Stop repeated coal trunks.", "Add a coal source near power."],
    }
    report = w.postmortem_markdown(d, {"end_reason": "stopped"}, out)

    assert "# Coal routing blocked progress" in report
    assert "- Verdict: `problems`" in report
    assert "1. Stop repeated coal trunks." in report
    assert "2. Add a coal source near power." in report
    assert "## Machine evidence" in report


def test_run_postmortem_writes_packet_verdict_and_report(tmp_path, monkeypatch):
    import watchdog as w

    d = tmp_path / "runs" / "20261128-145600-c977a4"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"task": "freeplay-open", "map": "seed-1"}), encoding="utf-8")
    (d / "result.json").write_text(json.dumps({"end_reason": "stopped"}), encoding="utf-8")

    monkeypatch.setattr(w, "ROOT", tmp_path)
    monkeypatch.setattr(w, "REVIEWS", tmp_path / "runs" / "watch" / "reviews")
    monkeypatch.setattr(w, "packet", lambda *_args, **_kwargs: {"run_id": d.name, "game_minute": 690})
    monkeypatch.setattr(w, "run_copilot", lambda *_args, **_kwargs: {
        "verdict": "problems",
        "certain": True,
        "title": "Repeated coal routing",
        "summary": "The run repeated a failing trunk.",
        "analysis": "## 1. Executive summary\n\nCoal routing cost the run.",
        "improvements": ["Hold repeated failures until terrain changes."],
    })

    result = w.run_postmortem(d)

    assert result["ok"]
    assert (tmp_path / "runs" / "watch" / "reviews").is_dir()
    assert Path(result["packet"]).is_file()
    assert Path(result["verdict"]).is_file()
    assert Path(result["report"]).is_file()
    assert Path(result["report"]) == d / "postmortem.md"
    assert Path(result["report"]).read_text(encoding="utf-8").startswith("# Repeated coal routing")


def test_watchdog_keeps_a_stopped_run_reviewable(tmp_path):
    import watchdog as w

    d = tmp_path / "20261128-145600-stopped"
    d.mkdir()
    (d / "result.json").write_text(json.dumps({"end_reason": "stopped"}), encoding="utf-8")

    class LatestRuns:
        def dirs(self):
            return [d]

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.runs = LatestRuns()
    assert dog.playing_run() == d


@pytest.mark.parametrize("fresh", [False, True])
def test_comeback_check_stops_when_new_run_result_appears(tmp_path, monkeypatch, fresh):
    import watchdog as w
    from types import SimpleNamespace

    old = "old-run"
    run = tmp_path / ("new-run" if fresh else old)
    run.mkdir()
    result = run / "result.json"
    if not fresh:
        result.write_text(json.dumps({"status": "finished", "end_reason": "ended_by_team"}))
    previous = w._result_marker(run)
    checks, alerts = [], []
    now = [0]

    def sleep(seconds):
        now[0] += seconds
        if now[0] == 30:
            result.write_text(json.dumps({"status": "finished", "end_reason": "time_up", "score": 143}))

    monkeypatch.setattr(w.time, "time", lambda: now[0])
    monkeypatch.setattr(w.time, "sleep", sleep)
    monkeypatch.setattr(w, "log", lambda *_args: None)
    monkeypatch.setattr(w, "new_alert", lambda *args, **kwargs: alerts.append((args, kwargs)))
    dog = w.Watchdog.__new__(w.Watchdog)
    dog.runs = SimpleNamespace(latest=lambda: run)
    monkeypatch.setattr(dog, "comeback_state",
                        lambda *_args: checks.append(now[0]) or {"run": True, "bot playing": False,
                                                               "game server up": False, "_run_id": run.name})

    dog._check_comeback("resume", old, fresh, None, 360, previous)

    assert checks == [15]
    assert now[0] == 30
    assert len(alerts) == 1
    assert alerts[0][0][0] == run.name
    assert "time_up" in alerts[0][0][3]


def test_comeback_check_keeps_waiting_for_a_resuming_run(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "old-run"
    run.mkdir()
    (run / "result.json").write_text(json.dumps({"status": "finished", "end_reason": "ended_by_team"}))
    previous = w._result_marker(run)
    checks = []
    now = [0]
    monkeypatch.setattr(w.time, "time", lambda: now[0])
    monkeypatch.setattr(w.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(w, "log", lambda *_args: None)
    monkeypatch.setattr(w, "write_status", lambda **_kwargs: None)
    monkeypatch.setattr(w, "new_alert", lambda *_args, **_kwargs: pytest.fail("startup should not fail"))
    dog = w.Watchdog.__new__(w.Watchdog)
    dog.runs = SimpleNamespace(latest=lambda: run)

    def state(*_args):
        checks.append(now[0])
        if now[0] == 30:
            (run / "result.json").unlink()
            return {"run": True, "bot playing": True, "game server up": True, "_run_id": run.name}
        return {"run": True, "bot playing": False, "game server up": False, "_run_id": run.name}

    monkeypatch.setattr(dog, "comeback_state", state)
    dog._check_comeback("resume", run.name, False, None, 360, previous)
    assert checks == [15, 30]


def test_resume_captures_previous_result_before_starting_process(tmp_path, monkeypatch):
    import watchdog as w

    run = tmp_path / "old-run"
    run.mkdir()
    result = run / "result.json"
    result.write_text(json.dumps({"status": "finished", "end_reason": "ended_by_team"}))
    previous = w._result_marker(run)
    calls = []
    monkeypatch.setattr(w, "saves", lambda _run: [{"complete": True, "name": "save", "minute": 26}])

    def resume(_run, _save):
        result.unlink()
        return {"ok": True}

    monkeypatch.setattr(w, "request_resume", resume)
    monkeypatch.setattr(w, "log", lambda *_args: None)
    dog = w.Watchdog.__new__(w.Watchdog)
    dog._answering = None
    monkeypatch.setattr(dog, "check_comeback", lambda *args, **kwargs: calls.append((args, kwargs)))

    dog.resume(run)
    assert calls[0][1]["previous_result"] == previous


def test_comeback_check_reports_startup_timeout_without_new_result(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "old-run"
    run.mkdir()
    (run / "result.json").write_text(json.dumps({"status": "finished", "end_reason": "ended_by_team"}))
    previous = w._result_marker(run)
    alerts = []
    now = [0]
    monkeypatch.setattr(w.time, "time", lambda: now[0])
    monkeypatch.setattr(w.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(w, "log", lambda *_args: None)
    monkeypatch.setattr(w, "new_alert", lambda *args, **kwargs: alerts.append(args))
    dog = w.Watchdog.__new__(w.Watchdog)
    dog.runs = SimpleNamespace(latest=lambda: run)
    monkeypatch.setattr(dog, "comeback_state",
                        lambda *_args: {"run": True, "bot playing": False, "game server up": False,
                                        "_run_id": run.name})

    dog._check_comeback("resume", run.name, False, None, 30, previous)
    assert len(alerts) == 1
    assert "bot playing, game server up missing" in alerts[0][2]


def test_upgrade_worktree_error_lists_scoped_dirty_files(tmp_path):
    import subprocess
    import watchdog as w

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.name", "Upgrade Test")
    git("config", "user.email", "upgrade@example.invalid")
    (tmp_path / "bots").mkdir()
    (tmp_path / "tests").mkdir()
    bot = tmp_path / "bots" / "crew.py"
    test = tmp_path / "tests" / "test_new.py"
    bot.write_text("before\n", encoding="utf-8")
    test.write_text("def test_new():\n    pass\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "initial")

    assert w._upgrade_worktree_error(tmp_path) is None

    bot.write_text("after\n", encoding="utf-8")
    test.unlink()

    error = w._upgrade_worktree_error(tmp_path)
    assert "bots/crew.py (modified)" in error
    assert "tests/test_new.py (deleted)" in error


def test_watchdog_stops_review_schedule_without_an_active_run(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "20261128-145600-stopped"
    run.mkdir()
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "_running", lambda _d: False)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=20, model=None))
    dog.runs = SimpleNamespace(latest=lambda: run)

    assert dog.sync_review_schedule() is False
    assert dog.next_check is None
    assert json.loads((tmp_path / "status.json").read_text())["next_check"] is None
    assert dog.request_review() == "No active run is available to review."


def test_watchdog_reschedules_when_a_run_becomes_active(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "20261128-150000-active"
    run.mkdir()
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "stats.json")
    monkeypatch.setattr(w.time, "time", lambda: 1000)
    monkeypatch.setattr(w, "_running", lambda _d: True)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=20, model=None))
    dog.runs = SimpleNamespace(latest=lambda: run)
    dog.next_check = None
    dog.first_review_pending = False

    assert dog.sync_review_schedule() is True
    assert dog.next_check == 2200


def test_resetting_watchdog_interval_restarts_the_active_timer(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "20261128-150000-active"
    run.mkdir()
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "WATCH", tmp_path)
    monkeypatch.setattr(w.time, "time", lambda: 1000)
    monkeypatch.setattr(w, "_running", lambda _d: True)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=5, model=None))
    dog.runs = SimpleNamespace(latest=lambda: run)
    dog.next_check = 1050

    dog.reset_review_interval(10)

    assert dog.a.interval == 10 and dog.next_check == 1600
    assert json.loads((tmp_path / "status.json").read_text())["next_check"] == "1970-01-01T00:26:40+00:00"

    monkeypatch.setattr(w, "_running", lambda _d: False)
    dog.reset_review_interval(20)
    assert dog.next_check is None
    monkeypatch.setattr(w, "_running", lambda _d: True)
    assert dog.sync_review_schedule() is True
    assert dog.next_check == 2200


def test_resetting_watchdog_interval_during_pause_or_review(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "WATCH", tmp_path)
    monkeypatch.setattr(w.time, "time", lambda: 1000)
    monkeypatch.setattr(w, "_running", lambda _d: True)
    dog = w.Watchdog(SimpleNamespace(now=True, interval=20, unsure_interval=5, model=None))
    dog.runs = SimpleNamespace(latest=lambda: tmp_path)
    dog.pause_review_schedule()
    dog.reset_review_interval(10)
    assert dog.next_check is None and dog.paused_review_seconds == 600
    dog.resume_review_schedule()
    assert dog.next_check == 1600

    dog.next_check = 1000
    monkeypatch.setattr(dog, "review", lambda **_kwargs: dog.reset_review_interval(15) or "unsure")
    dog.review_due()
    assert dog.next_check == 1900


def test_watchdog_schedule_api_requires_auth_and_valid_interval(tmp_path, monkeypatch):
    import launcher_common
    import watchdog as w
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from types import SimpleNamespace
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "WATCH", tmp_path)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=5, model=None))
    dog.runs = SimpleNamespace(latest=lambda: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), w.make_handler(dog.runs, "test-token", dog))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}/api/schedule"
    try:
        for body, token, code in [(b'{"interval_minutes": 10}', None, 401),
                                  (b'{"interval_minutes": true}', "test-token", 400),
                                  (b'{"interval_minutes": 0}', "test-token", 400)]:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            with pytest.raises(HTTPError) as error:
                urlopen(Request(url, data=body, headers=headers))
            assert error.value.code == code
        request = Request(url, data=b'{"interval_minutes": 10}',
                          headers={"Authorization": "Bearer test-token"})
        with urlopen(request) as response:
            assert json.loads(response.read()) == {"ok": True, "interval_minutes": 10}
        assert dog.a.interval == 10 and dog.next_check is None
        token_file = tmp_path / "token"
        token_file.write_text("test-token", encoding="utf-8")
        monkeypatch.setattr(launcher_common, "WATCHDOG_TOKEN", token_file)
        monkeypatch.setattr(launcher_common, "WATCHDOG_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setattr(launcher_common, "watchdog_status", lambda **_kwargs: {"busy": False})
        monkeypatch.setattr(launcher_common, "ensure_monitor", lambda _executable: None)
        launcher_common.start_watchdog("python.exe", 20)
        assert dog.a.interval == 20 and dog.next_check is None
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_fixing_pauses_and_resumes_review_timer(tmp_path, monkeypatch):
    import watchdog as w
    from pathlib import Path
    from types import SimpleNamespace

    now = [1000]
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w.time, "time", lambda: now[0])

    def fake_stats(**changes):
        state = getattr(fake_stats, "state", {"upgrades": 0})
        state.update(changes)
        fake_stats.state = state
        return state

    monkeypatch.setattr(w, "stats", fake_stats)
    monkeypatch.setattr(w, "update_alert", lambda *_args, **_kwargs: None)
    dog = w.Watchdog.__new__(w.Watchdog)
    dog.active_tasks = 0
    dog.next_check = 1100
    dog.review_paused = False
    dog.paused_review_seconds = None

    def fix_while_paused(*_args):
        assert dog.review_paused is True
        assert dog.next_check is None
        assert w.status_body(
            SimpleNamespace(latest=lambda: None), dog
        )["review_paused"] is True
        now[0] = 2000

    dog._fix = fix_while_paused
    dog.fix({"id": "alert"}, Path("run"), "")

    assert dog.review_paused is False
    assert dog.next_check == 2100
    assert w.status_body(
        SimpleNamespace(latest=lambda: None), dog
    )["review_paused"] is False


def test_watchdog_reviews_the_newest_game_not_an_older_running_game(tmp_path):
    import watchdog as w

    older = tmp_path / "20261128-140000-older"
    newest = tmp_path / "20261128-150000-newest"
    older.mkdir()
    newest.mkdir()

    class Runs:
        def dirs(self):
            return [newest, older]

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.runs = Runs()
    assert dog.playing_run() == newest


def test_watchdog_has_no_obs_control_api():
    import watchdog as w

    forbidden = (
        "obs_scene", "obs_call", "obs_streaming", "stream_state",
        "start_stream", "stop_stream", "follow_schedule", "ensure_relay",
    )
    assert not any(hasattr(w, name) for name in forbidden)

    source = (ROOT / "stream" / "watchdog.py").read_text(encoding="utf-8")
    assert "obsws-python" not in source
    assert "ensure_relay" not in source
    assert "/api/stream/" not in source


def test_watchdog_status_reports_active_tasks(tmp_path, monkeypatch):
    import watchdog as w

    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "stats.json")

    class Runs:
        def latest(self):
            return None

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.active_tasks = 1
    assert w.status_body(Runs(), dog)["busy"] is True

    dog.active_tasks = 0
    assert w.status_body(Runs(), dog)["busy"] is False


def test_watchdog_status_marks_stale_or_finished_run_not_playing(tmp_path, monkeypatch):
    import json
    import time
    import watchdog as w

    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "stats.json")
    run_dir = tmp_path / "runs" / "20261205-150000-abcdef"
    run_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text("{}", encoding="utf-8")

    live = {"status": "playing", "updated": time.time() - 31}
    (run_dir / "bot_live.json").write_text(json.dumps(live), encoding="utf-8")

    class Runs:
        def latest(self):
            return run_dir

    assert w.status_body(Runs())["playing"] is False

    live["updated"] = time.time()
    (run_dir / "bot_live.json").write_text(json.dumps(live), encoding="utf-8")
    (run_dir / "result.json").write_text(
        json.dumps({"status": "void", "end_reason": "stopped_by_organizer"}),
        encoding="utf-8",
    )
    assert w.status_body(Runs())["playing"] is False


def test_manual_review_updates_open_report_and_resets_schedule(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    run = tmp_path / "20261128-150000-abcdef"
    run.mkdir()
    monkeypatch.setattr(w, "WATCH", tmp_path)
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "stats.json")
    monkeypatch.setattr(w, "REVIEWS", tmp_path / "reviews")
    monkeypatch.setattr(w.time, "time", lambda: 1000)
    monkeypatch.setattr(w, "_running", lambda _d: True)
    alerts = [{"id": "existing", "run_id": run.name, "kind": "problems", "status": "open"}]
    monkeypatch.setattr(w, "load_alerts", lambda: alerts)
    monkeypatch.setattr(w, "packet", lambda *_a, **_kw: {"game_minute": 30, "flags": []})
    monkeypatch.setattr(w, "factorio_running", lambda: False)
    updates = []
    monkeypatch.setattr(w, "update_alert", lambda aid, **changes: updates.append((aid, changes)))

    def copilot(*_args, state, **_kwargs):
        state["usage"] = {"credits": 0.125, "models": {"model-used": 2}, "api_calls": 2}
        return {"verdict": "problems", "certain": True, "title": "Issue", "summary": "Still stuck",
                "analysis": "Overall review", "findings": [
                    {"title": "Power shortage", "description": "Power evidence and fix plan."},
                    {"title": "Idle labs", "description": "Research evidence and fix plan."},
                ], "improvements": []}

    monkeypatch.setattr(w, "run_copilot", copilot)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=5, model="fusion"))
    dog.runs = SimpleNamespace(latest=lambda: run)
    assert dog.review() == "waiting"
    assert dog.request_review() is None
    assert dog.request_review() == "The watchdog is busy."
    assert w.status_body(dog.runs, dog)["reviewing"] is True
    dog.review_due()
    assert dog.next_check == 2200
    assert updates[0][0] == "existing"
    assert updates[0][1]["summary"] == "Still stuck"
    assert [(f["id"], f["title"], f["status"]) for f in updates[0][1]["findings"]] == [
        ("finding-1", "Power shortage", "open"),
        ("finding-2", "Idle labs", "open"),
    ]
    status = w.status_body(dog.runs, dog)
    assert status["model"] == "fusion"
    assert status["last_review_usage"]["credits"] == 0.125
    assert status["last_review_usage"]["models"] == {"model-used": 2}
    assert status["next_check"] == "1970-01-01T00:36:40+00:00"
    alerts[0]["status"] = "answered"
    assert "approval is pending" in dog.request_review()


def test_watchdog_review_records_sdk_usage_even_on_failure(tmp_path, monkeypatch):
    import watchdog as w
    from bots import openai_bot
    from types import SimpleNamespace

    class Client:
        chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **_kw: (_ for _ in ()).throw(
            RuntimeError("request failed"))))

        def usage_summary(self):
            return {"credits": 0.25, "models": {"actual-model": 1}, "api_calls": 1}

        def close(self):
            pass

    monkeypatch.setattr(openai_bot, "make_client", lambda *_args: Client())
    state = {}
    out = w.run_copilot("review", "fusion", False, root=tmp_path, state=state)
    assert "request failed" in out["error"]
    assert state["usage"]["credits"] == 0.25
    assert state["usage"]["models"] == {"actual-model": 1}


def test_manual_unsure_review_uses_unsure_interval(tmp_path, monkeypatch):
    import watchdog as w
    from types import SimpleNamespace

    monkeypatch.setattr(w, "WATCH", tmp_path)
    monkeypatch.setattr(w, "STATUS", tmp_path / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "stats.json")
    monkeypatch.setattr(w.time, "time", lambda: 1000)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=5, model=None))
    dog.pending_review = True
    calls = []
    monkeypatch.setattr(dog, "review", lambda **kwargs: calls.append(kwargs) or "unsure")
    dog.review_due()
    assert calls == [{"force": True}]
    assert dog.next_check == 1300
    assert json.loads((tmp_path / "status.json").read_text())["next_check"] == "1970-01-01T00:21:40+00:00"


def test_watchdog_does_not_skip_new_run_for_alert_from_an_old_run(tmp_path, monkeypatch):
    import watchdog as w

    run = tmp_path / "20261128-150000-newest"
    run.mkdir()

    class Args:
        interval = 20
        unsure_interval = 20
        model = None
        full_run = False

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.a = Args()
    dog.runs = type("Runs", (), {"latest": lambda self: run})()
    dog.prev = {}

    monkeypatch.setattr(w, "RUNS", tmp_path)
    monkeypatch.setattr(w, "REVIEWS", tmp_path / "reviews")
    monkeypatch.setattr(w, "load_alerts", lambda: [{
        "id": "old-alert",
        "run_id": "20261128-140000-old",
        "status": "open",
    }])
    monkeypatch.setattr(w, "packet", lambda *_args, **_kwargs: {
        "run_id": run.name,
        "game_minute": 30,
        "flags": [],
    })
    monkeypatch.setattr(w, "run_copilot", lambda *_args, **_kwargs: {
        "verdict": "ok",
        "certain": True,
        "title": "Still moving",
        "summary": "No new problem.",
        "analysis": "",
        "improvements": [],
    })

    assert dog.review() == "ok"


def test_watchdog_test_runner_falls_back_to_system_python(tmp_path, monkeypatch):
    import watchdog as w

    test_file = tmp_path / "tests" / "test_upgrade.py"
    test_file.parent.mkdir()
    test_file.write_text("def test_upgrade(): pass\n", encoding="utf-8")
    state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}
    handlers = w._copilot_tool_handlers(tmp_path, True, state)

    system_python = r"C:\Python311\python.exe"
    monkeypatch.setattr(w, "find_system_python", lambda required_modules: system_python)

    calls = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        class Result:
            returncode = 0
            stdout = "1 passed\n"
            stderr = ""
        return Result()

    monkeypatch.setattr(w.subprocess, "run", fake_run)

    result = handlers["run_tests"]({"paths": ["tests/test_upgrade.py"]})

    assert result["ok"]
    assert state["tests_run"] and state["tests_passed"]
    assert calls[-1][0] == system_python
    assert calls[-1][1:5] == ["-m", "pytest", "-q", "-x"]


def test_copilot_review_tools_are_read_only_and_fixer_edits_are_scoped(tmp_path):
    import watchdog as w

    bot_file = tmp_path / "bots" / "brain" / "crew.py"
    bot_file.parent.mkdir(parents=True)
    bot_file.write_text("before\n", encoding="utf-8")
    review_tools = w._copilot_tool_handlers(tmp_path, False, {})
    assert set(review_tools) == {"read_file", "search_code"}
    assert "replace_text" not in {tool["function"]["name"] for tool in w._copilot_tool_specs(False)}
    assert review_tools["read_file"]({"path": "bots/brain/crew.py"})["content"] == "before\n"
    assert review_tools["read_file"]({"path": "../secrets/phone_token"})["error"]

    state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}
    fix_tools = w._copilot_tool_handlers(tmp_path, True, state)
    assert fix_tools["replace_text"]({"path": "bots/brain/crew.py", "old_text": "before", "new_text": "after"}) == {
        "ok": True, "path": "bots/brain/crew.py",
    }
    assert fix_tools["replace_text"]({"path": "arena/monitor.py", "old_text": "before", "new_text": "after"})["error"]
    assert fix_tools["create_test"]({"path": "tests/not_a_test.py", "content": "pass"})["error"]
    assert fix_tools["create_test"]({"path": "tests/test_upgrade_added.py", "content": "def test_added(): pass\n"})["ok"]
    assert "tests/test_upgrade_added.py" in state["changed"]

    w._restore_copilot_changes(tmp_path, state)
    assert bot_file.read_text(encoding="utf-8") == "before\n"
    assert not (tmp_path / "tests" / "test_upgrade_added.py").exists()


def test_watchdog_reads_bounded_line_ranges_in_large_files(tmp_path):
    import watchdog as w

    bot_file = tmp_path / "bots" / "large.py"
    bot_file.parent.mkdir()
    bot_file.write_text("x" * 200 + "\n" + "".join(f"line {i}\n" for i in range(2, 705)),
                        encoding="utf-8")
    for edits in (False, True):
        read = w._copilot_tool_handlers(tmp_path, edits, {})["read_file"]
        spec = next(t["function"] for t in w._copilot_tool_specs(edits) if t["function"]["name"] == "read_file")
        assert {"start_line", "end_line"} <= spec["parameters"]["properties"].keys()
        result = read({"path": "bots/large.py", "start_line": 650, "end_line": 652})
        assert result["content"] == "line 650\nline 651\nline 652\n"
        assert (result["start_line"], result["end_line"], result["truncated"]) == (650, 652, False)
        default_end = read({"path": "bots/large.py", "start_line": 2})
        assert default_end["end_line"] == 501 and default_end["next_start_line"] == 502
        assert read({"path": "../secrets/phone_token", "start_line": 1})["error"]
        for start, end in [(0, 1), (2, 1), (1, 501), (True, 2), ("1", 2), (900, 901)]:
            assert read({"path": "bots/large.py", "start_line": start, "end_line": end})["error"]

    real_read = w._copilot_tool_handlers(ROOT, False, {})["read_file"]
    crew_text = (ROOT / "bots" / "brain" / "crew.py").read_text(encoding="utf-8").splitlines()
    hand_line = next(i for i, line in enumerate(crew_text, 1) if "def hand_or_automate" in line)
    packs_line = next(i for i, line in enumerate(crew_text, 1) if "def ensure_packs" in line)
    crew = real_read({
        "path": "bots/brain/crew.py",
        "start_line": max(1, hand_line - 5),
        "end_line": packs_line + 5,
    })
    assert "def hand_or_automate" in crew["content"] and "def ensure_packs" in crew["content"]
    assert not crew["truncated"]
    upkeep_text = (ROOT / "bots" / "brain" / "upkeep.py").read_text(encoding="utf-8").splitlines()
    next_goal_line = next(i for i, line in enumerate(upkeep_text, 1) if "def next_goal" in line)
    upkeep = real_read({
        "path": "bots/brain/upkeep.py",
        "start_line": max(1, next_goal_line - 5),
        "end_line": next_goal_line + 40,
    })
    assert "def next_goal" in upkeep["content"] and not upkeep["truncated"]


def test_watchdog_range_pagination_never_splits_a_line(tmp_path):
    import watchdog as w

    bot_file = tmp_path / "bots" / "large.py"
    bot_file.parent.mkdir()
    bot_file.write_text("a" * 30000 + "\n" + "b" * 30000 + "\n" + "end\n", encoding="utf-8")
    read = w._copilot_tool_handlers(tmp_path, True, {})["read_file"]
    first = read({"path": "bots/large.py", "start_line": 1, "end_line": 3})
    assert first["content"] == "a" * 30000 + "\n"
    assert first["truncated"] and first["next_start_line"] == 2
    second = read({"path": "bots/large.py", "start_line": first["next_start_line"], "end_line": 3})
    assert second["content"] == "b" * 30000 + "\nend\n" and not second["truncated"]
    bot_file.write_text("x" * 50001, encoding="utf-8")
    assert "exceeds" in read({"path": "bots/large.py", "start_line": 1, "end_line": 1})["error"]


@pytest.mark.parametrize("has_save", [True, False])
def test_self_upgrade_pipeline_commits_edits_and_creates_resume_alert(tmp_path, monkeypatch, has_save):
    import subprocess
    import watchdog as w

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.name", "Upgrade Test")
    git("config", "user.email", "upgrade@example.invalid")
    bot_file = tmp_path / "bots" / "brain" / "crew.py"
    bot_file.parent.mkdir(parents=True)
    bot_file.write_text("before\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "initial")

    run_dir = tmp_path / "runs" / "20261128-235714-2d35"
    run_dir.mkdir(parents=True)
    (run_dir / "saves").mkdir()
    (run_dir / "meta.json").write_text("{}", encoding="utf-8")

    reviews_dir = tmp_path / "reviews"
    reviews_dir.mkdir()
    alerts = []
    alert_updates = []

    def fake_stats(**changes):
        if not hasattr(fake_stats, "value"):
            fake_stats.value = {"upgrades": 0}
        fake_stats.value.update(changes)
        return fake_stats.value

    monkeypatch.setattr(w, "ROOT", tmp_path)
    monkeypatch.setattr(w, "REVIEWS", reviews_dir)
    monkeypatch.setattr(w, "_upgrade_worktree_error", lambda _root: None)
    monkeypatch.setattr(w, "_running", lambda _run: False)
    monkeypatch.setattr(w, "saves", lambda _run: [{"complete": True, "path": "save.zip"}] if has_save else [])
    monkeypatch.setattr(w, "packet", lambda *_args, **_kwargs: {"run_id": run_dir.name, "game_minute": 200})
    monkeypatch.setattr(w, "stats", fake_stats)
    monkeypatch.setattr(w, "log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(w, "update_alert", lambda aid, **changes: alert_updates.append((aid, changes)))
    monkeypatch.setattr(w, "new_alert", lambda *_args, **details: alerts.append((_args, details)))
    prompts = []

    def fake_run_copilot(prompt, _model, edits=None, state=None, **_kwargs):
        prompts.append(prompt)
        handlers = w._copilot_tool_handlers(tmp_path, True, state)
        handlers["replace_text"]({
            "path": "bots/brain/crew.py",
            "old_text": "before",
            "new_text": "after",
        })
        handlers["create_test"]({
            "path": "tests/test_copper_lab_gate.py",
            "content": "def test_gate():\n    assert True\n",
        })
        state["tests_run"] = True
        state["tests_passed"] = True
        return {
            "fixed": True,
            "restart": False,
            "restart_reason": "The base is sound.",
            "needs_approval": None,
            "summary": "Added copper lab gate coverage.",
            "report": "Fixed and added focused coverage.",
        }

    monkeypatch.setattr(w, "run_copilot", fake_run_copilot)

    class Args:
        interval = 60
        model = "mai-code-2-flash"

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.a = Args()
    dog.prev = {}

    alert = {
        "id": "upgrade-alert",
        "run_id": run_dir.name,
        "title": "Copper lab gate",
        "analysis": "Whole review: includes multiple unrelated problems.",
        "findings": [
            {"id": "finding-1", "title": "Copper lab gate", "description": "The gate is missing."},
            {"id": "finding-2", "title": "Power shortage", "description": "Power margin is low."},
        ],
        "reply": {"finding_id": "finding-1"},
    }
    dog._fix(alert, run_dir, "")

    assert "Copper lab gate" in prompts[0]
    assert "The gate is missing." in prompts[0]
    assert "Power shortage" not in prompts[0]
    assert "Whole review" not in prompts[0]
    assert set(git("show", "--format=", "--name-only", "HEAD").stdout.splitlines()) == {
        "bots/brain/crew.py",
        "tests/test_copper_lab_gate.py",
    }
    assert bot_file.read_text(encoding="utf-8") == "after\n"
    assert (tmp_path / "tests" / "test_copper_lab_gate.py").is_file()
    resume_args, resume_details = next((args, details) for args, details in alerts if args[1] == "resume")
    assert resume_details["can_resume"] is has_save
    assert resume_details["restart"] is not has_save
    if not has_save:
        assert "No complete save is available" in resume_args[4]
    assert ("upgrade-alert", {"restart": not has_save}) in alert_updates

    bot_file.write_text("before\n", encoding="utf-8")
    (tmp_path / "tests" / "test_copper_lab_gate.py").unlink()
    alerts.clear()

    def failed_commit(_root, state, *_args):
        state["commit_attempted"] = True
        return None, "Git commit timed out"

    monkeypatch.setattr(w, "_commit_copilot_fix", failed_commit)
    dog._fix(alert, run_dir, "")
    assert bot_file.read_text(encoding="utf-8") == "after\n"
    assert (tmp_path / "tests" / "test_copper_lab_gate.py").is_file()
    assert alerts[-1][0][2] == "Self-upgrade needs Git recovery"
    assert alerts[-1][1]["can_resume"] is False


def test_self_upgrade_still_requires_a_save_when_it_stops_an_active_run(tmp_path, monkeypatch):
    import watchdog as w

    running = iter([True, False, False])
    alerts = []
    monkeypatch.setattr(w, "_upgrade_worktree_error", lambda _root: None)
    monkeypatch.setattr(w, "_running", lambda _run: next(running))
    monkeypatch.setattr(w, "request_control", lambda _run, _cmd: {"ok": True})
    monkeypatch.setattr(w, "saves", lambda _run: [])
    monkeypatch.setattr(w, "log", lambda *_args: None)
    monkeypatch.setattr(w, "update_alert", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(w, "new_alert", lambda *args, **details: alerts.append((args, details)))
    monkeypatch.setattr(w, "run_copilot", lambda *_args, **_kwargs: pytest.fail("Copilot must not run"))

    dog = w.Watchdog.__new__(w.Watchdog)
    dog._fix({"id": "alert", "title": "Finding", "analysis": "Problem"}, tmp_path, "")

    assert alerts[-1][0][2] == "Self-upgrade cancelled: no save"
    assert alerts[-1][1]["can_resume"] is False


@pytest.mark.parametrize("result", [
    {"error": "request failed"},
    {"needs_approval": "larger change", "summary": "Approval needed"},
    {"fixed": False, "summary": "Not fixed"},
])
def test_fix_failure_without_save_offers_fresh_run(tmp_path, monkeypatch, result):
    import watchdog as w

    alerts = []
    monkeypatch.setattr(w, "REVIEWS", tmp_path)
    monkeypatch.setattr(w, "_upgrade_worktree_error", lambda _root: None)
    monkeypatch.setattr(w, "_running", lambda _run: False)
    monkeypatch.setattr(w, "saves", lambda _run: [])
    monkeypatch.setattr(w, "packet", lambda *_args: {})
    monkeypatch.setattr(w, "log", lambda *_args: None)
    monkeypatch.setattr(w, "update_alert", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(w, "new_alert", lambda *args, **details: alerts.append((args, details)))
    monkeypatch.setattr(w, "run_copilot", lambda *_args, **_kwargs: result)

    dog = w.Watchdog.__new__(w.Watchdog)
    dog.a = type("Args", (), {"interval": 20, "model": "test"})()
    dog.prev = {}
    dog._fix({"id": "alert", "title": "Finding", "analysis": "Problem"}, tmp_path, "")

    assert alerts[-1][1]["can_resume"] is False
    assert alerts[-1][1]["restart"] is True
    assert "start a fresh run" in alerts[-1][0][4]


def test_self_upgrade_commit_only_commits_its_scoped_files(tmp_path):
    import subprocess
    import watchdog as w

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.name", "Upgrade Test")
    git("config", "user.email", "upgrade@example.invalid")
    bot_file = tmp_path / "bots" / "brain" / "crew.py"
    bot_file.parent.mkdir(parents=True)
    bot_file.write_text("before\n", encoding="utf-8")
    readme = tmp_path / "README.md"
    readme.write_text("original\n", encoding="utf-8")
    git("add", "bots", "README.md")
    git("commit", "-m", "initial")

    bot_file.write_text("after\n", encoding="utf-8")
    readme.write_text("staged but unrelated\n", encoding="utf-8")
    git("add", "README.md")
    commit, error = w._commit_copilot_fix(
        tmp_path, {"tests_run": True, "tests_passed": True, "changed": {"bots/brain/crew.py"}},
        3, "Repair the feeder", "Fixed the root cause.",
    )
    assert error is None and commit
    assert git("show", "--format=", "--name-only", "HEAD").stdout.splitlines() == ["bots/brain/crew.py"]
    assert "Self-upgrade #3: Repair the feeder" in git("show", "-s", "--format=%B", "HEAD").stdout
    assert "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>" in \
        git("show", "-s", "--format=%B", "HEAD").stdout
    assert git("diff", "--cached", "--name-only").stdout.splitlines() == ["README.md"]


def test_self_upgrade_commit_includes_new_test_file(tmp_path):
    import subprocess
    import watchdog as w

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.name", "Upgrade Test")
    git("config", "user.email", "upgrade@example.invalid")
    (tmp_path / "bots").mkdir()
    (tmp_path / "bots" / "brain.py").write_text("before\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "initial")

    (tmp_path / "bots" / "brain.py").write_text("after\n", encoding="utf-8")
    test_file = tmp_path / "tests" / "test_copper_lab_gate.py"
    test_file.parent.mkdir()
    test_file.write_text("def test_gate():\n    assert True\n", encoding="utf-8")

    commit, error = w._commit_copilot_fix(
        tmp_path,
        {
            "tests_run": True,
            "tests_passed": True,
            "changed": {"bots/brain.py", "tests/test_copper_lab_gate.py"},
        },
        4,
        "Add copper lab gate",
        "Added regression coverage.",
    )

    assert error is None and commit
    assert set(git("show", "--format=", "--name-only", "HEAD").stdout.splitlines()) == {
        "bots/brain.py",
        "tests/test_copper_lab_gate.py",
    }


def test_self_upgrade_commits_submodule_and_parent(tmp_path, monkeypatch):
    import subprocess
    import watchdog as w

    def git(directory, *args):
        return subprocess.run(["git", *args], cwd=directory, check=True, capture_output=True, text=True)

    atlas = tmp_path / "atlas-source"
    atlas.mkdir()
    git(atlas, "init")
    git(atlas, "config", "user.name", "Upgrade Test")
    git(atlas, "config", "user.email", "upgrade@example.invalid")
    (atlas / "bot.py").write_text("before\n", encoding="utf-8")
    git(atlas, "add", ".")
    git(atlas, "commit", "-m", "initial")

    root = tmp_path / "parent"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Upgrade Test")
    git(root, "config", "user.email", "upgrade@example.invalid")
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", str(atlas), "bots/atlas")
    git(root, "commit", "-am", "initial")
    checkout = root / "bots" / "atlas"
    git(checkout, "config", "user.name", "Upgrade Test")
    git(checkout, "config", "user.email", "upgrade@example.invalid")
    (checkout / "bot.py").write_text("after\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_atlas.py").write_text("def test_atlas(): pass\n", encoding="utf-8")

    state = {"tests_run": True, "tests_passed": True,
             "changed": {"bots/atlas/bot.py", "tests/test_atlas.py"}}
    commit, error = w._commit_copilot_fix(root, state, 1, "Fix Atlas", "Tested.")

    assert error is None and commit
    assert git(checkout, "show", "HEAD:bot.py").stdout == "after\n"
    assert git(root, "rev-parse", "HEAD:bots/atlas").stdout == git(checkout, "rev-parse", "HEAD").stdout
    assert set(git(root, "show", "--format=", "--name-only", "HEAD").stdout.splitlines()) == {
        "bots/atlas", "tests/test_atlas.py",
    }
    assert not git(root, "status", "--porcelain").stdout

    (checkout / "bot.py").write_text("another fix\n", encoding="utf-8")
    (root / "tests" / "test_atlas.py").write_text("def test_atlas(): assert True\n", encoding="utf-8")
    real_run = subprocess.run

    def fail_parent_commit(args, **kwargs):
        if args[:2] == ["git", "commit"] and kwargs.get("cwd") == str(root):
            return subprocess.CompletedProcess(args, 1, "", "parent commit rejected")
        return real_run(args, **kwargs)

    monkeypatch.setattr(w.subprocess, "run", fail_parent_commit)
    state = {"tests_run": True, "tests_passed": True,
             "changed": {"bots/atlas/bot.py", "tests/test_atlas.py"}}
    commit, error = w._commit_copilot_fix(root, state, 2, "Fix again", "Tested.")

    assert commit is None and "parent commit rejected" in error
    assert state["commit_attempted"] and state["submodule_commits"] == ["bots/atlas"]
    assert git(checkout, "show", "HEAD:bot.py").stdout == "another fix\n"
    assert git(root, "rev-parse", "HEAD:bots/atlas").stdout != git(checkout, "rev-parse", "HEAD").stdout
    assert (root / "tests" / "test_atlas.py").read_text(encoding="utf-8") == "def test_atlas(): assert True\n"


def test_self_upgrade_rejects_unexpected_submodule_edits(tmp_path):
    import subprocess
    import watchdog as w

    def git(directory, *args):
        return subprocess.run(["git", *args], cwd=directory, check=True, capture_output=True, text=True)

    atlas = tmp_path / "atlas-source"
    atlas.mkdir()
    git(atlas, "init")
    git(atlas, "config", "user.name", "Upgrade Test")
    git(atlas, "config", "user.email", "upgrade@example.invalid")
    (atlas / "bot.py").write_text("before\n", encoding="utf-8")
    git(atlas, "add", ".")
    git(atlas, "commit", "-m", "initial")
    root = tmp_path / "parent"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Upgrade Test")
    git(root, "config", "user.email", "upgrade@example.invalid")
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", str(atlas), "bots/atlas")
    git(root, "commit", "-am", "initial")
    checkout = root / "bots" / "atlas"
    (checkout / "bot.py").write_text("after\n", encoding="utf-8")
    (checkout / "extra.py").write_text("unrelated\n", encoding="utf-8")
    old_head = git(checkout, "rev-parse", "HEAD").stdout

    commit, error = w._commit_copilot_fix(
        root, {"tests_run": True, "tests_passed": True, "changed": {"bots/atlas/bot.py"}}, 1, "Fix", "Tested.",
    )

    assert commit is None and "changed-file" in error
    assert git(checkout, "rev-parse", "HEAD").stdout == old_head
    assert (checkout / "extra.py").read_text(encoding="utf-8") == "unrelated\n"

    (checkout / "extra.py").unlink()
    git(checkout, "checkout", "--detach")
    commit, error = w._commit_copilot_fix(
        root, {"tests_run": True, "tests_passed": True, "changed": {"bots/atlas/bot.py"}}, 1, "Fix", "Tested.",
    )
    assert commit is None and "Check out a branch" in error
    assert git(checkout, "rev-parse", "HEAD").stdout == old_head
