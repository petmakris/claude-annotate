"""Who may use Talk through a proxy: the logins a setting lists, proven by the proxy's signed identity header.

Talk on a shared machine sits behind a reverse proxy that other people's tailnet logins can reach, and a page that
can start Claude must not open for them. The proxy asks the tailnet who is calling, puts the answer on every request
(`X-Tailnet-Identity`, `-Login`, `-Device`, `-Address`) and signs it (`X-Tailnet-Proof`: `v1=` and the HMAC-SHA256 of
those four values, joined by newlines after `v1`, keyed with a file only the proxy's owner can read). A caller that
reaches Talk's own port around the proxy could send any login it likes, so a header counts only when its proof
matches, and a proxied request with no matching proof is refused (a proxy whose lookup is down sends none).

Two settings, both read from the environment (a service's installer writes them into its unit):

- `TALK_OWNER_LOGINS`: the logins that may use Talk, separated by spaces or commas. Empty or unset: no gate, as on a
  machine nobody else reaches.
- `TALK_IDENTITY_KEY_FILE`: the proxy's signing key file. Unreadable or empty: every proxied request is refused.

- `TALK_ADMIT_LOCAL`: set to 1 on a machine where only its own user can reach the proxy from the machine itself.
  The proxy signs such a caller as `local`, with no login (a browser on the machine that opens Talk's own address),
  and with this setting it passes. Leave it unset where a tunnel or a userspace tailnet hands other people's
  requests to the proxy from 127.0.0.1: there `local` does not mean the owner.

A request that comes straight to the port from this machine (`talk.py` `direct`) is not proxied and is not asked: the
people who can make one are the machine's own user and the owner's devices.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
from typing import Mapping

IDENTITY = "X-Tailnet-Identity"
LOGIN = "X-Tailnet-Login"
DEVICE = "X-Tailnet-Device"
ADDRESS = "X-Tailnet-Address"
PROOF = "X-Tailnet-Proof"


def owners(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """The logins the setting lists, lower case."""
    raw = (os.environ if env is None else env).get("TALK_OWNER_LOGINS", "")
    return frozenset(p.lower() for p in raw.replace(",", " ").split() if p)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    return bool(owners(env))


def read_key(env: Mapping[str, str] | None = None) -> bytes | None:
    path = (os.environ if env is None else env).get("TALK_IDENTITY_KEY_FILE", "").strip()
    if not path:
        return None
    try:
        key = Path(path).expanduser().read_bytes().strip()
    except OSError:
        return None
    return key or None


def sign(key: bytes, identity: str, login: str, device: str, address: str) -> str:
    msg = "\n".join(("v1", identity, login, device, address)).encode("utf-8", "surrogateescape")
    return "v1=" + hmac.new(key, msg, hashlib.sha256).hexdigest()


def proven_login(headers: Mapping[str, str], key: bytes | None) -> str:
    """The login the proxy vouches for, lower case, or "" when there is no key, no proof or the proof does not match.
    Only an identity the proxy found (`ok`) names a login."""
    if not key:
        return ""
    values = [str(headers.get(h, "")).strip() for h in (IDENTITY, LOGIN, DEVICE, ADDRESS, PROOF)]
    identity, login, device, address, proof = values
    if identity != "ok" or not login or not proof:
        return ""
    # As bytes, with what cannot be read kept: a spoofed header may hold any byte, and it must be refused, not raise.
    if not hmac.compare_digest(proof.encode("utf-8", "surrogateescape"),
                               sign(key, identity, login, device, address).encode()):
        return ""
    return login.lower()


def admits_local(env: Mapping[str, str] | None = None) -> bool:
    return (os.environ if env is None else env).get("TALK_ADMIT_LOCAL", "").strip().lower() in ("1", "true", "yes")


def proven_local(headers: Mapping[str, str], key: bytes | None) -> bool:
    """Whether the proxy vouches that the caller is on this machine itself: identity `local`, with a proof that matches."""
    if not key:
        return False
    identity, login, device, address, proof = [str(headers.get(h, "")).strip() for h in (IDENTITY, LOGIN, DEVICE, ADDRESS, PROOF)]
    if identity != "local" or not proof:
        return False
    return hmac.compare_digest(proof.encode("utf-8", "surrogateescape"), sign(key, identity, login, device, address).encode())


def admits(headers: Mapping[str, str], env: Mapping[str, str] | None = None) -> bool:
    """Whether a proxied request may pass: its proven login is one the setting lists, or, where the setting allows
    it, the proxy vouches that the caller is on this machine itself."""
    key = read_key(env)
    if proven_login(headers, key) in owners(env):
        return True
    return admits_local(env) and proven_local(headers, key)
