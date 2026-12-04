"""The monitor page's data: run folders in, one JSON view out; the brain bot's telemetry file."""

import json
import os
import time
from pathlib import Path

from arena.monitor import Runs


def _run(tmp_path, rid="20261118-120000-abcdef"):
    d = tmp_path / "local" / rid
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps({"task": "freeplay-green", "map": "practice-1", "task_config": {
        "id": "freeplay-green", "title": "T", "budgets": {"ticks": 216000},
        "score": {"milestones": [{"id": "a", "name": "A", "points": 1}]}}}))
    rows = [{"seq": 1, "action": {"type": "scan", "radius": 100}, "ok": True, "data": {"patches": [1]}},
            {"seq": 2, "action": {"type": "move", "x": 1.234, "y": 2}, "ok": True,
             "data": {"position": {"x": 1, "y": 2}}, "budgets": {"ticks_used": 600}, "score": 10},
            {"seq": 3, "action": {"type": "stats"}, "ok": True, "data": {"milestones": {"a": 300}}}]
    (d / "actions.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return d


def test_monitor_reads_a_run_folder(tmp_path):
    d = _run(tmp_path)
    runs = Runs(tmp_path)
    assert [r["id"] for r in runs.listing()] == [d.name]
    assert runs.find("../../secrets") is None                       # only real run ids
    v = runs.detail(d)
    assert v["calls"] == 3 and v["position"] == [1, 2] and v["scan"] == {"patches": [1]}
    assert v["actions"][0]["type"] == "stats" and v["actions"][-1]["args"] == "radius=100"
    assert v["stats"]["milestones"] == {"a": 300} and v["live"] is None
    trace = runs.python_trace(d)
    assert trace["latest_seq"] == 3 and len(trace["calls"]) == 3
    assert trace["calls"][-1]["request"] == {"type": "stats"}
    assert trace["calls"][-1]["response"]["data"] == {"milestones": {"a": 300}}


def test_monitor_upgrade_render_preserves_details_and_drafts():
    html = (Path(__file__).resolve().parents[1] / "arena" / "monitor.html").read_text(encoding="utf-8")
    assert "Waiting for live overseer status." in html
    assert "Waiting for the first overseer look." in html
    assert "The overseer is reading the base now." in html
    assert 'details[data-upgrade-detail][open]' in html
    assert 'data-upgrade-detail="${esc(a.id)}"' in html
    assert 'openDetails.has(detail.dataset.upgradeDetail)' in html
    assert 'textarea.upgrade-reply' in html
    assert 'replyDrafts.get(replyId)' in html
    assert 'data-finding="${esc(findingId)}"' in html
    assert 'not_selected: "Not selected"' in html
    assert 'findingStatus === "open"' in html
    assert 'signature === upgradesSignature' in html
    assert 'window.scrollTo({ top: pageScroll' in html
    assert 'replacement.focus({ preventScroll: true })' in html


def test_monitor_renders_run_when_watchdog_reports_fail():
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the monitor JavaScript")
    html = (Path(__file__).resolve().parents[1] / "arena" / "monitor.html").read_text(encoding="utf-8")
    script = r"""
const html = require("fs").readFileSync(0, "utf8");
let current = "run", upgradesSignature = JSON.stringify([{ id: "alert" }]), failed = true, rendered = null;
const elements = { upgradeList: {}, status: {} };
const $ = id => elements[id];
const esc = s => String(s);
const document = { hidden: false };
const loadWatchdog = async () => {};
const getJSON = async path => {
    if (path === "/api/upgrades") {
        if (failed) throw new Error("404");
        return { alerts: [{ id: "alert" }] };
    }
    return { id: "run", calls: 101 };
};
const render = run => { rendered = run; };
const renderUpgrades = alerts => {
    const signature = JSON.stringify(alerts);
    if (signature === upgradesSignature) return;
    upgradesSignature = signature;
    elements.upgradeList.innerHTML = "reports restored";
};
eval(html.slice(html.indexOf("async function loadUpgrades()"), html.indexOf("async function loadRuns()")));
eval(html.slice(html.indexOf("async function tick()"), html.indexOf('$("run").addEventListener("change"')));
(async () => {
    await tick();
    await new Promise(resolve => setImmediate(resolve));
    if (!rendered || rendered.calls !== 101 || !elements.upgradeList.innerHTML.includes("404"))
        throw new Error("run data must render despite a watchdog error");
    failed = false;
    await tick();
    await new Promise(resolve => setImmediate(resolve));
    if (elements.upgradeList.innerHTML !== "reports restored")
        throw new Error("watchdog reports must recover after an error");
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", script], input=html, encoding="utf-8", capture_output=True)
    assert result.returncode == 0, result.stderr


def test_python_trace_endpoint_serves_detailed_calls(tmp_path):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen

    from arena.monitor import Runs, _handler

    d = _run(tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(Runs(tmp_path)))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_port}/api/runs/{d.name}/python") as response:
            trace = json.loads(response.read())
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
    assert trace["latest_seq"] == 3
    assert trace["calls"][0]["request"] == {"type": "scan", "radius": 100}
    assert trace["calls"][0]["response"]["ok"] is True


def test_monitor_lists_upgrade_reports_and_records_organizer_replies(tmp_path):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from arena.monitor import Runs, _handler

    alerts = tmp_path / "watch" / "alerts"
    alerts.mkdir(parents=True)
    alert = {"id": "20261128-120000-ab12", "created": "2026-11-28T12:00:00+00:00",
             "run_id": "20261118-120000-abcdef", "kind": "problems", "title": "Shortage",
             "summary": "Copper is short.", "analysis": "Verified source issue.", "status": "open", "reply": None}
    path = alerts / f"{alert['id']}.json"
    path.write_text(json.dumps(alert), encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(Runs(tmp_path)))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(f"{url}/api/upgrades") as response:
            assert json.loads(response.read())["alerts"] == [alert]
        request = Request(f"{url}/api/upgrades/{alert['id']}/reply",
                          data=json.dumps({"decision": "fix", "text": "Fix the systemic issue."}).encode(),
                          headers={"Content-Type": "application/json", "X-Arena-Monitor": "1"}, method="POST")
        with urlopen(request) as response:
            replied = json.loads(response.read())
        assert replied["status"] == "answered"
        assert replied["reply"]["decision"] == "fix"
        assert replied["reply"]["text"] == "Fix the systemic issue."
        duplicate = Request(f"{url}/api/upgrades/{alert['id']}/reply",
                            data=b'{"decision":"run"}',
                            headers={"Content-Type": "application/json", "X-Arena-Monitor": "1"}, method="POST")
        try:
            urlopen(duplicate)
            assert False, "a report must only be answered once"
        except HTTPError as exc:
            assert exc.code == 409
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_fixing_one_finding_marks_others_not_selected(tmp_path):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from arena.monitor import Runs, _handler

    alerts = tmp_path / "watch" / "alerts"
    alerts.mkdir(parents=True)
    alert = {
        "id": "20261129-120000-ab12",
        "created": "2026-11-29T12:00:00+00:00",
        "run_id": "20261118-120000-abcdef",
        "kind": "problems",
        "title": "Several problems",
        "summary": "The run has two issues.",
        "analysis": "",
        "findings": [
            {"id": "finding-1", "title": "Power shortage", "description": "Power evidence.", "status": "open"},
            {"id": "finding-2", "title": "Idle labs", "description": "Research evidence.", "status": "open"},
        ],
        "status": "open",
        "reply": None,
    }
    (alerts / f"{alert['id']}.json").write_text(json.dumps(alert), encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(Runs(tmp_path)))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}/api/upgrades/{alert['id']}/reply"
    headers = {"Content-Type": "application/json", "X-Arena-Monitor": "1"}
    try:
        missing = Request(url, data=b'{"decision":"fix"}', headers=headers, method="POST")
        try:
            urlopen(missing)
            assert False, "a finding must be selected for a fix"
        except HTTPError as exc:
            assert exc.code == 400

        request = Request(url, data=b'{"decision":"fix","finding_id":"finding-1","text":"Fix power only."}',
                          headers=headers, method="POST")
        with urlopen(request) as response:
            replied = json.loads(response.read())
        assert replied["reply"]["finding_id"] == "finding-1"
        assert [f["status"] for f in replied["findings"]] == ["selected", "not_selected"]

        duplicate = Request(url, data=b'{"decision":"fix","finding_id":"finding-2"}',
                            headers=headers, method="POST")
        try:
            urlopen(duplicate)
            assert False, "a review can select only one finding"
        except HTTPError as exc:
            assert exc.code == 409
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_monitor_proxies_manual_review_and_live_status(tmp_path, monkeypatch):
    from stream import watchdog as w
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from types import SimpleNamespace
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    import arena.monitor as monitor

    run = _run(tmp_path)
    token_file = tmp_path / "token"
    token_file.write_text("test-token", encoding="utf-8")
    monkeypatch.setattr(monitor, "WATCHDOG_TOKEN", token_file)
    monkeypatch.setattr(w, "WATCH", tmp_path / "watch")
    monkeypatch.setattr(w, "STATUS", tmp_path / "watch" / "status.json")
    monkeypatch.setattr(w, "STATS", tmp_path / "watch" / "stats.json")
    monkeypatch.setattr(w, "load_alerts", lambda: [])
    monkeypatch.setattr(w, "_running", lambda _d: True)
    dog = w.Watchdog(SimpleNamespace(now=False, interval=20, unsure_interval=5, model=None))
    dog.runs = Runs(tmp_path)
    watchdog_server = ThreadingHTTPServer(("127.0.0.1", 0), w.make_handler(dog.runs, "test-token", dog))
    w.write_status(api_port=watchdog_server.server_port,
                   last_review_usage={"credits": 0.4, "models": {"actual": 1}})
    monitor_server = ThreadingHTTPServer(("127.0.0.1", 0), monitor._handler(Runs(tmp_path)))
    workers = [Thread(target=s.serve_forever, daemon=True) for s in (watchdog_server, monitor_server)]
    for worker in workers:
        worker.start()
    url = f"http://127.0.0.1:{monitor_server.server_port}"
    try:
        with urlopen(f"{url}/api/watchdog") as response:
            status = json.loads(response.read())
        assert status["run_id"] == run.name and status["next_check"]
        assert status["pid"] == os.getpid() and status["root"] == str(w.ROOT)
        assert status["model"] == "mai-code-2-flash" and status["last_review_usage"]["credits"] == 0.4
        denied = Request(f"{url}/api/watchdog/review", data=b"{}", method="POST")
        try:
            urlopen(denied)
            assert False, "monitor header is required"
        except HTTPError as exc:
            assert exc.code == 403
        request = Request(f"{url}/api/watchdog/review", data=b"{}",
                          headers={"X-Arena-Monitor": "1"}, method="POST")
        with urlopen(request) as response:
            assert response.status == 202
        with urlopen(f"{url}/api/watchdog") as response:
            assert json.loads(response.read())["reviewing"] is True
        try:
            urlopen(request)
            assert False, "duplicate reviews must be rejected"
        except HTTPError as exc:
            assert exc.code == 409
    finally:
        for server in (monitor_server, watchdog_server):
            server.shutdown()
            server.server_close()
        for worker in workers:
            worker.join(timeout=2)


def test_telemetry_writes_live_state_and_events(tmp_path):
    from brain.telemetry import Telemetry
    t = Telemetry(tmp_path)
    t.set(current_goal={"text": "build labs"})
    t.event("plan", note="go")
    t.close(status="finished", score=5)
    live = json.loads((tmp_path / "bot_live.json").read_text())
    assert live["status"] == "finished" and live["score"] == 5 and live["events"][0]["kind"] == "plan"
    assert json.loads((tmp_path / "bot_events.jsonl").read_text().splitlines()[0])["note"] == "go"
    assert time.time() - live["updated"] < 5


def test_telemetry_writes_copilot_credits_and_models_by_role(tmp_path):
    from brain.telemetry import Telemetry

    class Client:
        def __init__(self, summary):
            self.summary = summary

        def usage_summary(self):
            return self.summary

    class Strategist:
        name = "Strategist"
        doctrine = ""
        calls = 2
        cost_usd = 0.0
        max_cost = 0.0
        model = "auto"
        tokens = {}
        client = Client({"api_calls": 2, "credits": 0.75, "models": {"copilot-model-x": 2},
                         "requested_model": "auto"})

    class Overseer:
        name = "Overseer"
        calls = 1
        cost_usd = 0.0
        client = Client({"api_calls": 1, "credits": 0.25, "models": {"copilot-model-y": 1},
                         "requested_model": "auto"})

    class ClientWrapper:
        def __init__(self, client):
            self.client = client

    class Designer:
        name = "Designer"
        calls = 1
        cost_usd = 0.0
        client = ClientWrapper(Client({"api_calls": 1, "credits": 0.5, "models": {"copilot-model-z": 1},
                                       "requested_model": "auto"}))

    t = Telemetry(tmp_path)
    t.bind(None, None, Strategist(), overseer=Overseer(), designer=Designer())
    t.close(status="finished")
    live = json.loads((tmp_path / "bot_live.json").read_text())
    assert live["copilot_usage"] == {
        "api_calls": 4, "credits": 1.5,
        "models": {"copilot-model-x": 2, "copilot-model-y": 1, "copilot-model-z": 1},
        "roles": {
            "strategist": {"api_calls": 2, "credits": 0.75, "models": {"copilot-model-x": 2},
                           "requested_model": "auto"},
            "overseer": {"api_calls": 1, "credits": 0.25, "models": {"copilot-model-y": 1},
                         "requested_model": "auto"},
            "designer": {"api_calls": 1, "credits": 0.5, "models": {"copilot-model-z": 1},
                         "requested_model": "auto"},
        },
    }
    assert live["strategist"]["copilot_usage"]["models"] == {"copilot-model-x": 2}


def test_the_stream_overlay_gets_a_light_view_of_the_run_that_is_playing(tmp_path):
    d = _run(tmp_path)
    older = _run(tmp_path, "20261117-120000-abcdef")
    (d / "bot_live.json").write_text(json.dumps({
        "status": "playing", "updated": time.time(), "game_minute": 12.5, "activity": "walking",
        "current_goal": {"text": "build factory {'item': 'x'}", "since_minute": 10, "budget_min": 30, "who": "overseer"},
        "roadmap": {"stages": [{"name": "Power", "done": True, "status": "done"}], "power": {"capacity_kw": 900},
                    "next_step": {"do": "x"}},
        "overseer": {"notes": [{"minute": 9, "assessment": "fine", "changes": []}], "thinking": True},
        "base": [{"id": 1}, {"id": 2}], "trace": [{"big": "x"}] * 50, "supervisor": {"notes": [{"minute": 1}]}}))
    runs = Runs(tmp_path)
    assert runs.latest() == d                                       # the playing one, not the older
    v = runs.overlay(d)
    assert v["score"] == 10 and v["milestones"][0]["name"] == "A" and not v["finished"] and not v["stale"]
    live = v["live"]
    assert live["current_goal"]["budget_min"] == 30 and live["overseer"]["thinking"] and live["sites"] == 2
    assert "trace" not in live and "next_step" not in live["roadmap"]   # only what the overlay draws
    assert runs.overlay(older)["live"]["status"] is None             # a run without telemetry still answers


def test_roadmap_stages_get_the_game_minute_they_were_first_cleared():
    from bots.brain.telemetry import stamp_stages
    seen = {}
    stages = [{"name": "Power", "done": True}, {"name": "Red", "done": False}]
    stamp_stages(stages, seen, 3.0, primed=False)             # done before the first look: time unknown
    assert stages[0]["done_minute"] is None and "done_minute" not in stages[1]
    later = [{"name": "Power", "done": True}, {"name": "Red", "done": True}]
    stamp_stages(later, seen, 41.5, primed=True)
    assert later[0]["done_minute"] is None and later[1]["done_minute"] == 41.5
    again = [{"name": "Power", "done": True}, {"name": "Red", "done": True}]
    stamp_stages(again, seen, 90.0, primed=True)              # the first time sticks
    assert again[1]["done_minute"] == 41.5


def test_the_overlay_races_the_best_earlier_run():
    from arena.monitor import personal_best, stage_splits
    live = {"stage_minutes": {"Bootstrap resources automated": 8.0, "Power and labs": 15.0},
            "milestones": {"bootstrap-resources": 3600 * 8, "red-auto": 3600 * 50, "oil": 3600 * 60},
            "roadmap": {"stages": [{"name": "Green science automated", "done": True, "done_minute": 99.0}]}}
    sp = stage_splits(live)
    assert sp == {"Bootstrap resources automated": 8.0, "Power and labs": 15.0,
                  "Red science automated": 50.0, "Green science automated": 99.0}  # no oil
    pb = personal_best([("a", {"Power and labs": 12.0}),
                        ("b", {"Power and labs": 20.0, "Red science automated": 70.0}),
                        ("c", {"Power and labs": 18.0, "Red science automated": 60.0}), ("d", {})])
    assert pb["run"] == "c" and pb["runs"] == 3                     # furthest, then fastest there
    assert pb["best"] == {"Power and labs": 12.0, "Red science automated": 60.0}
    assert personal_best([("x", {})]) is None


def test_a_science_split_is_the_games_automated_milestone_never_hand_crafting():
    from arena.monitor import stage_splits
    from brain.telemetry import stamp_stages
    # run 20261124-165213: stamped red at 27.4 from statistics that count hand-crafting; the milestone came at 50.5
    old = {"stage_minutes": {"Power and labs": 15.0, "Red science automated": 27.4},
           "milestones": {"red-auto": 3600 * 50.5}}
    assert stage_splits(old)["Red science automated"] == 50.5
    early = {"stage_minutes": {"Red science automated": 34.7},           # no milestone yet, stage not done now
             "roadmap": {"stages": [{"name": "Red science automated", "done": False}]}}
    assert "Red science automated" not in stage_splits(early)
    seen = {"Red science automated": 34.7}                                # a resumed run's old stamp goes too
    stamp_stages([{"name": "Red science automated", "done": False, "milestone": "red-auto"}], seen, 40.0, True)
    assert seen == {}
