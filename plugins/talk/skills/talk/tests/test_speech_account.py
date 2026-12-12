"""Which speech key Talk uses, and who pays: the setting, the page's card in Settings, and the setup check's lines."""
import json

import pytest

import talk
import talk_account
import talk_service
from call_page import CallPage, needs_node, served

SECRET = "sk-the-azure-key-itself-0123456789"
OWN = {"provider": "Azure Speech", "resource": "talk-speech", "billed_to": 'Azure subscription "Talk"', "region": "Switzerland North",
       "tier": "Standard (paid)", "key": "azure-speech-talk", "shared_with": []}
SHARED = {**OWN, "resource": "lomem's resource", "billed_to": 'Azure subscription "lomem"', "region": "Germany West Central",
          "key": "azure-speech-lomem", "shared_with": ["tunatutor Production", "explain"]}


def test_the_service_is_handed_the_account_setting():
    assert "TALK_SPEECH_ACCOUNT" in talk_service.PASSED
    env = talk_service.service_env({"PATH": "/usr/bin", "TALK_SPEECH": "local", "TALK_SPEECH_ACCOUNT": json.dumps(OWN)})
    assert json.loads(env["TALK_SPEECH_ACCOUNT"])["key"] == "azure-speech-talk"


def test_view_reads_the_row_and_keeps_only_text():
    got = talk_account.view({"TALK_SPEECH_ACCOUNT": json.dumps({**OWN, "tier": {"x": 1}, "shared_with": ["a", 3, None, ["b"], ""]})})
    assert got["described"] is True and got["resource"] == "talk-speech" and got["key"] == "azure-speech-talk"
    assert got["tier"] == "" and got["shared_with"] == ["a", "3"]


@pytest.mark.parametrize("raw", [None, "", "  ", "{not json", "[1, 2]", '"text"', "7"])
def test_an_absent_or_bad_setting_gives_what_the_other_settings_know(raw):
    env = {"TALK_AZURE_REGION": "westeurope"}
    if raw is not None:
        env["TALK_SPEECH_ACCOUNT"] = raw
    got = talk_account.view(env)
    assert got == {"described": False, "provider": "Azure Speech", "resource": "", "billed_to": "", "tier": "", "key": "",
                   "region": "westeurope", "shared_with": []}


def test_the_azure_region_setting_wins_and_local_speech_has_no_region():
    assert talk_account.view({"AZURE_SPEECH_REGION": "a", "TALK_AZURE_REGION": "b"})["region"] == "a"
    local = talk_account.view({"TALK_SPEECH": "local", "TALK_AZURE_REGION": "b"})
    assert local["provider"] == "Local speech" and local["region"] == ""


def served_with(tmp_path, monkeypatch, account=None):
    monkeypatch.setenv("AZURE_SPEECH_KEY", SECRET)
    monkeypatch.setenv("TALK_AZURE_KEY_COMMAND", "echo " + SECRET)
    if account is not None:
        monkeypatch.setenv("TALK_SPEECH_ACCOUNT", account if isinstance(account, str) else json.dumps(account))
    return served(tmp_path, [])


def test_the_page_is_given_the_account_and_never_the_key(tmp_path, monkeypatch):
    html, states = served_with(tmp_path, monkeypatch, OWN)
    assert '"azure-speech-talk"' in html and "talk-speech" in html
    assert SECRET not in html and SECRET not in json.dumps(states)


def card(page):
    ids = ("acct", "acctai", "acctname", "acctwhere", "acctbill", "acctkey", "acctwarn")
    page.check("[%s]" % ", ".join(f"[$('{i}').hidden, $('{i}').textContent]" for i in ids))
    page.check("$('acct').classList.contains('warn')")
    return page


@needs_node
def test_the_card_of_a_key_that_is_talks_own(tmp_path, monkeypatch):
    html, states = served_with(tmp_path, monkeypatch, OWN)
    parts, amber = card(CallPage(html, states)).run()
    assert parts[0][0] is False and amber is False
    assert [p[1] for p in parts[1:]] == ["Az", "Azure Speech · talk-speech", "Switzerland North · Standard (paid)",
                                         'Billed to: Azure subscription "Talk"', "Key: vault azure-speech-talk · used only by Talk", ""]
    assert parts[6][0] is True   # no warning line


@needs_node
def test_the_card_of_a_key_shared_with_another_tool_is_amber_and_says_whose_bill(tmp_path, monkeypatch):
    html, states = served_with(tmp_path, monkeypatch, SHARED)
    parts, amber = card(CallPage(html, states)).run()
    assert amber is True
    assert parts[5][1] == "Key: vault azure-speech-lomem"   # not "used only by Talk"
    assert parts[6] == [False, "Shared with tunatutor Production, explain. Talk's use is on that bill."]


@needs_node
@pytest.mark.parametrize("raw", [None, "{not json"])
def test_the_card_without_an_account_says_what_it_knows_and_that_it_is_not_described(tmp_path, monkeypatch, raw):
    monkeypatch.setenv("TALK_AZURE_REGION", "westeurope")
    monkeypatch.setenv("TALK_SPEECH", "azure")
    html, states = served_with(tmp_path, monkeypatch, raw)
    parts, amber = card(CallPage(html, states)).run()
    assert amber is False
    assert parts[2][1] == "Azure Speech" and parts[3][1] == "westeurope"
    assert parts[4][0] is True and parts[5][0] is True   # no billing line, no key line: nothing is made up
    assert parts[6] == [False, "Not described: the service was started without TALK_SPEECH_ACCOUNT"]


@needs_node
def test_the_card_is_said_in_greek_too(tmp_path, monkeypatch):
    html, states = served_with(tmp_path, monkeypatch, SHARED)
    parts, _ = card(CallPage(html, states, stored={"language": "el"})).run()
    assert parts[4][1].startswith("Χρεώνεται σε:") and parts[6][1].startswith("Κοινό με ")


def test_the_card_is_read_only_and_holds_no_control():
    from pathlib import Path
    html = (Path(talk.__file__).parent / "static" / "call.html").read_text()
    block = html[html.index('id="acct"'):html.index('data-t="set.listen"')]
    assert "<button" not in block and "<select" not in block and "<input" not in block


# --- the setup check -----------------------------------------------------------------------------

def test_the_lines_of_an_own_key():
    assert talk_account.lines({"described": True, **OWN}) == [
        "[ok] Azure Speech: resource talk-speech, Switzerland North, Standard (paid)",
        '[ok] billed to Azure subscription "Talk"; key from vault azure-speech-talk',
        "[ok] the key is Talk's own: no other tool on the Keys list uses it"]


def test_the_lines_of_a_shared_key_warn_and_name_the_other_tools():
    out = talk_account.lines({"described": True, **SHARED})
    assert out[-1] == "[warn] the key azure-speech-lomem is also used by tunatutor Production, explain"
    assert not any("Talk's own" in line for line in out)


def test_the_lines_of_an_undescribed_account_warn():
    out = talk_account.lines(talk_account.view({"TALK_AZURE_REGION": "westeurope"}))
    assert len(out) == 1 and out[0].startswith("[warn] speech account not described") and "westeurope" in out[0]


class FakeEngine:
    """Stands in for speech.transcribe: refuses every call past `allowed` at once, as Azure does a free key (error 4429)."""
    def __init__(self, allowed):
        import threading
        self.allowed, self.running, self.lock, self.gate = allowed, 0, threading.Lock(), threading.Barrier(talk_account.CONCURRENT)

    def __call__(self, audio, language=None):
        self.gate.wait(timeout=5)   # all five are in flight together
        with self.lock:
            self.running += 1
            refused = self.running > self.allowed
        if refused:
            raise RuntimeError("Azure speech to text failed: Error code 4429: too many concurrent transcriptions")


def test_five_at_once_all_accepted():
    accepted, why = talk_account.probe(FakeEngine(5), b"wav")
    assert (accepted, why) == (5, "")
    assert talk_account.concurrency_line(accepted, 5, why) == "[ok] 5 transcriptions at once accepted (meeting and speaker labels need 2)"


def test_a_free_key_accepts_one_and_the_line_warns_naming_4429():
    accepted, why = talk_account.probe(FakeEngine(1), b"wav")
    assert accepted == 1 and "4429" in why
    line = talk_account.concurrency_line(accepted, 5, why)
    assert line.startswith("[warn] only 1 of 5") and "4429" in line and "need 2" in line


def test_a_refusal_with_no_message_still_gives_a_reason():
    def silent(audio, language):
        raise TimeoutError()

    accepted, why = talk_account.probe(silent, b"wav", 2)
    assert accepted == 0 and why == "TimeoutError"


def test_three_accepted_is_ok_and_says_how_many():
    accepted, why = talk_account.probe(FakeEngine(3), b"wav")
    assert talk_account.concurrency_line(accepted, 5, why).startswith("[ok] 3 of 5 transcriptions at once accepted")


def test_doctor_prints_the_account_and_the_concurrency_and_never_the_key(monkeypatch, capsys):
    monkeypatch.setenv("TALK_SPEECH_ACCOUNT", json.dumps(SHARED))
    monkeypatch.setenv("AZURE_SPEECH_KEY", SECRET)
    engine = FakeEngine(1)
    monkeypatch.setattr(talk.speech, "engine", lambda: type("E", (), {"NAME": "Azure"}))
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "describe", lambda info: "fake engine")
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda v: ("v", None))
    monkeypatch.setattr(talk.speech, "speak", lambda *a, **k: talk.speech.Spoken(audio=b"clip", ext="wav", duration=0))
    first = []   # the round trip's own speech to text comes first, alone; the five at once follow
    monkeypatch.setattr(talk.speech, "transcribe", lambda *a: engine(*a) if first else first.append(1) or "the doorbell is ready")
    monkeypatch.setattr(talk.stage_mod, "daemon_status", lambda: None)
    monkeypatch.setattr(talk, "running_server", lambda port: None)
    monkeypatch.setattr(talk, "port_held", lambda port: False)
    talk.doctor(talk.build_parser().parse_args(["--doctor", "--port", "8766"]))
    out = capsys.readouterr().out
    assert "[ok] Azure Speech: resource lomem's resource, Germany West Central, Standard (paid)" in out
    assert "[warn] the key azure-speech-lomem is also used by tunatutor Production, explain" in out
    assert "[warn] only" in out and "4429" in out
    assert SECRET not in out


def test_doctor_skips_the_concurrency_check_for_local_speech(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(talk.speech, "ensure_running", lambda **kw: {})
    monkeypatch.setattr(talk.speech, "describe", lambda info: "fake engine")
    monkeypatch.setattr(talk.speech, "resolve_voice", lambda v: ("v", None))
    monkeypatch.setattr(talk.speech, "speak", lambda *a, **k: talk.speech.Spoken(audio=b"", ext="wav", duration=0))
    monkeypatch.setattr(talk.speech, "transcribe", lambda *a: called.append(1) or "the doorbell is ready")
    monkeypatch.setattr(talk.stage_mod, "daemon_status", lambda: None)
    monkeypatch.setattr(talk, "running_server", lambda port: None)
    monkeypatch.setattr(talk, "port_held", lambda port: False)
    talk.doctor(talk.build_parser().parse_args(["--doctor", "--port", "8766"]))
    assert "transcriptions at once" not in capsys.readouterr().out and called == [1]
