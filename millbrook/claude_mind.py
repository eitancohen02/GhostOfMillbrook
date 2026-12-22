"""ClaudeMind: a resident whose choices are made by a Claude agent (Claude Agent SDK).

Each time the world asks this resident a Question, the agent is woken with who they are,
where they are, what they perceived since they last thought (their inbox) and the
question. It answers through one tool, `choose`, which the world checks: an option that
does not exist is refused, and the agent may try again. Code still decides what is true;
the agent only picks among the options the world offers.

Logged per wake-up: `wake` (why, and the inbox), `tool` (each choose call, accepted or
refused), `model` (time, tokens, estimated cost) and, through world.ask, `think`.
Uses the Claude Code subscription login: never set ANTHROPIC_API_KEY.
"""

import asyncio

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock,
                              create_sdk_mcp_server, query, tool)

from .minds import Answer, Mind

MODEL = "claude-haiku-5-5"
TIMEOUT_S = 90
INBOX_LINES = 15        # the most recent perceptions that go into the prompt

SYSTEM = """You are {name}, the {job} of Millbrook, a small town. You are {trait}.
You live in {home}{work}. You look like {look}.{story}
You only know what you have perceived yourself. Stay in character.
Whenever you are asked what to do, decide by calling the `choose` tool exactly once with
one of the option keys you are given. Keep `thought` to one short sentence in the third
person, starting with your name (it is shown to others watching the town)."""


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

    def begin(self, me, q, world):
        """On the main thread: read the inbox, log the wake-up, and build the session.
        Returns (work, entries): work() runs in a thread; entries are logged when it is done."""
        secret = {"secret": True} if q.secret else {}
        inbox = me.read_inbox(world.turn)
        seen = [f"[{i['clock'].split(' ', 2)[-1] or 'earlier'}] {i['text']}" for i in inbox[-INBOX_LINES:]]
        world.log.write("wake", me.name, f"{me.name} is woken to decide: {q.situation}",
                        reason=q.kind, mind=self.source, model=self.model, inbox_items=len(inbox), inbox=seen, **secret)
        prompt = self._prompt(me, q, world, seen)
        system = SYSTEM.format(name=me.name, job=me.job, trait=me.trait, home=me.home, look=me.look,
                               story=(f"\nYour story: {me.backstory}" if me.backstory else "") + ties_text(me),
                               work=f" and work at the {me.workplace}" if me.workplace else "")
        entries, picked = [], {}

        @tool("choose", "Decide what you do now: pick one option key and explain briefly.",
              {"type": "object",
               "properties": {
                   "option": {"type": "string", "enum": list(q.options), "description": "one of the option keys"},
                   "thought": {"type": "string", "description": "one short sentence, third person, starting with your name"},
                   "feeling": {"type": "string", "description": "one word"},
                   "reasoning": {"type": "string", "description": "why, in a few words"}},
               "required": ["option", "thought", "feeling", "reasoning"]})
        async def choose(args):
            option = str(args.get("option", ""))
            ok = option in q.options and not picked
            why = None if ok else ("already chose" if picked else f"'{option}' is not one of {sorted(q.options)}")
            entries.append(("tool", me.name, f"{me.name} calls choose('{option}')" + ("" if ok else f": refused, {why}."),
                            dict(tool="choose", args=args, accepted=ok, refusal=why, question=q.kind, **secret)))
            if not ok:
                return {"content": [{"type": "text", "text": f"Refused: {why}. Choose again."}], "is_error": True}
            picked.update(args)
            return {"content": [{"type": "text", "text": "Done."}]}

        def work():   # in a worker thread: no world or log access here
            options = ClaudeAgentOptions(
                model=self.model, system_prompt=system,
                mcp_servers={"millbrook": create_sdk_mcp_server("millbrook", tools=[choose])},
                allowed_tools=["mcp__millbrook__choose"], tools=[], setting_sources=[], max_turns=3)
            result, said = run_agent(prompt, options)
            entries.append(("model", me.name, f"{me.name}'s mind ({self.model}) answered in {result.duration_ms / 1000:.1f}s"
                            + (f", about ${result.total_cost_usd:.4f}" if result.total_cost_usd else "") + ".",
                            dict(model=self.model, question=q.kind, **usage_details(result),
                                 prompt=prompt, said=said.strip() or None, **secret)))
            if not picked:
                raise RuntimeError("the agent never made a valid choice")
            return Answer(picked["option"], picked.get("thought", ""), picked.get("feeling", ""),
                          picked.get("reasoning", ""))
        return work, entries

    def _prompt(self, me, q, world, seen):
        place = world.town.place_name(me.pos)
        lines = [f"It is {world.clock_text()}. You are in {place}."]
        if seen:
            lines += ["", "Since you last stopped to think, you perceived:", *[f"- {s}" for s in seen]]
        if q.kind == "arrest":
            lines += ["", "The clues the police have so far:", *[f"- {c}" for c in q.facts.get("clues", [])]]
        lines += ["", q.situation, "", "Your options:", *[f"- {k}: {v}" for k, v in q.options.items()],
                  "", "Call the choose tool now."]
        return "\n".join(lines)
