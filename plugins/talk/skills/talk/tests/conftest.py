"""talk needs Python 3.11+ and aiohttp; skip its suite cleanly where either is missing.

`talk.py` is a `uv run --script` program that declares its own dependencies;
requirements-test.txt installs aiohttp for its tests on Python 3.11 and newer.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

# Servers and clients started by the tests keep their files here, never in the real talk folder.
os.environ["TALK_RUN_DIR"] = tempfile.mkdtemp(prefix="talk-run-")
# Tests never run a key command or reach Azure: the engine is the local one, faked where a test speaks.
os.environ["TALK_SPEECH"] = "local"
os.environ["TALK_REVIVE"] = "0"
# The talker (talker.py) runs `claude -p`: off in the tests, which turn it on with a fake answer where they need it.
os.environ["TALK_TALKER"] = "0"
# Talk runs Claude itself for a note no session owns (talk_answerer.py): never the real one. A test that needs a run points
# this at a fake program of its own.
os.environ["TALK_CLAUDE_COMMAND"] = "/nonexistent/talk-test-no-claude"
os.environ["TALK_PROJECT_ROOTS"] = "/nonexistent/talk-test-no-projects"
# The machine's own addresses and lines are not the tests': a test that reads one sets it.
for name in ("TALK_SPEECH_ACCOUNT", "TALK_STAGE_BASE", "TALK_URL_BASE", "TALK_ATTACH_COMMAND", "TALK_OTHER_NOTES_URL", "TALK_HOME_DIR"):
    os.environ.pop(name, None)

# The tests import `helpers` and the skill's modules by bare name, as they do
# when run from inside the skill directory.
HERE = Path(__file__).resolve().parent
for path in (HERE, HERE.parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

collect_ignore_glob = []
if sys.version_info < (3, 11) or importlib.util.find_spec("aiohttp") is None:
    collect_ignore_glob = ["test_*.py"]


def pytest_report_header(config):
    if collect_ignore_glob:
        return ("talk: every talk test is SKIPPED, this Python lacks 3.11+ or aiohttp; "
                "run with: uv run --with pytest --with requests --with aiohttp python -m pytest")


if not collect_ignore_glob:
    import pytest

    @pytest.fixture(autouse=True)
    def no_real_accounts(monkeypatch):
        """A test never asks the machine's own `@claude account status`: the command is one no PATH has, and its reading is not kept."""
        import talk_accounts
        monkeypatch.setattr(talk_accounts, "COMMAND", ("@talk-test-no-such-command", "account", "status", "--json"))
        talk_accounts.forget()
        yield
        talk_accounts.forget()

    @pytest.fixture(autouse=True)
    def no_real_server(monkeypatch):
        """A test never starts a detached talk server: it would outlive the test and hold the real port."""
        import talk

        def refuse(port, log_path):
            raise AssertionError("a test tried to start a real talk server")

        monkeypatch.setattr(talk, "spawn_server", refuse)

    @pytest.fixture(autouse=True)
    def own_data_dir(monkeypatch, tmp_path):
        """What talk keeps across calls (voice samples, the acknowledgements) goes in the test's own folder, never in
        the real ~/.local/share/talk."""
        import talk

        monkeypatch.setattr(talk, "DATA_DIR", tmp_path / "talk-data")

    @pytest.fixture(autouse=True)
    def no_real_service(monkeypatch, tmp_path):
        """A test never sees the machine's launchd service, nor drives launchctl: the plist is looked
        for in the test's own folder, and a test that wants launchctl fakes it."""
        import talk_service

        def refuse(*args):
            raise AssertionError(f"a test tried to run launchctl {' '.join(args)}")

        monkeypatch.setattr(talk_service, "plist_path", lambda: tmp_path / "LaunchAgents" / "dev.talk.plist")
        monkeypatch.setattr(talk_service, "launchctl", refuse)
        monkeypatch.setattr(talk_service, "unit_path", lambda: tmp_path / "systemd" / "talk.service")
        monkeypatch.setattr(talk_service, "systemctl", lambda *a: refuse(*a))
