"""Crime: a hidden murderer, weapons, attacks, evidence, sound, witnesses and the police.

Code here decides what is true (who can see whom, whether an attack kills, what evidence
is left). The choices (which weapon, whom to hunt, how to react to a scream, whether to
report, whom to arrest) are questions put to each resident's mind (see minds.py), so the
lab can hand them to d3 or Claude without touching this file. Choosing the murderer and
motive at setup comes from the game manager (manager.py) with --manager, else from the seed.
"""

import math
from collections import Counter
from dataclasses import dataclass, field

from .minds import Question, nearest_first
from .people import Plan
from .world import CLEAR_RANGE, WALL_DAMPING

POLICE = ("officer", "detective")

# weapon -> (chance to kill, chance to injure, how far the attack is heard)
WEAPONS = {
    "fist": (0.10, 0.55, 3.0),
    "hammer": (0.50, 0.35, 4.0),
    "knife": (0.70, 0.25, 3.0),
    "gun": (0.90, 0.07, 16.0),
}
WOUNDS = {"fist": "heavy bruising", "hammer": "a crushed skull", "knife": "stab wounds", "gun": "a gunshot wound"}
SCREAM = 9.0
REPORT_PATIENCE = 15 * 60  # a witness waits at the station overnight if no officer is in
DNA_DELAY = 24 * 60        # the lab in the city takes a day
DNA_CHANCE = 0.45          # times (1 - carefulness)
HUNT_START, HUNT_END = 23 * 60, 4 * 60

MOTIVES = [
    "owes them a fortune and cannot pay",
    "jealousy over a lost love",
    "an old family grudge",
    "being humiliated by them in public",
]


@dataclass
class Item:
    kind: str
    origin: str          # where it was kept: "the Bakery"
    pos: tuple = None    # on the ground, or
    holder: str = None   # carried by


@dataclass
class Evidence:
    kind: str            # body, blood, weapon
    pos: tuple
    turn: int
    victim: str = None
    details: dict = field(default_factory=dict)
    found: bool = False


class Crime:
    def __init__(self, world, max_kills=3, setup=None):
        self.world = w = world
        rng = w.rng
        self.max_kills = max_kills
        civilians = [p for p in w.people if p.job not in POLICE]
        if setup:   # chosen by the game manager (manager.py), already checked there
            self.murderer = m = w.by_name[setup["murderer"].lower()]
            self.target = w.by_name[setup["target"].lower()]
            self.motive, self.careful = setup["motive"], setup["careful"]
            chosen_by = "manager"
        else:       # the random setup
            self.murderer = m = rng.choice(civilians)
            self.target = rng.choice([p for p in civilians if p is not m])
            self.motive = rng.choice(MOTIVES)
            self.careful = round(rng.uniform(0.2, 0.9), 2)
            chosen_by = "fate"
        self.kills = 0
        self.kill_sites = []          # (turn, pos, victim)
        self.last_attack = -10 ** 9
        self.prey = None
        self.ask_again = 0            # a mind that says "not now" is asked again later
        self.evidence = []
        self.items = []
        for kind, place in [("knife", "Bakery"), ("knife", "Tavern"), ("hammer", "Smithy")]:
            self.items.append(Item(kind, f"the {place}", pos=rng.choice(w.town.buildings[place].tiles)))
        for p in w.people:
            if p.job in POLICE:
                p.weapon = "gun"
                self.items.append(Item("gun", "the Police Station", holder=p.name))
        # the police's view of the case
        self.case_open = False
        self.clues = []               # dicts: kind, text, suspects (set of names), strong
        self.cleared = set()
        self.dna_pending = []         # (ready_turn, name, victim)
        self.held_until = {}          # name -> turn of release
        self.arrest_target = None
        self.last_top = None
        for action, hook in [("fetch", self._on_fetch), ("report_crime", self._on_report),
                             ("check_noise", self._on_check_noise), ("examine", self._on_examine)]:
            w.arrival_hooks[action] = hook
        w.crime = self
        w.log.write("event", "world",
                    f"{'Fate' if chosen_by == 'fate' else 'The manager'} chooses {m.name} as the murderer: "
                    f"{m.name} {self.motive} ({self.target.name}).",
                    cause="setup", secret=True, chosen_by=chosen_by, murderer=m.name, target=self.target.name,
                    motive=self.motive, careful=self.careful, max_kills=max_kills)

    # ----------------------------------------------------------------------
    def step(self):
        self._murderer_turn()
        self._sightings()
        self._discoveries()
        self._police_turn()

    def secret(self, kind, who, text, **details):
        self.world.log.write(kind, who, text, secret=True, **details)

    # --- the murderer ---------------------------------------------------------
    def _murderer_turn(self):
        w, m = self.world, self.murderer
        if not m.alive or m.arrested or w.finished or m.name in w.thinking:
            return
        minute = w.minute_of_day
        night = minute >= HUNT_START or minute < HUNT_END
        action = m.plan.action if m.plan else None

        # the murderer's mind decides: get a weapon during the day
        if not m.weapon and not night and 8 * 60 <= minute < 20 * 60 and action is None and w.turn >= self.ask_again:
            free = [i for i in self.items if i.pos and not i.holder]
            if free:
                options = {f"take:{k}": f"the {i.kind} from {i.origin}" for k, i in enumerate(free)}
                options["wait"] = "not now"
                distances = {f"take:{k}": round(math.dist(i.pos, m.pos), 1) for k, i in enumerate(free)}
                q = Question("weapon", "I need a weapon, and I know where some are kept.", options,
                             {"distances": distances, "motive": self.motive, "target": self.target.name}, secret=True)
                def then(a):
                    item = None if a.choice == "wait" else free[int(a.choice.split(":")[1])]
                    if not item or item.holder or not item.pos:   # waits, or someone took it meanwhile
                        self.ask_again = w.turn + 60
                        return
                    place = w.town.place_name(item.pos)
                    w._set_plan(m, Plan("fetch", place, w.turn + 150, f"get the {item.kind} from {item.origin}",
                                        action="fetch", payload=item, tile=item.pos, secret=True))
                w.ask(m, q, then)

        # the murderer's mind decides: hunt at night (one attack per night), and whom
        if (night and self.kills < self.max_kills and w.turn - self.last_attack > 600
                and action not in ("hunt", "flee") and w.turn >= self.ask_again):
            def start(prey):
                now = w.minute_of_day
                self.prey = prey
                if prey and (now >= HUNT_START or now < HUNT_END):   # still night when the answer comes
                    until = w.turn + ((HUNT_END - now) % (24 * 60))
                    w._set_plan(m, Plan("hunt", "street", until, "prowl the night", action="hunt",
                                        tile=prey.pos, secret=True))
                else:
                    self.ask_again = w.turn + 60
            self._choose_prey(start)
            return

        if action == "hunt":
            prey = self.prey
            if not prey or not prey.alive or prey.arrested:
                def retarget(new):
                    self.prey = new
                    if not new:
                        m.plan = None
                        m.current = None
                self._choose_prey(retarget)
                prey = self.prey
                if not prey or not prey.alive or m.name in w.thinking:
                    return
            if m.target != prey.pos:
                m.plan.tile = m.target = prey.pos
                m.path = w.town.path(m.pos, prey.pos)
            close = max(abs(m.pos[0] - prey.pos[0]), abs(m.pos[1] - prey.pos[1])) <= 1
            if close and not w.town.walls_between(m.pos, prey.pos):
                witnesses = [o for o in w.living() if o not in (m, prey) and w.can_see(o, m)]
                if not witnesses:
                    self._attack(m, prey)

    def _choose_prey(self, then):
        """Ask the murderer's mind whom to hunt tonight (or nobody); then(person or None)."""
        w, m = self.world, self.murderer
        civilians = [p for p in w.living() if p is not m and p.job not in POLICE and not p.arrested]
        candidates = nearest_first(m, civilians)
        if self.target in civilians and self.target not in candidates:
            candidates.insert(0, self.target)
        if not candidates:
            return then(None)
        options = {f"hunt:{p.name}": f"{p.name}, {p.look}, now in {w.town.place_name(p.pos)}"
                   + (" (the one I hate)" if p is self.target else "") for p in candidates}
        options["stay_home"] = "not tonight"
        q = Question("hunt", "It is night. Whom do I go after?", options,
                     {"target": self.target.name if self.target.alive else None, "motive": self.motive,
                      "weapon": m.weapon or "fist", "kills": self.kills,
                      "distances": {f"hunt:{p.name}": round(math.dist(p.pos, m.pos), 1) for p in candidates}},
                     secret=True)
        def answered(a):
            prey = None if a.choice == "stay_home" else w.by_name[a.choice.split(":", 1)[1].lower()]
            then(prey if prey and prey.alive and not prey.arrested else None)
        w.ask(m, q, answered)

    def _on_fetch(self, m, plan):
        w, item = self.world, plan.payload
        if item.holder or item.pos is None:
            plan.done = True
            return
        if any(w.can_see(o, m) for o in w.living() if o is not m):
            return  # someone is watching; wait
        item.holder, item.pos = m.name, None
        m.weapon = item.kind
        plan.done, plan.until_turn = True, min(plan.until_turn, w.turn + 5)
        self.secret("event", m.name, f"{m.name} quietly pockets the {item.kind} from {item.origin}.",
                    cause="theft", item=item.kind, origin=item.origin)

    def _attack(self, m, v):
        w, rng = self.world, self.world.rng
        kind = m.weapon or "fist"
        p_kill, p_injure, noise = WEAPONS[kind]
        was_asleep = v.asleep
        if was_asleep:
            p_kill = min(0.95, p_kill + 0.15)
        place = w.town.place_name(v.pos)
        self.last_attack = w.turn
        roll = rng.random()
        if not was_asleep and v.weapon and rng.random() < 0.5:
            outcome = "repelled"
        elif roll < p_kill:
            outcome = "killed"
        elif roll < p_kill + p_injure:
            outcome = "injured"
        else:
            outcome = "missed"
        verbs = {"killed": "kills", "injured": "wounds", "missed": "attacks but misses", "repelled": "attacks, but is fought off by"}
        self.secret("event", m.name, f"{m.name} {verbs[outcome]} {v.name} with a {kind} in {place}"
                    + (" while they sleep." if was_asleep else "."),
                    cause="murder attempt", victim=v.name, weapon=kind, outcome=outcome,
                    roll=round(roll, 2), chance_kill=round(p_kill, 2), victim_was_asleep=was_asleep)
        v.asleep = False

        # sounds: the weapon itself, and a scream unless the victim died in their sleep
        if noise >= 8:
            self.noise(v.pos, noise, "a gunshot", exclude=[m, v])
        if not (outcome == "killed" and was_asleep):
            self.noise(v.pos, SCREAM, "a scream", exclude=[m, v])

        if outcome == "killed":
            v.alive, v.plan, v.path = False, None, []
            self.kills += 1
            self.kill_sites.append((w.turn, v.pos, v.name))
            dna = m.name if rng.random() < (1 - self.careful) * DNA_CHANCE else None
            self.evidence.append(Evidence("body", v.pos, w.turn, v.name,
                                          {"wound": WOUNDS[kind], "weapon": kind, "dna": dna}))
            self.evidence.append(Evidence("blood", v.pos, w.turn, v.name, {"dna": None}))
            if m.weapon and rng.random() < (1 - self.careful) * 0.5:
                item = next(i for i in self.items if i.holder == m.name)
                item.holder, item.pos, m.weapon = None, v.pos, None
                self.evidence.append(Evidence("weapon", v.pos, w.turn, v.name,
                                              {"weapon": kind, "origin": item.origin}))
                self.secret("event", m.name, f"In the hurry, {m.name} drops the {kind} beside {v.name}.",
                            cause="carelessness")
            if self.kills >= self.max_kills:
                w.finished = f"the murderer killed {self.kills} people"
        else:
            # the survivor saw the attacker up close, but the dark blurs even that
            label = w.label_for(v, m)
            if outcome == "repelled":
                m.injured = True
                self.evidence.append(Evidence("blood", m.pos, w.turn, v.name, {"dna": m.name}))
            else:
                v.injured = v.injured or outcome == "injured"
            w.log.write("perceive", v.name, f"{v.name} is attacked and sees the attacker: {label}.",
                        how="seen", label=label, actual=m.name, secret_actual=True)
            w._set_plan(v, Plan("report", "Police Station", w.turn + REPORT_PATIENCE, "tell the police about the attack",
                                action="report_crime",
                                payload={"kind": "attack", "label": label, "place": place, "turn": w.turn}))
            w.log.write("think", v.name, f"{v.name} runs for the police station, shaking.",
                        source="script", reasoning=f"I was attacked by {label}", feeling="terrified")
        w._set_plan(m, Plan("flee", m.home, w.turn + 120, "slip home unseen", secret=True))

    # --- sound ------------------------------------------------------------------
    def noise(self, pos, loudness, what, exclude):
        w = self.world
        where = w.town.place_name(pos)
        hearers = []
        for p in w.living():
            if p in exclude or p.arrested:
                continue
            d = math.dist(pos, p.pos)
            eff = d + WALL_DAMPING * w.town.walls_between(pos, p.pos)
            if eff > loudness or (p.asleep and eff > loudness / 2):
                continue  # too far, or too faint to wake a sleeper
            hearers.append((p, eff))
        w.log.write("event", "world", f"{what[0].upper() + what[1:]} rings out in {where}; "
                    f"{len(hearers)} {'person hears' if len(hearers) == 1 else 'people hear'} it.",
                    cause="sound", sound=what, place=where, pos=list(pos), loudness=loudness,
                    wall_damping=WALL_DAMPING, heard_by=[p.name for p, _ in hearers])
        for p, eff in hearers:
            woke = p.asleep
            p.asleep = False
            clear = eff <= CLEAR_RANGE * 2
            src = f"from {where}" if clear else "somewhere nearby"
            w.log.write("perceive", p.name, f"{p.name} {'wakes to' if woke else 'hears'} {what} {src}.",
                        how="heard", sound=what, clarity="clear" if clear else "faint",
                        source_place=where if clear else None, woke=woke)
            self._react_to_noise(p, what, pos if clear else None)

    def _react_to_noise(self, p, what, pos):
        w = self.world
        if p is self.murderer:
            return
        options = {"hide": "lock the door and hide", "ignore": "carry on"}
        if pos:
            options["investigate"] = f"go to {w.town.place_name(pos)} and see what happened"
        where = f"from {w.town.place_name(pos)}" if pos else "somewhere nearby"
        q = Question("noise", f"I hear {what} {where}.", options, {"sound": what, "place": w.town.place_name(pos) if pos else None})
        def then(a):
            if a.choice == "investigate":
                w._set_plan(p, Plan("check", "street", w.turn + 45, f"find out what the {what.split()[-1]} was",
                                    action="check_noise", tile=pos))
            elif a.choice == "hide":
                w._set_plan(p, Plan("hide", p.home, w.turn + 90, "hide at home after hearing " + what))
        w.ask(p, q, then)

    def _on_check_noise(self, p, plan):
        plan.done, plan.until_turn = True, min(plan.until_turn, self.world.turn + 10)
        if not any(e.pos == p.pos and e.kind == "body" for e in self.evidence):
            self.world.log.write("event", p.name, f"{p.name} looks around {self.world.town.place_name(p.pos)} but finds nothing.",
                                 cause="checking a noise")

    # --- witnesses -------------------------------------------------------------
    def _sightings(self):
        """At night, anyone outdoors is noticed by whoever is awake and can see them."""
        w = self.world
        if not w.is_night():
            return
        for subject in w.living():
            b = w.town.building_at(subject.pos)
            if (b and b.walled) or subject.arrested:
                continue
            for o in w.living():
                if o is subject or o.asleep or not w.can_see(o, subject):
                    continue
                label = w.label_for(o, subject)
                if label == "someone":
                    continue
                if any(s[3] == subject.name and w.turn - s[0] < 60 for s in o.sightings):
                    continue
                o.sightings.append((w.turn, label, subject.pos, subject.name))
                w.log.write("perceive", o.name, f"{o.name} sees {label} out in {w.town.place_name(subject.pos)} at night.",
                            how="seen", label=label, actual=subject.name, distance=round(math.dist(o.pos, subject.pos), 1))

    def _discoveries(self):
        w = self.world
        for ev in self.evidence:
            if ev.kind != "body" or ev.found:
                continue
            for p in w.living():
                if p is self.murderer or p.asleep or p.arrested or not w.can_see_pos(p, ev.pos):
                    continue
                self._discover(p, ev)
                break

    def _discover(self, p, body):
        w = self.world
        for ev in self.evidence:
            if ev.pos == body.pos:
                ev.found = True
        place = w.town.place_name(body.pos)
        news = f"{body.victim} was found dead in {place}!"
        w.log.write("perceive", p.name, f"{p.name} finds the body of {body.victim} in {place}.",
                    how="seen", victim=body.victim, place=place)
        p.rumor, p.rumor_from, p.told = news, "own eyes", set()
        if p.job in POLICE:
            self._add_clue("body", f"{p.name} found the body of {body.victim} in {place}.", body=body, by=p.name)
            return
        self.noise(p.pos, SCREAM, "a scream", exclude=[p])   # nobody chooses to scream
        q = Question("body", f"I just found {body.victim} dead in {place}.",
                     {"report": "run to the police station", "flee": "run home"},
                     {"victim": body.victim, "place": place})
        def then(a):
            if a.choice == "flee":
                w._set_plan(p, Plan("flee", p.home, w.turn + 120, "run home in terror"))
            else:
                w._set_plan(p, Plan("report", "Police Station", w.turn + REPORT_PATIENCE, f"report the body of {body.victim}",
                                    action="report_crime", payload={"kind": "body", "body": body}))
            self.on_news(p, news)
        w.ask(p, q, then)

    def on_news(self, p, text):
        """When someone learns of a murder, they may remember what they saw that night."""
        w = self.world
        if "found dead" not in text or p.arrested or p is self.murderer:
            return
        for turn, pos, victim in self.kill_sites:
            useful = [s for s in p.sightings if turn - 180 <= s[0] <= turn + 30 and math.dist(s[2], pos) <= 14]
            if useful and not (p.plan and p.plan.action == "report_crime"):
                s = useful[-1]
                place = w.town.place_name(s[2])
                q = Question("news", f"{text} That night I saw {s[1]} out in {place}.",
                             {"report": "tell the police what I saw", "keep_quiet": "keep it to myself"},
                             {"label": s[1], "place": place, "victim": victim})
                def then(a, s=s, place=place):
                    if a.choice == "report" and not (p.plan and p.plan.action == "report_crime"):
                        w._set_plan(p, Plan("report", "Police Station", w.turn + REPORT_PATIENCE, "tell the police what they saw",
                                            action="report_crime",
                                            payload={"kind": "sighting", "label": s[1], "turn": s[0], "place": place}))
                w.ask(p, q, then)
                return

    # --- the police -----------------------------------------------------------
    def _on_report(self, p, plan):
        w = self.world
        here = w.town.building_at(p.pos)
        officers = [o for o in w.living() if o.job in POLICE and o is not p and not o.arrested
                    and w.town.building_at(o.pos) is here]
        if not officers and p.job not in POLICE:
            return  # nobody at the desk; wait
        plan.done, plan.until_turn = True, min(plan.until_turn, w.turn + 10)
        info = plan.payload
        officer = officers[0] if officers else None
        say = (lambda line: w.say(p, [officer], line)) if officer else (lambda line: None)
        if info["kind"] == "body":
            body = info["body"]
            say(f"{body.victim} is dead! In {w.town.place_name(body.pos)}!")
            self._add_clue("body", f"{p.name} reported the body of {body.victim}.", body=body, by=p.name)
        elif info["kind"] in ("attack", "sighting"):
            what = "attacked me" if info["kind"] == "attack" else "was out that night"
            say(f"It was {info['label']}. They {what}, in {info['place']}.")
            self._add_clue(info["kind"], f"{p.name} says {info['label']} {what} in {info['place']}.",
                           label=info["label"], by=p.name)

    def _matching(self, label):
        w = self.world
        alive = {q.name for q in w.living()}
        if label.lower() in w.by_name:
            return {w.by_name[label.lower()].name}
        hits = set()
        for q in w.people:
            if label == q.look or label == f"a {q.height()} figure":
                hits.add(q.name)
        return hits & alive

    def _add_clue(self, kind, text, body=None, by=None, label=None):
        w = self.world
        if kind == "body":
            self.case_open = True
            inv = self.investigator()
            if inv:
                w._set_plan(inv, Plan("examine", "street", w.turn + 240, f"examine the body of {body.victim}",
                                      action="examine", payload=body, tile=body.pos))
            w.log.write("event", "police", f"The police open a case: {text}", cause="report", reporter=by)
            return
        if any(c.get("by") == by and c.get("label") == label for c in self.clues):
            return  # the same witness repeating the same thing is not new evidence
        suspects = self._matching(label)
        strong = kind == "attack" and label.lower() in w.by_name
        self.clues.append({"kind": kind, "text": text, "suspects": suspects, "strong": strong,
                           "by": by, "label": label})
        self._reason(f"new clue: {text}")

    def investigator(self):
        cops = [p for p in self.world.living() if p.job in POLICE and not p.arrested]
        cops.sort(key=lambda p: p.job != "detective")
        return cops[0] if cops else None

    def _on_examine(self, inv, plan):
        w, body = self.world, plan.payload
        plan.done, plan.until_turn = True, min(plan.until_turn, w.turn + 15)
        d = body.details
        w.log.write("event", inv.name, f"{inv.name} examines the body of {body.victim}: {d['wound']}.",
                    cause="investigation", wound=d["wound"])
        for ev in self.evidence:
            if ev.pos == body.pos and ev.kind == "weapon":
                w.log.write("event", inv.name, f"{inv.name} bags a {ev.details['weapon']} found by the body; it came from {ev.details['origin']}.",
                            cause="investigation", origin=ev.details["origin"])
        for ev in self.evidence:
            if ev.pos == body.pos and ev.kind in ("body", "weapon"):
                ev.details["removed"] = True
        w.log.write("event", inv.name, f"{body.victim}'s body is carried to the Clinic.", cause="investigation")
        dnas = [ev.details.get("dna") for ev in self.evidence if ev.pos == body.pos and ev.details.get("dna")]
        if dnas:
            self.dna_pending.append((w.turn + DNA_DELAY, dnas[0], body.victim))
            w.log.write("event", inv.name, f"{inv.name} sends a sample from {body.victim}'s body to the city lab; results in a day.",
                        cause="investigation")
        else:
            w.log.write("think", inv.name, f"{inv.name} finds no trace of the killer on {body.victim}.",
                        source="script", reasoning="the killer was careful", feeling="frustrated")

    def _reason(self, why):
        """Score the clues, then ask the investigator's mind whether to arrest anyone.

        Each clue names the people it fits; a suspect scores one point per clue they fit
        (three for DNA or a victim naming them). The scripted mind arrests a single top
        suspect once they have at least two points."""
        w = self.world
        if self.arrest_target:
            return
        excluded = self.cleared | {p.name for p in w.people if p.arrested or not p.alive}
        scores = Counter()
        for c in self.clues:
            for name in c["suspects"] - excluded:
                scores[name] += 3 if c["strong"] else 1
        if not scores:
            return
        best = max(scores.values())
        top = sorted(n for n, s in scores.items() if s == best)
        if top != self.last_top:
            self.last_top = top
            w.log.write("think", "police", f"The police now suspect {', '.join(top)} most (fits {best} point{'s' * (best > 1)} of evidence).",
                        source="script", reasoning=why, feeling="determined",
                        scores=dict(scores.most_common(8)))
        inv = self.investigator()
        if not inv:
            return
        ranked = scores.most_common(5)
        options = {f"arrest:{n}": f"arrest {n} (fits {s} point{'s' * (s > 1)} of evidence)" for n, s in ranked}
        options["wait"] = "gather more evidence first"
        q = Question("arrest", f"The clues so far point at: {', '.join(f'{n} ({s})' for n, s in ranked)}.",
                     options, {"scores": dict(ranked), "clues": [c["text"] for c in self.clues], "why": why})
        def then(a):
            if not a.choice.startswith("arrest:") or self.arrest_target:
                return
            target = w.by_name[a.choice.split(":", 1)[1].lower()]
            if not target.alive or target.arrested or target.name in self.cleared:
                return                     # things changed while the investigator was thinking
            self.arrest_target = target
            w._set_plan(inv, Plan("arrest", "street", w.turn + 300, f"arrest {target.name}",
                                  action="arrest", tile=target.pos))
        w.ask(inv, q, then)

    def _police_turn(self):
        w = self.world
        for ready, name, victim in list(self.dna_pending):
            if w.turn >= ready:
                self.dna_pending.remove((ready, name, victim))
                w.log.write("event", "world", f"The lab results are in: DNA on {victim}'s body belongs to {name}.",
                            cause="dna test", match=name)
                self.clues.append({"kind": "dna", "text": f"DNA on {victim} matches {name}",
                                   "suspects": {name}, "strong": True})
                self._reason(f"DNA on {victim} matches {name}")
        for name, until in list(self.held_until.items()):
            if w.turn >= until:
                p = w.by_name[name.lower()]
                p.arrested, p.plan, p.current = False, None, None
                del self.held_until[name]
                self.cleared.add(name)
                w.log.write("event", "police", f"The police release {name}: there is not enough to hold them.",
                            cause="released")
        target, inv = self.arrest_target, self.investigator()
        if not target:
            return
        if not target.alive:
            self.arrest_target = None
            return
        if not inv:
            return
        if not inv.plan or inv.plan.action != "arrest":
            w._set_plan(inv, Plan("arrest", "street", w.turn + 300, f"arrest {target.name}", action="arrest", tile=target.pos))
        if inv.target != target.pos:
            inv.plan.tile = inv.target = target.pos
            inv.path = w.town.path(inv.pos, target.pos)
        if max(abs(inv.pos[0] - target.pos[0]), abs(inv.pos[1] - target.pos[1])) <= 1:
            self._arrest(inv, target)

    def _arrest(self, inv, target):
        w = self.world
        self.arrest_target = None
        inv.plan = None
        inv.current = None
        target.arrested = True
        w._set_plan(target, Plan("held", "Police Station", w.turn + 10 ** 9, "held in a cell"))
        w.log.write("event", inv.name, f"{inv.name} arrests {target.name}.", cause="arrest", suspect=target.name)
        if target is self.murderer:
            w.finished = f"{target.name}, the murderer, was arrested"
            w.log.write("event", "world", f"{target.name} was the murderer. The court will decide the rest.",
                        cause="truth revealed")
        else:
            self.held_until[target.name] = w.turn + 720
            self.secret("think", target.name, f"{target.name} is innocent, and terrified.",
                        source="script", reasoning="I did nothing", feeling="desperate")
