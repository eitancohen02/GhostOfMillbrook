"""The person's commands: the ghost of Millbrook."""

HELP = """Ghost commands (type any time while the world runs):
  whisper <name> <text>   whisper into a resident's ear
  look <name>             see through a resident's eyes
  where <name>            where a resident is and what they're doing
  who [place]             list residents (optionally only those at a place)
  map                     draw the town
  pause | resume          stop or restart the clock
  speed <seconds>         seconds per turn (0 = as fast as possible)
  help                    this text
  quit                    end the run"""


class Ghost:
    def __init__(self, world, out=print):
        self.world = world
        self.out = out

    def find(self, name):
        name = name.lower()
        w = self.world
        if name in w.by_name:
            return w.by_name[name]
        matches = [p for key, p in w.by_name.items() if key.startswith(name)]
        return matches[0] if len(matches) == 1 else None

    def handle(self, line, control):
        """Run one command. `control` is a dict the main loop reads: paused, speed, running."""
        line = line.strip()
        if not line:
            return
        cmd, _, rest = line.partition(" ")
        cmd = cmd.lower()
        w, log = self.world, self.world.log

        if cmd == "help":
            self.out(HELP)
        elif cmd == "whisper":
            name, _, text = rest.partition(" ")
            target = self.find(name)
            if not target or not text.strip():
                self._bad(line, "usage: whisper <name> <text> (name must match one resident)")
                return
            w.whisper(target, text.strip())
        elif cmd == "look":
            target = self.find(rest.strip())
            if not target:
                self._bad(line, "usage: look <name>")
                return
            seen = w.visible_to(target)
            where = w.town.place_name(target.pos)
            if target.asleep:
                desc = f"{target.name} is asleep in {where} and sees nothing."
            elif not seen:
                desc = f"{target.name}, in {where}, sees nobody."
            else:
                desc = f"{target.name}, in {where}, sees: " + "; ".join(label for _, label, _ in seen)
            log.write("person", "ghost", f"The ghost looks through {target.name}'s eyes.",
                      action="look", subject=target.name,
                      seen=[{"label": label, "actual": p.name, "distance": round(d, 1)} for d, label, p in seen])
            self.out(desc)
        elif cmd == "where":
            target = self.find(rest.strip())
            if not target:
                self._bad(line, "usage: where <name>")
                return
            activity, place = target.current or ("?", "?")
            state = "asleep" if target.asleep else activity
            plan = f", plan: {target.plan.reason}" if target.plan else ""
            self.out(f"{target.name} ({target.trait} {target.job}) is in {w.town.place_name(target.pos)} "
                     f"at {target.pos}, {state}{plan}. Credibility {target.credibility:.2f}.")
        elif cmd == "who":
            place = rest.strip().lower()
            rows = []
            for p in w.people:
                here = w.town.place_name(p.pos)
                if place and place not in here.lower():
                    continue
                state = ("DEAD" if not p.alive else "arrested" if p.arrested else
                         "asleep" if p.asleep else (p.current[0] if p.current else "?"))
                rows.append(f"  {p.name:<9} {p.job:<10} {p.trait:<10} {here:<15} {state}")
            self.out("\n".join(rows) or "nobody there")
        elif cmd == "map":
            self.out(f"{w.clock_text()}\n{w.town.render(w.people)}")
        elif cmd == "pause":
            control["paused"] = True
            self.out("(paused)")
        elif cmd == "resume":
            control["paused"] = False
            self.out("(resumed)")
        elif cmd == "speed":
            try:
                control["speed"] = max(0.0, float(rest))
                self.out(f"(speed: {control['speed']}s per turn)")
            except ValueError:
                self._bad(line, "usage: speed <seconds>")
        elif cmd == "quit":
            control["running"] = False
        else:
            self._bad(line, "unknown command; type help")

    def _bad(self, line, why):
        self.world.log.write("error", "ghost", f"The world ignores the ghost's command '{line}': {why}.",
                             command=line, fallback="ignored")
