"""The game manager: a Claude agent that sets up the mystery before turn 1.

It sees the whole town and tells no one. It acts only through tools, and code checks
every call and can refuse it with a reason (the agent may then try again). Whatever the
manager does not settle validly is filled in by the random setup, with an `error` logged.

Tools so far:
  choose_murderer(murderer, target, motive, careful)

Everything the manager writes is secret (it gives the murderer away), so the UI shows it
only under F2. Logged: wake, tool (each call, accepted or refused), model, think.
"""

from claude_agent_sdk import ClaudeAgentOptions, create_sdk_mcp_server, tool

from .claude_mind import run_agent, usage_details

MODEL = "claude-sonnet-5-5"
POLICE = ("officer", "detective")

SYSTEM = """You are the hidden game manager of Millbrook, a small town in a murder mystery.
A person plays a ghost who can only whisper to residents; the police try to catch the killer.
You set the story up through your tools. Code checks each call and may refuse it with a reason:
read the reason and call again. You never speak to the residents and nobody sees your work.
Aim for a mystery that is fair but not obvious: a motive that grows out of who these people are,
a murderer who is not the most suspicious-looking person, and a first victim the town will miss."""


class Manager:
    def __init__(self, world, model=MODEL):
        self.world, self.model = world, model
        self.choices = {}       # what the manager settled, by tool name

    def secret(self, kind, text, **details):
        self.world.log.write(kind, "manager", text, secret=True, **details)

    # --- tools: each returns (ok, message); message explains a refusal ---------------
    def _choose_murderer(self, args):
        by_name = self.world.by_name
        m, t = by_name.get(str(args.get("murderer", "")).lower()), by_name.get(str(args.get("target", "")).lower())
        motive = str(args.get("motive", "")).strip().rstrip(".")
        if not m:
            return False, f"there is no resident called '{args.get('murderer')}'"
        if m.job in POLICE:
            return False, f"{m.name} is police ({m.job}); the murderer must be a civilian"
        if not t:
            return False, f"there is no resident called '{args.get('target')}'"
        if t is m:
            return False, "the murderer cannot be their own target"
        if t.job in POLICE:
            return False, f"{t.name} is police; the first target must be a civilian"
        if not 5 <= len(motive) <= 160:
            return False, "the motive must be a short phrase (5 to 160 characters)"
        try:
            careful = float(args.get("careful"))
        except (TypeError, ValueError):
            return False, "careful must be a number from 0.2 to 0.9"
        if not 0.2 <= careful <= 0.9:
            return False, f"careful must be from 0.2 to 0.9, not {careful}"
        self.choices["choose_murderer"] = {"murderer": m.name, "target": t.name, "motive": motive,
                                           "careful": round(careful, 2)}
        return True, f"Accepted: {m.name} will kill {t.name}."

    # --- the session --------------------------------------------------------------
    def setup(self):
        """Run the manager once. Returns the accepted choices (possibly incomplete)."""
        prompt = self._prompt()
        self.secret("wake", "The game manager wakes to set up the mystery.", reason="setup",
                    model=self.model, prompt=prompt)
        tools = [self._make_tool("choose_murderer",
                                 "Pick the murderer, their first target, the motive and how careful they are.",
                                 {"murderer": ("string", "a civilian resident's name"),
                                  "target": ("string", "another civilian resident's name"),
                                  "motive": ("string", "a short phrase that completes '<murderer> ...' and "
                                             "calls the target 'them', e.g. 'owes them a fortune and cannot pay'"),
                                  "careful": ("number", "0.2 (sloppy, leaves DNA and the weapon) to 0.9 (meticulous)"),
                                  "reasoning": ("string", "why this makes a good mystery, in one or two sentences")},
                                 self._choose_murderer)]
        options = ClaudeAgentOptions(
            model=self.model, system_prompt=SYSTEM,
            mcp_servers={"manager": create_sdk_mcp_server("manager", tools=tools)},
            allowed_tools=[f"mcp__manager__{t.name}" for t in tools],
            tools=[], setting_sources=[], max_turns=8)
        try:
            result, said = run_agent(prompt, options, timeout=180)
        except Exception as e:
            self.world.log.write("error", "manager", "The game manager failed; the random setup decides instead.",
                                 error=f"{type(e).__name__}: {e}", fallback="random")
            return self.choices
        self.secret("model", f"The game manager ({self.model}) finished in {result.duration_ms / 1000:.1f}s"
                    + (f", about ${result.total_cost_usd:.4f}" if result.total_cost_usd else "") + ".",
                    model=self.model, question="setup", **usage_details(result), said=said.strip() or None)
        for name in ("choose_murderer",):
            if name not in self.choices:
                self.world.log.write("error", "manager", f"The game manager never made a valid {name} call; "
                                     "the random setup fills the gap.", fallback="random", tool=name)
        return self.choices

    def _make_tool(self, name, description, fields, check):
        schema = {"type": "object",
                  "properties": {k: {"type": t, "description": d} for k, (t, d) in fields.items()},
                  "required": list(fields)}

        @tool(name, description, schema)
        async def handler(args):
            ok, message = check(args)
            shown = {k: v for k, v in args.items() if k != "reasoning"}
            self.secret("tool", f"The manager calls {name}({', '.join(f'{k}={v!r}' for k, v in shown.items())})"
                        + ("" if ok else f": refused, {message}."),
                        tool=name, args=args, accepted=ok, refusal=None if ok else message)
            if ok and args.get("reasoning"):
                self.secret("think", f"The manager: {args['reasoning']}", source="manager", tool=name)
            text = message if ok else f"Refused: {message}. Call {name} again with a fix."
            return {"content": [{"type": "text", "text": text}], **({} if ok else {"is_error": True})}
        return handler

    def _prompt(self):
        w = self.world
        rows = [f"- {p.name}: {p.trait} {p.job}, {p.look}; lives in {p.home}"
                + (f", works at the {p.workplace}" if p.workplace else "")
                + (f"; friends: {', '.join(sorted(p.friends))}" if p.friends else "; no close friends")
                for p in w.people]
        buildings = ", ".join(w.town.buildings)
        return "\n".join([
            f"Millbrook has {len(w.people)} residents. Places: {buildings}.",
            "Police (officer, detective) investigate and cannot be the murderer or the first target.",
            "Weapons lie in the Bakery and Tavern (knives) and the Smithy (a hammer); the police carry guns.",
            "", "The residents:", *rows, "",
            "Call choose_murderer now.",
        ])
