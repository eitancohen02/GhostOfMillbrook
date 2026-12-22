"""Residents: who they are, their daily routine, and how the town is populated."""

from dataclasses import dataclass, field

TRAITS = ["skeptical", "credulous", "nervous", "dutiful", "curious"]

NAMES = [
    "Mara", "Tobias", "Ilse", "Henrik", "Greta", "Oskar", "Lena", "Felix", "Rosa", "Anton",
    "Clara", "Jonas", "Edda", "Pavel", "Nina", "Viktor", "Hanne", "Bruno", "Sofie", "Emil",
    "Agnes", "Kasimir", "Lotte", "Ruben", "Wilma", "Otto", "Frieda", "Matthias", "Ida", "Gustav",
]

HEIGHTS = ["tall", "short", "stocky", "slim", "broad-shouldered", "stooped"]
COLORS = ["red", "green", "grey", "blue", "brown", "black", "yellow", "white"]
GARMENTS = ["coat", "scarf", "hat", "cloak", "apron", "jacket"]

# job, workplace (None = no fixed one), how many, shift start hour, shift end hour
JOBS = [
    ("officer", "Police Station", 2, 7, 19),
    ("detective", "Police Station", 1, 8, 18),
    ("barkeep", "Tavern", 1, 15, 23.5),
    ("cook", "Tavern", 1, 11, 20),
    ("baker", "Bakery", 2, 4.5, 13),
    ("doctor", "Clinic", 1, 8, 17),
    ("nurse", "Clinic", 1, 7, 16),
    ("smith", "Smithy", 2, 7, 16),
    ("clerk", "Town Hall", 2, 9, 17),
    ("mayor", "Town Hall", 1, 10, 16),
    ("merchant", "Market", 4, 7, 17),
    ("laborer", "*", 4, 7, 16),       # works at a random workshop
    ("retired", None, 4, 0, 0),
    ("drifter", None, 4, 0, 0),
]
FLEXIBLE = ("laborer", "retired", "drifter")   # the slots the manager may turn into staff of new places


# what a secret plan looks like from outside
COVER_STORIES = {"hunt": "out for a walk", "fetch": "running an errand", "flee": "heading home"}


@dataclass
class Entry:
    minute: int      # minute of day the entry starts
    activity: str    # sleep, morning, work, patrol, evening, stroll, ...
    place: str       # building name, or "street" for wandering


@dataclass
class Plan:
    """A temporary goal that overrides the routine until it expires."""
    activity: str
    place: str
    until_turn: int
    reason: str
    action: str = ""          # what to do on arrival: "report", "investigate", ...
    payload: object = ""
    done: bool = False
    tile: tuple = None        # exact destination, if not a random tile of `place`
    secret: bool = False      # hidden from the person's view (the murderer's plans)


@dataclass
class Person:
    name: str
    job: str
    trait: str
    look: str
    home: str
    workplace: str
    routine: list
    pos: tuple
    friends: set = field(default_factory=set)
    backstory: str = ""              # one sentence, known around town (set by the game manager)
    ties: list = field(default_factory=list)   # (kind, other name, note): rival, debt, owed, old_love
    credibility: float = 1.0
    plan: Plan = None
    current: tuple = None            # (activity, place) being pursued
    target: tuple = None
    path: list = field(default_factory=list)
    rumor: str = None                # something they believe and will pass on
    rumor_from: str = None           # "voice" or the name of who told them
    told: set = field(default_factory=set)   # who they already passed the rumor to
    asleep: bool = False
    alive: bool = True
    injured: bool = False
    arrested: bool = False
    weapon: str = None               # kind of weapon carried, if any
    sightings: list = field(default_factory=list)  # night sightings: (turn, label, pos, actual)
    mind: object = None              # decides for them: see minds.py
    inbox: list = field(default_factory=list)  # what they perceived since their mind last read it
    inbox_lost: int = 0              # older items dropped because the inbox was full
    last_read: int = 0               # turn the inbox was last read

    def read_inbox(self, turn):
        """Everything perceived since the last read, oldest first; empties the inbox.

        For a lab mind's prompt ("since you last thought: ..."). Each item is a dict with
        turn, clock, how (seen, heard, overheard, told, whispered, ...) and text."""
        items, lost = self.inbox, self.inbox_lost
        self.inbox, self.inbox_lost, self.last_read = [], 0, turn
        if lost:
            items.insert(0, {"turn": None, "clock": "", "how": "forgotten",
                             "text": f"(and {lost} older things you no longer remember clearly)"})
        return items

    def shown_activity(self, reveal=False):
        """What an onlooker (or the ghost) sees them doing: secret plans get a cover story."""
        if self.asleep:
            return "asleep"
        activity = self.plan.activity if self.plan else (self.current[0] if self.current else "?")
        if self.plan and self.plan.secret and not reveal:
            return COVER_STORIES.get(activity, "out and about")
        return activity

    def height(self):
        return self.look.split()[1]

    def clothes(self):
        return self.look.split(" in a ", 1)[1]
    def routine_entry(self, minute_of_day):
        chosen = self.routine[0]
        for e in self.routine:
            if e.minute <= minute_of_day:
                chosen = e
        return chosen

    def goal(self, minute_of_day):
        """(activity, place) the person is pursuing now: plan first, then routine."""
        if self.plan:
            return self.plan.activity, self.plan.place
        e = self.routine_entry(minute_of_day)
        return e.activity, e.place


def _jitter(rng, hours):
    return max(0, min(24 * 60 - 1, int(hours * 60) + rng.randint(-20, 20)))


def build_routine(job, work, home, rng, patrol=False, shift=None):
    j = lambda h: _jitter(rng, h)
    r = [Entry(0, "sleep", home)]
    if job == "retired":
        r += [Entry(j(7.5), "morning", home), Entry(j(9), "shopping", "Market"),
              Entry(j(12), "lunch", "Tavern"), Entry(j(14), "stroll", "street"),
              Entry(j(16), "nap", home)]
        if rng.random() < 0.5:
            r.append(Entry(j(19), "evening", "Tavern"))
        r.append(Entry(j(21), "sleep", home))
    elif job == "drifter":
        r += [Entry(j(9), "stroll", "street"), Entry(j(13), "lunch", "Market"),
              Entry(j(15), "stroll", "street"), Entry(j(18), "evening", "Tavern"),
              Entry(j(23), "sleep", home)]
    else:
        start, end = shift or next((s, e) for name, _, _, s, e in JOBS if name == job)
        if start >= 6:
            r.append(Entry(j(start - 0.5), "morning", home))
        r.append(Entry(j(start), "patrol" if patrol else "work", "street" if patrol else work))
        if end >= 22:
            r.append(Entry(j(end), "sleep", home))
        else:
            if end < 18:
                r.append(Entry(j(end), *rng.choice([("stroll", "street"), ("errands", "Market"), ("rest", home)])))
            if end < 19 and rng.random() < 0.5:
                r.append(Entry(j(19), "evening", "Tavern"))
            r.append(Entry(j(22), "sleep", home))
    r.sort(key=lambda e: e.minute)
    return r


def add_visit(routine, start, end, activity, place):
    """Fit a visit (minutes start..end) into a routine, then resume what was planned.
    Returns False, changing nothing, if it would cut into work, a patrol or sleep."""
    def at(minute):
        chosen = routine[0]
        for e in routine:
            if e.minute <= minute:
                chosen = e
        return chosen
    if end <= start:
        return False
    during = [at(start)] + [e for e in routine if start < e.minute < end]
    if any(e.activity in ("work", "patrol", "sleep") for e in during):
        return False
    after = at(end)
    routine[:] = [e for e in routine if not start <= e.minute < end]
    routine.append(Entry(start, activity, place))
    if after.minute != end:
        routine.append(Entry(end, after.activity, after.place))
    routine.sort(key=lambda e: e.minute)
    return True


def populate(town, rng, roles=None, ties=None, homes=None):
    """Create the residents. `roles` (from the game manager) fixes each name's job, trait and
    backstory, in its order; without it, names, jobs and traits are dealt from the seed."""
    names = NAMES[:]
    rng.shuffle(names)
    houses = [b.name for b in town.buildings.values() if b.kind == "home"]
    workshops = ["Smithy", "Market", "Bakery"]
    people = []
    patrol_given = False
    places = {b.place["staff"]: b.place for b in town.buildings.values() if b.place}   # staff title -> place
    if roles:
        slots = [(r["job"], places[r["job"]]["name"] if r["job"] in places else
                  next(j[1] for j in JOBS if j[0] == r["job"]), r) for r in roles]
    else:
        slots = [(job, work, None) for job, work, count, _, _ in JOBS for _ in range(count)]
    for job, work, role in slots:
        name = role["name"] if role else names.pop()
        home = (homes or {}).get(name) or houses[len(people) % len(houses)]
        if work == "*":
            work_place = rng.choice(workshops)
        else:
            work_place = work or ""
        # looks are not unique on purpose: two people may fit a witness's description
        look = f"a {rng.choice(HEIGHTS)} figure in a {rng.choice(COLORS)} {rng.choice(GARMENTS)}"
        patrol = job == "officer" and not patrol_given
        patrol_given = patrol_given or patrol
        start = rng.choice(town.buildings[home].tiles)
        people.append(Person(
            name=name, job=job, trait=role["trait"] if role else rng.choice(TRAITS), look=look, home=home,
            backstory=role["backstory"] if role else "",
            workplace=work_place,
            routine=build_routine(job, work_place, home, rng, patrol=patrol,
                                  shift=(places[job]["opens"], places[job]["closes"]) if job in places else None),
            pos=start,
        ))
    for place in places.values():   # who visits the new places, and when
        for v in place["visitors"]:
            for p in people:
                if p.job != place["staff"] and (p.job in v["who"] or p.name in v["who"]):
                    add_visit(p.routine, _jitter(rng, v["from"]), _jitter(rng, v["to"]), v["activity"], place["name"])
    if ties:   # from the game manager
        by = {p.name: p for p in people}
        for t in ties:
            a, b, kind, note = by[t["a"]], by[t["b"]], t["kind"], t["note"]
            if kind == "friend":
                a.friends.add(b.name)
                b.friends.add(a.name)
            elif kind == "debt":
                a.ties.append(("debt", b.name, note))      # a owes b
                b.ties.append(("owed", a.name, note))
            else:
                a.ties.append((kind, b.name, note))
                b.ties.append((kind, a.name, note))
        return people
    # friendships: coworkers and housemates are likelier friends
    for i, a in enumerate(people):
        for b in people[i + 1:]:
            close = (a.workplace and a.workplace == b.workplace) or a.home == b.home
            if rng.random() < (0.45 if close else 0.06):
                a.friends.add(b.name)
                b.friends.add(a.name)
    return people
