"""ClaudeMind: a resident whose choices are made by a Claude agent (Claude Agent SDK).

Each time the world asks this resident a Question, the agent is woken with who they are,
where they are, what they perceived since they last thought (their inbox) and the
question. It answers through `choose`, which the world checks: an option that does not
exist is refused, and the agent may try again. Some questions (an ended plan, a new part
of the day) also offer `move`: go to a place and stay a while, which the world checks
(the place exists, can be reached, the agent is not held in a cell) and turns into a Plan.
Many questions offer `talk`: say a line to someone near enough (no wall between, awake).
The world speaks it through World.say, so others may overhear; a scripted listener weighs
it like a rumor when it is news, and an agent listener gets it in its inbox. Words are
only words: they never change what is true.
Code still decides what is true; the agent only decides what the character tries.

Logged per wake-up: `wake` (why, and the inbox), `tool` (each choose call, accepted or
refused), `model` (time, tokens, estimated cost) and, through world.ask, `think`.
Uses the Claude Code subscription login: never set ANTHROPIC_API_KEY.
"""

import asyncio

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock,
                              create_sdk_mcp_server, query, tool)

from .minds import Answer, Mind
from .world import STAY_MINUTES, TALKS_PER_WAKE, check_move, check_talk

MODEL = "claude-haiku-5-5"
TIMEOUT_S = 90
INBOX_LINES = 15        # the most recent perceptions that go into the prompt

SYSTEM = """You are {name}, the {job} of Millbrook, a small town. You are {trait}.
You live in {home}{work}. You look like {look}.{story}
You only know what you have perceived yourself. Stay in character.
Whenever you are asked what to do, decide by calling exactly one deciding tool, once:
`choose` with one of the option keys you are given, or `move` when it is offered. Before
that, when `talk` is offered, you may say something to someone near you (at most twice).
Others hear your words and decide for themselves whether to believe them. If a tool
refuses, read why and try again. Keep `thought` to one short sentence in the third
person, starting with your name (it is shown to others watching the town)."""

THOUGHT = {"thought": {"type": "string", "description": "one short sentence, third person, starting with your name"},
           "feeling": {"type": "string", "description": "one word"},
           "reasoning": {"type": "string", "description": "why, in a few words"}}


def run_agent(prompt, options, timeout=TIMEOUT_S):
    """Run one agent session to the end; return (ResultMessage, the text it said)."""
    async def go():
        result, said = None, ""

        async def stream():   # in-process tools need streaming input
            yield {"type": "user", "message": {"role": "user", "content": prompt}}

        async for m in query(prompt=stream(), options=options):
            if isinstance(m, AssistantMessage):
                said += "".join(b.text for b in m.content if isinstance(b, TextBlock))
            elif isinstance(m, ResultMessage):
                result = m
        if result is None:
            raise RuntimeError("no result from the agent")
        return result, said
    return asyncio.run(asyncio.wait_for(go(), timeout))


def usage_details(result):
    """The `model` log fields for a finished session."""
    usage = result.usage or {}
    return dict(duration_ms=result.duration_ms, duration_api_ms=result.duration_api_ms, turns=result.num_turns,
                input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                cache_read_tokens=usage.get("cache_read_input_tokens"),
                cache_write_tokens=usage.get("cache_creation_input_tokens"),
                estimated_cost_usd=result.total_cost_usd, is_error=result.is_error)


TIE_WORDS = {"rival": "{o} is your rival", "debt": "you owe {o} money", "owed": "{o} owes you money",
             "old_love": "{o} is your old love"}


def ties_text(me):
    parts = [TIE_WORDS[k].format(o=other) + (f" ({note})" if note else "") for k, other, note in me.ties]
    if me.friends:
        parts.insert(0, "friends: " + ", ".join(sorted(me.friends)))
    return ("\nYour ties: " + "; ".join(parts) + ".") if parts else ""


class ClaudeMind(Mind):
    source = "claude"

    def __init__(self, model=MODEL):
        self.model = model

    slow = True             # thinks in the background; the town keeps going
    acts = True             # uses action tools (move), and is woken to plan its day

    def begin(self, me, q, world):
        """On the main thread: read the inbox, log the wake-up, and build the session.
        Returns (work, entries): work() runs in a thread; entries are logged when it is done."""
        inbox = me.read_inbox(world.turn)
        secret = {"secret": True} if q.secret or world.keeps_secrets(me) or any(i.get("secret") for i in inbox) else {}
        seen = [f"[{i['clock'].split(' ', 2)[-1] or 'earlier'}] {i['text']}" for i in inbox[-INBOX_LINES:]]
        world.log.write("wake", me.name, f"{me.name} is woken to decide: {q.situation}",
                        reason=q.kind, mind=self.source, model=self.model, inbox_items=len(inbox), inbox=seen, **secret)
        ctx = world.action_context(me) if q.tools else None   # snapshot for the tools' checks
        prompt = self._prompt(me, q, world, seen, ctx)
        system = SYSTEM.format(name=me.name, job=me.job, trait=me.trait, home=me.home, look=me.look,
                               story=(f"\nYour story: {me.backstory}" if me.backstory else "") + ties_text(me),
                               work=f" and work at the {me.workplace}" if me.workplace else "")
        entries, picked, action, talks = [], {}, {}, []

        def answer(name, args, ok, why, shown):
            entries.append(("tool", me.name, f"{me.name} calls {name}('{shown}')" + ("" if ok else f": refused, {why}."),
                            dict(tool=name, args=args, accepted=ok, refusal=why, question=q.kind, **secret)))
            if not ok:
                return {"content": [{"type": "text", "text": f"Refused: {why}. Try again."}], "is_error": True}
            return {"content": [{"type": "text", "text": "Done."}]}

        @tool("choose", "Decide what you do now: pick one option key and explain briefly.",
              {"type": "object",
               "properties": {"option": {"type": "string", "enum": list(q.options), "description": "one of the option keys"},
                              **THOUGHT},
               "required": ["option", "thought", "feeling", "reasoning"]})
        async def choose(args):
            option = str(args.get("option", ""))
            ok = option in q.options and not picked
            why = None if ok else ("you already decided" if picked else f"'{option}' is not one of {sorted(q.options)}")
            if ok:
                picked.update(args)
            return answer("choose", args, ok, why, option)

        @tool("move", "Instead of an option: go to a place and stay there a while (this ends your turn to decide).",
              {"type": "object",
               "properties": {
                   "place": {"type": "string", "description": "a building (e.g. 'Tavern', 'House 3'), "
                             "'street near <building>', 'street' to wander, or 'home'"},
                   "minutes": {"type": "integer", "description": f"how long to stay once there, "
                               f"{STAY_MINUTES[0]}-{STAY_MINUTES[1]}"},
                   "activity": {"type": "string", "description": "what you do there, one to three words"},
                   "reason": {"type": "string", "description": "your goal, a few words (others may see it)"},
                   **THOUGHT},
               "required": ["place", "minutes", "activity", "reason", "thought", "feeling", "reasoning"]})
        async def move(args):
            ok, why, act = check_move(ctx, args)   # reads only the snapshot: safe in this thread
            if ok and picked:
                ok, why = False, "you already decided"
            if ok:
                picked.update(args, option="move")
                action.update(act)
            return answer("move", args, ok, why, args.get("place", ""))

        @tool("talk", f"Say one line to someone near you (at most {TALKS_PER_WAKE} per decision). Then still decide.",
              {"type": "object",
               "properties": {
                   "to": {"type": "string", "description": "who: a name, or a description as you see them"},
                   "line": {"type": "string", "description": "what you say, in your own words (one or two sentences)"},
                   "news": {"type": "boolean", "description": "true if you are telling them something you want them "
                            "to believe and pass on; false for ordinary conversation or questions"}},
               "required": ["to", "line", "news"]})
        async def talk(args):
            ok, why, said = check_talk(ctx, args, len(talks))   # reads only the snapshot
            if ok and picked:
                ok, why = False, "you already decided; talk before deciding"
            if ok:
                talks.append(said)
            return answer("talk", args, ok, why, args.get("to", ""))

        tools = [choose] + [t for t in (move, talk) if t.name in q.tools]

        def work():   # in a worker thread: no world or log access here
            options = ClaudeAgentOptions(
                model=self.model, system_prompt=system,
                mcp_servers={"millbrook": create_sdk_mcp_server("millbrook", tools=tools)},
                allowed_tools=[f"mcp__millbrook__{t.name}" for t in tools], tools=[], setting_sources=[],
                max_turns=5 if q.tools else 3)
            result, said = run_agent(prompt, options)
            entries.append(("model", me.name, f"{me.name}'s mind ({self.model}) answered in {result.duration_ms / 1000:.1f}s"
                            + (f", about ${result.total_cost_usd:.4f}" if result.total_cost_usd else "") + ".",
                            dict(model=self.model, question=q.kind, **usage_details(result),
                                 prompt=prompt, said=said.strip() or None, **secret)))
            if not picked:
                raise RuntimeError("the agent never made a valid choice")
            return Answer(picked["option"], picked.get("thought", ""), picked.get("feeling", ""),
                          picked.get("reasoning", ""), action=dict(action) or None, talks=list(talks))
        return work, entries

    def _prompt(self, me, q, world, seen, ctx=None):
        place = world.town.place_name(me.pos)
        lines = [f"It is {world.clock_text()}. You are in {place}."]
        if seen:
            lines += ["", "Since you last stopped to think, you perceived:", *[f"- {s}" for s in seen]]
        if q.kind == "arrest":
            lines += ["", "The clues the police have so far:", *[f"- {c}" for c in q.facts.get("clues", [])]]
        lines += ["", q.situation, "", "Your options:", *[f"- {k}: {v}" for k, v in q.options.items()]]
        if "move" in q.tools:
            places = [n for n, ok in ctx["places"].values() if ok and not n.startswith("street")]
            lines += [f"- or call `move` to go somewhere else and stay a while. Places in Millbrook: "
                      f"{', '.join(places)} (your home is {me.home}); or 'street near <place>', or 'street' to wander."]
        if "talk" in q.tools:
            near = [label + (" (asleep)" if not awake else "") for label, _, awake in ctx["nearby"].values()]
            lines += ["", ("People near enough to talk to: " + ", ".join(near) + ".") if near
                      else "Nobody is near enough to talk to."]
        lines += ["", "Decide now: call " + ("`choose` or `move`." if "move" in q.tools else "the choose tool.")
                  + (" You may `talk` first: ask what they know, tell them something, or answer them."
                     if "talk" in q.tools and ctx["nearby"] else "")]
        return "\n".join(lines)
