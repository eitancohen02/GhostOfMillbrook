"""The world: clock, movement, perception, chatter, and scripted reactions."""

import math
import random
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from .minds import Answer, HandOff, Question, ScriptedMind, Thought
from .people import NAMES, Plan, populate
from .town import DAY_END, DAY_START, Town, layout_size, make_layout

START_MINUTE = 6 * 60

SIGHT_RANGE = 12.0
TALK_RANGE = 5.0          # how far ordinary speech carries
CLEAR_RANGE = 2.5         # within this (after walls) the words are clear
WALL_DAMPING = 2.0        # each wall between costs this much range
CHAT_COOLDOWN = 180       # turns before the same pair chats again

# agents (minds that act through tools)
PLAN_WAKE_GAP = 30        # turns between two plan wake-ups of the same agent
PLAN_WAKES_PER_DAY = 8    # at most this many plan wake-ups per agent per game day
STAY_MINUTES = (10, 240)  # how long a `move` may ask to stay
MOVE_PATIENCE = 120       # a move not reached within this many turns is given up
TALK_TO_RANGE = 4.0       # how close someone must be (and no wall between) to be talked to
TALKS_PER_WAKE = 2        # `talk` calls allowed in one wake-up
LINE_MAX = 240            # characters of one spoken line
POLICE_NEWS_CAUSES = ("report", "dna test", "released")   # police events every officer agent learns of

SMALL_TALK = [
    "Busy day at the {work}.",
    "They say it'll rain by evening.",
    "Have you tried the new bread at the bakery?",
    "The tavern was loud last night.",
    "My back aches from all this walking.",
    "Did you hear the mayor wants a new well?",
    "I barely slept, the dogs were barking all night.",
    "The market had fresh apples this morning.",
]


def blurred(observer, other, d, dark=False):
    """What an observer can tell about someone at distance d (one step blurrier in the dark)."""
    if dark:
        d += 3
    if d <= 3:
        return other.name
    if d <= 6:
        return other.look
    if d <= 9:
        return f"a {other.height()} figure"
    return "someone"


def normalize_place(raw, home=None):
    """An agent's place name in a canonical lower-case form: 'bakery', 'street near bakery', 'street'."""
    key = " ".join(str(raw).lower().replace("_", " ").split()).strip(" .'\"")
    for prefix in ("go to ", "the "):
        key = key.removeprefix(prefix)
    for prefix in ("the street near ", "street near ", "the street outside ", "street outside ",
                   "outside ", "near ", "by "):
        if key.startswith(prefix):
            key = "street near " + key.removeprefix(prefix).removeprefix("the ")
            break
    if key in ("streets", "the streets", "street", "wander", "wander the streets"):
        key = "street"
    if home and key in ("home", "my home", "my house", "street near home", "street near my home"):
        key = key.replace("my home", home.lower()).replace("my house", home.lower()).replace("home", home.lower())
    return key


def check_move(ctx, args):
    """Check a `move` call against a snapshot from World.action_context (safe in a worker thread).
    Returns (ok, refusal, action)."""
    raw = str(args.get("place", "")).strip()
    if ctx["arrested"]:
        return False, "you are held in a cell at the Police Station and cannot leave", None
    key = normalize_place(raw, ctx["home"])
    if key not in ctx["places"]:
        names = ", ".join(n for n, ok in ctx["places"].values() if ok and not n.startswith("street"))
        return False, (f"there is no place called '{raw}' in Millbrook; places are: {names}; "
                       f"or 'street near <place>', or 'street' to wander"), None
    name, reachable = ctx["places"][key]
    if not reachable:
        return False, f"there is no way to get to {name} from here", None
    try:
        minutes = int(args.get("minutes", 60))
    except (TypeError, ValueError):
        minutes = 60
    minutes = max(STAY_MINUTES[0], min(STAY_MINUTES[1], minutes))
    activity = " ".join(str(args.get("activity", "")).split()[:3]).lower() or ("stroll" if name == "street" else "visit")
    return True, None, {"tool": "move", "place": name, "minutes": minutes, "activity": activity,
                        "reason": str(args.get("reason", "")).strip()[:120] or f"go to {name}"}


def _label_key(label):
    key = " ".join(str(label).lower().split()).strip(" .'\"")
    for prefix in ("the ", "a ", "an "):
        key = key.removeprefix(prefix)
    return key


def check_talk(ctx, args, said):
    """Check a `talk` call against the snapshot (safe in a worker thread). `said` counts the
    lines already said in this wake-up. Returns (ok, refusal, talk). Words are only words:
    the line changes nothing but what others hear and may choose to believe."""
    to, line = str(args.get("to", "")).strip(), " ".join(str(args.get("line", "")).split())[:LINE_MAX]
    near = ", ".join(label + (" (asleep)" if not awake else "") for label, _, awake in ctx["nearby"].values()) or "nobody"
    if said >= TALKS_PER_WAKE:
        return False, f"you have already said {TALKS_PER_WAKE} things; decide what you do now", None
    if not line:
        return False, "say something: the line is empty", None
    who = ctx["nearby"].get(_label_key(to))
    if not who:
        return False, f"nobody you can call '{to}' is near enough to talk to; near you: {near}", None
    label, name, awake = who
    if not awake:
        return False, f"{label} is asleep", None
    return True, None, {"to": name, "label": label, "line": line, "news": bool(args.get("news", False))}


class _Code:
    source = "code"           # decisions code settles for a lab mind, with no model


CODE = _Code()


class World:
    def __init__(self, log, seed, roles=None, ties=None, town_map=None):
        self.log = log
        self.seed = seed
        self.rng = random.Random(seed)
        places = (town_map or {}).get("places", [])     # new kinds of places from the game manager
        self.town = (Town(make_layout(town_map["buildings"], places), layout_size(town_map), places)
                     if town_map else Town())
        self.people = populate(self.town, self.rng, roles, ties, town_map and town_map["homes"])
        self.by_name = {p.name.lower(): p for p in self.people}
        self.turn = 0
        self.last_chat = {}
        self.finished = None        # set to a reason when the run should end
        self.arrival_hooks = {}     # plan.action -> callable(person, plan)
        self.crime = None
        self.fallback_mind = ScriptedMind()
        self.pool = ThreadPoolExecutor(max_workers=self.MAX_THINKING, thread_name_prefix="mind")
        self.thinking = {}          # name -> Thought, for agents thinking right now
        self.waiting_questions = {} # name -> [(question, then)] asked while they were busy
        self.plan_wakes = {}        # name -> (turn, day, count) of an agent's plan wake-ups
        log.listeners.append(self._to_inboxes)
        for p in self.people:
            p.mind = ScriptedMind()
        self._sync_clock()
        self.log.write("event", "world", f"Millbrook wakes: a run begins with {len(self.people)} residents.",
                       seed=seed, residents=len(self.people))
        for p in self.people:
            where = f"works at the {p.workplace}" if p.workplace else "has no fixed work"
            self.log.write("event", "world",
                           f"{p.name}, a {p.trait} {p.job}, lives in {p.home} and {where}.",
                           cause="setup", person=p.name, job=p.job, trait=p.trait, look=p.look,
                           **({"backstory": p.backstory} if p.backstory else {}),
                           **({"ties": [list(t) for t in p.ties]} if p.ties else {}),
                           home=p.home, workplace=p.workplace, friends=sorted(p.friends),
                           routine=[(f"{e.minute // 60:02d}:{e.minute % 60:02d}", e.activity, e.place) for e in p.routine])

    # --- clock --------------------------------------------------------------
    @property
    def minute_total(self):
        return START_MINUTE + self.turn

    @property
    def minute_of_day(self):
        return self.minute_total % (24 * 60)

    @property
    def day(self):
        return self.minute_total // (24 * 60) + 1

    def clock_text(self):
        m = self.minute_of_day
        return f"Day {self.day} {m // 60:02d}:{m % 60:02d}"

    def _sync_clock(self):
        self.log.turn = self.turn
        self.log.clock = self.clock_text()

    # --- main step ----------------------------------------------------------
    def step(self):
        """Advance one minute. Returns False (and does nothing) while waiting for a slow thought."""
        self._collect_thoughts()
        if self.waiting_for():
            return False
        self.turn += 1
        self._sync_clock()
        m = self.minute_of_day
        if m == 0:
            self.log.write("event", "world", f"Midnight: day {self.day} begins.", cause="clock")
        elif m == DAY_START:
            self.log.write("event", "world", "The sun rises over Millbrook.", cause="clock")
        elif m == DAY_END:
            self.log.write("event", "world", "The sun sets; only lamps and windows give light now.", cause="clock")

        for p in self.living():
            self._update_goal(p)
            self._move(p)
            self._arrive(p)
        if self.crime:
            self.crime.step()
        self._chatter()
        return True

    def living(self):
        return [p for p in self.people if p.alive]

    def is_night(self):
        m = self.minute_of_day
        return not (DAY_START <= m < DAY_END)

    # --- movement -----------------------------------------------------------
    def _update_goal(self, p):
        ended = None
        if p.plan and self.turn >= p.plan.until_turn:
            self.log.write("event", p.name, (f"{p.name} is done with '{p.plan.reason}' and returns to the daily routine." if p.plan.done
                            else f"{p.name} gives up on '{p.plan.reason}' and returns to the daily routine."),
                           cause="plan expired", plan=p.plan.reason, secret=p.plan.secret)
            ended, p.plan = p.plan, None
        goal = p.goal(self.minute_of_day)
        moved_on = goal != p.current and p.current is not None and not p.plan
        if goal != p.current:
            p.current = goal
            p.asleep = False
            activity, place = goal
            p.target = p.plan.tile if p.plan and p.plan.tile else self._pick_tile(place)
            p.path = self.town.path(p.pos, p.target)
            where = "the streets" if place == "street" else place
            cause = f"plan: {p.plan.reason}" if p.plan else "routine"
            self.log.write("event", p.name, f"{p.name} heads to {where} ({activity}).",
                           cause=cause, activity=activity, place=place, target=p.target,
                           secret=bool(p.plan and p.plan.secret))
        if p.mind.acts and (ended or moved_on):
            self._wake_to_plan(p, ended, goal)

    def _pick_tile(self, place):
        if place == "street":
            return self.rng.choice(self.town.street_tiles)
        return self.rng.choice(self.town.buildings[place].tiles)

    def _move(self, p):
        if p.name in self.thinking:
            return                  # stands still while thinking
        if p.path:
            p.pos = p.path.pop(0)
        elif p.current and p.current[1] == "street" and p.pos == p.target:
            # wanderers pick a new spot once they reach one
            p.target = self._pick_tile("street")
            p.path = self.town.path(p.pos, p.target)

    def _arrive(self, p):
        if p.path or p.pos != p.target:
            return
        if p.current and p.current[0] == "sleep" and not p.asleep:
            p.asleep = True
        plan = p.plan
        if not plan or plan.done:
            return
        if plan.action == "report":
            officers = [o for o in self.people if o.job in ("officer", "detective")
                        and self.town.building_at(o.pos) is self.town.building_at(p.pos) and o is not p]
            if officers:
                officer = officers[0]
                plan.done = True
                self.say(p, [officer], f"A voice spoke to me, officer. It said: '{plan.payload}'")
                p.credibility = max(0.0, p.credibility - 0.2)
                self.log.write("think", officer.name,
                               f"{officer.name} writes it down but suspects {p.name} slept badly.",
                               source="script", reasoning="Voices are not evidence.", feeling="doubtful",
                               about=p.name, credibility=round(p.credibility, 2))
        elif plan.action == "visit":           # an agent's move: the stay starts on arrival
            plan.done = True
            plan.until_turn = self.turn + plan.payload
        elif plan.action in self.arrival_hooks:
            self.arrival_hooks[plan.action](p, plan)
        elif plan.action == "investigate":
            plan.done = True
            plan.until_turn = min(plan.until_turn, self.turn + 10)
            self.log.write("event", p.name, f"{p.name} searches the {plan.place} but finds nothing unusual.",
                           cause="whisper", place=plan.place)

    # --- perception ---------------------------------------------------------
    def can_see_pos(self, a, pos):
        if a.asleep or not a.alive:
            return False
        d = math.dist(a.pos, pos)
        if d > SIGHT_RANGE or self.town.walls_between(a.pos, pos) > 0:
            return False
        return d <= 1.5 or self.town.is_lit(pos, self.minute_of_day)

    def can_see(self, a, b):
        return a is not b and b.alive and self.can_see_pos(a, b.pos)

    def label_for(self, a, b):
        return blurred(a, b, math.dist(a.pos, b.pos), dark=self.is_night())

    def visible_to(self, a):
        seen = []
        for b in self.people:
            if self.can_see(a, b):
                seen.append((math.dist(a.pos, b.pos), self.label_for(a, b), b))
        return sorted(seen, key=lambda t: t[0])

    def hearing(self, source_pos, exclude, loudness=TALK_RANGE):
        """People who hear a sound at source_pos, with how clearly."""
        heard = []
        for p in self.people:
            if p in exclude or p.asleep or not p.alive:
                continue
            d = math.dist(source_pos, p.pos)
            effective = d + WALL_DAMPING * self.town.walls_between(source_pos, p.pos)
            if effective <= loudness:
                heard.append((p, "clear" if effective <= CLEAR_RANGE else "muffled"))
        return heard

    def say(self, speaker, listeners, line, channel="spoken"):
        overheard = self.hearing(speaker.pos, exclude=[speaker, *listeners])
        to = [l.name for l in listeners]
        clear = [p.name for p, c in overheard if c == "clear"]
        text = f"{speaker.name} tells {', '.join(to)}: \"{line}\""
        muffled = len(overheard) - len(clear)
        if clear:
            text += f" Overheard by {', '.join(clear)}."
        if muffled:
            text += f" {muffled} more hear{'s' if muffled == 1 else ''} only muffled voices."
        self.log.write("message", speaker.name, text, to=to, channel=channel, line=line,
                       place=self.town.place_name(speaker.pos),
                       overheard_by=[p.name for p, _ in overheard], overheard_clearly=clear)
        for p, clarity in overheard:
            if clarity == "clear":
                t = f"{p.name} overhears {speaker.name} say: \"{line}\""
            else:
                t = f"{p.name} hears muffled voices nearby but can't make out the words."
            self.log.write("perceive", p.name, t, how="overheard", clarity=clarity,
                           source=speaker.name if clarity == "clear" else None,
                           content=line if clarity == "clear" else None)

    # --- chatter between residents -------------------------------------------
    def _chatter(self):
        awake = [p for p in self.people if not p.asleep and p.alive and not p.arrested]
        for i, a in enumerate(awake):
            for b in awake[i + 1:]:
                if max(abs(a.pos[0] - b.pos[0]), abs(a.pos[1] - b.pos[1])) > 1:
                    continue
                if self.town.walls_between(a.pos, b.pos):
                    continue
                key = tuple(sorted((a.name, b.name)))
                if self.turn - self.last_chat.get(key, -CHAT_COOLDOWN) < CHAT_COOLDOWN:
                    continue
                friends = b.name in a.friends
                if self.rng.random() > (0.2 if friends else 0.01):
                    continue
                self.last_chat[key] = self.turn
                speaker, listener = (a, b) if self.rng.random() < 0.5 else (b, a)
                # someone with a rumor to pass on leads the talk
                if b.rumor and a.name not in b.told:
                    speaker, listener = b, a
                if a.rumor and b.name not in a.told:
                    speaker, listener = a, b
                self._converse(speaker, listener, friends)

    def _converse(self, speaker, listener, friends):
        if speaker.rumor and (listener.rumor == speaker.rumor or listener.name == speaker.rumor_from):
            speaker.told.add(listener.name)   # they already know it
        if speaker.rumor and listener.name not in speaker.told:
            speaker.told.add(listener.name)
            if speaker.rumor_from == "voice":
                line = f"I swear a voice whispered to me: '{speaker.rumor}'"
                speaker.credibility = max(0.0, speaker.credibility - 0.1)
            elif speaker.rumor_from == "own eyes":
                line = f"I saw it with my own eyes: {speaker.rumor}"
            else:
                line = f"{speaker.rumor_from} told me something: '{speaker.rumor}'"
            self.say(speaker, [listener], line)
            self._weigh_rumor(listener, speaker)
            return
        if friends:
            line = self.rng.choice(SMALL_TALK).format(work=speaker.workplace or "market")
        else:
            line = "Good day."
        self.say(speaker, [listener], line)

    def _weigh_rumor(self, listener, speaker, rumor=None):
        """Ask the listener whether to believe what the speaker told them: the speaker's rumor,
        or (from an agent's `talk`) the line itself."""
        from_voice = rumor is None and speaker.rumor_from == "voice"
        rumor = speaker.rumor if rumor is None else rumor
        if listener.rumor == rumor:
            return
        q = Question("rumor", f"{speaker.name} tells me: '{rumor}'",
                     {"believe": "believe it and pass it on", "doubt": "don't believe it"},
                     {"speaker": speaker.name, "credibility": round(speaker.credibility, 2),
                      "from_voice": from_voice, "rumor": rumor}, tools=("talk",))
        source = speaker.name

        def then(a):
            if a.choice == "believe":
                listener.rumor, listener.rumor_from, listener.told = rumor, source, set()
                if self.crime:
                    self.crime.on_news(listener, rumor)
        self.ask(listener, q, then)

    # --- perception inboxes ----------------------------------------------------------
    INBOX_SIZE = 40

    def _to_inboxes(self, e):
        """Route what each resident perceived (and what was said to them) into their inbox."""
        if e["kind"] == "perceive":
            if e.get("clarity") == "muffled" and e.get("how") == "overheard":
                return  # muffled chatter carries nothing to think about
            self._deliver(e["who"], e, e.get("how", "perceived"), e["text"])
        elif e["kind"] == "message":
            for name in e.get("to", []):
                self._deliver(name, e, "told", f"{e['who']} tells you: \"{e.get('line', e['text'])}\"")
        elif e["kind"] in ("event", "think"):
            for name, how in self._concerns(e):
                self._deliver(name, e, how, e["text"], secret=bool(e.get("secret")))

    def _concerns(self, e):
        """Agents an event or a scripted thought is about, so they learn their own results:
        what they did and found (an examined body, a search), being arrested or released, and,
        for the police, the case news. Routine comings and goings and a mind's own thoughts
        (which it already knows) are left out. Only agents' inboxes are filled."""
        cause, who = str(e.get("cause", "")), e["who"]
        out = []
        if e["kind"] == "think":
            if e.get("source") == "script" and "question" not in e:   # code's reflexes, not a mind's answer
                out.append((who, "did"))
            if who == "police":                                       # the case's suspects, as scored by code
                out += [(p.name, "learned") for p in self.people if p.job in ("officer", "detective")]
        elif cause not in ("routine", "plan expired", "setup", "clock", "sound") and not cause.startswith("plan:"):
            if who.lower() in self.by_name:
                out.append((who, "did"))
            if cause == "arrest" and e.get("suspect"):
                out.append((e["suspect"], "happened"))
            elif cause == "released":
                m = re.match(r"The police release (\w+):", e["text"])
                if m:
                    out.append((m.group(1), "happened"))
            if cause in POLICE_NEWS_CAUSES:
                out += [(p.name, "learned") for p in self.people if p.job in ("officer", "detective")]
        seen, agents = set(), []
        for name, how in out:
            p = self.by_name.get(name.lower())
            if p and p.mind.acts and p.name not in seen:
                seen.add(p.name)
                agents.append((p.name, how))
        return agents

    def _deliver(self, name, e, how, text, secret=False):
        p = self.by_name.get(name.lower())
        if not p or not p.alive:
            return
        p.inbox.append({"turn": e["turn"], "clock": e["clock"], "how": how, "text": text,
                        **({"secret": True} if secret else {})})
        if len(p.inbox) > self.INBOX_SIZE:
            p.inbox.pop(0)
            p.inbox_lost += 1

    # --- minds --------------------------------------------------------------------
    MAX_THINKING = 3          # agents thinking at the same time; the rest wait their turn
    MAX_THINK_TURNS = 15      # the world waits for a thought older than this many minutes

    def ask(self, p, q, then=None):
        """Ask a resident's mind a question, then call then(answer).

        A quick mind (the script, d3) answers at once. A slow mind (a Claude agent) thinks
        in the background while the town goes on; the resident stands still meanwhile, and
        then() runs when the answer arrives. A question for someone already thinking waits
        until they finish (a newer question of the same kind replaces an older one)."""
        mind = p.mind or self.fallback_mind
        if getattr(mind, "slow", False):
            if p.name in self.thinking:
                queue = self.waiting_questions.setdefault(p.name, [])
                queue[:] = [(qq, tt) for qq, tt in queue if qq.kind != q.kind] + [(q, then)]
                return None
            first = mind.first(p, q, self)          # code first (a D3Mind keeps its plan, or picks Claude)
            if isinstance(first, Answer):
                return self._settle(p, q, then, CODE, first)
            return self._think(p, q, then, first or mind)
        try:
            a = mind.decide(p, q, self)
            self._check(a, q)
        except Exception as e:  # a model call failed or answered nonsense: the character falls back to its script
            return self._fallback(p, q, then, mind, e)
        return self._settle(p, q, then, mind, a)

    def _think(self, p, q, then, mind):
        """Start a slow mind on a question in the background."""
        try:
            work, entries = mind.begin(p, q, self)
        except Exception as e:
            return self._fallback(p, q, then, mind, e)
        self.thinking[p.name] = Thought(p, q, then, mind, self.pool.submit(work), entries, self.turn)
        return None

    @staticmethod
    def _check(a, q):
        if a.choice not in q.options and not (a.action and a.choice in q.tools):
            raise ValueError(f"chose '{a.choice}', which is not one of {sorted(q.options)}")

    def _fallback(self, p, q, then, mind, e):
        self.log.write("error", p.name, f"{p.name}'s mind failed on a {q.kind} question; scripted rules decide instead.",
                       error=f"{type(e).__name__}: {e}", fallback="script", mind=mind.source,
                       **({"secret": True} if q.secret else {}))
        return self._settle(p, q, then, self.fallback_mind, self.fallback_mind.decide(p, q, self))

    def _settle(self, p, q, then, mind, a):
        if a.thought:
            self.log.write("think", p.name, a.thought, source=mind.source, reasoning=a.reasoning,
                           feeling=a.feeling, question=q.kind, choice=a.choice,
                           **({"action": a.action} if a.action else {}),
                           **({"secret": True} if q.secret else {}))
        for talk in a.talks:
            self.agent_talk(p, talk, q.secret)
        if a.choice == "move" and a.action:
            self.agent_move(p, a.action, q.secret)
            return a
        if then:
            then(a)
        return a

    def _collect_thoughts(self):
        """Apply the answers of agents that finished thinking (on the main thread)."""
        for name, t in list(self.thinking.items()):
            if not t.future.done():
                continue
            del self.thinking[name]
            for kind, who, text, details in t.entries:   # what the agent did while thinking
                self.log.write(kind, who, text, **details)
            if not t.person.alive or t.person.arrested:
                continue
            try:
                a = t.future.result()
                if not isinstance(a, HandOff):
                    self._check(a, t.q)
            except Exception as e:
                self._fallback(t.person, t.q, t.then, t.mind, e)
            else:
                if isinstance(a, HandOff):           # d3 was unsure: the same question goes to Claude
                    self._think(t.person, t.q, t.then, a.mind)
                    if name in self.thinking:
                        continue                     # questions asked meanwhile wait for that answer
                else:
                    self._settle(t.person, t.q, t.then, t.mind, a)
            queued = self.waiting_questions.pop(name, [])
            if queued:
                q, then = queued.pop(0)
                if queued:
                    self.waiting_questions[name] = queued
                self.ask(t.person, q, then)

    def waiting_for(self):
        """Residents whose thinking has taken so long that the world waits for them."""
        return [t.person for t in self.thinking.values() if self.turn - t.turn >= self.MAX_THINK_TURNS]

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    # --- agents: when they plan, and what their tools may do ------------------------
    def _wake_to_plan(self, p, ended, goal):
        """An agent's plan ended, or its routine moves on: let it choose what to do next.

        Code filters out moments with nothing to decide: going to bed, being held, already
        thinking, a routine step with nothing new perceived since the last thought, and
        anything beyond PLAN_WAKES_PER_DAY or sooner than PLAN_WAKE_GAP after the last one."""
        activity, place = goal
        if activity == "sleep" or p.asleep or p.arrested or not p.alive or p.name in self.thinking:
            return
        if not ended and not p.inbox:
            return
        if not self._may_wake(p):
            return
        where = "the streets" if place == "street" else place
        habit = f"By habit you would now {activity} ({where})."
        if ended:
            situation = f"You are {'done with' if ended.done else 'giving up on'} '{ended.reason}'. {habit}"
        else:
            situation = f"Your day moves on. {habit}"
        q = Question("plan", situation + " What do you do next?",
                     {"routine": f"follow your routine: {activity} ({where})"},
                     {"activity": activity, "place": place},
                     secret=bool(self.crime and p is self.crime.murderer), tools=("move", "talk"))
        self.ask(p, q)

    def _reachable(self, start):
        """Every tile someone at start can walk to (the same steps as Town.path)."""
        town, seen = self.town, {tuple(start)}
        queue = deque(seen)
        while queue:
            x, y = queue.popleft()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (x + dx, y + dy)
                    if nxt in seen or not town.walkable(nxt):
                        continue
                    if dx and dy and not (town.walkable((x + dx, y)) and town.walkable((x, y + dy))):
                        continue
                    seen.add(nxt)
                    queue.append(nxt)
        return seen

    def _street_near(self, b, reach):
        """The reachable street tile closest to a building's door (or its middle, for the Market)."""
        spot = b.door or (b.x + b.w // 2, b.y + b.h // 2)
        tiles = [t for t in self.town.street_tiles if math.dist(t, spot) <= 4 and t in reach]
        return min(tiles, key=lambda t: (math.dist(t, spot), t)) if tiles else None

    def action_context(self, p):
        """What an agent's tools may check against, taken on the main thread (the tools run in
        a worker thread while the agent stands still). The world checks again when applying."""
        reach = self._reachable(p.pos)
        places = {}
        for name, b in self.town.buildings.items():
            places[name.lower()] = (name, any(t in reach for t in b.tiles))
            places[f"street near {name}".lower()] = (f"street near {name}", self._street_near(b, reach) is not None)
        places["street"] = ("street", any(t in reach for t in self.town.street_tiles))
        nearby = {}                # what the agent can call them -> (label, name, awake)
        for d, label, other in self.visible_to(p):
            if self._in_talk_range(p, other):
                nearby.setdefault(_label_key(label), (label, other.name, not other.asleep))
        return {"places": places, "arrested": p.arrested, "home": p.home, "here": self.town.place_name(p.pos),
                "nearby": nearby}

    def _in_talk_range(self, a, b, slack=0.0):
        return math.dist(a.pos, b.pos) <= TALK_TO_RANGE + slack and not self.town.walls_between(a.pos, b.pos)

    def agent_talk(self, p, talk, secret=False):
        """Apply an accepted `talk`: check again (the listener may have walked off or fallen
        asleep), then speak through say(), so overhearing and walls apply as for anyone."""
        listener = self.by_name[talk["to"].lower()]
        why = None
        if not p.alive:
            return
        if not listener.alive:
            why = f"{talk['label']} is dead"
        elif listener.asleep:
            why = f"{talk['label']} fell asleep"
        elif not self._in_talk_range(p, listener, slack=1.0):
            why = f"{talk['label']} walked out of earshot while you were thinking"
        if why:
            self.log.write("tool", p.name, f"{p.name} calls talk('{talk['label']}'): refused, {why}.",
                           tool="talk", args=talk, accepted=False, refusal=why, applied=True,
                           **({"secret": True} if secret else {}))
            return
        self.say(p, [listener], talk["line"])
        self._deliver(p.name, {"turn": self.turn, "clock": self.clock_text()}, "said",
                      f"You tell {talk['label']}: \"{talk['line']}\"")
        if listener.mind.acts:
            self._wake_spoken_to(listener, p, talk["line"])
        elif talk["news"]:
            self._weigh_rumor(listener, p, rumor=talk["line"])

    def _wake_spoken_to(self, p, speaker, line):
        """An agent who is spoken to by another agent may answer (within the wake-up budget);
        otherwise the words wait in its inbox for its next thought."""
        if p.asleep or p.arrested or not self._may_wake(p):
            return
        activity, place = p.goal(self.minute_of_day)
        where = "the streets" if place == "street" else place
        q = Question("spoken_to", f"{self.label_for(p, speaker)} just said to you: \"{line}\" What do you do?",
                     {"carry_on": f"carry on with what you were doing: {activity} ({where})"},
                     {"speaker": speaker.name, "line": line},
                     secret=bool(self.crime and p is self.crime.murderer), tools=("move", "talk"))
        self.ask(p, q)

    def keeps_secrets(self, p):
        """The murderer's mind is secret whatever it is asked: its wake-ups, prompts and memories."""
        return bool(self.crime and p is self.crime.murderer)

    def _may_wake(self, p):
        """The wake-up budget for plans and conversation: one per PLAN_WAKE_GAP turns, and at
        most PLAN_WAKES_PER_DAY per game day. Records the wake-up when it is allowed."""
        last, day, count = self.plan_wakes.get(p.name, (-10 ** 9, self.day, 0))
        if day != self.day:
            count = 0
        if self.turn - last < PLAN_WAKE_GAP or count >= PLAN_WAKES_PER_DAY:
            return False
        self.plan_wakes[p.name] = (self.turn, self.day, count + 1)
        return True

    def agent_move(self, p, action, secret=False):
        """Apply an accepted `move`, checking again: things may have changed while the agent thought."""
        name, why, tile = action["place"], None, None
        if not p.alive:
            return
        if p.arrested:
            why = "you are held in a cell at the Police Station and cannot leave"
        elif name.startswith("street near "):
            tile = self._street_near(self.town.buildings[name.removeprefix("street near ")], self._reachable(p.pos))
            why = None if tile else f"there is no way to get to {name} from here"
        if why:
            self.log.write("tool", p.name, f"{p.name} calls move('{name}'): refused, {why}.",
                           tool="move", args=action, accepted=False, refusal=why, applied=True,
                           **({"secret": True} if secret else {}))
            return
        if name == "street":
            plan = Plan(action["activity"], "street", self.turn + action["minutes"], action["reason"],
                        done=True, secret=secret)   # wandering has no arrival: it is done when the time is up
        else:
            plan = Plan(action["activity"], name, self.turn + MOVE_PATIENCE + action["minutes"], action["reason"],
                        action="visit", payload=action["minutes"], tile=tile, secret=secret)
        self._set_plan(p, plan)

    # --- the ghost ------------------------------------------------------------
    def whisper(self, target, text):
        self.log.write("person", "ghost", f"The ghost whispers to {target.name}: \"{text}\"",
                       action="whisper", to=target.name, content=text)
        if not target.alive:
            self.log.write("event", "world", f"{target.name} is dead; the whisper falls on no ears.",
                           cause="whisper to the dead")
            return
        if target.asleep:
            self.log.write("perceive", target.name, f"{target.name} stirs in their sleep, half-dreaming a voice.",
                           how="whispered", source="ghost", asleep=True, content=None)
            self.log.write("think", target.name, f"{target.name} will remember only a strange dream.",
                           source="script", reasoning="asleep when the voice came", feeling="restless")
            return
        self.log.write("perceive", target.name, f"{target.name} hears a voice from nowhere: \"{text}\"",
                       how="whispered", source="ghost", content=text)
        place = self._mentioned_place(text)
        options = {"ignore": "dismiss it", "believe": "believe it and tell friends",
                   "hide": "hurry home and hide for an hour", "wander": "look around for whoever spoke"}
        if target.job not in ("officer", "detective"):
            options["report"] = "go and tell the police"
        if place:
            options["investigate"] = f"go and see what is at the {place}"
        q = Question("whisper", f"A voice from nowhere whispers to me: '{text}'", options, {"text": text, "place": place},
                     tools=("talk",))
        self.ask(target, q, lambda a: self._on_whisper(target, a.choice, text, place))

    def _on_whisper(self, target, choice, text, place):
        if choice == "believe":
            target.rumor, target.rumor_from, target.told = text, "voice", set()
        elif choice == "hide":
            self._set_plan(target, Plan("hide", target.home, self.turn + 60, "hide at home after hearing a voice"))
        elif choice == "report":
            self._set_plan(target, Plan("report", "Police Station", self.turn + 90,
                                        "report the voice to the police", action="report", payload=text))
        elif choice == "investigate":
            self._set_plan(target, Plan("investigate", place, self.turn + 60,
                                        f"see what is at the {place}", action="investigate"))
        elif choice == "wander":
            self._set_plan(target, Plan("wander", "street", self.turn + 30, "look for the source of the voice"))

    def _mentioned_place(self, text):
        low = text.lower()
        for name, b in self.town.buildings.items():
            if b.place:     # a new place: its full name, or a word only it has ("church" in "Old Church")
                if name.lower() in low or any(re.search(rf"\b{re.escape(w)}\b", low) for w in self._place_words(name)):
                    return name
                continue
            words = [name.lower(), name.split()[0].lower()]
            if any(w in low for w in words if w not in ("house", "town")):
                return name
        return None

    def _place_words(self, name):
        others = {w for n in self.town.buildings if n != name for w in n.lower().split()}
        common = {"old", "new", "the", "saint", "little", "great", "north", "south", "east", "west",
                  "upper", "lower", "house", "town", "hall", "home"} | {n.lower() for n in NAMES}
        return [w for w in re.findall(r"[a-z]+", name.lower()) if len(w) >= 4 and w not in common | others]

    def _set_plan(self, p, plan):
        p.plan = plan
        p.current = None  # force the goal to be recomputed next turn
