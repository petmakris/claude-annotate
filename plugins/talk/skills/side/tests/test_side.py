"""The side window: its channel (turns, answers, the file that keeps them), its doorbell over a real socket, and its
page's script run under node on the webcompanion package's small DOM. No browser, and a spare port every time."""
from __future__ import annotations

import http.client
import json
import shutil
import socket
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
from webcompanion.testing import DOM_SHIM

from skills.side import side

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@pytest.fixture(autouse=True)
def own_state(tmp_path, monkeypatch):
    monkeypatch.setattr(side, "STATE", tmp_path / "state")
    monkeypatch.setattr(side, "CHANNELS", {})


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), side.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def ask(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body if body is None or isinstance(body, str) else json.dumps(body), headers or {})
        r = conn.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        conn.close()


def press(port, text, n):
    return ask(port, "POST", "/c/x/answer", {"text": text, "n": n}, {"X-Side": "1"})


def turn():
    return {"line": "t", "blocks": [{"kind": "buttons", "items": ["Yes", "No"]}]}


def test_a_doorbell_that_was_killed_does_not_swallow_the_next_answer(server):
    ask(server, "POST", "/c/x/turn", turn())
    dead = socket.create_connection(("127.0.0.1", server))
    dead.sendall(b"GET /c/x/answer HTTP/1.1\r\nHost: x\r\n\r\n")
    time.sleep(0.3)  # it waits on the server now
    dead.close()
    time.sleep(0.1)
    assert press(server, "Yes", 1)[0] == 200
    time.sleep(0.3)
    assert ask(server, "GET", "/c/x/answer") == (200, {"text": "Yes"})


def test_an_answer_no_session_took_is_kept_when_the_server_restarts(server):
    ask(server, "POST", "/c/x/turn", turn())
    press(server, "Yes", 1)
    side.CHANNELS.clear()  # the server starts again
    assert ask(server, "GET", "/c/x/answer") == (200, {"text": "Yes"})
    time.sleep(0.2)
    assert [a for a, _ in side.Channel("x").answers] == []  # handed over once, never again


def test_a_second_press_on_a_turn_is_refused_so_the_session_gets_one_answer(server):
    ask(server, "POST", "/c/x/turn", turn())
    assert [press(server, "Yes", 1)[0], press(server, "No", 1)[0]] == [200, 409]
    assert [a for a, _ in side.CHANNELS["x"].answers] == ["Yes"]
    assert side.CHANNELS["x"].turns[0]["answered"] == "Yes"


@pytest.mark.parametrize("saved", ['[{"n": 1, "blo', "{}", "[1]", ""])
def test_a_half_written_file_is_put_aside_and_the_channel_works(saved):
    side.STATE.mkdir()
    (side.STATE / "x.json").write_text(saved)
    ch = side.Channel("x")
    ch.add(turn())
    assert [t["n"] for t in side.Channel("x").turns] == [1]
    assert (side.STATE / "x.bad").read_text() == saved


def test_the_file_is_replaced_whole_never_cut_short(monkeypatch):
    ch = side.Channel("x")
    ch.add(turn())
    monkeypatch.setattr(side.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        ch.add(turn())
    assert len(json.loads((side.STATE / "x.json").read_text())) == 1


@pytest.mark.parametrize("body", [[], 3, {"blocks": None}, {"blocks": [None]}, {"blocks": ["text"]}])
def test_a_turn_that_is_no_turn_is_refused_with_a_reason(server, body):
    status, got = ask(server, "POST", "/c/x/turn", body)
    assert status == 400 and got["error"]
    assert side.CHANNELS["x"].turns == []


# -- the page -----------------------------------------------------------------------------------------

PRELUDE = """
import { install, settle, advance, setBody, document, ShimEvent } from %(shim)s;
install({ url: "http://side.test/c/x" });
setBody(%(page)s);
let turns = %(turns)s, fail = false;
const sent = [], streams = [];
globalThis.fetch = async (url, opts) => {
  if (opts?.method === "POST") sent.push(JSON.parse(opts.body));
  if (fail) throw new TypeError("no connection");
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify({ turns, version: turns.length })) };
};
globalThis.EventSource = class { constructor() { streams.push(this); this.readyState = 1; } close() { this.readyState = 2; } };
const $ = (q) => document.querySelector(q);
const word = () => $("#state").textContent;
const fire = (el, type, more = {}) => el.dispatchEvent(new ShimEvent(type, { bubbles: true, ...more }));
const type = (q, text) => { $(q).value = text; $(q).focus(); fire($(q), "input"); };
const out = [];
(0, eval)(%(script)s);
await settle();
"""


def page(steps, turns):
    text = side.page("x")
    script = text[text.index("<script>") + 8:text.index("</script>")]
    code = PRELUDE % {"shim": json.dumps(DOM_SHIM.as_uri()), "page": json.dumps(text), "turns": json.dumps(turns),
                      "script": json.dumps(script)}
    done = subprocess.run(["node", "--input-type=module", "-e", code + steps + "\nprocess.stdout.write(JSON.stringify(out));process.exit(0);"],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout)


def numbered(n, **more):
    return {**turn(), "n": n, "at": "10:00", "line": f"turn {n}", **more}


@needs_node
def test_words_being_typed_survive_a_new_turn_and_a_redraw():
    got = page("""
      type('input[data-n="1"]', "half a thought");
      streams[0].onmessage({}); await settle();
      out.push($('input[data-n="1"]').value, document.activeElement === $('input[data-n="1"]'));
      turns = [...turns, %s];
      streams[0].onmessage({}); await settle();
      out.push($('input[data-n="1"]')?.value, document.activeElement === $('input[data-n="1"]'));
    """ % json.dumps(numbered(2)), [numbered(1)])
    assert got == ["half a thought", True, "half a thought", True]


@needs_node
def test_an_answer_that_does_not_reach_the_server_says_so_and_keeps_the_words():
    got = page("""
      type('input[data-n="1"]', "yes please"); fail = true;
      $('button[data-free="1"]').click(); await settle();
      out.push(word(), $('input[data-n="1"]').value);
      fail = false; $('button[data-free="1"]').click(); await settle();
      out.push(sent.length, $('input[data-n="1"]').value);
    """, [numbered(1)])
    assert got == ["not sent, try again", "yes please", 2, ""]


@needs_node
def test_a_double_press_sends_one_answer():
    assert page("""const b = $('button[data-n="1"]'); b.click(); b.click(); await settle(); out.push(sent);""",
                [numbered(1)]) == [[{"text": "Yes", "n": 1}]]


@needs_node
def test_a_stream_the_browser_gave_up_on_is_opened_again():
    got = page("""
      streams[0].onerror({}); await advance(5000); out.push(streams.length);
      streams[0].readyState = 2; streams[0].onerror({}); out.push(word()); await advance(5000); out.push(streams.length);
    """, [numbered(1)])
    assert got == [1, "reconnecting", 2]


@needs_node
def test_a_block_the_page_cannot_draw_never_blanks_the_turn():
    bad = [{"kind": "table", "rows": [3]}, {"kind": "list", "items": {}}, None, {"kind": "text", "text": "still here"}]
    got = page("out.push($('#root').textContent);", [numbered(1, blocks=bad)])
    assert "still here" in got[0] and got[0].count("This block could not be shown") == 3


@needs_node
def test_an_older_turn_opens_from_the_keyboard():
    got = page("""
      const row = $('[data-old="1"]'); out.push(row.getAttribute("role"), row.getAttribute("tabindex"), row.getAttribute("aria-expanded"));
      row.focus(); fire(row, "keydown", { key: "Enter" }); await settle();
      out.push($('[data-old="1"]').getAttribute("aria-expanded"), document.activeElement === $('[data-old="1"]'));
    """, [numbered(1), numbered(2)])
    assert got == ["button", "0", "false", "true", True]
