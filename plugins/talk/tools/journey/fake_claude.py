#!/usr/bin/env python3
"""A stand-in for `claude -p --output-format stream-json` for the screen journey: it answers at once, by a word in the prompt.

    slow    works for a few seconds first, saying what it does (the page shows "Claude, working")
    long    a long answer with a list and a code block
    ask     an answer that ends with a question card
    refine  a refined prompt card
    else    a short answer

It prints the same lines Claude does (system init, an assistant tool use, the result), the shape tests/test_answerer.py fakes.
"""
import json
import sys
import time

args = sys.argv[1:]
sid = args[args.index("--session-id") + 1] if "--session-id" in args else (args[args.index("--resume") + 1] if "--resume" in args else "journey")
prompt = args[args.index("--") + 1] if "--" in args else ""
low = prompt.lower()


def out(o):
    print(json.dumps(o), flush=True)


out({"type": "system", "subtype": "init", "session_id": sid})
if "slow" in low:
    for tool in ("Read", "Grep", "Bash", "Read"):
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": tool, "input": {}}]}})
        time.sleep(2.5)
else:
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]}})

if "refine" in low:
    reply = ("Here is the prompt, ready to start.\n[[prompt]]\nIn the glasshouse checkout, make Talk's player one round button "
             "the height of the pills beside it, with no bar and no time. Keep word taps and the arrow keys as the way to move "
             "through an answer. Run the talk suite once at the end.\n[[/prompt]]\nPress Start work when it reads right.")
elif "ask" in low:
    reply = ("There are two ways to do this, and they differ in how much changes at once.\n"
             "[[ask: Which one should I take? | The small change first | Everything in one go | Neither, explain more]]")
elif "long" in low:
    reply = ("The turn goes through four steps.\n\n"
             "1. The page records what you say and sends it in pieces while you speak.\n"
             "2. The server turns the pieces into words and waits for the pause that ends your turn.\n"
             "3. Talk starts Claude for the turn and shows what it does while it works.\n"
             "4. The answer comes back, its voice is made, and the page plays it.\n\n"
             "The part that decides when the voice stops is short:\n\n"
             "```js\n} else if (body && body.entry) {   // the one moment the voice stops\n"
             "  if (held) { audio.pause(); held = null; }\n  chime(520);\n}\n```\n\n"
             "Everything else lets the voice play on, whatever the microphone hears.")
else:
    reply = "Yes, I hear you well. Your words are coming through clearly, so we can go ahead. What do you want to do?"
out({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "result": reply, "session_id": sid})
