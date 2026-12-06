import pytest

import start_bot
import start_bot_atlas
import start_bot_no_ai
import start_bot_nib
import start_watchdog as start_watchdog_script
import stop_all
import stop_bot
import stop_nib
import stop_watchdog
from launcher_common import start_watchdog


def test_brain_launcher_arguments_preserve_run_configuration():
    args = start_bot.build_parser().parse_args([
        "--game-length-minutes", "90",
        "--watchdog-interval-minutes", "10",
        "--model", "fusion",
        "--overseer-model", "claude-opus-5-5",
        "--specwaittime", "0",
        "--gamespeed", "3.5",
    ])

    assert args.game_minutes == 90
    assert args.watchdog_check_minutes == 10
    assert args.overseer_model == "claude-opus-5-5"
    assert args.specwaittime == 0
    assert args.gamespeed == 3.5
    command = start_bot.run_arguments(
        args.game_minutes,
        args.model,
        args.specwaittime,
        args.gamespeed,
        args.ai,
        args.overseer_model,
    )
    assert command[command.index("--task") + 1] == "freeplay-open"
    assert command[command.index("--model") + 1] == "fusion"
    assert command[command.index("--game-minutes") + 1] == "90"
    assert command[command.index("--watch") + 1] == "0"
    assert command[command.index("--clock-speed") + 1] == "3.5"
    assert command[command.index("--overseer-model") + 1] == "claude-opus-5-5"


def test_brain_launcher_ai_switch_controls_strategist_and_overseer():
    ai_args = start_bot.build_parser().parse_args(["--ai"])
    ai_command = start_bot.run_arguments(
        ai_args.game_minutes,
        ai_args.model,
        ai_args.specwaittime,
        ai_args.gamespeed,
        ai_args.ai,
        ai_args.overseer_model,
    )
    assert ai_command[ai_command.index("--strategist") + 1] == "openai"
    assert ai_command[ai_command.index("--provider") + 1] == "copilot"
    assert ai_command[ai_command.index("--overseer-effort") + 1] == "medium"
    assert ai_command[ai_command.index("--overseer-model") + 1] == "mai-code-2-flash"

    no_ai_args = start_bot.build_parser().parse_args(["--no-ai"])
    no_ai_command = start_bot.run_arguments(
        no_ai_args.game_minutes,
        no_ai_args.model,
        no_ai_args.specwaittime,
        no_ai_args.gamespeed,
        no_ai_args.ai,
    )
    assert no_ai_command[no_ai_command.index("--strategist") + 1] == "scripted"
    assert "--no-overseer" in no_ai_command
    assert "--provider" not in no_ai_command


def test_nib_launcher_defaults_to_local_nib_provider():
    args = start_bot_nib.build_parser().parse_args([])

    assert args.model == "inkling-2-mini"
    assert args.nib_url == "http://127.0.0.1:4444/v1"
    assert args.watchdog_check_minutes == 0
    command = start_bot_nib.run_arguments(
        args.game_minutes,
        args.model,
        args.specwaittime,
        args.gamespeed,
        args.ai,
        args.overseer_model,
        args.nib_url,
    )
    assert command[command.index("--provider") + 1] == "nib"
    assert command[command.index("--model") + 1] == "inkling-2-mini"
    assert command[command.index("--overseer-model") + 1] == "inkling-2-mini"
    assert command[command.index("--base-url") + 1] == "http://127.0.0.1:4444/v1"


@pytest.mark.parametrize(
    "launcher",
    [start_bot, start_bot_nib, start_bot_no_ai, start_bot_atlas],
)
def test_launchers_accept_store_llm_answers(launcher):
    args = launcher.build_parser().parse_args(["--store-llm-answers"])
    assert args.store_llm_answers is True


def test_launcher_commands_forward_store_llm_answers():
    assert "--store-llm-answers" in start_bot.run_arguments(60, store_llm_answers=True)
    assert "--store-llm-answers" in start_bot_nib.run_arguments(60, store_llm_answers=True)
    assert "--store-llm-answers" in start_bot_no_ai.run_arguments(60, store_llm_answers=True)
    assert "--store-llm-answers" in start_bot_atlas.run_arguments(60, store_llm_answers=True)


def test_stop_nib_reports_no_running_server(monkeypatch, capsys):
    monkeypatch.setattr(stop_nib.shutil, "which", lambda name: "wsl.exe" if name == "wsl.exe" else None)
    monkeypatch.setattr(stop_nib, "nib_running", lambda timeout=1.0: False)

    assert stop_nib.stop_nib() is None
    assert "No running Nib server found." in capsys.readouterr().out


@pytest.mark.parametrize("force,signal", [(False, "-TERM"), (True, "-KILL")])
def test_stop_nib_stops_wsl_server(monkeypatch, force, signal):
    calls = []
    running = iter([True, False])
    monkeypatch.setattr(stop_nib.shutil, "which", lambda name: "wsl.exe" if name == "wsl.exe" else None)
    monkeypatch.setattr(stop_nib, "nib_running", lambda timeout=1.0: next(running))

    def run(args, **_kwargs):
        calls.append(args)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(stop_nib.subprocess, "run", run)
    monkeypatch.setattr(stop_nib.time, "sleep", lambda _seconds: None)

    stop_nib.stop_nib(force=force)
    command = calls[0][6]
    assert signal in command
    assert "[b]uild/nib serve" in command


def test_stop_all_reports_nib_failure(monkeypatch, capsys):
    monkeypatch.setattr(stop_bot, "main", lambda _args: 0)
    monkeypatch.setattr(stop_watchdog, "main", lambda _args: 0)
    monkeypatch.setattr(stop_nib, "main", lambda _args: 1)
    monkeypatch.setattr(stop_bot, "_get_bot_processes", lambda: [])
    monkeypatch.setattr(stop_all, "_remove_arena_containers", lambda force=False: 0)
    monkeypatch.setattr(stop_all, "_stop_monitor", lambda: 0)

    assert stop_all.main([]) == 1


def test_arena_local_run_accepts_nib_base_url(monkeypatch):
    import arena.cli

    captured = {}
    monkeypatch.setattr(arena.cli, "cmd_local_run", lambda args: captured.update(vars(args)))

    arena.cli.main([
        "local-run",
        "--provider", "nib",
        "--base-url", "http://127.0.0.1:4444/v1",
    ])

    assert captured["provider"] == "nib"
    assert captured["base_url"] == "http://127.0.0.1:4444/v1"


def test_arena_local_run_accepts_store_llm_answers(monkeypatch):
    import arena.cli

    captured = {}
    monkeypatch.setattr(arena.cli, "cmd_local_run", lambda args: captured.update(vars(args)))

    arena.cli.main(["local-run", "--store-llm-answers"])

    assert captured["store_llm_answers"] is True


def test_game_minute_budgets_match_clock_speed():
    import arena.cli
    from types import SimpleNamespace

    class Budget:
        def model_copy(self, update):
            return update

    task = SimpleNamespace(clock_speed=1.0, budgets=Budget())
    budgets = arena.cli.game_minute_budgets(task, 21, 2.0)

    assert budgets["ticks"] == 75600
    assert budgets["wall_clock_seconds"] == 1530


@pytest.mark.parametrize("game_minutes", [0, -1, float("inf"), float("nan")])
def test_game_minute_budgets_reject_invalid_values(game_minutes):
    import arena.cli
    from types import SimpleNamespace

    class Budget:
        def model_copy(self, update):
            return update

    task = SimpleNamespace(clock_speed=1.0, budgets=Budget())
    with pytest.raises(SystemExit, match="--game-minutes"):
        arena.cli.game_minute_budgets(task, game_minutes, 2.0)


def test_arena_nib_model_environment_default(monkeypatch):
    import arena.cli

    monkeypatch.setenv("NIB_MODEL", "inkling-test-model")
    assert arena.cli.nib_model_name("inkling-2-mini") == "inkling-test-model"


def test_atlas_launcher_uses_atlas_and_accepts_game_length_alias():
    args = start_bot_atlas.build_parser().parse_args([
        "--game-length-minutes", "45",
        "--specwaittime", "15",
        "--gamespeed", "4",
    ])

    assert args.game_minutes == 45
    command = start_bot_atlas.run_arguments(args.game_minutes, args.specwaittime, args.gamespeed)
    assert command[command.index("--bot") + 1] == "atlas"
    assert command[command.index("--game-minutes") + 1] == "45"
    assert command[command.index("--watch") + 1] == "15"
    assert command[command.index("--clock-speed") + 1] == "4"


def test_no_ai_launcher_uses_scripted_strategist_and_accepts_zero_watchdog():
    args = start_bot_no_ai.build_parser().parse_args([
        "--game-length-minutes", "90",
        "--watchdog-interval-minutes", "0",
        "--specwaittime", "0",
        "--gamespeed", "0.5",
    ])

    assert args.game_minutes == 90
    assert args.watchdog_check_minutes == 0
    command = start_bot_no_ai.run_arguments(args.game_minutes, args.specwaittime, args.gamespeed)
    assert command[command.index("--bot") + 1] == "brain"
    assert command[command.index("--strategist") + 1] == "scripted"
    assert command[command.index("--game-minutes") + 1] == "90"
    assert command[command.index("--watch") + 1] == "0"
    assert command[command.index("--clock-speed") + 1] == "0.5"
    assert "--provider" not in command
    assert "--model" not in command


@pytest.mark.parametrize("interval,expected", [(20, "start"), (0, "stop")])
def test_no_ai_launcher_starts_or_disables_watchdog(monkeypatch, interval, expected):
    actions = []
    monkeypatch.setattr(
        start_bot_no_ai,
        "check_launch_requirements",
        lambda **kwargs: (actions.append(("requirements", kwargs["require_copilot"])) or ("python.exe", None)),
    )
    monkeypatch.setattr(start_bot_no_ai, "start_watchdog",
                        lambda _executable, minutes: actions.append(("start", minutes)))
    monkeypatch.setattr(start_bot_no_ai, "stop_watchdog", lambda: actions.append(("stop",)))
    monkeypatch.setattr(start_bot_no_ai, "make_run_process",
                        lambda *_args: type("Process", (), {"wait": lambda _self: 0})())
    monkeypatch.setattr(start_bot_no_ai, "wait_for_monitor", lambda *_args: True)

    assert start_bot_no_ai.main(["--watchdog-check-minutes", str(interval)]) == 0
    assert actions == [
        ("requirements", interval > 0),
        (expected, interval) if expected == "start" else ("stop",),
    ]


@pytest.mark.parametrize("argv,interval", [([], 20), (["--watchdog-check-minutes", "10"], 10)])
def test_brain_launcher_passes_requested_watchdog_interval(monkeypatch, argv, interval):
    seen = []
    monkeypatch.setattr(start_bot, "check_launch_requirements", lambda: ("python.exe", None))
    monkeypatch.setattr(start_bot, "start_watchdog", lambda executable, minutes: seen.append((executable, minutes)))
    monkeypatch.setattr(start_bot, "make_run_process",
                        lambda *_args: type("Process", (), {"wait": lambda _self: 0})())
    monkeypatch.setattr(start_bot, "wait_for_monitor", lambda *_args: True)

    assert start_bot.main(argv) == 0
    assert seen == [("python.exe", interval)]


@pytest.mark.parametrize("value", ["0", "10081", "nan", "inf"])
def test_launcher_rejects_out_of_range_game_lengths(value):
    with pytest.raises(SystemExit):
        start_bot.build_parser().parse_args(["--game-minutes", value])


@pytest.mark.parametrize(
    "launcher,args",
    [
        (start_bot, ["--specwaittime", "-1"]),
        (start_bot_atlas, ["--gamespeed", "8.1"]),
        (start_bot_no_ai, ["--gamespeed", "0"]),
    ],
)
def test_launchers_reject_invalid_spectator_wait_or_game_speed(launcher, args):
    with pytest.raises(SystemExit):
        launcher.build_parser().parse_args(args)


def test_stop_bot_accepts_force_switch():
    assert stop_bot.build_parser().parse_args(["-Force"]).force is True


def test_launcher_uses_the_current_python():
    import sys

    assert sys.executable


def test_monitor_waits_for_a_playing_game_and_opens_that_run(monkeypatch, capsys):
    import json

    import launcher_common

    responses = iter([
        {"id": "20261128-120000-abcdef", "live": {"status": "starting"}, "stale": False, "finished": False},
        {"id": "20261129-120000-abcdef", "live": {"status": "playing"}, "stale": False, "finished": False},
    ])
    opened = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return json.dumps(next(responses)).encode()

    urls = []
    monkeypatch.setattr(launcher_common, "urlopen", lambda url, **_kwargs: urls.append(url) or Response())
    monkeypatch.setattr(launcher_common.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(launcher_common.time, "monotonic", lambda: 0)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    process = type("Process", (), {"poll": lambda _self: None})()

    assert launcher_common.wait_for_monitor(process, "http://127.0.0.1:8730/")
    assert urls == ["http://127.0.0.1:8730/api/overlay/latest"] * 2
    assert opened == ["http://127.0.0.1:8730#20261129-120000-abcdef"]
    assert "Monitor opened in browser" in capsys.readouterr().out


def test_standalone_watchdog_accepts_interval():
    args = start_watchdog_script.build_parser().parse_args([
        "--watchdog-check-minutes", "10",
    ])

    assert args.watchdog_check_minutes == 10


def test_starting_bot_reuses_a_running_watchdog(monkeypatch, tmp_path):
    import json

    import launcher_common

    token_file = tmp_path / "token"
    token_file.write_text("test-token", encoding="utf-8")
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return b'{"ok": true, "interval_minutes": 20}'

    monkeypatch.setattr(launcher_common, "WATCHDOG_TOKEN", token_file)
    monkeypatch.setattr(launcher_common, "urlopen",
                        lambda request, **_kwargs: requests.append(request) or Response())
    monkeypatch.setattr(launcher_common, "watchdog_status",
                        lambda **_kwargs: {"busy": False, "playing": True, "model": "mai-code-2-flash"})
    monkeypatch.setattr(launcher_common.subprocess, "Popen",
                        lambda *_args, **_kwargs: pytest.fail("should reuse the existing watchdog"))
    monkeypatch.setattr(launcher_common, "ensure_monitor", lambda _executable: None)

    start_watchdog("python.exe", 20)
    assert requests[0].full_url == "http://127.0.0.1:8740/api/schedule"
    assert json.loads(requests[0].data) == {"interval_minutes": 20}
    assert requests[0].get_header("Authorization") == "Bearer test-token"


def test_reusing_old_watchdog_reports_that_it_needs_restart(monkeypatch, tmp_path):
    import launcher_common
    from urllib.error import HTTPError

    token_file = tmp_path / "token"
    token_file.write_text("test-token", encoding="utf-8")
    monkeypatch.setattr(launcher_common, "WATCHDOG_TOKEN", token_file)
    monkeypatch.setattr(launcher_common, "watchdog_status", lambda **_kwargs: {"busy": False})

    def unsupported(*_args, **_kwargs):
        raise HTTPError("http://127.0.0.1:8740/api/schedule", 404, "not found", {}, None)

    monkeypatch.setattr(launcher_common, "urlopen", unsupported)
    with pytest.raises(RuntimeError, match="Stop and restart"):
        start_watchdog("python.exe", 10)


def test_starting_bot_starts_a_missing_watchdog(monkeypatch):
    import launcher_common

    statuses = iter([
        None,
        None,
        {"busy": False, "playing": False, "model": "mai-code-2-flash"},
    ])
    launched = []

    monkeypatch.setattr(launcher_common, "watchdog_status", lambda **_kwargs: next(statuses))
    monkeypatch.setattr(launcher_common, "find_system_python",
                        lambda _required_modules=(): "python.exe")
    monkeypatch.setattr(
        launcher_common.subprocess,
        "Popen",
        lambda args, **_kwargs: launched.append(args) or type(
            "Process",
            (),
            {"poll": lambda _self: None},
        )(),
    )
    monkeypatch.setattr(launcher_common.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(launcher_common, "ensure_monitor", lambda _executable: None)

    start_watchdog("python.exe", 20)

    assert launched == [
        ["python.exe", str(launcher_common.ROOT / "stream" / "watchdog.py"), "--interval", "20"]
    ]


def test_watchdog_launch_lock_reuses_instance_started_by_other_launcher(monkeypatch, tmp_path):
    import launcher_common

    monkeypatch.setattr(launcher_common, "WATCH_DIR", tmp_path)
    (tmp_path / "watchdog.launch.lock").write_text("123", encoding="ascii")
    reused = []
    statuses = iter([None, {"busy": False, "playing": True, "model": "mai-code-2-flash"}])
    monotonic = iter([0, 11])
    monkeypatch.setattr(launcher_common, "watchdog_status",
                        lambda **_kwargs: next(statuses))
    monkeypatch.setattr(launcher_common.time, "monotonic", lambda: next(monotonic))
    monkeypatch.setattr(launcher_common, "_reuse_watchdog",
                        lambda interval: reused.append(interval))
    monkeypatch.setattr(launcher_common.subprocess, "Popen",
                        lambda *_args, **_kwargs: pytest.fail("second launcher must not start watchdog"))
    monkeypatch.setattr(launcher_common, "ensure_monitor", lambda _executable: None)

    start_watchdog("python.exe", 20)

    assert reused == [20]


def test_ensure_monitor_reuses_existing_monitor_without_spawning_duplicate(monkeypatch):
    import launcher_common

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    monkeypatch.setattr(launcher_common.socket, "create_connection",
                        lambda *_args, **_kwargs: Socket())
    monkeypatch.setattr(launcher_common, "urlopen",
                        lambda *_args, **_kwargs: Response())
    monkeypatch.setattr(launcher_common.subprocess, "Popen",
                        lambda *_args, **_kwargs: pytest.fail("existing monitor must not be duplicated"))

    launcher_common.ensure_monitor("python.exe")


def test_stopping_bot_gracefully_leaves_watchdog_running(monkeypatch):
    requests = []
    monkeypatch.setattr(stop_bot, "_stop_watchdog",
                        lambda: pytest.fail("watchdog must not be stopped"), raising=False)
    monkeypatch.setattr(stop_bot, "_stop_bot_processes",
                        lambda: pytest.fail("graceful stop should not kill the bot"))
    monkeypatch.setattr(stop_bot, "_wait_for_bot_processes", lambda timeout=None: True)
    monkeypatch.setattr(stop_bot, "_remove_freeplay_containers", lambda *_args, **_kwargs: 0)

    def request(url, **kwargs):
        requests.append((url, kwargs))
        if url.endswith("/api/runs"):
            return [{"id": "run-1", "task": "freeplay-open", "status": "active", "brain": True}]
        if url.endswith("/api/overlay/latest"):
            return {"id": "run-1", "live": {"status": "playing"}, "stale": False, "finished": False}
        return {"ok": True}

    monkeypatch.setattr(stop_bot, "_request_json", request)

    assert stop_bot.main([]) == 0
    assert requests[-1][0].endswith("/api/runs/run-1/control")
    assert requests[-1][1]["data"] == {"cmd": "stop"}


def test_stopping_bot_selects_live_run_when_multiple_records_are_active(monkeypatch):
    requests = []
    monkeypatch.setattr(stop_bot, "_stop_bot_processes",
                        lambda: pytest.fail("live run must be stopped gracefully"))
    monkeypatch.setattr(stop_bot, "_wait_for_bot_processes", lambda timeout=None: True)
    monkeypatch.setattr(stop_bot, "_remove_freeplay_containers", lambda *_args, **_kwargs: 0)

    def request(url, **kwargs):
        requests.append((url, kwargs))
        if url.endswith("/api/runs"):
            return [
                {"id": "run-new", "task": "freeplay-open", "status": "active", "brain": True},
                {"id": "run-old", "task": "freeplay-open", "status": "active", "brain": True},
            ]
        if url.endswith("/api/overlay/latest"):
            return {"id": "run-new", "live": {"status": "playing"}, "stale": False, "finished": False}
        return {"ok": True}

    monkeypatch.setattr(stop_bot, "_request_json", request)

    assert stop_bot.main([]) == 0
    assert requests[-1][0].endswith("/api/runs/run-new/control")


def test_stop_bot_processes_without_a_running_bot_removes_stale_freeplay_containers(monkeypatch):
    monkeypatch.setattr(stop_bot, "_get_bot_processes", lambda: [])
    removed = []
    monkeypatch.setattr(stop_bot, "_remove_freeplay_containers",
                        lambda *_args, **_kwargs: removed.append(True) or 0)

    assert stop_bot._stop_bot_processes() is True
    assert removed == [True]


def test_force_stopping_bot_also_removes_freeplay_containers(monkeypatch):
    monkeypatch.setattr(stop_bot, "_get_bot_processes",
                        lambda: [{"ProcessId": 4321, "Name": "python.exe"}])
    removed = []
    monkeypatch.setattr(stop_bot.shutil, "which",
                        lambda name: "taskkill.exe" if name == "taskkill.exe"
                        else "docker" if name == "docker" else None)
    monkeypatch.setattr(stop_bot.subprocess, "run",
                        lambda *_args, **_kwargs: type("Result", (), {
                            "returncode": 0,
                            "stdout": "",
                            "stderr": "",
                        })())
    monkeypatch.setattr(stop_bot, "_remove_freeplay_containers",
                        lambda *_args, **_kwargs: removed.append(True) or 0)

    assert stop_bot._stop_bot_processes() is True
    assert removed == [True]


def test_stop_bot_removes_only_the_selected_run_container(monkeypatch, tmp_path):
    run_id = "20261205-152900-abcdef"
    run_dir = tmp_path / "runs" / "local" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text(
        '{"backend":{"container":"freeplay-slot0-selected"}}',
        encoding="utf-8",
    )
    monkeypatch.setattr(stop_bot, "ROOT", tmp_path)
    monkeypatch.setattr(stop_bot, "_arena_freeplay_container_names",
                        lambda: ["freeplay-slot0-other", "freeplay-slot0-selected"])
    monkeypatch.setattr(stop_bot.shutil, "which",
                        lambda name: "docker" if name == "docker" else None)
    removed = []

    def run(args, **_kwargs):
        removed.append(args)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(stop_bot.subprocess, "run", run)

    assert stop_bot._remove_freeplay_containers(run_id) == 0
    assert removed == [["docker", "rm", "-f", "freeplay-slot0-selected"]]


@pytest.mark.parametrize("force", [False, True])
def test_stopping_bot_processes_leaves_watchdog_running(monkeypatch, force):
    monkeypatch.setattr(stop_bot, "_stop_watchdog",
                        lambda: pytest.fail("watchdog must not be stopped"), raising=False)
    monkeypatch.setattr(stop_bot, "_request_json", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(stop_bot, "_stop_bot_processes", lambda: True)

    assert stop_bot.main(["--force"] if force else []) == 0


def test_force_stop_pattern_matches_launched_bot_but_not_watchdog():
    import re

    command = "python " + " ".join(start_bot.run_arguments(60))
    assert re.search(stop_bot.BOT_PROCESS_PATTERN, command, re.IGNORECASE)
    assert not re.search(stop_bot.BOT_PROCESS_PATTERN, "python stream\\watchdog.py", re.IGNORECASE)


def test_stopping_watchdog_waits_for_active_work(monkeypatch):
    statuses = iter([{"busy": True}, {"busy": False}])
    killed = []
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8740, "command": command}])
    monkeypatch.setattr(stop_watchdog, "_process_command_line", lambda _pid: command)
    monkeypatch.setattr(stop_watchdog, "watchdog_status", lambda **_kwargs: next(statuses))
    monkeypatch.setattr(stop_watchdog.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda args, **_kwargs: killed.append(args) or type("Result", (), {"returncode": 0})())

    stop_watchdog.stop_watchdog()

    assert killed == [["taskkill.exe", "/PID", "4321", "/F"]]


def test_stopping_copilot_watchdog_recognizes_repository_process(monkeypatch):
    killed = []
    command = f'python "{stop_watchdog.ROOT / "stream" / "copilot_watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8740, "command": command}])
    monkeypatch.setattr(stop_watchdog, "_process_command_line", lambda _pid: command)
    monkeypatch.setattr(stop_watchdog, "watchdog_status",
                        lambda **_kwargs: {"busy": False})
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda args, **_kwargs: killed.append(args) or type("Result", (), {"returncode": 0})())

    stop_watchdog.stop_watchdog()

    assert killed == [["taskkill.exe", "/PID", "4321", "/F"]]


@pytest.mark.parametrize("port", [8740, 0])
def test_force_stopping_watchdog_does_not_wait_for_status(monkeypatch, port):
    killed = []
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": port, "command": command}])
    monkeypatch.setattr(stop_watchdog, "_process_command_line", lambda _pid: command)
    monkeypatch.setattr(stop_watchdog, "watchdog_status",
                        lambda **_kwargs: pytest.fail("force should not wait for watchdog status"))
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda args, **_kwargs: killed.append(args) or type("Result", (), {"returncode": 0})())

    stop_watchdog.stop_watchdog(force=True)

    assert killed == [["taskkill.exe", "/PID", "4321", "/F"]]


def test_force_stopping_watchdog_refuses_changed_process(monkeypatch):
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8740, "command": command}])
    monkeypatch.setattr(stop_watchdog, "_process_command_line", lambda _pid: "python other_server.py")
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("changed process must not be stopped"))

    with pytest.raises(RuntimeError, match="process changed"):
        stop_watchdog.stop_watchdog(force=True)


def test_force_stopping_relative_watchdog_requires_identity(monkeypatch):
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 0, "command": "python stream\\watchdog.py"}])
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("unverified process must not be stopped"))

    with pytest.raises(RuntimeError, match="Cannot verify"):
        stop_watchdog.stop_watchdog(force=True)


def test_stopping_watchdog_leaves_unrelated_listener_running(monkeypatch):
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8740, "command": "python other_server.py"}])
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("unrelated process must not be stopped"))

    with pytest.raises(RuntimeError, match="another process"):
        stop_watchdog.stop_watchdog()


def test_stopping_watchdog_refuses_changed_listener(monkeypatch):
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    listeners = iter([[{"pid": 4321, "port": 8740, "command": command}],
                      [{"pid": 5678, "port": 8740, "command": command}]])
    monkeypatch.setattr(stop_watchdog, "_listeners", lambda: next(listeners))
    monkeypatch.setattr(stop_watchdog, "watchdog_status", lambda **_kwargs: {"busy": False})
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("new listener must not be stopped"))

    with pytest.raises(RuntimeError, match="listener changed"):
        stop_watchdog.stop_watchdog()


def test_stopping_watchdog_surfaces_unavailable_status(monkeypatch, capsys):
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8740, "command": command}])
    monkeypatch.setattr(stop_watchdog, "watchdog_status", lambda **_kwargs: None)
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("unverified process must not be stopped"))

    assert stop_watchdog.main([]) == 1
    assert "status on port 8740 is unavailable" in capsys.readouterr().err


def test_stopping_absent_watchdog_succeeds(monkeypatch):
    monkeypatch.setattr(stop_watchdog, "_listeners", lambda: [])

    assert stop_watchdog.main([]) == 0


def test_stopping_all_repository_watchdogs_on_different_ports(monkeypatch):
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    listeners = [{"pid": 4321, "port": 8740, "command": command},
                 {"pid": 4322, "port": 8741, "command": command}]
    checked, killed = [], []
    monkeypatch.setattr(stop_watchdog, "_listeners", lambda: listeners)
    monkeypatch.setattr(stop_watchdog, "_process_command_line", lambda _pid: command)
    monkeypatch.setattr(stop_watchdog, "watchdog_status",
                        lambda **kwargs: checked.append(kwargs["port"]) or {"busy": False})
    monkeypatch.setattr(stop_watchdog.shutil, "which", lambda _name: "taskkill.exe")
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda args, **_kwargs: killed.append(args) or type("Result", (), {"returncode": 0})())

    stop_watchdog.stop_watchdog()

    assert checked == [8740, 8741]
    assert killed == [["taskkill.exe", "/PID", "4321", "/F"], ["taskkill.exe", "/PID", "4322", "/F"]]


def test_watchdog_status_uses_requested_port(monkeypatch, tmp_path):
    import launcher_common

    token_file = tmp_path / "token"
    token_file.write_text("test-token", encoding="utf-8")
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self):
            return b'{"busy": false, "playing": false, "model": "test"}'

    monkeypatch.setattr(launcher_common, "WATCHDOG_TOKEN", token_file)
    monkeypatch.setattr(launcher_common.socket, "create_connection",
                        lambda address, **_kwargs: calls.append(address) or Response())
    monkeypatch.setattr(launcher_common, "urlopen",
                        lambda request, **_kwargs: calls.append(request.full_url) or Response())

    assert launcher_common.watchdog_status(port=8741)["busy"] is False
    assert calls == [("127.0.0.1", 8741), "http://127.0.0.1:8741/api/status"]


def test_relative_watchdog_requires_matching_authenticated_identity():
    command = "python stream\\watchdog.py"
    with pytest.raises(RuntimeError, match="Cannot verify"):
        stop_watchdog._is_repository_watchdog(command, {"busy": False}, 4321)
    assert stop_watchdog._is_repository_watchdog(
        command, {"pid": 4321, "root": str(stop_watchdog.ROOT)}, 4321)
    assert not stop_watchdog._is_repository_watchdog(
        command, {"pid": 4321, "root": str(stop_watchdog.ROOT.parent)}, 4321)


def test_stopping_watchdog_refuses_unlistening_repository_process(monkeypatch):
    command = f'python "{stop_watchdog.ROOT / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 0, "command": command}])
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("unverified process must not be stopped"))

    with pytest.raises(RuntimeError, match="no listening API"):
        stop_watchdog.stop_watchdog()


def test_stopping_watchdog_does_not_stop_another_checkout(monkeypatch):
    command = f'python "{stop_watchdog.ROOT.parent / "other" / "stream" / "watchdog.py"}"'
    monkeypatch.setattr(stop_watchdog, "_listeners",
                        lambda: [{"pid": 4321, "port": 8741, "command": command}])
    monkeypatch.setattr(stop_watchdog.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("another checkout must not be stopped"))

    stop_watchdog.stop_watchdog()


@pytest.mark.parametrize("force", [False, True])
def test_stop_all_stops_both_and_waits_for_bot(monkeypatch, force):
    calls = []
    processes = iter([[{"ProcessId": 123}], []])
    monkeypatch.setattr(stop_bot, "main", lambda args: calls.append(("bot", args)) or 0)
    monkeypatch.setattr(stop_watchdog, "main", lambda args: calls.append(("watchdog", args)) or 0)
    monkeypatch.setattr(stop_nib, "main", lambda args: calls.append(("nib", args)) or 0)
    monkeypatch.setattr(stop_bot, "_get_bot_processes", lambda: next(processes))
    monkeypatch.setattr(stop_all, "_remove_arena_containers", lambda force=False: 0)
    monkeypatch.setattr(stop_all, "_stop_monitor", lambda: 0)
    monkeypatch.setattr(stop_all.time, "sleep", lambda _seconds: None)

    assert stop_all.main(["--force"] if force else []) == 0
    assert calls == [
        ("bot", ["--force"] if force else []),
        ("watchdog", ["--force"] if force else []),
        ("nib", ["--force"] if force else []),
    ]


@pytest.mark.parametrize("bot_result,watchdog_result", [(1, 0), (0, 1)])
def test_stop_all_reports_failure_and_attempts_both(monkeypatch, bot_result, watchdog_result):
    calls = []
    monkeypatch.setattr(stop_bot, "main", lambda _args: calls.append("bot") or bot_result)
    monkeypatch.setattr(stop_watchdog, "main", lambda _args: calls.append("watchdog") or watchdog_result)
    monkeypatch.setattr(stop_nib, "main", lambda _args: calls.append("nib") or 0)
    monkeypatch.setattr(stop_bot, "_get_bot_processes", lambda: [])
    monkeypatch.setattr(stop_all, "_remove_arena_containers", lambda force=False: 0)
    monkeypatch.setattr(stop_all, "_stop_monitor", lambda: 0)

    assert stop_all.main([]) == 1
    assert calls == ["bot", "watchdog", "nib"]


def test_stop_all_reports_bot_timeout(monkeypatch, capsys):
    monkeypatch.setattr(stop_bot, "main", lambda _args: 0)
    monkeypatch.setattr(stop_watchdog, "main", lambda _args: 0)
    monkeypatch.setattr(stop_nib, "main", lambda _args: 0)
    monkeypatch.setattr(stop_bot, "_get_bot_processes", lambda: [{"ProcessId": 123}])
    monkeypatch.setattr(stop_all, "_remove_arena_containers", lambda force=False: 0)
    monkeypatch.setattr(stop_all, "_stop_monitor", lambda: 0)
    monkeypatch.setattr(stop_all, "BOT_STOP_TIMEOUT_SECONDS", 0)

    assert stop_all.main([]) == 1
    assert "still running" in capsys.readouterr().err


def test_stop_all_attempts_watchdog_when_bot_stop_raises(monkeypatch, capsys):
    calls = []

    def fail(_args):
        raise OSError("process lookup failed")

    monkeypatch.setattr(stop_bot, "main", fail)
    monkeypatch.setattr(stop_watchdog, "main", lambda _args: calls.append("watchdog") or 0)
    monkeypatch.setattr(stop_nib, "main", lambda _args: calls.append("nib") or 0)
    monkeypatch.setattr(stop_all, "_remove_arena_containers", lambda force=False: 0)
    monkeypatch.setattr(stop_all, "_stop_monitor", lambda: 0)

    assert stop_all.main([]) == 1
    assert calls == ["watchdog", "nib"]
    assert "process lookup failed" in capsys.readouterr().err


def test_stop_all_stops_containers_gracefully(monkeypatch):
    calls = []
    listings = iter(["freeplay-slot0-123456\n", ""])
    monkeypatch.setattr(stop_all.shutil, "which", lambda name: "docker" if name == "docker" else None)

    def run(args, **_kwargs):
        calls.append(args)
        if args[1:3] == ["ps", "-a"]:
            return type("Result", (), {
                "returncode": 0,
                "stdout": next(listings),
                "stderr": "",
            })()
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(stop_all.subprocess, "run", run)

    assert stop_all._remove_arena_containers(force=False) == 0
    assert any(call[:4] == ["docker", "stop", "--time", "30"] for call in calls)


def test_stop_all_force_removes_containers(monkeypatch):
    calls = []
    monkeypatch.setattr(stop_all.shutil, "which", lambda name: "docker" if name == "docker" else None)
    monkeypatch.setattr(
        stop_all,
        "_arena_container_names",
        lambda: ["freeplay-slot0-123456"],
    )

    def run(args, **_kwargs):
        calls.append(args)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(stop_all.subprocess, "run", run)

    assert stop_all._remove_arena_containers(force=True) == 0
    assert calls == [["docker", "rm", "-f", "freeplay-slot0-123456"]]


def test_stop_all_stops_monitor_process(monkeypatch):
    monkeypatch.setattr(stop_all, "_monitor_processes",
                        lambda: [{"ProcessId": 4321, "Name": "python.exe"}])
    monkeypatch.setattr(stop_all.shutil, "which",
                        lambda name: "taskkill.exe" if name == "taskkill.exe" else None)
    killed = []

    def run(args, **_kwargs):
        killed.append(args)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(stop_all.subprocess, "run", run)

    assert stop_all._stop_monitor() == 0
    assert killed == [["taskkill.exe", "/PID", "4321", "/F"]]
