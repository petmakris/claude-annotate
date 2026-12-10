# The webcompanion package

Everything several skills share is in the `webcompanion` package (PyPI, repository petmakris/webcompanion), never in a
skill's folder and never reached across skills:

| In the package | What it is |
|---|---|
| `webcompanion.api`, `webcompanion.devdomains` | the daemon's client and its public address |
| `webcompanion.atomic` | `write_text_atomic`: a file written whole under a unique temp name, then `os.replace` (with a `mode` for owner-only files) |
| `webcompanion.visuals` | the drawing code: maps, lane sequences, flowcharts, bars and graphs, their layout (ELK through node, with a Python fallback) and font metrics. `docs/vz.md` is the guide to maps and sequences |
| `webcompanion.canvas` | the canvas engine (`canvas.py`, the depth documents, the scene layout) and the canvas page's files |
| `webcompanion.spotlight` | a spotlight spec's checks and normal form, shared by the spotlight skill and the stage's screen board |
| `webcompanion.shared` | the page files: `vz.css`, `visuals.css`, `vz-reveal.js`, `spotlight.js`, `drawpad.js`, `wc-boot.js`, `wc-open.js`, `wc-threads.js`, `markdown-it`, the backdrop looks, the fonts, the speech SDK |
| `webcompanion.testing` | `DOM_SHIM`, the node DOM stand-in the skills' page tests share |

A skill's page keeps its relative links (`vz.css`, `fonts/Inter-Variable.woff2`): the daemon serves any file of
`webcompanion.shared` under a session's `assets/` when the session's own static folder has none, so a skill carries no
copy. A skill that builds a page in Python reads a file with `webcompanion.shared.read_static(name)`. talk's own server
serves the one file its call page needs (the backdrop looks) the same way. A missing function or file is added to the
package and released, then the floor in every skill moves up (one number, `webcompanion>=1.2` at the time of writing,
in the wrapper, the PEP 723 headers and `requirements-test.txt`).

## The daemon rule

A skill reaches the daemon only through the `webcompanion` package, run under
uv. It imports `from webcompanion import api as wc` (the client: `request`,
`create_or_attach`, `put_items`, `wake_to`, `run_cli`, and the `DaemonError`
hierarchy) and `from webcompanion import devdomains` (the daemon's public
address). There is no copy of the client in this repository and none may be
added: a missing function is added to the package and released, then the
floor below moves up.

The package is not importable by a plain `python3`, so nothing that imports it
starts with one. The three kinds of entry point:

| Entry point | Starts as |
|---|---|
| `bin/claude-annotate` and everything run through it (annotate, ask_diff, dataflow, walkthrough, specimen, `glasshouse python -c`) | `uv run -q --no-project --with 'webcompanion>=1.2' python -m <module>`, set in the wrapper |
| A script run by path (`stage.py`, `journey.py`, `draw.py`, `icons.py`, `slides/bin/deck-canvas`, talk's `talk.py`) | `uv run -q --script <file>`, with `dependencies = ["webcompanion>=1.2"]` in the file's PEP 723 `# /// script` header |
| The canvas engine's command line | `webcompanion-canvas` (a console script of the package; `uv run --with webcompanion webcompanion-canvas ...`) |
| A tool that is itself run with extra packages (`plugins/talk/tools/talk_render`) | `uv run --with playwright --with 'webcompanion>=1.2' python ...` |

The floor is `>=1.2` in all of them and in `requirements-test.txt`, which is
how the suite imports the package too. Raise it everywhere at once.
`/annotate-doctor` checks that `uv` is on the machine and that it can run the
package.

