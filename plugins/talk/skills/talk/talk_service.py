"""The talk server as a launchd agent (macOS) or a systemd user unit (Linux), so its settings come from one
place and not from whichever session happened to start it.

A server a session starts inherits that session's environment. A session opened before the launcher
learned TALK_AZURE_KEY_COMMAND starts a server without it, and that server refuses every call
until it exits. Installed as a service, the server's environment is written once into its plist, at
install time, and a launch never starts a server itself: it asks launchd to.

    uv run --script talk.py --install-service     # from a shell that has the speech settings
    uv run --script talk.py --uninstall-service

On Linux the unit is made by the machine's own installer, which writes every setting into the unit (a unit gets
nothing from the login shell). This module only finds it and asks systemd for the server: `installed()` is true while
`~/.config/systemd/user/talk.service` is there, and `kickstart` is `systemctl --user start|restart talk`. The unit says
`KillMode=process`: a run of Claude for a note outlives the server that started it, so stopping the unit stops the server
only (a unit that kills its whole group ends a run in the middle, and the next server runs it once more with `--resume`).
"""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

LABEL = "dev.talk"
# What the server reads from its environment. AZURE_SPEECH_KEY is left out on purpose: a plist is a
# plain file, so the key is reached through TALK_AZURE_KEY_COMMAND instead. CLAUDE_CONFIG_DIR is left out
# too: it names the account of whichever session ran the install (a bondi session left the Mac's Talk on a
# full bondi, 12 December 2026). Without it the launcher starts Claude on the machine's default account, and
# a note runs on the account picked on its Start page.
PASSED = ("HOME", "PATH", "XDG_DATA_HOME", "TALK_AZURE_KEY_COMMAND", "TALK_AZURE_REGION", "AZURE_SPEECH_REGION",
          "TALK_SPEECH", "TALK_SPEECH_ACCOUNT", "TALK_VOICE", "TALK_LANGUAGE", "TALK_URL_BASE", "TALK_STAGE_BASE",
          "TALK_TALKER", "TALK_OWNER_LOGINS", "TALK_ADMIT_LOCAL", "TALK_IDENTITY_KEY_FILE", "TALK_CLAUDE_COMMAND",
          "TALK_ATTACH_COMMAND", "TALK_FOLDER_COMMAND", "TALK_PERSONAS", "TALK_MACHINE_NAME", "TALK_PEER_URL", "TALK_PEER_NAME", "TALK_PROJECT_ROOTS", "TALK_HOME_DIR",
          "TALK_DATA_DIR", "TALK_RUN_DIR", "TALK_OTHER_NOTES_URL", "TALK_TALKER_MODEL", "TALK_LOCAL_CACHE",
          "TALK_LOCAL_PROMPT", "TALK_LOCAL_STT_MODEL", "TALK_LOCAL_THREADS",
          "TALK_FRONTDESK", "TALK_FRONTDESK_MODEL", "TALK_FRONTDESK_TIMEOUT", "TALK_KEEPER_MODEL", "TALK_DIARIZE", "TALK_EARS_BIN", "TALK_EARS_HOME")
# A persona's token command (talk_personas.py): one variable for each persona, so they are kept by their shape.
PASSED_SHAPE = re.compile(r"^TALK_PERSONA_[A-Z0-9_]+_TOKEN_COMMAND$")


class ServiceError(Exception):
    """The service cannot be installed as asked; the message says why and what to do."""


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def target() -> str:
    return f"gui/{os.getuid()}/{LABEL}"


def supported() -> bool:
    return sys.platform == "darwin" and shutil.which("launchctl") is not None


UNIT = "talk.service"


def unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT


def systemd_supported() -> bool:
    return sys.platform.startswith("linux") and shutil.which("systemctl") is not None


def name() -> str:
    """What the service is called where this runs: the unit on Linux, the launchd label on a Mac."""
    return UNIT if systemd_supported() else LABEL


def installed() -> bool:
    """A launch asks launchd (a Mac) or systemd (Linux) for the server only while the plist or the unit is there."""
    if systemd_supported():
        return unit_path().is_file()
    return supported() and plist_path().is_file()


def service_env(env: dict) -> dict:
    """The settings the plist carries. Refuses an environment that would leave the server with no
    Azure key, or that would put the Azure key itself into the file."""
    choice = env.get("TALK_SPEECH", "").strip().lower()
    if not env.get("TALK_AZURE_KEY_COMMAND", "").strip() and choice != "local":
        if env.get("AZURE_SPEECH_KEY", "").strip():
            raise ServiceError("AZURE_SPEECH_KEY is set, but the service would have to write the key into its plist; "
                               "set TALK_AZURE_KEY_COMMAND to a command that prints it instead")
        raise ServiceError("TALK_AZURE_KEY_COMMAND is not set in this shell, so the service would have no "
                           "Azure key and refuse every call; install it from a shell that has it")
    kept = {k: env[k] for k in PASSED if env.get(k)}
    kept.update({k: v for k, v in sorted(env.items()) if PASSED_SHAPE.match(k) and v})
    return kept


def build(script: Path, port: int, uv: str, env: dict, log: Path) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [uv, "run", "-q", "--script", str(script), "--serve", "--stay", "--port", str(port)],
        "WorkingDirectory": str(script.parent),
        "EnvironmentVariables": service_env(env),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        # A run of Claude for a note outlives the server that started it (talk_answerer.py): a restart stops the server only
        "AbandonProcessGroup": True,
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }


BOOTSTRAP_TRIES = 6
BOOTSTRAP_WAIT_S = 1.0


def installed_env() -> dict:
    """The settings the installed plist carries, of the kind a plist may carry; empty when there is none."""
    try:
        kept = plistlib.loads(plist_path().read_bytes()).get("EnvironmentVariables") or {}
    except Exception:  # noqa: BLE001 - a damaged plist raises whatever its parser raises; the install writes a good one
        return {}
    if not isinstance(kept, dict):
        return {}
    return {k: v for k, v in kept.items() if isinstance(v, str) and (k in PASSED or PASSED_SHAPE.match(k))
            and k not in ("HOME", "PATH")}


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)


def install(script: Path, port: int, log: Path, env: dict | None = None) -> dict:
    """Write the plist and load it, replacing one loaded before. Returns what it wrote."""
    if not supported():
        raise ServiceError("--install-service is for launchd, so it is macOS only; on Linux the machine's installer makes "
                           "the systemd unit, and without one a launch starts the server")
    uv = shutil.which("uv")
    if not uv:
        raise ServiceError("uv is not on PATH; the service runs talk.py with uv")
    # What the installed service already carries stays, unless this shell says otherwise: a reinstall from a shell
    # that lacks a setting (the owner gate, a persona) must not silently drop it. A variable this shell sets to a
    # value wins. One it sets to nothing does not remove it: the plugin hands every setting nobody saved to a
    # session as an empty variable, so an empty talk_personas once took Mandy off the Mac (12 December 2026).
    # To take a setting away, --uninstall-service, then install again from a shell without it.
    shell = {k: v for k, v in (dict(os.environ) if env is None else env).items() if v != ""}
    spec = build(script, port, uv, {**installed_env(), **shell}, log)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    launchctl("bootout", target())  # not loaded yet is fine
    path.write_bytes(plistlib.dumps(spec))
    done = launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    for _ in range(BOOTSTRAP_TRIES - 1):   # launchd refuses a bootstrap while the old one is still going away
        if not done.returncode:
            break
        time.sleep(BOOTSTRAP_WAIT_S)
        done = launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    if done.returncode:
        raise ServiceError(f"launchctl bootstrap failed: {(done.stderr or done.stdout).strip() or done.returncode}")
    return spec


def uninstall() -> bool:
    """Unload and remove the plist; False when there was none."""
    path = plist_path()
    if not path.is_file():
        return False
    launchctl("bootout", target())
    path.unlink()
    return True


def systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60)


def kickstart(restart: bool = False) -> None:
    """Start the server now; with restart, stop the running one first (it hands its calls over)."""
    if systemd_supported():
        done = systemctl("restart" if restart else "start", UNIT)
        if done.returncode:
            raise ServiceError(f"systemctl {'restart' if restart else 'start'} {UNIT} failed: "
                               f"{(done.stderr or done.stdout).strip() or done.returncode}")
        return
    done = launchctl("kickstart", *(["-k"] if restart else []), target())
    if done.returncode:
        raise ServiceError(f"launchctl kickstart failed: {(done.stderr or done.stdout).strip() or done.returncode}")
