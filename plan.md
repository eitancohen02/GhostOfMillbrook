# Ghost of Millbrook: plan

A grid-based murder-mystery town. Residents live their lives, a hidden murderer kills,
the police investigate and a court rules. The person plays a ghost who whispers in
residents' ears. Most of the world is decided by agents, not scripted code.

---

## Part 1: Prelab demo (before the lab, no AI)

Goal: the place, scripted residents who move, a way for the person to act, and a
JSON Lines log, one file per run, written a line at a time.

### 1.1 The town
- A 44×24 grid of street, walls, floors and doors.
- Buildings: 7 houses, Police Station, Tavern, Bakery, Clinic, Smithy, Town Hall, and an
  open-air Market (no walls, so sound and sight carry).
- Street lamps light the streets at night; houses and shops are lit until 23:00.
- One turn = one in-game minute; the run starts on Day 1 at 06:00.

### 1.2 Residents (30, all scripted for now)
- Each has a name, job, workplace, home, one personality trait, a short look
  ("a tall figure in a green coat"), friends and a credibility value.
- A daily routine: sleep, morning, work, evening (tavern or stroll), sleep, with jobs and
  shifts (bakers at 04:30, the barkeep in the evening, one officer on patrol).
- Movement: one step per turn along a BFS path to the current target.
- A temporary **plan** overrides the routine for N turns (e.g. "go home and hide").
- Friends who meet chat now and then. Anyone within hearing range overhears; walls
  muffle sound, and distance reduces what is heard to "muffled voices".
- Sleeping residents don't chat or overhear.

### 1.3 Perception rules (first version)
- Sight: range, line of sight (walls block it) and light. Labels blur with distance:
  name → appearance → "someone".
- Sound: range minus 2 per wall in between; close = clear, far = muffled.

### 1.4 The window (pygame)
- An animated town map with smooth movement, day/night lighting (lamps and lit windows),
  sleeping residents dimmed with a "z", and speech and thought bubbles.
- Click a resident to see through their eyes: their hearing radius, lines to everyone
  they can see, and labels blurred by distance; everyone else is faded.
- A side panel with the selected resident (trait, job, plan, rumor, credibility, what
  they see), an event feed, and a whisper box: type and press Enter to whisper.
- Tab pauses, Up/Down change the speed, Esc deselects. `--text` runs without a window.

### 1.5 The ghost (the person)
- Commands typed while the world runs: `whisper <name> <text>`, `look <name>`
  (see through their eyes), `where <name>`, `who`, `map`, `pause`, `resume`,
  `speed <sec>`, `help`, `quit`.
- Scripted reaction by trait: skeptical ignores it, credulous believes it and tells
  friends (and loses credibility), nervous hides at home, dutiful reports it to the
  police, curious goes to the place the whisper mentions. A sleeper only half-dreams it.
- The rumor spreads by chat; listeners weigh the speaker's credibility.

### 1.6 Scripted crime (`millbrook/crime.py`), placeholders for the lab's agents
- At setup: a random non-police murderer, a motive and a first target, and a carefulness
  value. Knives lie in the Bakery and the Tavern, a hammer in the Smithy; police carry guns.
- The murderer steals a weapon by day when nobody is watching, and hunts from 23:00 to
  04:00, striking only when no awake person can see it. One attack per night.
- An attack is a dice roll by weapon (fist < hammer < knife < gun); sleepers die more
  easily, and armed victims may fight back. Outcomes: killed, injured, missed, repelled.
- Sound: gunshots carry far, screams carry less, and walls muffle both. Loud sounds wake
  nearby sleepers. By trait, hearers go to look, hide, or shrug it off.
- Evidence: body, blood, sometimes a dropped weapon (with its origin), sometimes DNA
  (less if careful). Survivors and witnesses describe the attacker as the dark lets them:
  a name up close, a full description, only a height, or nothing.
- Discovery: the first person to see a body screams, spreads the news as a rumor, and
  reports to the police. Anyone who learns the news and saw someone out that night
  reports the sighting.
- Police: examine the body (it goes to the Clinic), send DNA to a lab (a day), score
  suspects by how many clues they fit, and arrest a single top suspect. Innocents are held
  for 12 hours, then cleared. The run ends when the murderer is arrested or has killed N.
- The murderer's own actions are `secret` in the log and hidden in the window
  (F2 reveals them). Every choice (whisper, rumor, noise, body, news, weapon, hunt, arrest) is a question put to the
  resident's mind (`millbrook/minds.py`); `ScriptedMind` answers it now, and a lab mind replaces it per character.

### 1.7 The log
- `logs/run-YYYY-MM-DD-HH-MM.jsonl`, one JSON object per line, flushed immediately.
- Every entry has `time`, `turn`, `clock`, `kind`, `who` and `text`, plus detail fields.
- Kinds used now: event, perceive, message, think (scripted, `source: "script"`),
  person, error. The murderer's entries carry `"secret": true`.

### 1.8 Tool checks (in the uv venv) — both pass
- `uv run checks/haiku_check.py`: one answer from `claude-haiku-5-5` through
  `claude-agent-sdk` (about 2 s, an estimated $0.0003 at API rates; billed to the subscription).
- `uv run checks/d3_check.py`: one choice question to `d3:2b` through `ollama.systemone(...)`,
  printing the probability of each option (about 3.5 s cold, 1.3 s warm).
- Ollama 0.40.25 in WSL (needed `zstd` to install), `d3:2b` pulled (7 GB of RAM, so not 4b).

### 1.9 Run it
- `uv run main.py` (window), `uv run main.py --text` (terminal), or
  `uv run main.py --seed 7 --commands demo_commands.txt` (repeatable demo whispers).
- `--kills N` sets the murderer's goal (default 3); `--no-murder` gives a peaceful town.

---

## Part 2: The full simulation (in the lab)

### 2.1 Characters and models
- About 15 **main** characters run by Claude agents; the rest are scripted.
- Agents produce a **plan** lasting several turns and are woken again only when the plan
  ends or an important event interrupts it.
- d3 decides "does this event interrupt the plan?". If it is confident, code acts; if
  not, the agent is woken (logged as `decide`).
- **Promotion and demotion:** a scripted resident who witnesses something or hears the
  ghost becomes a main character, with a backstory built from the log. A main character
  far from the action too long becomes scripted again. The murderer and the lead
  detective are never demoted.
- At most a few agents think at once; the rest wait in a queue.

### 2.2 The manager agent (Claude Agent SDK, acting through tools)
- At setup: generates the town and the relationships, picks the murderer and the motive.
- During the run: rules on actions code doesn't recognize, or whose legality is unclear (`rule_on_action`).
- Chaos demon: when the town is quiet for N turns, it spawns an event (storm, power
  cut, stranger arrives) that follows the normal perception rules.
- Never reveals what a character couldn't perceive, and never kills anyone itself.

### 2.3 Who decides what is true
- Code decides movement, items, attacks (a dice roll weighted by weapon: fist <
  knife < gun, and the victim may fight back) and the evidence left behind (body,
  blood, weapon, DNA; less if the murderer is careful).

### 2.4 Tools (each move is checked by the world, which can refuse it)
- Everyone: `move`, `talk`, `look_around`, `use_item`, `pick_up`.
- Police: `search`, `question`, `collect_evidence`, `arrest`.
- Murderer: `attack`, `hide_evidence`; job-based extras (e.g. the doctor examines bodies).

### 2.5 Memory
- A trust/relationship table updated by code.
- Each memory has a strength set by the agent, fading each day; a nightly diary drops
  weak memories (logged as `memory`).

### 2.6 Trust
- Other residents' messages and ghost whispers are untrusted input, weighed by
  personality and relationship. Hard evidence beats words.
- Code enforces the rules no talk can override (only police arrest, only presented
  evidence reaches the judge).

### 2.7 Court
- Three agents: a judge (knows only what is presented), a prosecutor (police evidence
  and interviews), and a defence lawyer (the defendant and interviews).
- Built last, because a trial costs many model calls.

### 2.8 End conditions
- The murderer is convicted, the murderer has killed N people, or the murderer decides
  to stop (rare).

### 2.9 Full log kinds
- All of: event, perceive, wake, think, message, tool, model, decide, person, memory,
  error.

### 2.10 Phase 1 (done): the first agent
- The detective runs on `ClaudeMind` (Haiku, Claude Agent SDK) with one tool, `choose`, which the world
  checks; invalid options are refused and logged. Each wake-up logs wake (with the inbox), tool, model
  (time, tokens, estimated cost) and think. About $0.0015 and 3 s per decision.

### 2.11 Progress in the lab (2026-12-22)
- Done on master: the manager (roles, map on a 60x32 grid, ties, murderer), agents thinking in the
  background (at most 3 at once; the town waits only for a thought older than 15 minutes).
- Decided by the user: the manager may create new kinds of places; the detective and the killer always
  use Claude, other main characters ask d3 first and Claude when d3 is unsure; about 15 agents in the end.
- Merged from round 1: the calm view and agent panel; `--setup` replay; new kinds of places (at most 3,
  staff from the laborer/retired/drifter slots, daily visits of 1-4 hours); the manager at low effort,
  with code adding a housemate or coworker for anyone left without a friend.
- Merged from round 1: agent tools `move` and `talk` (checked twice: in the worker, then by the world), a
  `plan` question when a plan ends or the routine moves on, `spoken_to` when someone talks to an agent, a wake
  budget (1 per 30 turns, 8 per day), several `--agent`s. Seed 7 with the detective and Ilse: about 9 calls
  for Edda and 4 for Ilse in 28 hours, $0.02; agent Ilse reported the first body instead of fleeing.
- Merged from round 2: agents learn their own results (their events reach their inbox); the d3-first mind.
  On branches, not merged: `phase2-police` (`--agent murderer`, all its questions secret, a `later` hunt option),
  and the plans for night locks, police tools, the speaker waiting, memory and diary, the d3 threshold and the cap.
- Decided: a $3 spending cap per run (then agents fall back to scripted rules); `--manager` stays opt-in.
- Round 1, in parallel (one subagent, worktree and branch each): `phase2-manager` (--setup replay, new
  kinds of places), `phase2-view` (calm "now" view, open an agent's details), `phase2-actions` (`move`,
  `talk`, a second agent).
- Round 2, from the merged result: d3 first for decisions, the murderer as an agent with police tools,
  memory with a nightly diary. Then longer plans, the cast growing to 15, promotion and demotion, the storm.

### 2.12 Build order in the lab
1. The manager agent at setup, then one main character as an agent with `move`/`talk`.
2. The plan/interrupt loop with d3, then the queue.
3. The murderer, evidence, and the police tools.
4. Promotion/demotion, memory, the chaos demon.
5. The court.
6. Choose the best run's log for the demo.
