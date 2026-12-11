# The call page: what the user sees and does

Read this to explain the page to the user or to debug it. Nothing here is needed to answer a turn.

## How a turn travels

- The page records the user while they hold the floor, one turn at a time.
- They press **Talk**, speak and press **Done**, or type instead.
- While they speak, the page sends the recording to `talk.py` in pieces every 0.3 s (`/api/listen/piece`), and Azure recognises it as it comes. When they press **Done** the words are nearly all heard already, so they land in the text field, added to anything already typed, in a fraction of a second. Without Azure, or when a piece is lost, the whole recording is heard after Done, as before.
- The user checks or changes the words and presses **Send**, which queues them as a turn. Nothing reaches this session before Send.
- The page says nothing when a turn is sent. Each message the user sent shows ticks under it, as messaging apps do: one grey tick once the server has it (`sent`), two ticks in the accent colour once Claude has read it (its session collected the turn, or answered it). The spoken acknowledgements ("Got it.") were removed on 6 December 2026: they claimed an understanding nobody had.
- With the talker on (off by default; `TALK_TALKER=1` turns it on), the turn goes first to the talker: a lean Claude with no tools that answers from the call's transcript in about 2 s. Its words are said at once. When the turn needs real work it hands the turn on to this session, with its words beside it; a turn it answered alone reaches this session with the next one it hands on.
- A background "doorbell" command in this session exits with the turn, which wakes this session.
- This session answers with `talk_client.py reply`.
- When the session sends its first sentence first (`reply --first`), the page says that sentence at once, and the rest plays after it when it comes.
- The page shows the answer at once in its side panel. With Azure it starts playing within about half a second: the whole answer is still one request, but its audio is served while Azure makes it (`streaming`), and the words light up as their timings arrive. Without Azure the play button turns while the whole reading is made, then it plays.
- It plays the answer without a pause between sentences, lighting each word as it is said. A seek, a jump or a tap on a later word waits until the audio is whole; then it goes to the finished file.
- A tap on a word plays from there, and the panel keeps that word in view until the user scrolls away.

### Claude thinking

- From Send until the answer lands, the end of the conversation shows three dots, the step in a few words and a clock: **Sent** (no doorbell has collected it), Claude's own status line (`reply --status`), else what Claude reports it is doing, else **Claude is working**, **Taking longer than usual** (90 seconds on), **Not picked up** and **Claude has gone quiet** (amber).
- The clock counts from the question's own time, so a reload keeps it.
- Claude's status line is also said aloud, once, in the call's voice, while its turn is in flight: never over an answer, while the user records or speaks, on a page that does not hold the voice, or when the page opened after it came. One that comes while the acknowledgement plays is said after it.
- While a question is in flight or an answer is being made, the page asks the server for news every 0.2 s instead of every 0.8 s.
- One way out sits on that line: **Cancel** puts the words back in the field; when nothing moves it is **Send again**, which sends the question once more and replaces the first.
- Words typed meanwhile and sent are added to the question in flight.
- An answer to a question the user has since replaced is kept in the conversation, dimmed, with "Replaced by your correction" and **Play**; it is never read aloud by itself.
- An answer that arrives while another plays starts when that one ends.

## The floor

- One talk server on the machine holds the calls of every session, each at its own link.
- Pressing Talk, sending text or playing an answer in a call gives it the floor: every other call's page pauses its voice at once.
- An answer that arrives in another call is shown but not played.
- When another call takes the voice, this call pauses and the line above the field says which call took it. Play takes it back.
- Nothing changes for this session: it answers its own call by its call id.

## Other calls

- Every call is said in one set of words, on the Calls popover and on the Notes page: **Stalled**, **New answer** (or "N new answers"), **Answering**, **Talking now**, **Waiting for you** (the Notes page says **Open** for a note with nothing to answer), **Ended** (the Notes page leaves it blank). A glyph and a colour go with each word, never the colour alone.
- The Calls button shows in the panel's title only while another call needs the user (a stalled one or one with answers not heard), with how many. The popover lists this call first, then the others by need; **Next waiting** opens the one that needs the user most, **All calls** opens the Notes page (`/notes`).
- The tab's title and icon say what the call is doing, state word first: `Playing · topic`, `Answering · topic`, `Stalled · topic`, `Ended · topic`, `(2) New · topic`, plain `Talk · topic` otherwise.
- One polite live region (`#announcer`) says what happens while nobody watches the panel: Claude starts working, a call stalls or ends, an answer arrives, a board changes while the voice is silent, another call has a new answer. Each sentence is said once, never while the user is typing.

## Notes and dictation

- Opening the talk address (`/`) shows the page with no call and starts nothing: no call, no poll, no microphone. The first press of the microphone, or a typed Send, makes the call (`POST /api/start`) with no Claude session behind it and no stage; the address becomes `/c/<call id>`, so a reload is that call's page. Every call keeps a note folder (`notes/<call id>` under the talk data folder) that closing the call never removes.
- On a note made this way the microphone is one recording ended by Done, whatever the Settings say (the rows that choose how a turn ends are not shown). The words heard so far appear in the message field as they are recognised, and what the recording heard replaces them when Done is pressed. The field is editable afterwards, and its words are kept with the note a moment after each change, so words never sent are not lost; a reload or a restart puts them back.
- While the field holds words, three buttons sit under it: **Copy** (the words to the clipboard, then "Copied."), **Refine** and **Send**. Refine raises a `talk:refine` event and Send a cancelable `talk:send` event on the document; Copy raises `talk:copy`. A listener that answers a Refine sets `event.detail.handled = true`; with none, Talk's own Claude run does (see "Claude answers a note" below), and the field is emptied once the turn went.
- Once a Claude session answers the note, an **attach line** sits above the buttons: the exact terminal command that resumes that session (`cd <folder> && claude --resume <id>`, or the machine's own `TALK_ATTACH_COMMAND`), with Copy. A folder under the home folder is written `~/...` (the `~/` outside the quotes, so the shell expands it where the line is pasted; a command that quotes `{folder}` itself gets the full path). A refined prompt is written the same way: the home folder in it is `~`.
- A turn Talk could not get an answer to shows "Not picked up: <why>" at once, with Send again; nothing retries by itself.

## Claude answers a note

- A note made from the page has no session. **Send** (and **Refine**, and a press on a question card) runs Claude for the turn, one run each (`TALK_CLAUDE_COMMAND`, default `claude`): `-p --session-id <new id> --name talk-<call8>-<slug>` for the first turn, `-p --resume <id>` for each later one, in the note's folder (Talk's own `home` folder unless the note names one). What Claude prints is the answer; its tool calls are shown as status lines while it works. The note keeps the session id, the folder and the account folder (`CLAUDE_CONFIG_DIR`), so the attach line and a terminal resume show every turn.
- **Refine** sends the words as a refine turn: Claude is given the recipe in `references/refine.md` (normalize, segment, probe, classify, compose) and the project folders it may read (`TALK_PROJECT_ROOTS`, else `~/projects`), with only the Read, Grep and Glob tools until the prompt is delivered. It works out what the note is about and asks to narrow down first.
- A question is `[[ask: question | choice | choice]]` (two to five choices), the end of an answer. It is a card of pill buttons under that answer for as long as it is the newest thing in the call; a press is the user's next turn, said in their own words. It is no pause in the voice, so it shows whether or not the answer is played.
- The finished prompt is `[[prompt]] ... [[/prompt]]`. It arrives as an answer that is not spoken (`speech: skipped`, `prompt: true`) with **Copy** and **Start work**, is kept as the note's `prompt.txt`, and goes on the stage as a text board (`format: text`, with its own Copy): the note has no stage until then, so the server makes one and the page puts it up when its state names it. On a phone there is no stage (see "No stage on a phone" below): the prompt stays in the conversation with Copy and Start work, and no text board is made. A past note's prompt has Copy only: it has no call to start work from. A note Talk answers with no stage yet says "Nothing on the stage yet" (`selfAnswered` in the page's settings), like a dictated one.
- **Start work** (`POST /api/start-work`) opens a new note in a project folder with the prompt as its first turn. A folder the prompt names whole is taken; otherwise a card asks which project, from the folders Talk offers, and a name outside that list is refused.
- The title row has a **Notes** button (a new tab): the list of every note on this computer, built by scanning the note folders. A row gives the kind (Dictated, Refined, Talked), the first words, the time and the state; its menu has Open, Copy text, Copy prompt and Copy attach command. Opening a past note (`/n/<id>`) shows its conversation read only, with the three copies where the field was; a note whose call is still open opens as that call.

## The panel

The panel holds four things and nothing else. Every part must earn its place; anything that is a setting lives in Settings.

- **The title**: the call's topic, the Calls button when another call needs the user, and the gear.
- **The conversation**: one list, oldest first, like a chat. Each question is a bubble on the right; each answer is plain text under it. The answer being said lights the word being said, the words before it in full ink. A tap on any word of any answer plays from there; selecting text does not. The list keeps the word being said in view until the user scrolls away; then a small round arrow brings it back. Long questions fold at six lines with Show all.
- **The player**: one round play button, the position and the time (the time left while playing, else the length). It acts on the answer that plays, else the newest. Space plays and pauses; the left and right arrows move a sentence.
- **The field**: "Message", with the mic inside it. Once words are typed, Send takes the mic's place. While recording, the field gives way to the level and the time, with Cancel and Done. One quiet line above it says the one thing worth saying now: what happened to a send, why a recording gave no words, why the voice or the open microphone is not on, that the call ended.

What is typed and not sent is kept per call in the tab's session storage (`talk.draft.<call>`). A typed command ("slower", "repeat that") is never sent to Claude. The field takes the focus on load on a screen wider than 700 px.

## On a phone

- The phone's Back closes what is open over the page, newest first: the settings, the Keys sheet, the Calls list, the camera window. On the hands-free cover it ends hands-free, as Escape does. With nothing open it leaves Talk. Opening one adds a step to the history (`backOpen` in call.js); closing it any other way takes its step back (`backShut`).
- Talk's plain address opens the note this browser left open while it is still open (`talk_last` cookie); New note is `/?new=1`. Notes opens in the same window, so Back returns to the note.
- The on-screen keyboard shrinks the page (`interactive-widget=resizes-content`), so the field sits on it. The status bar takes the page's ground in light and dark (`meta theme-color`).
- The mic takes no scroll gesture and no long-press menu (it is held and slid up to lock). A pull at the top of a list never reloads the page. Under 760 px the Panel side row is hidden; on a touch-only device Keyboard shortcuts is hidden.

## Settings

The gear opens one sheet over the panel, grouped like a phone's settings:

- **Voice**: the voice (with Azure, each with a sample), the speed, the language.
- **Listening**: play new answers by themselves, the stage follows the voice, **Dark cover while hands-free** (on by default, see "Hands-free"), **When I stop talking** (three toggle buttons: Send on pause, Stop on pause, Manual; see "How a turn ends" below), the delay (1 to 10 s, default 5) for the first two, **To talk** (Tap to start and stop, Hold Space, Hold the mic) for Manual, and in Send on pause how speech interrupts the voice.
- **Display**: Light, Dark or Auto; the **Background**, one of the backdrop library's ten presets (each a ground for the light theme and its partner for the dark, class `bd-preset-<id>`), listed with a half-light, half-dark swatch; Mist until changed. The library is Petros's, copied as `static/backdrop.min.css` because npm is not available; the panel on the left or the right; text size Desk or TV (`?screen=tv` in the address does the same).
- **Keyboard shortcuts** (also `?`) and **End call** at the bottom.

The panel is as wide as it is dragged. Keys: Space (play and pause; with Manual and Hold Space chosen it holds to talk instead), ← →, Alt+S next speed, Alt+M the field, Alt+P the player, Alt+V follow the voice again, Alt+T Talk or Done, ? the keys, Esc closes a sheet (else keeps a counting-down turn open, else discards a recording), Return sends what is waiting from anywhere on the page (see "Keys for every mode"). Two skip links, the first stops of the page, go to the field and the player; a third reads the board in front as text.

## How a turn ends

One Settings row, **When I stop talking**, with three toggle buttons (never a `<select>`); the choice is kept as `talk.endMode` (`send`, `stop`, `manual`) and the delay as `talk.endDelay` (seconds). Choosing a mode never opens the microphone.

- **Send on pause** (default). The microphone stays open (Live mode below). Once the quiet after speech has lasted a moment (0.6 s, a quarter of a very short delay) a **countdown ring** appears on the field beside Send, draining over the chosen delay with the seconds left in it; the line above the field says "Sending in N s · speak or tap the ring to keep going · Return sends now". Any speech, a tap on the ring or Esc cancels it and keeps listening: a kept turn is not sent by quiet any more, only by more speech and then a pause, Return, or the 7 minute cap. The whole wait is the delay: the page sends `settled=1` and the server then adds no hold of its own for a sentence ending on "and", "um", "the" (`DANGLING`, `LIVE_JOIN_S` in `talk.py`); a page that does not send it (an older one) still gets the 4 s hold. A thought an older page left hanging is still joined to the next turn.
- **Stop on pause**. A recording (the Talk / Done flow) that closes by itself after the delay of quiet that follows speech; nothing is sent, the words wait in the field for Send or Return. Before any speech the wait is at least 8 s, and a click is not speech. The line above the field says "Listening · I stop after N s of quiet", then "Stopped listening · your words wait. Tap the mic to add more."
- **Manual**. No pause ever matters. The mic in the strip becomes a red stop button while recording: tap to start, tap (or Done) to stop, and the words land in the field to check, then Send. **To talk** adds a gesture: **Hold Space** (anywhere nothing is typed: the body, an empty field, a button of the panel; Space then no longer plays or pauses, the player's button, Alt+P and the arrows still do; letting go stops the microphone and never sends), or **Hold the mic** (press and hold; let go to stop; slide up 48 px to lock it open and tap to stop; a press under 0.3 s is a tap and leaves it open). A key or button let go before the microphone was ready still stops it when it is.

An old page's two settings are read once: Live kept on is Send on pause, Live switched off by hand is Manual; the old pause 0.8 or 1.2 s becomes 1 s and 2 s stays 2 s; with nothing kept, Send on pause and 5 s.

### Keys for every mode

Return sends from anywhere on the page while words wait (a button or link keeps its own Return): the speech that is counting down, else a recording stops (Done), else the words in the field. Shift+Return is a new line. Keyboard shortcuts > **Send with** switches the send key to ⌘ Return (or Ctrl+Return), and Return is then a new line. Esc keeps a counting-down turn open, else discards a recording. Alt+T starts or stops the microphone.

## Live mode

- Above the message field, one slim strip holds the player on the left and a two-part switch on the right: the **microphone** and the **camera**, 34 by 30 px each. With Send on pause, one press on the microphone turns on live mode, so the microphone stays open and each pause (the chosen delay) sends what was said. It turns green with the voice level, the field says **Listening · pause to send, or type** and the ring counts the pause down, and a press mutes it (a crossed-out red microphone).
- The camera button opens the **camera window** over the whole page, never inside the panel (`#camdlg`, `call-lip.js`). It is modal: its title bar moves it, its corner sizes it, and ×, Escape or a press outside closes it. It shows the mirrored picture while the camera runs, and at its foot the **camera gauge**, the camera check's switch and its display: a 40 px disc with a ring, five bars inside and a one-word caption beside it. The camera button in the strip takes the gauge's colour (green while it sees a face, amber after a drop) and its badge. Google's MediaPipe face tracker runs in the page about 15 times a second and gives, for each video frame, whether a face is there, how far the jaw is open (`jawOpen`) and how far the head is turned (from the facial transformation matrix). No picture leaves the browser; only the library and its model are downloaded, once.
- The rule: with no face in the picture, or a head turned more than 35 degrees away, the camera is not used and live speech works exactly as without it. Only while a face is there does the mouth decide: speech with the mouth shut is dropped and does not interrupt an answer, and speech held back that way interrupts as soon as the mouth moves or the face goes. An utterance is judged by the mouth only when a face was there for at least half of its voiced time; then it is kept when the mouth moved for at least a quarter of that time.
- The gauge shows seven states: **Camera off** (a camera icon), **Paused** (the user turned it on, but the microphone is muted or Live is off, so the camera stream is stopped and nothing is tracked), **Starting** (a turning ring), **Not used** (no face: dashed ring, grey dots), **Quiet** (a face, mouth still: green ring, flat green dots), **Talking** (green ring, the bars move with the jaw) and **Dropped** (amber ring and dots for 2.5 s after a sound is dropped, with a badge counting the sounds dropped in this call).
- A press turns the check on or off; off stops the camera stream, so the camera light goes out. It starts off in every call and the page never starts the camera by itself: "on last time" is only kept to say so in the gauge's tooltip.
- A line the talker answered alone while this session worked never sets this session's reply aside: the reply is still read, after the talker's line. Only a line the talker handed on is an addition that makes the reply `superseded`. Without the talker, every line said while the session works is an addition.
- Nothing listens between turns, so nothing is said by accident, unless the user presses the microphone. The microphone never opens when the page loads or a mode is chosen: one press starts it.
- **Listen only while this tab is in front** (Settings > Listening, on by default): while the page is hidden or another window has the focus, the open microphone is muted, and it is unmuted on return unless the user muted it. A press inside the stage still counts as this tab. A call with Hands-free on does not apply it: it keeps listening while another window has the focus (what a hidden page can still capture is the browser's to decide; see Hands-free).
- Then the microphone stays open, and what they say is sent after the pause the user chose (1 to 10 s, default 5), shown by the ring.
- The voice stops only when a turn is sent. Speaking over an answer leaves it playing, at full volume, for the whole utterance: no sound and no words heard meanwhile stop it. When the pause ends the utterance and the server takes its words as a turn, the answer stops; when they are nothing (a cough, "mm-hm", the voice's own echo) it goes on. A spoken command ("pause", "again") acts at the same moment. With the microphone closed nothing stops it until you send; a recording by hand leaves it playing too. The camera check still comes first: speech with a shut mouth is never sent.
- (Old, until 11 December 2026: words heard mid-sentence paused the voice, and a setting could limit that to cue words.) Speaking over an answer interrupted it only by words, never by sound. With "When I talk" the voice is not ducked or paused when you start to make a sound, however loud or long: a cough, a door, music or a noise leaves it playing. The utterance goes to the speech engine in pieces while you say it (`/api/listen/piece`, the same pieces as in Manual), and each reply to a piece says `speech: true` only when the words so far are ones the server would take as your speech: not empty, not the answer's own words heard back (an echo), not "mm-hm" or "yeah" (a backchannel), not a spoken command. The moment such words come back, mid-sentence, the voice pauses; if the whole utterance then turns out to be nothing (a backchannel, an echo, no words), the answer goes on from the start of its sentence. The camera check still comes first: speech with a shut mouth interrupts nothing, and does once the mouth moves.
- The mic button mutes and unmutes, and so does a headset's play/pause button while the microphone is open. Muting in the middle of a sentence never loses it: the sentence is sent as if its pause had come (a cough is still dropped). The same holds when the end-of-turn mode is changed, the microphone is lost, the input is moved, or the tab goes out of focus; what is already queued to be sent is never thrown away. In a recording by hand, the words shown while you spoke stay in the field if the whole recording comes back with no words. A microphone that delivers only silence for ten seconds shows **No sound heard**.
- **Resting**: "stop listening", "pause listening" or "take a break" (Greek "σταμάτα να ακούς") stops the answer and covers the page with a large "Resting. Say “start listening”." The microphone stays open: each utterance is still sent, with `resting=1`, and the server transcribes it and drops it, so nothing reaches Claude and resting uses no Claude turns. Only "start listening", "listen", "I'm back", "back to work" or "wake up" (Greek "άκου", "ξεκίνα να ακούς"), with "Claude", "please" or "ok" around them, wake the page. A click on the resting screen or the mic button wake it too; the mute button still closes the microphone fully. Resting never falls asleep after ten minutes of quiet.
- **Microphone** in Settings > Listening lists the inputs once the page may use the microphone. The one picked is kept; while none is picked, an input whose name holds "USB" or "Wireless" (a clip-on receiver) is used before the system's choice. A kept input that is unplugged falls back to the system's choice.
- "slower", "faster" and "say that again slower" are spoken commands for the voice speed, acted on by the page.

## Hands-free

One switch, **Hands-free**, sits in the strip beside the microphone. It is off at load and the page never turns it on; it is per call and kept nowhere, so a reload, End call, or the end of the microphone turns it off. Pressing it on the page with no call makes the call, as the first microphone press does.

- On, it is Live mode (Send on pause, the headset button; the voice stops only when a turn is sent) with four things set for this call only: the turn ends on a pause, answers play by themselves, the tab need not be in front (a hidden page, as with a phone's screen off, still listens and speaks each answer at once; tested on Android Chrome 11 December 2026, though Android's deep sleep pauses the network until it ends, and no words are lost), and a screen wake lock is held (`navigator.wakeLock`, asked for again on each return to the tab, since the browser drops it while the tab is hidden). The page listens again after each answer because live mode never closes the microphone. The user's own settings (When I stop talking, play new answers, listen only while this tab is in front) come back as they were when it ends; those rows are disabled while it is on. A microphone that was already open when it was switched on stays open when it is switched off.
- The **dark cover** (Settings > Listening, on by default) is a full-page dark screen with one state word (Listening, Hearing you, Thinking, Speaking, Paused), the words in large type (while you are heard, the words heard so far, growing with each piece the server hears, and nothing before there are any; while Claude thinks, the question being worked on; while the voice speaks, the sentence being said with its word being said lit; never the answer before), the pause counting down as a ring, a line saying the screen stays on (or that the browser would not keep it on), and **Hold to leave**. Leaving is a press held for 0.8 s, never a tap, so a stray touch in a car mount does not end it; Escape leaves at once. A warning that the line above the field would show (a failed recording, a microphone held back) is said on the cover too, with its button. Resting still covers it.
- It ends by itself when live mode does: ten minutes with no one speaking (an answer being said or Claude at work is not quiet), the microphone lost, the call ended. A microphone moved to another input in Settings keeps it on. A microphone that would not open leaves it off and says why (see below).
- Screen on only: a page cannot listen with the screen off (Chrome keeps background capture off), so pocket use is not what this is.

## Trouble lines

A failure is said in the line above the field, amber, with the one button that puts it right; the page never tries the fix by itself, and the line stays until the button is pressed or the next try succeeds (`setTrouble` in `call-wait.js`):

- A recording the server could not turn into words (a failed `/api/listen`): "Your recording was not turned into words: <why>" with **Try again**, which sends the kept recording once more.
- A recording with nothing in it: "Nothing was heard ..." with how long it was and whether the microphone gave a signal, with **Try again**, which is the microphone pressed again.
- A note the server could not make (the first press on the page with no call; `POST /api/start`): "The note could not be made: <why>" with **Try again**. A speech engine that cannot start (the local models cannot be loaded, the Azure key is refused) is a 503 with that reason and "then try again", never a bare 500.
- A microphone that would not open (permission, no device): "No microphone: <why>" with **Try again**; for Hands-free "Hands-free is off. No microphone: <why>" with **Try again**.
- The newest answer's voice was not made: "The voice was not made: <why>" with **Make the voice again** (`POST /api/speak`). The words are on the page either way.
- A turn nobody picked up, or Claude failing to start (command not found, not signed in, an error result), is the thinking line: "Not picked up: <why>" with **Send again**.

A turn that goes (Send, Refine, a card's press) clears the line that was about the words before it ("Stopped · check the words, then Send", "Copied."). The button always sits beside its words, however long they are; on the dark cover it sits under them.

While the dark cover is up the line is under it, so the cover repeats any amber line with its button.

## Speech engines

- Azure is used when its key is found: `AZURE_SPEECH_KEY`, else the output of `TALK_AZURE_KEY_COMMAND`.
- The region comes from `AZURE_SPEECH_REGION` or `TALK_AZURE_REGION` (the plugin's `talk_azure_region` setting is handed over as `TALK_AZURE_REGION`).
- Azure starts an answer in about half a second and is billed per character. Only Azure streams the answer's audio and hears a recording while the user speaks.
- Without a key, and without `TALK_SPEECH=local`, a call is refused at once with one line that says to set `AZURE_SPEECH_KEY` or `TALK_AZURE_KEY_COMMAND`. Talk never falls back to the browser's or the machine's own voice.
- `TALK_SPEECH=azure` asks for Azure by hand.
- `TALK_SPEECH=local` runs speech inside the talk server, on the CPU: faster-whisper hears and Piper speaks. Nothing leaves the machine and nothing is billed. It is installed on Linux only, and is never chosen by itself.
  - On a 16-core server, Whisper `small` hears 11 s of speech in about 5 s and Piper makes 11 s of speech in under a second.
  - `TALK_LOCAL_STT_MODEL` picks the Whisper model (the plugin's `talk_local_stt_model` setting, default `small`; `base` is about three times faster with more mistakes). `TALK_LOCAL_THREADS` sets its CPU threads (the `talk_local_threads` setting, default 8). `TALK_LOCAL_PROMPT` lists names Whisper should expect.
  - Piper voices are downloaded once into `~/.cache/talk-local/`. Greek text is read by Piper's one Greek voice.

## The stage beside the panel

- An answer with no board of its own is read on the stage in large type when the stage has no board in front; with a board in front the board stays and the sentence being said goes on the strip under it. The panel holds the full text either way.
- When the voice reaches a board's tag, the board takes the stage and the sentence being said stays under it on one line.
- At rest an answer with a board shows the board, and one with none leaves the board that was in front.
- A board the reader picked by hand stays in front until **Back to the voice**, which returns to the board the voice showed last (Key points, which no cue fronts, never keeps the stage). While it stays, the strip under it names its answer ("Answer 2:") and dims when that answer did not put the board up.
- The stage's own words (its toolbar, board counter, Copy, step control, Key points) follow the page's language, English or Greek.
- A tap on a part of a board offers Ask about this and Play from here.
- A note made from the page, and a past note, have no stage until a board comes. On a wide screen the stage area stays, since it is where boards and the reader go, and says "Nothing on the stage yet".

## No stage on a phone: the call is voice-only

- A page at phone width (up to 760 px) has no stage, for every kind of call: the panel is the whole page (`data-voice` on `.app`), the state ring is drawn round the page's edge, the stage is never loaded or laid out, and nothing on the page offers a board (no stage area, no "Show board", no "Nothing on the stage yet"). Hands-free, the microphone, the player and everything else are as on a wide page. A wide page is unchanged.
- The page says so to the server, which tells Claude. `GET /api/state?page=<id>&stage=1|0` says whether a stage fits on that page, with every poll, and `POST /api/start` carries `page` and `stage` for the first press that makes a note. A page turned or resized across the breakpoint polls at once, and a closing page's `pagehide` release ends what it said.
- The call has a stage in front of the user while at least one open page can show one (`Call.stage_now`: `available`, else `none`); a page that stopped polling for `STAGE_REPORT_TTL_S` (90 s) stops counting, and with no page reporting the last answer stands (a call nobody has reported on has a stage). The state carries `stage`, and `GET /api/stage` answers it for `stage.py`.
- Claude is told with every turn. A session answering a call gets `stage` (and, with `none`, `stage_note`) in the `TALK_TURN` JSON, `stage_changed: true` the first time it differs from what it was last told, and the client prints a `stage:` line after that turn. The Claude Talk runs for a note gets the same note in its system prompt (`VOICE_ONLY_NOTE` in `talk_answerer.py`, and `STAGE_BACK_NOTE` once the stage is back). The note: no stage is in front of the user, they only listen and speak, answer for the ear (short spoken sentences, no code, tables, lists or "as you can see"), put nothing on the stage, and when the content truly needs a picture or code say so in a sentence and offer to show it at a screen.
- While none is available a board is dropped, and nothing interrupts the voice: the reply's `[[show]]` blocks and its point, verb and key tags are taken out, its words are said, and `reply` prints one `board:` line saying that no stage is in front of the user. A reply that was only boards is refused with that line as the reason. `reply --board-for` and `stage.py show` on a call's stage say it too and exit 0. Refine's finished prompt still arrives in the conversation with Copy and Start work; only its text board (and the stage Talk would make for it) is skipped. A stage that becomes available again takes boards as before.
- Tests: `test_voice_only.py` (server, client, answerer, `stage.py`), `test_call_answers.py` (the page).
