# Ghost of Millbrook (Lab 10)

A grid-town murder mystery. The person plays a ghost who whispers to residents.
`plan.md` is the source of truth: Part 1 (prelab, done) and Part 2 (the lab: agents).

## Working with the user
- The user designs the world: ask before adding features, and don't build ahead of the plan.

## Run
- Everything runs in the uv venv: `uv run main.py` (pygame window), `uv run main.py --text`.
  By default 10 main characters are agents, picked near the story (`pick_cast` in main.py: detective, murderer,
  target, housemates, ties, officers, neighbours); `--agents N` changes it, `--agents 0` = scripted and free,
  explicit `--agent` replaces the automatic pick
- Repeatable demo: `uv run main.py --seed 7 --commands demo_commands.txt`; options `--kills N`, `--no-murder`
- Agent run (phase 1): `uv run main.py --text --seed 7 --speed 0 --turns 1800 --agent detective --commands agent_commands.txt`;
  `--agent NAME_OR_JOB` (repeatable; a job picks the next resident with it) gives a resident a `ClaudeMind`. Agents think in background threads (at most 3);
  the town goes on, and waits only for a thought older than 15 minutes (`World.ask(p, q, then)`, `_collect_thoughts`)
- `--manager`: a Claude game manager (Sonnet, low effort, ~45 s, ~$0.15) sets up the mystery before turn 1; all its
  entries are secret. Each setup is saved as `logs/run-...-setup.json`; `--setup FILE` (that file or a run log) replays
  the town with no model call, through the same checks. Use replays to compare work; edit the JSON to try things
- Tool checks: `uv run checks/haiku_check.py`, `uv run checks/d3_check.py` (Ollama with `d3:2b`; the machine has 7 GB of RAM)
- Log viewer: `uv run viewer.py` (index of all runs), `--latest`, or a path; writes HTML to `views/` (git-ignored)
  and opens it in the Windows browser. URL settings like `#who=Clara&secrets=1` preset the filters.
  Headless check: `~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell --screenshot`.
- Test the GUI headless with `SDL_VIDEODRIVER=dummy` and `App.run(screenshot=(path, frame))`.
  Feed fake `wake`/`tool`/`model`/`think` entries through `log.write`; a real ClaudeMind in a test makes paid calls.

## Code map
- `millbrook/runlog.py`: JSONL log, one file per run in `logs/`; every entry has time, turn, clock, kind, who, text
- `millbrook/town.py`: grid, buildings, BFS paths, line of sight, light; `Town(layout, size)` (default `LAYOUT` on 44x24;
  manager maps are `BIG` = 60x32), `layout_problems`, per-town `w`, `h`, `lamps` and `paved`. Don't assume a fixed grid size.
  New kinds of places (up to 3, from `assign_roles`): `PLACE_STYLES`, `Building.place`; art in `pixelart.PLACE_ART`;
  routines via `people.add_visit`; staff come from the flexible job slots (`people.FLEXIBLE`)
- `millbrook/people.py`: residents, routines, `Plan` (overrides the routine; `tile`, `action`, `secret`)
  and `inbox`: what each one perceived since `read_inbox()` (filled from the log by `World._to_inboxes`)
- `millbrook/world.py`: turn loop, perception (sight blur, sound and walls), chatter and rumors, ghost whispers
- `millbrook/crime.py`: murderer, attacks, evidence, witnesses, police (code decides what is true)
- `millbrook/minds.py`: every choice is a `Question` to `person.mind` via `world.ask`; `ScriptedMind` holds the
  prelab rules. A lab mind (d3, Claude) answers the same questions; a failed or invalid answer logs an `error`
  and falls back to the script
- `millbrook/manager.py`: the game manager (`save`, `replay`, `load_calls` for setups); runs before the world exists; tools checked by code (`assign_roles`, `design_map`, `set_relationships`, `choose_murderer`), random setup on failure
- `millbrook/d3_mind.py`: the d3-first mind for agents other than the detective and killer: code first (nothing new:
  keep the routine), then d3 (logged as `decide`), then Claude when d3's confidence is below `THRESHOLD` (0.5, not yet
  calibrated; d3's confidence is 1 - normalized entropy, stricter than the top probability). Needs Ollama with d3:2b.
  `--agent` picks the mind by role; `--no-d3` gives every agent Claude only
- `millbrook/claude_mind.py`: `ClaudeMind`, a Haiku agent with in-process tools `choose`, and `move`/`talk` when the
  Question lists them (`q.tools`; Answer has `action` and `talks`); logs wake, tool, model, think. Tools check a
  snapshot from `World.action_context` in the worker thread; the world checks again when applying
  (`agent_move`, talk). Agents wake to plan when a plan ends or the routine moves on with something new perceived,
  at most once per 30 turns and 8 times a day (`_may_wake`); `spoken_to` wakes an agent someone talks to
- `millbrook/ghost.py`: the person's commands; `millbrook/gui.py`: the pygame window (F2 reveals secrets, F3 skips ahead to the next notable moment,
  F4 swaps the calm "now" view for the full feed); clicking an agent shows its last wake (inbox, thought, prompt, cost)
- `millbrook/pixelart.py`: procedural pixel art (no image files), oblique 3/4 view with cut-away buildings;
  drawn at 10 art px per tile and scaled 2× or 3× (`--scale`, or `MILLBROOK_SCALE` for headless tests).
  Sprites follow each resident's `look`, so witnesses' descriptions can be checked by eye.

## Conventions
- Code decides what is true (moves, attack rolls, evidence); agents only decide what a character tries.
- The murderer's log entries carry `"secret": true` and stay hidden in the UI unless F2 is pressed.
- Scripted thoughts are logged as `think` with `source: "script"`; log agent thoughts without it.
- Never set `ANTHROPIC_API_KEY`: the SDK should use the Claude Code subscription login.
- Commit only when the user asks.
