"""Ghost of Millbrook: prelab version (scripted residents, no AI).

Run:  uv run main.py                       # graphical window
      uv run main.py --text                # terminal only, type 'help'
      uv run main.py --seed 7 --commands demo_commands.txt
      uv run main.py --manager             # a Claude game manager sets the town up
      uv run main.py --setup logs/run-...-setup.json   # reuse that town, no model call
"""

import argparse
import queue
import sys
import threading
import time
from pathlib import Path

from millbrook.crime import Crime
from millbrook.ghost import Ghost
from millbrook.runlog import RunLog
from millbrook.world import World

ROOT = Path(__file__).resolve().parent
ECHO_KINDS = {"message", "think", "person", "error", "wake", "tool", "model", "decide"}


def read_commands(path):
    """Command file lines look like '45: whisper Mara the baker is hiding something'."""
    schedule = {}
    for raw in Path(path).read_text().splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        turn, _, cmd = raw.partition(":")
        schedule.setdefault(int(turn), []).append(cmd.strip())
    return schedule


def pick_cast(world, n):
    """The n residents closest to the story, as main characters: the detective, the murderer,
    the first target, their housemates and close ties, the officers, then their neighbours."""
    if n <= 0:
        return []
    crime = world.crime
    people = world.people
    core = [p for p in people if p.job == "detective"]
    if crime:
        m, t = crime.murderer, crime.target
        core += [m, t]
        core += [p for p in people if p.home in (m.home, t.home)]
        core += [p for p in people if p.name in t.friends | m.friends
                 or any(o in (m.name, t.name) for _, o, _ in p.ties)]
    core += [p for p in people if p.job == "officer"]
    homes = {p.home for p in core}
    core += [p for p in people if p.home in homes or p.workplace in {q.workplace for q in core if q.workplace}]
    core += people
    cast = []
    for p in core:
        if p not in cast:
            cast.append(p)
    return [p.name for p in cast[:n]]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=None, help="random seed (default: random)")
    ap.add_argument("--speed", type=float, default=0.3, help="seconds per turn")
    ap.add_argument("--turns", type=int, default=0, help="stop after this many turns (0 = run until quit)")
    ap.add_argument("--commands", help="file of scheduled ghost commands, 'turn: command'")
    ap.add_argument("--quiet", action="store_true", help="print less to the console")
    ap.add_argument("--kills", type=int, default=3, help="the murderer wins after this many kills")
    ap.add_argument("--no-murder", action="store_true", help="a peaceful town (no murderer)")
    ap.add_argument("--scale", type=int, default=0, help="pixel size in the window: 2 or 3 (default: fit the screen)")
    ap.add_argument("--manager", action="store_true", help="a Claude game manager sets up the mystery")
    ap.add_argument("--setup", metavar="FILE",
                    help="replay a manager setup (a -setup.json file or a run log) with no model call")
    ap.add_argument("--agent", action="append", default=[], metavar="NAME_OR_JOB",
                    help="make this resident a main character (an agent): a name, or a job (e.g. detective); "
                         "repeat for several. The detective and the killer use Claude for every decision; "
                         "others ask d3 first and Claude when d3 is unsure")
    ap.add_argument("--agents", type=int, default=10, metavar="N",
                    help="with no --agent given, this many main characters are picked near the story "
                         "(default 10; 0 = everyone scripted, no model calls)")
    ap.add_argument("--no-d3", action="store_true", help="every --agent uses Claude for every decision (no Ollama)")
    ap.add_argument("--text", action="store_true", help="run in the terminal instead of a window")
    ap.add_argument("--screenshot", help=argparse.SUPPRESS)  # "path:frame", for testing the window
    args = ap.parse_args()
    if args.manager and args.setup:
        ap.error("--manager and --setup cannot be used together")

    seed = args.seed if args.seed is not None else int(time.time()) % 100000
    log = RunLog(ROOT / "logs")

    def echo(entry):
        if not args.text or entry.get("secret") or (args.quiet and entry["kind"] != "person"):
            return
        cause = str(entry.get("cause", ""))
        if entry["kind"] in ECHO_KINDS or (entry["kind"] == "event" and cause not in ("setup", "routine")
                                           and not cause.startswith("plan")):
            print(f"[{entry['clock']}] {entry['text']}", flush=True)

    log.listeners.append(echo)
    choices = {}
    if args.manager or args.setup:
        from millbrook.manager import Manager
        log.clock = "Day 1 06:00"          # the manager works before the first turn
        manager = Manager(log)
        choices = manager.replay(args.setup) if args.setup else manager.setup()
        setup_path = log.path.with_name(log.path.stem + "-setup.json")
        manager.save(setup_path)
        print(f"Town {'replayed from ' + args.setup if args.setup else 'set up by the manager'}; "
              f"reuse it with --setup {setup_path.relative_to(ROOT)}")
    world = World(log, seed, roles=choices.get("assign_roles"), ties=choices.get("set_relationships"),
                  town_map=choices.get("design_map"))
    if not args.no_murder:
        Crime(world, max_kills=args.kills, setup=choices.get("choose_murderer"))
    for who in args.agent or pick_cast(world, args.agents):
        from millbrook.claude_mind import ClaudeMind
        # a name picks that resident; a job picks the first of that job not yet played by an agent
        # (so '--agent officer --agent officer' gives both officers)
        p = world.by_name.get(who.lower()) or next(
            (p for p in world.people if p.job.lower() == who.lower() and not p.mind.acts), None)
        if not p:
            taken = any(p.job.lower() == who.lower() for p in world.people)
            raise SystemExit(f"--agent {who}: " + ("every resident with that job is already an agent" if taken
                                                     else "no resident with that name or job"))
        if p.mind.acts:
            continue                       # named twice
        killer = bool(world.crime and p is world.crime.murderer)
        always_claude = args.no_d3 or p.job == "detective" or killer
        if always_claude:
            p.mind = ClaudeMind()
        else:
            from millbrook.d3_mind import D3Mind
            p.mind = D3Mind(ClaudeMind())
        log.write("event", "world", f"{p.name} the {p.job} is played by "
                  + ("a Claude agent." if always_claude else "an agent that asks d3 first, then Claude."),
                  cause="setup", agent=p.name, mind=p.mind.source, **({"secret": True} if killer else {}))
    ghost = Ghost(world)
    control = {"paused": False, "speed": args.speed, "running": True}
    schedule = read_commands(args.commands) if args.commands else {}

    print(f"Ghost of Millbrook — seed {seed}, logging to {log.path.relative_to(ROOT)}")
    if not args.text:
        from millbrook.gui import App
        control["turns"] = args.turns
        shot = None
        if args.screenshot:
            path, _, frame = args.screenshot.rpartition(":")
            shot = (path, int(frame))
        App(world, ghost, control, schedule, scale=args.scale).run(screenshot=shot)
        world.close()
        reason = control.get("reason", "quit by the ghost")
        log.write("event", "world", f"The run ends ({reason}) at {world.clock_text()}.", cause=reason)
        log.close()
        print(f"Log written to {log.path}")
        return

    print("Type 'help' for ghost commands.\n")

    commands = queue.Queue()
    if sys.stdin.isatty():
        def reader():
            for line in sys.stdin:
                commands.put(line)
            commands.put("quit")
        threading.Thread(target=reader, daemon=True).start()

    reason = "quit by the ghost"
    try:
        while control["running"]:
            for cmd in schedule.pop(world.turn, []):
                print(f"> {cmd}")
                ghost.handle(cmd, control)
            while not commands.empty():
                ghost.handle(commands.get(), control)
            if not control["running"]:
                break
            if control["paused"]:
                time.sleep(0.05)
                continue
            if not world.step():
                time.sleep(0.05)            # waiting for an agent that has thought for too long
                continue
            if world.minute_of_day % 60 == 0 and not args.quiet:
                print(f"-- {world.clock_text()} --", flush=True)
            if world.finished:
                reason = world.finished
                break
            if args.turns and world.turn >= args.turns:
                reason = f"reached {args.turns} turns"
                break
            if control["speed"]:
                time.sleep(control["speed"])
    except KeyboardInterrupt:
        reason = "interrupted"
    world.close()
    log.write("event", "world", f"The run ends ({reason}) at {world.clock_text()}.", cause=reason)
    log.close()
    print(f"\nLog written to {log.path}")


if __name__ == "__main__":
    main()
