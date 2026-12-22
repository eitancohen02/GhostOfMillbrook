"""D3Mind: a main character who asks the small, fast d3 model first and Claude only when needed.

Each Question goes through three steps (the user's rule for main characters other than
the detective and the killer):
1. Code first: a `plan` question with nothing new perceived since the last look keeps the
   routine, with no model at all.
2. d3 (a local decision model through Ollama, about 1.3 s) for questions with a short fixed
   option list that need no tool: whisper, rumor, noise, body, news, and for `plan` the
   check "does anything I perceived interrupt my plan?". When d3 is confident (see
   THRESHOLD) its answer stands.
3. Claude (a ClaudeMind) when d3 is unsure, when the plan is interrupted (it must choose
   where to go), for open-ended questions (`spoken_to`: what to say) and when Ollama fails.

d3 runs in the background like any slow mind (begin/work in a worker thread); when it is
unsure its work() returns a HandOff and the world starts the Claude mind on the same
Question. Each d3 decision is logged as `decide` (options, probabilities, confidence, and
whether Claude was woken); code decisions are logged as `decide` with by="code".
"""

import math
import threading
import time

import ollama

from .minds import Answer, HandOff, Mind

MODEL = "d3:2b"
TIMEOUT_S = 60           # a cold start loads 3 GB from disk
KEEP_ALIVE = "10m"       # keep the model loaded between questions
THRESHOLD = 0.5          # d3's confidence (1 - normalized entropy) needed to skip Claude
D3_KINDS = ("whisper", "rumor", "noise", "body", "news")   # fixed options, no tool needed
RECENT = 8               # perceptions shown to d3

_lock = threading.Lock()  # one d3 call at a time: the machine has little memory


def confidence(probabilities):
    """1 - normalized entropy, the same measure d3 reports for choice questions."""
    ps = [p for p in probabilities if p > 0]
    if len(probabilities) < 2:
        return 1.0
    return 1 - (-sum(p * math.log(p) for p in ps) / math.log(len(probabilities)))


class D3Mind(Mind):
    source = "d3"
    slow = True            # d3 takes a second or more: it thinks in the background too
    acts = True            # woken to plan its day (the interrupt check), and Claude may move and talk
    down = None            # set when Ollama cannot be reached: every question then goes to Claude

    def __init__(self, claude, model=MODEL, threshold=THRESHOLD):
        self.claude, self.model, self.threshold = claude, model, threshold
        self.checked = -1  # turn of the last look at the inbox (by d3); Claude empties the inbox itself

    def first(self, me, q, world):
        """On the main thread: settle by code, or pick Claude, before any d3 call."""
        if q.kind == "plan" and not self._new(me):
            secret = {"secret": True} if q.secret else {}
            world.log.write("decide", me.name, f"{me.name} keeps to the routine: nothing new since the last thought.",
                            by="code", question=q.kind, choice="routine", woke_claude=False, **secret)
            return Answer("routine")
        if self.down or (q.kind not in D3_KINDS and q.kind != "plan"):
            return self.claude
        return None

    def _new(self, me):
        return [i for i in me.inbox if i["turn"] is None or i["turn"] > self.checked]

    def begin(self, me, q, world):
        """On the main thread: the state d3 sees. work() asks d3 in a worker thread."""
        secret = {"secret": True} if q.secret else {}
        recent = [i["text"] for i in me.inbox[-RECENT:]]
        self.checked = world.turn
        state = {"me": f"{me.name}, a {me.trait} {me.job}", "time": world.clock_text(),
                 "place": world.town.place_name(me.pos),
                 "recently perceived": recent or ["nothing unusual"]}
        if q.kind == "plan":
            habit = q.options["routine"].removeprefix("follow your routine: ")
            question = {"type": "noul",
                        "instructions": f"{me.name} is about to {habit}. Did {me.name} perceive anything that "
                                        f"should make a {me.trait} {me.job} stop and choose something else to do?",
                        "criteria": {"true": "yes, something perceived matters enough to change plans",
                                     "false": "no, nothing important: carry on with the routine"}}
        else:
            facts = {k: v for k, v in q.facts.items() if v is not None and k != "rumor"}
            if facts:
                state["facts"] = facts
            question = {"type": "choice",
                        "instructions": f"{me.name} thinks: \"{q.situation}\" What does {me.name}, being {me.trait}, "
                                        f"do now?",
                        "criteria": dict(q.options)}
        entries = []

        def log(text, **details):
            entries.append(("decide", me.name, text, dict(by="d3", model=self.model, question=q.kind, **details, **secret)))

        def work():   # in a worker thread: no world or log access here
            start = time.monotonic()
            try:
                with _lock:
                    reply = ollama.Client(timeout=TIMEOUT_S).systemone(
                        model=self.model, state=state, questions={"q": question}, keep_alive=KEEP_ALIVE)
                answer = reply.answers["q"]
            except Exception as e:
                if isinstance(e, ConnectionError):
                    D3Mind.down = str(e)
                entries.append(("error", me.name, f"{me.name}'s d3 mind failed on a {q.kind} question; Claude decides instead.",
                                dict(error=f"{type(e).__name__}: {e}", fallback="claude", mind=self.source, **secret)))
                return HandOff(self.claude, "d3 failed")
            ms = round((time.monotonic() - start) * 1000)
            if q.kind == "plan":
                p = answer.noul
                probs = {"interrupt": round(p, 3), "routine": round(1 - p, 3)}
                conf = confidence([p, 1 - p])
                choice = "interrupt" if p >= 0.5 else "routine"
            else:
                probs = {k: round(v, 3) for k, v in answer.probabilities.items()}
                conf, choice = answer.confidence, answer.choice
            sure = conf >= self.threshold
            wake = not sure or choice == "interrupt" or (q.kind != "plan" and choice not in q.options)
            why = ("d3 is unsure" if not sure else "the plan is interrupted" if choice == "interrupt"
                   else "d3 chose no valid option" if wake else "")
            text = (f"{me.name} asks d3 about the {q.kind}: {choice} ({probs.get(choice, 0):.0%}, "
                    f"confidence {conf:.2f})" + (f"; {why}, so Claude is woken." if wake else "."))
            log(text, options=list(q.options), situation=q.situation, choice=choice, probabilities=probs,
                confidence=round(conf, 3), threshold=self.threshold, woke_claude=wake,
                **({"why": why} if wake else {}), duration_ms=ms, state=state)
            if wake:
                return HandOff(self.claude, why)
            if q.kind == "plan":
                return Answer("routine")
            return Answer(choice, f"{me.name} decides: {q.options[choice]}.", "",
                          f"d3, confidence {conf:.2f}")
        return work, entries
