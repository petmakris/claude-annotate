# The server, its service and the activity hook

## A call stays open while this session listens

- A call has no time limit while its doorbell is armed.
- The user can stay silent for hours, or close the page, and open the same link later to carry on.
- Closing the page never ends the call. Only End call, `--end`, or an hour with no turn and no doorbell does.
- So always re-arm the doorbell after an answer.

## Notes: a call leaves a folder

- Every call keeps `notes/<call id>/` under the talk data folder (`TALK_DATA_DIR`, else `$XDG_DATA_HOME/talk`, else `~/.local/share/talk`): `note.json` (kind, title, first words, times, state, the Claude session and folder that answer it), `state.json` (the call's record, with no token), `transcript.md`, `prompt.txt` once there is a prompt, and `audio/`.
- Closing or ending a call never removes the folder. `GET /api/notes` lists the notes by scanning the `note.json` files; `GET /api/notes/<id>` reads one; `/notes` is the page, `/n/<id>` a past note read-only.
- A page opened at `/` has no call: the first microphone press, typed Send or Hands-free switch makes one (`POST /api/start`, with the page's id and whether a stage fits on it: `page`, `stage`) with no Claude session behind it and no stage. The new note takes the floor (the answer carries `floor_n`), so another call's hold never stops the recording the press begins. The words in its message field are saved with the note (`POST /api/field`), so words never sent are not lost.
- `TALK_ATTACH_COMMAND` is the line a note's menu and the page's attach line give to continue its Claude session in a terminal, with `{id}` and `{folder}` filled in (default `cd {folder} && claude --resume {id}`). `TALK_OTHER_NOTES_URL` is the link to the other computer's Notes.

## Whether a stage is in front of the user

- Each page of a call says whether a stage fits on it: `?stage=1|0` on its `/api/state?page=<id>` poll, and `page` and `stage` in `POST /api/start`. `Call.page_stage` keeps the last report of each page; `Call.stage_now()` is `available` while any page that polled in the last `STAGE_REPORT_TTL_S` can show one, `none` when every such page cannot, and the last answer when none reports. `POST /api/player {page, release: true}` ends a page's report at once.
- `view.stage` carries it; `GET /api/stage` (the call's token) answers `{stage}` for `stage.py`. A turn handed to a doorbell carries `stage`, `stage_note` and `stage_changed` (`stage_fields` in `build_app`); the Claude run for a note gets `voice_only` and `stage_back` in `talk_answerer.plan`. `Call.answer` takes the boards and their tags out of a reply while it is `none` (`without_boards`) and adds one `board:` line (`BOARD_DROPPED_TEXT`), `put_on_stage` and `answer_prompt` do nothing for a board then, and `answer_boards` says it and shows none. The page's half is in `call-page.md`, "No stage on a phone".

## Claude answers a note no session owns

- `talk_answerer.py` builds the command and reads the run; `Server.wake`, `answer_turns` and `run_turn` in `talk.py` run it. A call made by `POST /api/start` (or by Start work) is `self_answered`: each turn offered on it is collected by the server itself, not a doorbell, and Claude is run for it with `$TALK_CLAUDE_COMMAND` (default `claude`; a machine's setup may point it at its own launcher) as `-p --output-format stream-json --verbose`, `--session-id <uuid> --name talk-<call8>-<slug>` the first time and `--resume <id>` after, with the prompt after `--`. One run at a time for a call; a turn sent meanwhile is the next run. Nothing runs between turns.
- A run that gives no answer (no result, an error result, or success with no words or no turns) leaves the turn waiting and stalled at once, with `not_picked` in the state; no session id is kept from a failed first run. A cancelled turn stops its run (the run and everything it started).
- A run outlives the server that started it, so a restart in the middle of a turn runs nothing twice. Claude is started in a session of its own through `sh -c`, with its output in files in the note's `run/` folder (`out.jsonl`, `err.txt`, and `exit` once it ended) and a record of it in `run/run.json` (the turn, the words, the session, the process). A server that stops (`hand_over`) leaves the run going; the next server finds the open turn (`Call.reoffer_open`) and the record, and follows the same run to its result (`talk_answerer.follow`). The files are removed once the answer is in the call. A record that belongs to another turn is dropped. Words said while the run was going and not yet sent when the server stopped are a turn of their own, run next.
- Only a run that really died (no `exit` file and no process: the server's unit killed the whole group, or the machine went down) is run once more: `--resume <its session>` with a message that says it was cut off and to do only what is left, never `--session-id`, and its answer begins with a line that says so. A second death is `not_picked` and is not run again by itself. The unit must leave the run alone for the first case to hold: the launchd plist says `AbandonProcessGroup`, a systemd unit needs `KillMode=process`.
- Claude's auto-memory is off for every run (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in the run's environment, first turn and `--resume` alike), and Talk's own home folder holds `.claude/settings.local.json` with `autoMemoryEnabled: false` (a value already there stays) so a terminal that continues a note there keeps it off. A project folder is the person's own and gets no file.
- `TALK_FOLDER_COMMAND` is a command (split like a shell line) run with a note's folder as its last argument, before the first run in that folder, with the environment of the run (the account included). It runs only for Talk's home folder and the project folders Talk offers (`talk_answerer.folder_offered`), never for another path, and a failure is only said in the log. A machine's setup points it at what marks the folder trusted, so the first terminal that continues the note does not ask whether to trust it.
- `TALK_PROJECT_ROOTS` (separated like PATH, default `~/projects`) are the folders whose subfolders are the projects a refine may read and Start work may open; `TALK_HOME_DIR` moves the folder a note works in when it names none. The refine recipe is `references/refine.md`, read by the server, not by a session.

## A persona answers a note

- A persona is a named answerer that lives in another service. `TALK_PERSONAS` lists them as `id=address` pairs separated by spaces (the plugin setting `talk_personas`); `talk_personas.py` reads it, and `Server.run_persona_turn` in `talk.py` asks.
- The service offers two routes. `GET <address>/persona` answers its card: `{"id", "name", "about", "holds", "placeholder", "voice"?}`. `POST <address>/ask` takes `{"text", "thread", "turn", "asker", "door": "talk"}` and answers `application/x-ndjson`, one JSON object a line: `{"type": "status", "words"}`, `{"type": "alive"}` at least every 15 seconds, and last, once, `{"type": "answer", "ok", "text", "sources": [{"title", "kind", "url", "detail"?}], "stored": [{"id", "kind", "title"}]}`. `ok: false` carries the reason in `text`; any other status than 200 answers `{"error"}`.
- `thread` is the note's id, so a note is one conversation for the persona. `turn` is `<call id>:<turn id>`, so a turn asked again after a restart can be answered once. Closing the connection stops the run; no line for 60 seconds is a failure.
- An address that is not on this machine is asked only with a token: `TALK_PERSONA_<ID>_TOKEN_COMMAND` is the command that prints it, sent as `Authorization: Bearer`. The service keeps the setting and each token command (`talk_service.py`).
- The page with no call shows a row of toggle buttons when a persona is set up: Claude, then each persona with its card as fetched when the page was built. The choice goes with `POST /api/start` as `persona` (an id from the setting, never an address) and is never stored; `/p/<id>` opens the page on that persona. A persona whose service does not answer its card is listed with its button off and the reason.
- An address whose host's first label is a persona's id opens the page on that persona, as `/p/<id>` does (`mandy.mac.okimotus.com` for `mandy`, a devdomains route to Talk's port). The page is then that persona's app: its title is the persona's name, and its manifest (`/app/<id>.webmanifest`) and touch icon are the persona's (`static/persona-*.png`), so a home screen link to the address is the persona's own app.
- Every page shows the machine it runs on in a quiet chip beside the title, and the tab names the app: `TALK_MACHINE_NAME` (the service keeps it), else the host's short name. So the Mac's Talk and main's are told apart at a glance.
- A persona's note keeps its persona for life (`note.json` holds its id and name). Its answer is shown and read as plain words: no board, scene or prompt tag of it is acted on, one `[[ask: question | choice | choice]]` at the very end is a question card, sources are links only when http or https (at most 8, never read aloud), and what it kept is one quiet line each. It has no Refine, no Start work, no Claude session and no attach line.
- A persona that gives no answer leaves the turn waiting and stalled at once with the reason in `not_picked`, as a Claude run does; Send again asks again.

## Hands-free in a meeting, and the front desk of "Only me"

- `POST /api/handsfree {"on": bool, "mode": "only_me" | "meeting", "name"?: str}` sets the call's `handsfree` (`{on, mode, since}`). `name` is who is called (default: the persona's name, else "Claude"). `meeting` starts the Mac's ears (`talk_ears.Ears`, imported only here: a server without it runs, and the route answers 503 "not installed"). One call at a time holds the ears: a second gets 409 with the reason; no grant or no helper binary is 503 with the reason, which the page shows. Off, `only_me`, End call and a closed call stop the ears.
- Each utterance the ears cut is transcribed by the same engine as `/api/listen`, then sorted by `talk_meeting.classify` (pure), in this order: (1) her own voice (the words repeat her last answer, `Call.echo_of`, or a fragment of two words or less while the voice plays or less than 1 s after): dropped, except a command by name; a longer line said while she speaks is the room talking over her and is kept; (2) paused (`<name>, stop listening`): dropped until `<name>, listen again`; (3) a command: `<name>, stop` cuts the voice (`meeting.stop` counts them, and `yield` is set), `<name>, stop listening` pauses, `<name>, listen again` resumes, `<name>, go on` clears `yield`; (4) a call: the first words are the name, alone or after hey, ok or okay, fuzzy on how a recogniser spells it (Mandy, Mandi, Mindy, Mandie; a card's `spellings` too; "Claude" only as written, never Clod or Cloud); the rest is the question; the name alone opens a 6 s window for the next line; (5) an addition: while a question waits, a line within 8 s that starts with and, also or and also joins it; (6) a follow-up: within 20 s after her last answer finished playing, a line that is a question or an instruction and does not start with another person's name (a capitalised word and a comma); (7) otherwise a heard line (`{id, at, text}`, the last 400 kept; every line, question, answer and note goes to `meeting.jsonl` in the note's folder). A question is a normal turn (`you` entry with `meeting: true` and `asked_at`); two open questions share one turn when it is not collected yet, else the second is answered after the first (an addition).
- An answer to a meeting turn is shown at once and its voice held: the state's `release` is `{<answer id>: bool}`, false until the ears report a gap of 1.5 s of quiet after the answer is ready (the voice is then released at once when the room is already quiet). The page plays an answer only when its `release` is not false. The answer's text may end with `[[quiet]]` (the room settled it and the answerer agrees); when lines were heard after the question, a lean Claude also checks once whether the room settled it. Such an answer is shown with `superseded: true`, `superseded_kind: "settled by the room"` and never played. A line of three words or more heard while the voice plays sets `yield: true` (judged on words, never on the sound level, since the ears hear her own voice too): the page stops at the end of the current sentence until `<name>, go on`.
- The ears never keep listening on their own: they stop when no page of the note has polled for two minutes (`MEETING_PAGE_GONE_S`) or nothing was said for fifteen (`MEETING_QUIET_S`), and `meeting.ears.why` says which.
- The notes keeper (`talk_meeting.Keeper`) runs when a gap comes and at least 4 new heard lines (or a question and its answer) arrived since the last keep, one call at a time, as a lean `claude -p` with no tools (`TALK_KEEPER_MODEL`, default `claude-haiku-5-5`). It writes a sentence only for a decision, a task someone took, an open question, a contradiction or a correction (at most 15 words), or replaces the note a correction names. Notes are `{at, text}` in `meeting.notes`.
- A meeting turn is told the meeting: the notes and the heard lines of the last 15 minutes, with one rule block (a hook, not a lecture: the verdict and the one fact that matters, the detail left for the room to ask, one short sentence at best and two at most; start with the subject, never name who asked, "I don't know" when neither the meeting nor its own knowledge holds it, end with `[[quiet]]` when the room settled it and it agrees). Claude run by Talk gets them in its message and system prompt; a session gets `meeting: {name, notes, lines, rules}` in its `TALK_TURN`; a persona gets the same object as the optional `meeting` field of `POST /ask` (`notes` and `lines` are `[{at, text}]`, `at` epoch seconds). A persona that ignores the field still answers. The answer's sources may carry `{"title": "From this meeting · 09:08", "kind": "meeting"}` with no url.
- `GET /api/state` carries `handsfree`, `meeting` (`{on, paused, name, since, notes, heard (the last 30), open (a question waits), ears: {ok, why, level}, stop}`), `release`, `yield` and `held`. A meeting that stopped keeps its notes and heard lines with `on: false`.
- Front desk (`talk_frontdesk.py`): for a live utterance with `hf=only_me` on `/api/listen` (only while no thought hangs, and when `TALK_FRONTDESK` is not 0), `decide` returns `skip` (at most 3 words, no question, no command; counting, "ok"), `send` (the name starts it, or within 20 s of an answer) or asks a lean Claude (`TALK_FRONTDESK_MODEL`, default `claude-haiku-5-5`, `TALK_FRONTDESK_TIMEOUT` seconds, default 1.5) with the last turns: `send` or `hold`; any failure or timeout is `send`. A short reply to an answer that ended in a question is sent, not skipped. `/api/listen` answers `{"text": "", "frontdesk": "skip"}`, or `{"text": "", "frontdesk": "hold", "held": {id, at, text}}`; the call keeps the last 5 held in `held`. `POST /api/held/send {"id"}` offers one after all (404 when it is gone).

## Restarting the server

- A call outlives the server process that holds it.
- When the server stops (a crash, a `kill`, a restart to load new code), its open calls are not ended.
- The next server on the port carries each one on with the same link, call id, conversation and stage.
- The page shows "Reconnecting to the call..." and then "Reconnected."
- `talk_client.py` waits up to 90 seconds for that server, starting one itself after a few seconds if nobody else has.
- So a doorbell or reply keeps its `--call` id through a restart, and you do not open a new call.

## The service (launchd on a Mac, systemd on Linux)

- On a Mac the server can run as a launchd agent, `dev.talk`: `uv run --script "$SKILL_DIR/talk.py" --install-service`, run from a shell that has the speech settings.
- The plist keeps `TALK_AZURE_KEY_COMMAND`, the region and the addresses.
- It refuses to install without a key command unless `TALK_SPEECH=local`.
- From then on no launch or doorbell starts a server itself: each asks launchd.
- So a session opened before the speech settings changed cannot start a server without them.
- Install it again after those settings change. A reinstall keeps every setting the installed plist carries that the shell does not set (the owner gate, a persona), takes the shell's value where it sets one, and drops one the shell sets to nothing. `--uninstall-service` goes back to servers started by launches.

On Linux the server runs as a systemd user unit, `talk.service`, made by the machine's own installer (this repository ships none: it is written by the setup that owns the machine, which puts every setting into the unit, since a unit gets nothing from a login shell). `talk_service.installed()` is true while `~/.config/systemd/user/talk.service` is there, and a launch asks systemd (`systemctl --user start|restart talk.service`) as it asks launchd on a Mac. `--install-service` is launchd only.

A page that can start Claude behind a proxy other people's logins reach admits only the logins `TALK_OWNER_LOGINS` lists (spaces or commas), proven by the proxy's signed identity (`X-Tailnet-Identity`, `-Login`, `-Device`, `-Address` and `X-Tailnet-Proof`, an HMAC-SHA256 keyed with the file `TALK_IDENTITY_KEY_FILE` names; `talk_gate.py`). Every request that comes through a proxy (a forwarded-for header, or a peer that is not this machine) is asked, whatever its cookie; a missing key, a missing proof or a login not listed is a 403. A request straight from this machine is not asked. With no login listed there is no gate.

## Loading new code

- `uv run --script "$SKILL_DIR/talk.py" --restart` loads new code into a server that holds calls.
- With the service installed, `--restart` and a launch that finds older code restart it through launchd and hand the calls over.
- On Linux the unit restarts the same way (`systemctl --user restart talk.service`); the server hands its open calls over when systemd stops it (SIGTERM). A machine's installer may also restart the unit when its checkout changes.
- A server on code from before the hand-over cannot hand its calls over, so `--restart` leaves it running while it holds an open call and says so.

## The activity hook

- `hooks/talk-activity.sh` lists this session's tool calls on the call page while it works.
- The plugin registers it through its `hooks/hooks.json`, so nothing needs installing.
- Remove any older copy registered in `~/.claude/settings.json`, or every event shows twice.
- It exits at once when no call is running and never fails a tool call.
- Each session shows only on the call its doorbell names, so other sessions on the machine never appear.

## The fast layer

- The talker (`talker.py`) answers each turn first, only with `TALK_TALKER=1` (off by default since 6 December 2026: its quick answers often had nothing real to say). It runs `claude -p` with no tools, no MCP servers and no settings (`TALK_TALKER_MODEL`, the plugin's `talk_talker_model` setting, default Sonnet), reads the last 40 entries of the call, and ends its answer with `[[worker]]` when the turn needs this session. `Call.talk_first` says its words as an answer with `talker: true`, then offers the turn to this session with a `talker` line (`handed_on`), or keeps it in `talker_backlog` to send with the next turn it hands on. When the talker fails, the turn goes to this session as without a talker.
- A line the talker answered alone, or has not answered yet, is in `talker_held` (and its entry carries `talker_held: true`): `added_to_since` skips it, so it never makes the reply to an earlier turn `superseded`, and the page still plays an answer that came before it (`userMovedOn` in `call-player.js`).
- Azure speech tries again after a 429 when no audio was sent yet.
- Apart from the talker, only this session says facts. The server only fills the silence: the session's own status line made into audio, and the session's first sentence (`reply --first`, kept per turn in `leads`, so a hand-over keeps it).
- An answer made by Azure is `streaming` from its first piece of audio: its `audio` ends `?live=1`, and the audio route serves the file as it grows (`GrowingAudio`), with no length and no ranges. When it is whole the entry is `ready` and its `audio` is the plain file.
- `/api/listen/piece?rid=<id>&seq=<n>` takes a recording in pieces while the user speaks (`speech.listener`, Azure's push stream); `/api/listen?draft=1&rid=<id>&pieces=<n>` returns what it heard, else hears the whole recording. A recording whose pieces stop for a minute is closed.

## Finding why a voice stopped early

Three records explain an answer whose voice stopped before its end. All three live in `~/.local/share/talk/run/`:

- `server.log`, `listen:` lines: every utterance the microphone sent during a call, with the answer playing (`interrupted`), how far in (`at`), and the words recognised.
- `server.log`, `trace:` lines: one for each answer that stopped more than 0.15 s before its end. `by` names who called `pause()` (a short stack), or `browser` when no code did (the headset, the system, the media keys).
- `trace.jsonl`: the same stop with the page's flight recorder, the last 80 events of the voice and the microphone (`call-player.js`, `tl()`): sources set, play, waiting, stalled, volume, seeks, each `pause()` with its caller, speech starting and ending, the server's reply to each utterance, commands, mute and settle.

Read the last one with `tail -1 ~/.local/share/talk/run/trace.jsonl | python3 -m json.tool`.
