"""Where shared code lives, and where servers may run, asserted.

There is no server in this repo any more. Every skill pushes to the separately
installed webcompanion daemon through the `webcompanion` package (`webcompanion.api`); nothing here
may start one of its own.
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / "skills"

def _production_files():
    """{skill name: [its non-test source files]} for every real skill."""
    out = {}
    for skill in sorted(SKILLS.iterdir()):
        if not (skill / "SKILL.md").is_file():
            continue          # _shared and tests are not skills
        out[skill.name] = [
            f for f in skill.rglob("*")
            if f.is_file() and f.suffix in (".py", ".sh", ".md")
            and "tests" not in f.relative_to(skill).parts
        ]
    return out


class TestTheSharedLayerIsThePackage(unittest.TestCase):
    """What several skills share lives in the webcompanion package (visuals, shared page files, the canvas engine,
    the spotlight spec), never in a skill's folder and never reached across skills."""

    def test_there_is_no_shared_folder(self):
        self.assertFalse((SKILLS / "_shared").exists())

    def test_no_production_file_names_the_old_shared_folder(self):
        old = []
        for skill, files in _production_files().items():
            for f in files:
                if re.search(r"skills[./]_shared|\"_shared\"|'_shared'", f.read_text(encoding="utf-8", errors="replace")):
                    old.append(f.relative_to(REPO).as_posix())
        self.assertEqual(old, [])

    def test_tests_do_not_count_as_production_files(self):
        for skill, files in _production_files().items():
            self.assertFalse(any("tests" in f.relative_to(SKILLS / skill).parts for f in files), skill)
        self.assertNotIn("tests", _production_files())

    def test_nothing_starts_a_server_of_its_own(self):
        launchers = []
        for files in _production_files().values():
            for f in files:
                src = f.read_text(encoding="utf-8", errors="replace")
                if re.search(r"web_companion[./]server|ensure_server\.sh|"
                             r"\bserver\.run\(|watcher\.sh", src):
                    launchers.append(f.relative_to(REPO).as_posix())
        self.assertEqual(launchers, [],
                         "every skill pushes to the webcompanion daemon")


# The one skill that runs a server of its own: talk's call page is a long-lived speech server that
# launchd keeps up, one per machine, so it cannot be a push to the daemon. side (a trial, 7 December 2026) is one
# standard-library file with its own small server, so the window works without the daemon. Every other skill pushes.
SERVER_SKILLS = {"talk", "side"}

# Every way production code binds a port or serves HTTP: aiohttp, the standard library's servers,
# a raw socket, asyncio's and the usual third-party runners.
_SERVER_BIND = re.compile(
    r"\bweb\.(?:run_app|AppRunner|TCPSite|UnixSite|SockSite)\b|\b(?:TCPSite|UnixSite|SockSite)\(|"
    r"\bhttp\.server\b|\bsocketserver\b|\b\w*HTTPServer\b|\bserve_forever\b|"
    r"\basyncio\.(?:start_server|start_unix_server)\b|\.create_server\(|"
    r"\.bind\(\s*[(\"']|\.listen\(|\buvicorn\b|\bhypercorn\b|\bwaitress\b|\bgunicorn\b")


def _servers_found(skills_dir: Path) -> list:
    """Production .py and .sh files under `skills_dir` that bind a port, outside SERVER_SKILLS."""
    found = []
    for f in sorted(skills_dir.rglob("*")):
        rel = f.relative_to(skills_dir).parts
        if (not f.is_file() or f.suffix not in (".py", ".sh") or rel[0] in SERVER_SKILLS
                or "tests" in rel or "static" in rel or "vendor" in rel):
            continue
        if _SERVER_BIND.search(f.read_text(encoding="utf-8", errors="replace")):
            found.append("/".join(rel))
    return found


class TestOnlyTalkBindsAPort(unittest.TestCase):
    def test_no_skill_but_talk_binds_a_port_or_serves_http(self):
        self.assertEqual(_servers_found(SKILLS), [],
                         "every skill but talk pushes to the webcompanion daemon; none owns a port")

    def test_talk_is_still_the_one_that_does(self):
        # The allowlist must name a real server: were talk's gone, the exception would hide a new one.
        talk = (SKILLS / "talk" / "talk.py").read_text(encoding="utf-8")
        self.assertRegex(talk, r"web\.TCPSite\(")

    def test_the_check_sees_each_shape_of_bind_in_a_skill_that_is_not_talk(self):
        import tempfile
        shapes = {
            "aiohttp": "from aiohttp import web\nweb.run_app(app)\n",
            "tcpsite": "await web.TCPSite(runner, '127.0.0.1', 1).start()\n",
            "stdlib": "import http.server\nhttp.server.HTTPServer(('', 1), H).serve_forever()\n",
            "socketserver": "import socketserver\n",
            "socket": "s.bind(('127.0.0.1', 0))\n",
            "asyncio": "await asyncio.start_server(cb, '127.0.0.1', 1)\n",
        }
        for name, code in shapes.items():
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                (root / "other" / "tests").mkdir(parents=True)
                (root / "talk").mkdir()
                (root / "other" / "mod.py").write_text(code)
                (root / "talk" / "talk.py").write_text(code)
                (root / "other" / "tests" / "test_x.py").write_text(code)
                self.assertEqual(_servers_found(root), ["other/mod.py"], name)
