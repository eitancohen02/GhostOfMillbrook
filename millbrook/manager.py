"""The game manager: a Claude agent that sets up the mystery before turn 1.

It sees the whole town and tells no one. It acts only through tools, and code checks
every call and can refuse it with a reason (the agent may then try again). Whatever the
manager does not settle validly is filled in by the random setup, with an `error` logged.

It runs before the world exists, so code checks each call against the manager's own
earlier choices. Tools, in the order they must be called:
  assign_roles(residents)                           job, trait and backstory for everyone
  design_map(buildings)                             where every building stands, and who lives where
  set_relationships(ties)                           friends, rivals, debts, old loves
  choose_murderer(murderer, target, motive, careful)
If roles are never accepted, the whole setup is random.

Everything the manager writes is secret (it gives the murderer away), so the UI shows it
only under F2. Logged: wake, tool (each call, accepted or refused), model, think.

The accepted calls can be saved as a setup file (`save`) and replayed later without a
model call (`replay`, from that file or from a run log), so runs can share one town.
"""

import json
from collections import Counter
from pathlib import Path

from claude_agent_sdk import ClaudeAgentOptions, create_sdk_mcp_server, tool

from .claude_mind import run_agent, usage_details
from .people import JOBS, NAMES, TRAITS
from .town import BIG, MAX_HOUSES, MAX_SIZE, MIN_SIZE, PUBLIC, Town, layout_problems, make_layout

MODEL = "claude-sonnet-5-6"   # the CLI warns "unrecognized_model" but serves it
POLICE = ("officer", "detective")
ORDER = ("assign_roles", "design_map", "set_relationships", "choose_murderer")
TIE_KINDS = {"friend": "friends (they chat and share news)", "rival": "rivals",
             "debt": "a owes b money", "old_love": "former lovers"}

SYSTEM = """You are the hidden game manager of Millbrook, a small town in a murder mystery.
A person plays a ghost who can only whisper to residents; the police try to catch the killer.
You set the story up through your tools. Code checks each call and may refuse it with a reason:
read the reason and call again. You never speak to the residents and nobody sees your work.
Aim for a mystery that is fair but not obvious: a motive that grows out of who these people are,
a murderer who is not the most suspicious-looking person, and a first victim the town will miss."""


class Manager:
    def __init__(self, log, model=MODEL):
        self.log, self.model = log, model
        self.choices = {}       # what the manager settled, by tool name
        self.calls = {}         # the accepted calls' arguments, by tool name (for a setup file)

    def secret(self, kind, text, **details):
        self.log.write(kind, "manager", text, secret=True, **details)

    def call(self, name, args):
        """Check one tool call; remember its arguments if accepted. Returns (ok, message)."""
        ok, message = getattr(self, "_" + name)(args)
        if ok:
            self.calls[name] = args
        return ok, message

    # --- tools: each returns (ok, message); message explains a refusal ---------------
    def _assign_roles(self, args):
        rows = args.get("residents")
        if not isinstance(rows, list):
            return False, "residents must be a list of {name, job, trait, backstory}"
        names = [str(r.get("name", "")).strip().capitalize() for r in rows if isinstance(r, dict)]
        if len(names) != len(rows):
            return False, "each resident must be an object with name, job, trait and backstory"
        missing = sorted(set(NAMES) - set(names))
        extra = sorted(set(names) - set(NAMES))
        twice = sorted(n for n, c in Counter(names).items() if c > 1)
        if missing or extra or twice:
            return False, "use each of the 30 names exactly once" + "".join(
                f"; {label}: {', '.join(v)}" for label, v in
                (("missing", missing), ("not a resident", extra), ("listed twice", twice)) if v)
        want = {job: count for job, _, count, _, _ in JOBS}
        got = Counter(str(r.get("job", "")).strip().lower() for r in rows)
        if got != Counter(want):
            wrong = [f"{j}: {got.get(j, 0)} given, {n} needed" for j, n in want.items() if got.get(j, 0) != n]
            wrong += [f"'{j}' is not a job here" for j in got if j not in want]
            return False, "the job counts are wrong (" + "; ".join(wrong) + ")"
        for r, name in zip(rows, names):
            if str(r.get("trait", "")).strip().lower() not in TRAITS:
                return False, f"{name}'s trait must be one of {', '.join(TRAITS)}"
            if not 10 <= len(str(r.get("backstory", "")).strip()) <= 240:
                return False, f"{name}'s backstory must be one sentence (10 to 240 characters)"
        self.choices["assign_roles"] = [
            {"name": name, "job": str(r["job"]).strip().lower(), "trait": str(r["trait"]).strip().lower(),
             "backstory": str(r["backstory"]).strip()} for r, name in zip(rows, names)]
        return True, "Accepted: the roles are set. Now call design_map."

    def _design_map(self, args):
        if "assign_roles" not in self.choices:
            return False, "call assign_roles first (and have it accepted)"
        rows = args.get("buildings")
        if not isinstance(rows, list) or not all(isinstance(b, dict) for b in rows):
            return False, "buildings must be a list of {name, x, y, w, h, door, residents}"
        try:
            layout = make_layout(rows)
        except (KeyError, TypeError, ValueError) as e:
            return False, f"each building needs name, x, y, w, h (whole numbers) and door ({e})"
        problems = layout_problems(layout, BIG)
        homes = {}
        names = {n.lower(): n for n in NAMES}
        for b in rows:
            residents = b.get("residents") or []
            if b["name"] in PUBLIC:
                if residents:
                    problems.append(f"nobody lives in the {b['name']}; list residents only for houses")
                continue
            if not residents:
                problems.append(f"{b['name']} has nobody living in it")
            for r in residents:
                n = names.get(str(r).strip().lower())
                if not n:
                    problems.append(f"'{r}' in {b['name']} is not a resident")
                elif n in homes:
                    problems.append(f"{n} is housed twice ({homes[n]} and {b['name']})")
                else:
                    homes[n] = b["name"]
        homeless = sorted(set(NAMES) - set(homes))
        if homeless:
            problems.append(f"nobody gave a home to: {', '.join(homeless)}")
        if problems:
            picture = "" if any("overlap" in p or "inside" in p or "exactly one" in p for p in problems) else \
                "\nThe map as given:\n" + Town(layout, BIG).render([])
            return False, "; ".join(problems[:12]) + picture
        self.choices["design_map"] = {"size": list(BIG), "buildings": [
            {k: b.get(k) for k in ("name", "x", "y", "w", "h", "door")} for b in rows], "homes": homes}
        return True, "Accepted: this is the town. Here it is:\n" + Town(layout, BIG).render([]) + \
            "\nNow call set_relationships."

    def _set_relationships(self, args):
        if "assign_roles" not in self.choices:
            return False, "call assign_roles first (and have it accepted)"
        ties = args.get("ties")
        if not isinstance(ties, list) or not 20 <= len(ties) <= 160:
            return False, "ties must be a list of 20 to 160 {a, b, kind, note}"
        names = {n.lower(): n for n in NAMES}
        clean, seen = [], set()
        for k, t in enumerate(ties):
            if not isinstance(t, dict):
                return False, f"tie {k + 1} must be an object with a, b, kind and note"
            a, b = names.get(str(t.get("a", "")).strip().lower()), names.get(str(t.get("b", "")).strip().lower())
            kind = str(t.get("kind", "")).strip().lower()
            if not a or not b:
                return False, f"tie {k + 1}: '{t.get('a') if not a else t.get('b')}' is not a resident"
            if a == b:
                return False, f"tie {k + 1}: {a} cannot be tied to themself"
            if kind not in TIE_KINDS:
                return False, f"tie {k + 1}: kind must be one of {', '.join(TIE_KINDS)}"
            key = (kind, a, b) if kind == "debt" else (kind, *sorted((a, b)))
            if key in seen:
                continue                      # a repeat does no harm; keep the first
            seen.add(key)
            clean.append({"a": a, "b": b, "kind": kind, "note": str(t.get("note", "")).strip()[:160]})
        friendless = sorted(set(NAMES) - {n for t in clean if t["kind"] == "friend" for n in (t["a"], t["b"])})
        if friendless:
            return False, f"everyone needs at least one friend to talk to; no friend for: {', '.join(friendless)}"
        self.choices["set_relationships"] = clean
        return True, f"Accepted: {len(clean)} ties. Now call choose_murderer."

    def _choose_murderer(self, args):
        if "assign_roles" not in self.choices:
            return False, "call assign_roles first (and have it accepted)"
        jobs = {r["name"].lower(): r for r in self.choices["assign_roles"]}
        m, t = jobs.get(str(args.get("murderer", "")).strip().lower()), jobs.get(str(args.get("target", "")).strip().lower())
        motive = str(args.get("motive", "")).strip().rstrip(".")
        if not m:
            return False, f"there is no resident called '{args.get('murderer')}'"
        if m["job"] in POLICE:
            return False, f"{m['name']} is police ({m['job']}); the murderer must be a civilian"
        if not t:
            return False, f"there is no resident called '{args.get('target')}'"
        if t is m:
            return False, "the murderer cannot be their own target"
        if t["job"] in POLICE:
            return False, f"{t['name']} is police; the first target must be a civilian"
        if not 5 <= len(motive) <= 160:
            return False, "the motive must be a short phrase (5 to 160 characters)"
        try:
            careful = float(args.get("careful"))
        except (TypeError, ValueError):
            return False, "careful must be a number from 0.2 to 0.9"
        if not 0.2 <= careful <= 0.9:
            return False, f"careful must be from 0.2 to 0.9, not {careful}"
        self.choices["choose_murderer"] = {"murderer": m["name"], "target": t["name"], "motive": motive,
                                           "careful": round(careful, 2)}
        return True, f"Accepted: {m['name']} will kill {t['name']}. The setup is complete."

    # --- the session --------------------------------------------------------------
    def setup(self):
        """Run the manager once. Returns the accepted choices (possibly incomplete)."""
        prompt = self._prompt()
        self.secret("wake", "The game manager wakes to set up the mystery.", reason="setup",
                    model=self.model, prompt=prompt)
        resident = {"type": "object", "properties": {
            "name": {"type": "string"}, "job": {"type": "string", "enum": [j[0] for j in JOBS]},
            "trait": {"type": "string", "enum": TRAITS},
            "backstory": {"type": "string", "description": "one sentence: history, ties, what they want or hide"}},
            "required": ["name", "job", "trait", "backstory"]}
        tools = [self._make_tool("assign_roles",
                                 "Give every resident a job, a personality trait and a one-sentence backstory.",
                                 {"residents": ({"type": "array", "items": resident}, "all 30 residents, once each"),
                                  "reasoning": ("string", "the idea behind this cast, in one or two sentences")}),
                 self._make_tool("design_map",
                                 "Lay out the town: every building's position, size and door, and who lives in each house.",
                                 {"buildings": ({"type": "array", "items": {"type": "object", "properties": {
                                     "name": {"type": "string"},
                                     "x": {"type": "integer"}, "y": {"type": "integer"},
                                     "w": {"type": "integer"}, "h": {"type": "integer"},
                                     "door": {"type": "string", "enum": ["top", "bottom"]},
                                     "residents": {"type": "array", "items": {"type": "string"},
                                                   "description": "houses only: who lives here"}},
                                     "required": ["name", "x", "y", "w", "h", "door"]}},
                                     "the seven public places plus 1 to 9 houses"),
                                  "reasoning": ("string", "how the layout fits these people, in one or two sentences")}),
                 self._make_tool("set_relationships",
                                 "Set who is tied to whom: friends, rivals, debts and old loves.",
                                 {"ties": ({"type": "array", "items": {"type": "object", "properties": {
                                     "a": {"type": "string"}, "b": {"type": "string"},
                                     "kind": {"type": "string", "enum": list(TIE_KINDS)},
                                     "note": {"type": "string", "description": "a few words, e.g. 'since school'"}},
                                     "required": ["a", "b", "kind", "note"]}},
                                     "20 to 160 ties; for debt, a owes b; everyone needs at least one friend"),
                                  "reasoning": ("string", "the shape of the town's ties, in one sentence")}),
                 self._make_tool("choose_murderer",
                                 "Pick the murderer, their first target, the motive and how careful they are.",
                                 {"murderer": ("string", "a civilian resident's name"),
                                  "target": ("string", "another civilian resident's name"),
                                  "motive": ("string", "a short phrase that completes '<murderer> ...' and "
                                             "calls the target 'them', e.g. 'owes them a fortune and cannot pay'"),
                                  "careful": ("number", "0.2 (sloppy, leaves DNA and the weapon) to 0.9 (meticulous)"),
                                  "reasoning": ("string", "why this makes a good mystery, in one or two sentences")})]
        options = ClaudeAgentOptions(
            model=self.model, system_prompt=SYSTEM,
            mcp_servers={"manager": create_sdk_mcp_server("manager", tools=tools)},
            allowed_tools=[f"mcp__manager__{t.name}" for t in tools],
            tools=[], setting_sources=[], max_turns=14)
        try:
            result, said = run_agent(prompt, options, timeout=180)
        except Exception as e:
            self.log.write("error", "manager", "The game manager failed; the random setup decides instead.",
                                 error=f"{type(e).__name__}: {e}", fallback="random")
            return self.choices
        self.secret("model", f"The game manager ({self.model}) finished in {result.duration_ms / 1000:.1f}s"
                    + (f", about ${result.total_cost_usd:.4f}" if result.total_cost_usd else "") + ".",
                    model=self.model, question="setup", **usage_details(result), said=said.strip() or None)
        self._report_gaps()
        return self.choices

    def _report_gaps(self):
        for name in ORDER:
            if name not in self.choices:
                self.log.write("error", "manager", f"The game manager never made a valid {name} call; "
                                     "the random setup fills the gap.", fallback="random", tool=name)

    # --- setup files ----------------------------------------------------------------
    def save(self, path):
        """Write the accepted calls as a setup file that `replay` (and --setup) can reuse."""
        Path(path).write_text(json.dumps({"model": self.model, "calls": self.calls}, indent=1,
                                         ensure_ascii=False) + "\n", encoding="utf-8")

    def replay(self, path):
        """Set the town up again from a setup file or a run log, with no model call.
        Every call is checked again, so a hand-edited file is held to the same rules."""
        calls = load_calls(path)
        for name in ORDER:
            if name not in calls:
                continue
            ok, message = self.call(name, calls[name])
            self.secret("tool", f"Replayed {name} from {Path(path).name}" + ("" if ok else f": refused, {message}."),
                        tool=name, args=calls[name], accepted=ok, refusal=None if ok else message, replayed=True)
        self.log.write("event", "manager", f"The town was replayed from {path} (no model call).",
                       cause="setup", replayed=str(path), tools=[n for n in ORDER if n in self.choices])
        self._report_gaps()
        return self.choices

    def _make_tool(self, name, description, fields):
        schema = {"type": "object",
                  "properties": {k: ({**t, "description": d} if isinstance(t, dict) else {"type": t, "description": d})
                                 for k, (t, d) in fields.items()},
                  "required": list(fields)}

        @tool(name, description, schema)
        async def handler(args):
            ok, message = self.call(name, args)
            shown = {k: (f"[{len(v)} items]" if isinstance(v, list) else repr(v)) for k, v in args.items() if k != "reasoning"}
            self.secret("tool", f"The manager calls {name}({', '.join(f'{k}={v}' for k, v in shown.items())})"
                        + ("" if ok else f": refused, {message}."),
                        tool=name, args=args, accepted=ok, refusal=None if ok else message)
            if ok and args.get("reasoning"):
                self.secret("think", f"The manager: {args['reasoning']}", source="manager", tool=name)
            text = message if ok else f"Refused: {message}. Call {name} again with a fix."
            return {"content": [{"type": "text", "text": text}], **({} if ok else {"is_error": True})}
        return handler

    def _prompt(self):
        from .town import Town
        jobs = [f"- {job} x{count}" + (f" (works at the {work})" if work and work != "*" else
                                       " (works at the Smithy, Market or Bakery)" if work == "*" else " (no fixed work)")
                for job, work, count, _, _ in JOBS]
        return "\n".join([
            f"Millbrook has 30 residents. Public places: {', '.join(PUBLIC)}.",
            f"Their names: {', '.join(NAMES)}.",
            "", "Jobs to fill, exactly this many of each:", *jobs,
            "", f"Traits (one each; they shape how a person reacts to rumours, screams and ghostly voices): "
            f"{', '.join(TRAITS)}.",
            "Backstories are known around town; they give residents history with each other.",
            "Police (officer, detective) investigate and cannot be the murderer or the first target.",
            "Weapons lie in the Bakery and Tavern (knives) and the Smithy (a hammer); the police carry guns.",
            "", f"The map is a grid of {BIG[0]}x{BIG[1]} tiles (x 0..{BIG[0] - 1} left to right, "
            f"y 0..{BIG[1] - 1} top to bottom). There is room to spare: use it for streets, open ground",
            "and separate neighbourhoods, so that not everyone lives within earshot of everyone else.",
            "Buildings are rectangles including their walls; code draws walls, streets and lamps.",
            f"Keep buildings inside x 1..{BIG[0] - 2} and y 1..{BIG[1] - 2}, with at least one street tile between them,",
            "and each door (in the middle of its top or bottom wall) must open onto a street.",
            "Minimum sizes (w x h): " + ", ".join(f"{n} {a}x{b}" for n, (a, b) in MIN_SIZE.items() if n != "home")
            + f", houses {MIN_SIZE['home'][0]}x{MIN_SIZE['home'][1]}; maximum {MAX_SIZE[0]}x{MAX_SIZE[1]}.",
            f"Required: the seven places above (the Market is an open square), plus 1 to {MAX_HOUSES} houses named",
            "House 1, House 2, ... Every resident lives in exactly one house; fit households to the people",
            "(families, lodgers, someone who lives alone, who lives near whom), and place buildings so",
            "the layout tells the story: who lives by the tavern, whose house stands apart, which shops face",
            "each other. Do not just copy a tidy grid of rows. Example of one building:",
            '  {"name": "House 3", "x": 30, "y": 2, "w": 7, "h": 5, "door": "bottom", "residents": ["Ida", "Otto"]}',
            "", "Call the tools in this order: assign_roles, design_map, set_relationships, choose_murderer,",
            "so the town and ties grow out of the backstories and the motive out of all of them.",
        ])


def load_calls(path):
    """The accepted manager calls in a setup file (.json) or a run log (.jsonl), by tool name."""
    path = Path(path)
    if path.suffix == ".jsonl":
        calls = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e.get("who") == "manager" and e.get("kind") == "tool" and e.get("accepted"):
                calls[e["tool"]] = e["args"]      # a later accepted call replaces an earlier one
        return calls
    return json.loads(path.read_text(encoding="utf-8"))["calls"]
