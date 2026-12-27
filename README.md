# Ghost of Millbrook

A murder mystery in a small pixel-art town. Thirty residents have homes, jobs and daily
routines, and one of them is secretly a murderer. You are a ghost: you can look through
anyone's eyes and whisper in their ear, but what they do about it is up to them.

![The town of Millbrook in the morning](docs/screenshot.png)

The main characters can be played by AI agents, and everyone else follows scripted rules.
Agents only decide what a character *tries* to do. Code decides what is true: movement,
who can see or hear what, attack rolls and evidence.

## Quick start

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv run main.py --agents 0
```

This plays the fully scripted town, with no AI and no cost.

## Playing with agents

```sh
uv run main.py
```

By default, 10 residents close to the story become agents. This needs:

- **Claude**, through the Claude Agent SDK, with a Claude Code login. Agents run on Claude
  Haiku, and **their calls count against your Claude usage**.
- **[Ollama](https://ollama.com)** with the `d3:2b` model. Agents other than the detective
  and the murderer ask this local model first, and Claude only when it is unsure. Add
  `--no-d3` to skip it and use Claude for everything.

| Option | What it does |
| --- | --- |
| `--agents N` | number of agents, picked near the story (default 10) |
| `--agent NAME_OR_JOB` | choose an agent yourself, e.g. `--agent detective`; repeatable |
| `--manager` | a Claude game manager designs the town and the mystery first |
| `--setup FILE` | replay a saved manager setup without calling the manager again |
| `--seed N` | repeat the same random setup |
| `--kills N` | the murderer wins after this many kills (default 3) |
| `--no-murder` | a peaceful town |
| `--text` | play in the terminal instead of a window |

`uv run main.py --help` lists the rest.

## Controls

Click a resident to see through their eyes, then type a message and press Enter to whisper.

| Key | Action |
| --- | --- |
| Tab | pause or resume |
| Up / Down | faster / slower |
| F2 | reveal secrets, including the murderer |
| F3 | skip ahead to the next notable moment |
| F4 | switch between the calm view and the full feed |
| Esc | clear the text, or deselect the resident |

You can also type commands: `whisper <name> <text>`, `look <name>`, `where <name>`,
`who [place]`, `map`, `pause`, `resume`, `speed <seconds>`, `help` and `quit`.

## Reading a run

Every run is saved in `logs/` as JSON Lines. To browse the runs as web pages:

```sh
uv run viewer.py            # all runs
uv run viewer.py --latest   # the newest one
```

## How it works

- **Perception:** sight needs light and a clear line, and blurs with distance. Walls muffle
  sound. Residents know only what they saw, heard or were told.
- **Minds:** every choice is a question put to a resident's mind, which may be scripted, the
  local model or Claude. If an agent fails or gives an invalid answer, the script takes over.
- **Crime:** attacks leave blood, weapons, DNA and witnesses. The police work from those
  clues, and can arrest the wrong person.

The code is in `millbrook/`, and the design is in [plan.md](plan.md).

## License

[MIT](LICENSE)
