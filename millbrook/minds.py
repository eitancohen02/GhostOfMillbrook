"""Minds: what a resident decides, kept apart from what the world allows.

At each decision point the world asks the resident's mind a Question: a short situation,
a set of named options, and facts. The mind answers with one option plus a thought, a
feeling and its reasoning (the lab's `think` entry). Code then applies the option's
effect and judges whether it works, so a mind can only choose, never cheat.

ScriptedMind holds the prelab rules (by personality trait). In the lab, a D3Mind or a
ClaudeMind answers the same questions, and a character switches mind with one line:
    person.mind = ClaudeMind(...)
A D3Mind (d3_mind.py) settles what it can by code or with d3 and hands the rest to a
ClaudeMind: its work() returns a HandOff, and the world starts the Claude mind next.
The question kinds and their options are listed in QUESTION_KINDS below.
"""

import math
from dataclasses import dataclass, field

POLICE = ("officer", "detective")

QUESTION_KINDS = {
    "whisper": "a voice from nowhere spoke to me: ignore, believe, hide, report, investigate, wander",
    "rumor": "someone told me a story: believe, doubt",
    "noise": "I heard a scream or a shot: investigate, hide, ignore",
    "body": "I found a body: report, flee",
    "news": "I learned of a murder and remember someone out that night: report, keep_quiet",
    "weapon": "(murderer) get a weapon: take:<n>, wait",
    "hunt": "(murderer) tonight's victim: hunt:<name>, stay_home",
    "arrest": "(investigator) the clues so far: arrest:<name>, wait",
    "plan": "(agents) my plan ended or my day moves on: routine, or the move tool",
    "spoken_to": "(agents) someone spoke to me: carry_on, or the move tool (talk back with the talk tool)",
}


@dataclass
class Question:
    kind: str              # one of QUESTION_KINDS
    situation: str         # one or two sentences, from the resident's point of view
    options: dict          # option key -> what it means
    facts: dict = field(default_factory=dict)
    secret: bool = False   # the murderer's own thoughts stay hidden from the person
    tools: tuple = ()      # action tools a mind that can act may use: "move" (instead of an option), "talk"


@dataclass
class Answer:
    choice: str
    thought: str = ""      # one sentence for the log; empty means nothing worth logging
    feeling: str = ""
    reasoning: str = ""
    action: dict = None    # a checked tool call that replaces the option (choice is then the tool's name)
    talks: list = field(default_factory=list)   # checked `talk` calls: dicts with to, line, news


@dataclass
class Thought:
    """A slow mind at work: the world applies `then` when `future` is done."""
    person: object
    q: Question
    then: object
    mind: object
    future: object
    entries: list          # log entries (kind, who, text, details) to write when it finishes
    turn: int              # when it started


@dataclass
class HandOff:
    """What a slow mind's work() returns to pass the same Question on to another mind."""
    mind: object
    why: str = ""


class Mind:
    source = "mind"        # shown in the log's `think` entries
    slow = False           # slow minds think in the background: begin() instead of decide()
    acts = False           # minds that act through tools (move, ...) are also woken to plan their day

    def first(self, me, q, world):
        """For slow minds, on the main thread before begin(): an Answer settled by code at once,
        another mind to ask instead, or None to think as usual."""
        return None

    def decide(self, me, q, world):
        raise NotImplementedError

    def begin(self, me, q, world):
        """For slow minds, on the main thread: return (work, entries). work() runs in a thread
        and returns an Answer; entries collects log entries to write when it is done."""
        raise NotImplementedError


class ScriptedMind(Mind):
    """The prelab rules: each personality trait reacts the same way every time."""
    source = "script"

    def decide(self, me, q, world):
        return getattr(self, "_" + q.kind)(me, q, world)

    def _whisper(self, me, q, world):
        trait, police = me.trait, me.job in POLICE
        if trait == "skeptical":
            return Answer("ignore", f"{me.name} shrugs the voice off as tiredness.", "annoyed", "voices are not real")
        if trait == "credulous":
            return Answer("believe", f"{me.name} believes the voice and wants to tell friends.", "excited",
                          "the voice must know something")
        if trait == "nervous":
            return Answer("hide", f"{me.name} is frightened and hurries home.", "afraid",
                          "something unnatural is happening")
        if trait == "dutiful":
            if police:
                return Answer("ignore", f"{me.name}, an officer, makes a note of the voice and keeps working.",
                              "unsettled", "duty first")
            return Answer("report", f"{me.name} decides the police should know about this.", "worried",
                          "it is my duty to report strange things")
        place = q.facts.get("place")
        if place:
            return Answer("investigate", f"{me.name} wants to see what is at the {place}.", "curious",
                          f"the voice mentioned the {place}")
        return Answer("wander", f"{me.name} wanders off looking for whoever spoke.", "curious",
                      "there must be someone hiding nearby")

    def _rumor(self, me, q, world):
        speaker, cred, from_voice = q.facts["speaker"], q.facts["credibility"], q.facts["from_voice"]
        if me.trait == "skeptical" or cred < 0.5:
            verdict = "wonders if they are losing their mind" if from_voice else "dismisses it as idle gossip"
            return Answer("doubt", f"{me.name} doesn't believe {speaker} and {verdict}.", "uneasy",
                          f"trait {me.trait}, {speaker}'s credibility {cred:.2f}")
        return Answer("believe", f"{me.name} believes {speaker} and will pass the story on.", "intrigued",
                      f"trusts {speaker} (credibility {cred:.2f})")

    def _noise(self, me, q, world):
        what = q.facts["sound"]
        if me.trait in ("curious", "dutiful") or me.job in POLICE:
            if "investigate" in q.options:
                return Answer("investigate", f"{me.name} goes to see what happened.", "alarmed",
                              f"{what} means someone needs help")
            return Answer("ignore", f"{me.name} listens hard, but can't tell where it came from.", "alarmed",
                          "too far to tell")
        if me.trait == "nervous":
            return Answer("hide", f"{me.name} locks the door and hides.", "afraid", "it is not safe out there")
        return Answer("ignore", f"{me.name} tells themself it was just drunks from the tavern.", "uneasy",
                      "nothing ever happens here")

    def _body(self, me, q, world):
        reason = f"{q.facts['victim']} is dead, someone did this"
        if me.trait == "nervous":
            return Answer("flee", f"{me.name} is horrified and runs home.", "horrified", reason)
        return Answer("report", f"{me.name} is horrified.", "horrified", reason)

    def _news(self, me, q, world):
        label = q.facts["label"]
        if me.trait == "nervous":
            return Answer("keep_quiet", "", "afraid", "better not to get involved")
        return Answer("report", f"{me.name} remembers seeing {label} out that night.", "anxious",
                      "it might matter to the police")

    def _weapon(self, me, q, world):
        takes = [k for k in q.options if k.startswith("take:")]
        if not takes:
            return Answer("wait")
        best = min(takes, key=lambda k: q.facts["distances"][k])
        item = q.options[best]
        return Answer(best, f"{me.name} decides to take {item}.", "cold",
                      f"needs a weapon; {me.name} {q.facts['motive']}")

    def _hunt(self, me, q, world):
        target = q.facts.get("target")
        hunts = [k for k in q.options if k.startswith("hunt:")]
        if not hunts:
            return Answer("stay_home")
        choice = f"hunt:{target}" if f"hunt:{target}" in hunts else min(hunts, key=lambda k: q.facts["distances"][k])
        name = choice.split(":", 1)[1]
        return Answer(choice, f"{me.name} slips out into the night, looking for {name}.", "tense",
                      f"{name} is the one tonight")

    def _plan(self, me, q, world):
        return Answer("routine")

    def _spoken_to(self, me, q, world):
        return Answer("carry_on")

    def _arrest(self, me, q, world):
        scores = q.facts["scores"]
        if not scores:
            return Answer("wait")
        best = max(scores.values())
        top = [n for n, s in scores.items() if s == best]
        if len(top) == 1 and best >= 2:
            return Answer(f"arrest:{top[0]}", f"{me.name} sets out to arrest {top[0]}.", "resolute",
                          q.facts.get("why", ""))
        return Answer("wait")


def nearest_first(me, people, limit=6):
    return sorted(people, key=lambda p: math.dist(p.pos, me.pos))[:limit]
