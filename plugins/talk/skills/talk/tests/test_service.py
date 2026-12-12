"""The talk server as a launchd agent: its settings come from its plist, and a launch asks launchd
for it instead of starting one with the session's own environment."""
import plistlib
import subprocess
from pathlib import Path

import pytest

from helpers import talk

import talk_service

KEYED = {"HOME": "/Users/me", "PATH": "/usr/bin", "TALK_AZURE_KEY_COMMAND": "print-key azure-speech",
         "TALK_AZURE_REGION": "switzerlandwest", "TALK_SPEECH": "", "UNRELATED": "x"}


def test_the_plist_carries_the_speech_settings_and_runs_a_server_that_stays():
    spec = talk_service.build(Path("/p/skills/talk/talk.py"), 8766, "/bin/uv", KEYED, Path("/l/server.log"))
    assert spec["ProgramArguments"] == ["/bin/uv", "run", "-q", "--script", "/p/skills/talk/talk.py",
                                        "--serve", "--stay", "--port", "8766"]
    assert spec["EnvironmentVariables"] == {"HOME": "/Users/me", "PATH": "/usr/bin",
                                            "TALK_AZURE_KEY_COMMAND": "print-key azure-speech",
                                            "TALK_AZURE_REGION": "switzerlandwest"}
    assert spec["KeepAlive"] is True and spec["RunAtLoad"] is True
    plistlib.dumps(spec)  # it is a valid plist


def test_the_plist_never_takes_the_installing_sessions_account(tmp_path, monkeypatch):
    env = dict(KEYED, CLAUDE_CONFIG_DIR="/h/.claude-x", TALK_TALKER="0")
    spec = talk_service.build(Path("/p/skills/talk/talk.py"), 8766, "/bin/uv", env, Path("/l/server.log"))
    assert "CLAUDE_CONFIG_DIR" not in spec["EnvironmentVariables"]
    assert spec["EnvironmentVariables"]["TALK_TALKER"] == "0"
    old = tmp_path / "dev.talk.plist"   # one an earlier install wrote with it is not carried into the next
    old.write_bytes(plistlib.dumps({"EnvironmentVariables": {"CLAUDE_CONFIG_DIR": "/h/.claude-x", "TALK_TALKER": "0"}}))
    monkeypatch.setattr(talk_service, "plist_path", lambda: old)
    assert talk_service.installed_env() == {"TALK_TALKER": "0"}


def test_the_plist_carries_the_folder_command_and_leaves_a_run_of_claude_going_when_the_server_stops():
    env = dict(KEYED, TALK_FOLDER_COMMAND="/h/env/trust")
    spec = talk_service.build(Path("/p/skills/talk/talk.py"), 8766, "/bin/uv", env, Path("/l/server.log"))
    assert spec["EnvironmentVariables"]["TALK_FOLDER_COMMAND"] == "/h/env/trust"
    assert spec["AbandonProcessGroup"] is True   # a restart stops the server only; a run of Claude for a note finishes (talk_answerer.py)


def test_a_shell_without_the_key_command_cannot_install_a_server_that_would_have_no_key():
    with pytest.raises(talk_service.ServiceError, match="TALK_AZURE_KEY_COMMAND is not set"):
        talk_service.service_env({"PATH": "/usr/bin"})
    assert talk_service.service_env({"PATH": "/usr/bin", "TALK_SPEECH": "local"})["TALK_SPEECH"] == "local"


def test_the_azure_key_itself_never_goes_into_the_plist():
    with pytest.raises(talk_service.ServiceError, match="write the key into its plist"):
        talk_service.service_env({"PATH": "/usr/bin", "AZURE_SPEECH_KEY": "secret"})
    env = talk_service.service_env({**KEYED, "AZURE_SPEECH_KEY": "secret"})
    assert "AZURE_SPEECH_KEY" not in env and "secret" not in env.values()


def test_install_writes_the_plist_and_loads_it(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(talk_service, "systemd_supported", lambda: False)  # a Mac, wherever the test runs
    monkeypatch.setattr(talk_service, "supported", lambda: True)
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(talk_service, "launchctl", lambda *a: ran.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log", env=KEYED)
    written = plistlib.loads(talk_service.plist_path().read_bytes())
    assert written["EnvironmentVariables"]["TALK_AZURE_KEY_COMMAND"] == "print-key azure-speech"
    assert [a[0] for a in ran] == ["bootout", "bootstrap"] and ran[1][2] == str(talk_service.plist_path())
    assert talk_service.installed()


@pytest.fixture
def service(monkeypatch):
    """The service is installed; kickstart brings up a server with a new pid, as launchd would."""
    state = {"pid": 100, "kicks": []}
    info = {"port": 8766, "token": "t"}
    monkeypatch.setattr(talk_service, "installed", lambda: True)

    def kickstart(restart=False):
        state["kicks"].append(restart)
        state["pid"] += 1

    monkeypatch.setattr(talk_service, "kickstart", kickstart)
    monkeypatch.setattr(talk, "running_server", lambda port: info if state["kicks"] else None)
    monkeypatch.setattr(talk, "server_health", lambda i: {"pid": state["pid"], "code": talk.code_version(),
                                                         "open": 0, "handover": True, "service": True})
    return state


def test_with_the_service_installed_a_launch_asks_launchd_and_never_starts_a_server(service, monkeypatch):
    monkeypatch.setattr(talk, "port_held", lambda port: False)
    assert talk.start_server(8766) == {"port": 8766, "token": "t"}  # no_real_server fails any spawn
    assert service["kicks"] == [False]


def test_a_service_on_older_code_is_restarted_through_launchd(service, monkeypatch):
    service["kicks"].append(False)  # it is running already
    monkeypatch.setattr(talk, "server_health", lambda i: {"pid": service["pid"], "open": 0, "handover": True,
                                                         "service": True,
                                                         "code": "older" if service["kicks"] == [False] else talk.code_version()})
    talk.start_server(8766)
    assert service["kicks"] == [False, True]


def test_restart_goes_through_launchd_and_waits_for_the_new_server(service, capsys):
    service["kicks"].append(False)
    assert talk.restart_server(8766) == 0
    assert service["kicks"] == [False, True]
    assert "restarted on port 8766: pid 101" in capsys.readouterr().out


def test_a_doorbell_reviving_a_lost_server_asks_launchd_when_the_service_is_installed(monkeypatch):
    import talk_client
    kicks = []
    monkeypatch.setattr(talk_service, "installed", lambda: True)
    monkeypatch.setattr(talk_service, "kickstart", lambda restart=False: kicks.append(restart))
    monkeypatch.setattr(talk_client.subprocess, "Popen", lambda *a, **k: pytest.fail("the doorbell started a server itself"))
    talk_client.spawn_server(8766)
    assert kicks == [False]


def test_install_returns_the_spec_it_wrote(tmp_path, monkeypatch):
    monkeypatch.setattr(talk_service, "supported", lambda: True)
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(talk_service, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    spec = talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log", env=KEYED)
    assert spec == plistlib.loads(talk_service.plist_path().read_bytes())


def test_install_service_says_it_installed_and_exits_0_or_2_when_it_could_not(monkeypatch, capsys):
    monkeypatch.setattr(talk, "running_server", lambda port: None)
    monkeypatch.setattr(talk, "port_held", lambda port: False)
    monkeypatch.setattr(talk, "service_up", lambda port: {"port": port, "token": "t"})
    monkeypatch.setattr(talk, "server_health", lambda info: {"engine": "azure", "pid": 7})
    monkeypatch.setattr(talk_service, "install", lambda *a, **k: {"EnvironmentVariables": KEYED})
    assert talk.install_service(8766) == 0
    assert "installed" in capsys.readouterr().out + capsys.readouterr().err

    def refuse(*a, **k):
        raise talk_service.ServiceError("launchctl refused")
    monkeypatch.setattr(talk_service, "install", refuse)
    assert talk.install_service(8766) == 2


def test_serve_runs_the_server_and_a_plain_launch_does_not(monkeypatch):
    served = []
    monkeypatch.setattr(talk, "run_server", lambda port, stay=False: served.append((port, stay)) or "serving")
    monkeypatch.setattr(talk.asyncio, "run", lambda job: 0 if job == "serving" else job)
    monkeypatch.setattr(talk.sys, "argv", ["talk.py", "--serve", "--stay", "--port", "9"])
    assert talk.main() == 0 and served == [(9, True)]
    monkeypatch.setattr(talk.sys, "argv", ["talk.py", "--restart", "--port", "9"])
    monkeypatch.setattr(talk, "restart_server", lambda port: 0)
    talk.main()
    assert served == [(9, True)]  # --restart is not --serve


# ---- systemd (Linux): the unit is made by the machine's installer; talk only finds it and asks for the server ----


def test_on_linux_the_service_is_the_systemd_unit_when_its_file_is_there(monkeypatch, tmp_path):
    monkeypatch.setattr(talk_service.sys, "platform", "linux")
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/usr/bin/systemctl")
    assert not talk_service.installed()
    talk_service.unit_path().parent.mkdir(parents=True)
    talk_service.unit_path().write_text("[Service]\n")
    assert talk_service.installed() and talk_service.name() == "talk.service"


def test_on_linux_without_systemctl_there_is_no_service(monkeypatch):
    monkeypatch.setattr(talk_service.sys, "platform", "linux")
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: None)
    talk_service.unit_path().parent.mkdir(parents=True)
    talk_service.unit_path().write_text("[Service]\n")
    assert not talk_service.installed()


def test_on_linux_kickstart_starts_or_restarts_the_unit_and_says_why_when_systemd_refuses(monkeypatch):
    ran = []
    monkeypatch.setattr(talk_service.sys, "platform", "linux")
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/usr/bin/systemctl")
    monkeypatch.setattr(talk_service, "systemctl", lambda *a: ran.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    talk_service.kickstart()
    talk_service.kickstart(restart=True)
    assert ran == [("start", "talk.service"), ("restart", "talk.service")]
    monkeypatch.setattr(talk_service, "systemctl", lambda *a: subprocess.CompletedProcess(a, 5, "", "Unit not found."))
    with pytest.raises(talk_service.ServiceError, match="Unit not found"):
        talk_service.kickstart()


def test_install_service_on_linux_points_at_the_machines_installer(monkeypatch, tmp_path):
    monkeypatch.setattr(talk_service.sys, "platform", "linux")
    with pytest.raises(talk_service.ServiceError, match="installer makes the systemd unit"):
        talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log", env=KEYED)


def test_a_reinstall_keeps_what_the_service_carries_unless_the_shell_gives_another_value(tmp_path, monkeypatch):
    monkeypatch.setattr(talk_service, "supported", lambda: True)
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(talk_service, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    first = {**KEYED, "TALK_OWNER_LOGINS": "me@example.com", "TALK_PERSONAS": "guide=http://127.0.0.1:7000",
             "TALK_PERSONA_GUIDE_TOKEN_COMMAND": "print-token", "TALK_VOICE": "old"}
    talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log", env=first)
    # a shell that knows none of them, changes one, and has the others empty, as the plugin hands unsaved settings
    spec = talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log",
                                env={**KEYED, "TALK_VOICE": "new", "TALK_PERSONAS": "", "TALK_PERSONA_GUIDE_TOKEN_COMMAND": ""})
    kept = spec["EnvironmentVariables"]
    assert kept["TALK_OWNER_LOGINS"] == "me@example.com" and kept["TALK_PERSONAS"] == "guide=http://127.0.0.1:7000"
    assert kept["TALK_VOICE"] == "new" and kept["TALK_PERSONA_GUIDE_TOKEN_COMMAND"] == "print-token"


def test_a_bootstrap_refused_while_the_old_service_goes_away_is_tried_again(tmp_path, monkeypatch):
    ran = []

    def launchctl(*a):
        ran.append(a[0])
        failing = a[0] == "bootstrap" and ran.count("bootstrap") < 3
        return subprocess.CompletedProcess(a, 5 if failing else 0, "", "Bootstrap failed: 5: Input/output error")
    monkeypatch.setattr(talk_service, "supported", lambda: True)
    monkeypatch.setattr(talk_service.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(talk_service, "launchctl", launchctl)
    monkeypatch.setattr(talk_service.time, "sleep", lambda s: None)
    talk_service.install(Path("/p/talk.py"), 8766, tmp_path / "server.log", env=KEYED)
    assert ran == ["bootout", "bootstrap", "bootstrap", "bootstrap"]
