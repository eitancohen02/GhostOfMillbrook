"""Pygame window for Millbrook: a pixel-art town in an oblique top-down view, the residents,
an event feed and the ghost's whisper box.

The town is drawn at art resolution (pixelart.T art pixels per tile) onto a small canvas,
then scaled up by a whole number so the pixels stay crisp. Text is drawn afterwards at
screen resolution.
"""

import itertools
import math
import os
import time
from collections import deque
from types import SimpleNamespace

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from . import pixelart as px  # noqa: E402
from .pixelart import FOOT_Y, SPRITE_H, SPRITE_W, STRIP_UP, T  # noqa: E402
from .town import H, W  # noqa: E402,F401  (today's size, for choose_scale)

try:
    from bidi import get_display  # noqa: E402
except ImportError:  # older python-bidi
    from bidi.algorithm import get_display  # noqa: E402
from .world import TALK_RANGE  # noqa: E402

BG = (22, 20, 28)
PANEL = (36, 32, 44)
PANEL_EDGE = (70, 62, 84)
TEXT = (232, 226, 212)
DIM = (150, 144, 134)
GHOST = (186, 140, 255)
FFWD_CAUSES = {"sound", "report", "investigation", "dna test", "arrest", "released", "truth revealed"}
FFWD_MAX_TURNS = 24 * 60           # fast-forward gives up after a whole day of nothing
FFWD_FRAME_S = 0.03                # simulation time per frame while fast-forwarding
WISP_MS = 1400                     # how long a whisper takes to drift to its listener
SOUND_MS = 1800                      # how long a sound wave takes to spread and fade
SOUND_C = {"a scream": (255, 90, 110), "a gunshot": (255, 170, 60)}

JOB_C = {
    "officer": (90, 140, 240), "detective": (160, 130, 100), "barkeep": (60, 190, 180),
    "cook": (110, 210, 170), "baker": (240, 214, 150), "doctor": (240, 240, 240),
    "nurse": (210, 230, 240), "smith": (200, 110, 80), "clerk": (180, 140, 220),
    "mayor": (220, 100, 210), "merchant": (240, 160, 70), "laborer": (180, 140, 100),
    "retired": (180, 180, 180), "drifter": (130, 200, 110),
}

KIND_C = {
    "message": (232, 226, 212), "think": (150, 200, 255), "person": GHOST,
    "error": (255, 110, 100), "event": (214, 196, 140), "perceive": (170, 170, 170),
    "ui": (130, 220, 160),
}

NOTABLE_C = {"event": (214, 196, 140), "body": (255, 150, 140), "police": (150, 200, 255),
             "agent": (150, 200, 255), "person": GHOST, "secret": (255, 110, 100)}
REPLY_MS = 20000                   # how long a command's answer stays in the calm view
TEXT_CACHE_MAX = 4000              # rendered text surfaces kept between frames

COMMANDS = {"whisper", "look", "where", "who", "map", "pause", "resume", "speed", "help", "quit"}
BUBBLE_MS = 2600
BUBBLE_TURNS = 12
MAX_DARK = 178


def wrap(font, text, width):
    words, lines, line = text.split(), [], ""
    for w in words:
        trial = f"{line} {w}".strip()
        if font.size(trial)[0] <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines or [""]


FONT_NAMES = ("dejavusans", "freesans", "liberationsans")   # cover Hebrew and most scripts


def fit(font, text, width):
    """The text cut to one line of at most width pixels, ending in an ellipsis if cut."""
    if font.size(text)[0] <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.size(text[:mid].rstrip() + "…")[0] <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def load_font(size):
    for name in FONT_NAMES:
        path = pygame.font.match_font(name)
        if path:
            return pygame.font.Font(path, size)
    return pygame.font.Font(None, size + 6)


def visual(text):
    """Right-to-left text (Hebrew, Arabic) reordered for left-to-right drawing."""
    if any("\u0590" <= ch <= "\u08ff" or "\ufb1d" <= ch <= "\ufefc" for ch in text):
        return get_display(text)
    return text


def darkness(minute):
    """0 by day, 1 by night, with a dusk and dawn ramp."""
    if 6.5 * 60 <= minute < 18.5 * 60:
        return 0.0
    if 18.5 * 60 <= minute < 19.5 * 60:
        return (minute - 18.5 * 60) / 60
    if 5.5 * 60 <= minute < 6.5 * 60:
        return 1 - (minute - 5.5 * 60) / 60
    return 1.0


def choose_scale(requested=0, size=(W, H)):
    """The largest pixel size (2 or 3) at which the whole window fits the screen."""
    if requested:
        return requested
    env = os.environ.get("MILLBROOK_SCALE")
    if env:
        return int(env)
    pygame.display.init()
    info = pygame.display.Info()
    gw, gh = size
    fits = lambda s: gw * T * s + 400 <= info.current_w and gh * T * s + 290 <= info.current_h
    return 3 if fits(3) else 2


class App:
    def __init__(self, world, ghost, control, schedule, scale=0):
        pygame.init()
        pygame.display.set_caption("Ghost of Millbrook")
        self.GW, self.GH = world.town.w, world.town.h
        self.S = S = choose_scale(scale, (self.GW, self.GH))
        self.TILE = T * S
        self.MAP_W, self.MAP_H = self.GW * self.TILE, self.GH * self.TILE
        self.HUD_H = 40
        self.FEED_H = 200 if S >= 3 else 190
        self.INPUT_H = 40
        self.SIDE_W = 400
        self.WIN_W = self.MAP_W + self.SIDE_W
        self.WIN_H = self.HUD_H + self.MAP_H + self.FEED_H + self.INPUT_H
        self.screen = pygame.display.set_mode((self.WIN_W, self.WIN_H))
        self.clock = pygame.time.Clock()
        self.f_small = load_font(13)
        self.f = load_font(15)
        self.f_big = load_font(21)

        self.world, self.ghost, self.control, self.schedule = world, ghost, control, schedule
        self.art = px.TownArt(world.town)
        self.canvas = pygame.Surface((self.GW * T, self.GH * T))
        self.fx = pygame.Surface((self.GW * T, self.GH * T), pygame.SRCALPHA)   # overlays drawn after darkness
        self.sprites = {}
        self.facing = {}
        self.dark_cache = {}
        self.glow_lamp = px.radial_rgb(14, (120, 90, 40))
        self.glow_fire = px.radial_rgb(12, (150, 70, 20))
        self.blood = {}

        self.feed = deque(maxlen=200)
        self.full_feed = False    # F4: the busy feed instead of the calm "now" view
        self.notable = deque(maxlen=60)   # (clock, text, color key, secret) for the calm view
        self.reply = (0, [])      # (ticks, lines): the latest answer to a typed command
        self.quiet_ui = False     # set while a click runs 'look' (the side panel shows it)
        self.text_cache = {}
        self.minds = {}           # resident -> their agent's calls and totals, collected from the log
        self.mind_cache = {}      # laid-out lines of the call shown in the side panel
        self.call_ids = itertools.count()
        self.side_scroll = 0      # how far the agent section is scrolled (mouse wheel)
        self.scroll_for = None
        self.fit_cache = {}
        self.bubbles = {}         # name -> (text, color, expires_ms, thought, turn)
        self.rings = {}           # name -> (color, expires_ms, turn)
        self.sounds = []          # (start_ms, color, loudness, {tile: distance after walls})
        self.wisps = []           # (start_ms, listener name, start point in art px)
        self.wisp_layer = pygame.Surface((self.MAP_W, self.MAP_H), pygame.SRCALPHA)
        self.selected = None
        self.reveal = False
        self.ffwd = None          # (start turn, why it stopped) while fast-forwarding
        self.input = ""
        self.prev_pos = {p.name: p.pos for p in world.people}
        self.last_step = time.monotonic()
        ghost.out = self.ui_line
        world.log.listeners.append(self.on_log)
        pygame.key.start_text_input()

    def txt(self, font, text, color):
        """Rendered text, cached: the window draws the same lines at 60 frames a second."""
        key = (id(font), str(text), color)
        img = self.text_cache.get(key)
        if img is None:
            if len(self.text_cache) > TEXT_CACHE_MAX:
                self.text_cache.clear()
            img = self.text_cache[key] = font.render(visual(str(text)), True, color)
        return img

    def fit(self, font, text, width):
        key = (id(font), text, width)
        out = self.fit_cache.get(key)
        if out is None:
            if len(self.fit_cache) > TEXT_CACHE_MAX:
                self.fit_cache.clear()
            out = self.fit_cache[key] = fit(font, text, width)
        return out

    # --- log and feed -----------------------------------------------------
    def ui_line(self, text):
        lines = str(text).splitlines()
        for line in lines:
            self.feed.append(("ui", self.world.clock_text(), line, False))
        if not self.quiet_ui and lines:
            now = pygame.time.get_ticks()
            start, old = self.reply
            self.reply = (now, old + lines) if now - start < 100 else (now, lines)   # one answer may come in parts

    def notable_kind(self, e):
        """For the calm view: what kind of notable moment this entry is, or None."""
        kind, cause = e["kind"], e.get("cause")
        if e.get("secret"):
            return "secret" if kind == "event" and cause in ("murder attempt", "theft", "carelessness") else None
        if kind == "event" and cause in FFWD_CAUSES:
            return "event"
        if kind == "perceive" and "victim" in e:
            return "body"
        if kind == "think" and e["who"] == "police":
            return "police"
        if kind == "think" and e.get("source") not in (None, "script"):
            return "agent"
        if kind == "person" and e.get("action") == "whisper":
            return "person"
        return None

    def interesting(self, e):
        """Worth stopping a fast-forward for: what the town would notice (plus secrets under F2)."""
        if e.get("secret"):
            return self.reveal and e["kind"] == "event" and e.get("cause") in ("murder attempt", "theft", "carelessness")
        return (e["kind"] == "event" and e.get("cause") in FFWD_CAUSES
                or e["kind"] == "perceive" and "victim" in e           # a body is found
                or e["kind"] == "think" and e["who"] == "police")       # the police change their mind

    def on_log(self, e):
        now = pygame.time.get_ticks()
        kind, who = e["kind"], e["who"]
        if self.ffwd and self.interesting(e):
            self.stop_ffwd(e["text"])
        if kind == "message":
            self.bubbles[who] = (e.get("line", e["text"]), TEXT, now + BUBBLE_MS, False, self.world.turn)
            for name in e.get("overheard_clearly", []):
                self.rings[name] = ((250, 220, 90), now + 1200, self.world.turn)
        elif kind == "think" and not e.get("secret"):
            self.bubbles[who] = (e["text"].split(" ", 1)[1] if " " in e["text"] else e["text"],
                                 KIND_C["think"], now + BUBBLE_MS + 800, True, self.world.turn)
        elif kind == "event" and e.get("cause") == "sound":
            self.add_sound(e, now)
        elif kind == "perceive" and e.get("how") == "heard":
            self.rings[who] = (SOUND_C.get(e.get("sound"), (255, 120, 120)), now + 2000, self.world.turn)
        elif kind == "person" and e.get("action") == "whisper":
            self.rings[e["to"]] = (GHOST, now + WISP_MS + 1800, self.world.turn)
            target = self.world.by_name.get(e["to"].lower())
            if target:
                ax, ay = self.art_pos(target)
                side = -1 if ax > self.GW * T / 2 else 1   # come in from the side with more room
                start = (min(max(ax + side * 6 * T, 4), self.GW * T - 4), max(ay - 5 * T, 4))
                self.wisps.append((now, target.name, start))
        cause = str(e.get("cause", ""))
        show = kind in ("message", "think", "person", "error") or (
            kind == "event" and cause not in ("setup", "routine", "plan expired", "") and not cause.startswith("plan"))
        if show:
            self.feed.append((kind, e["clock"], e["text"], bool(e.get("secret"))))
        note = self.notable_kind(e)
        if note:
            self.notable.append((e["clock"], e["text"], note, bool(e.get("secret"))))
        if who == "ghost" and kind == "error":       # a typed command the world ignored
            self.reply = (now, [e["text"]])
        self.collect_mind(e)

    def collect_mind(self, e):
        """Group an agent's entries by wake-up: wake, then tool calls, model, and think (or error)."""
        kind, who = e["kind"], e["who"]
        if who.lower() not in self.world.by_name:      # the manager and the police are not residents
            return
        secret = bool(e.get("secret"))
        if kind == "wake":
            m = self.minds.setdefault(who, {"calls": deque(maxlen=30), "n": [0, 0], "cost": [0.0, 0.0]})
            m["calls"].append({"wake": e, "tools": [], "model": None, "think": None, "error": None,
                               "secret": secret, "v": 0, "id": next(self.call_ids)})
            m["n"][secret] += 1
            return
        m = self.minds.get(who)
        if not m or not m["calls"]:
            return
        call = m["calls"][-1]
        if call["think"] or call["error"]:              # that wake-up is settled; this entry is not part of it
            return
        if kind == "tool":
            call["tools"].append(e)
        elif kind == "model":
            call["model"] = e
            m["cost"][call["secret"]] += e.get("estimated_cost_usd") or 0.0
        elif kind == "think" and e.get("source") not in (None, "script"):
            call["think"] = e
        elif kind == "error" and e.get("mind") not in (None, "script"):
            call["error"] = e
        else:
            return
        call["v"] += 1

    def add_sound(self, e, now):
        """Work out once how far the sound carries to each tile: distance, plus a cost per wall."""
        town, (sx, sy), loud = self.world.town, e["pos"], e["loudness"]
        reach, r = {}, int(loud) + 1
        for y in range(max(0, sy - r), min(self.GH, sy + r + 1)):
            for x in range(max(0, sx - r), min(self.GW, sx + r + 1)):
                d = math.dist((sx, sy), (x, y))
                if d > loud:
                    continue
                eff = d + e.get("wall_damping", 2.0) * town.walls_between((sx, sy), (x, y))
                if eff <= loud:
                    reach[(x, y)] = eff
        self.sounds.append((now, SOUND_C.get(e.get("sound"), (255, 120, 120)), loud, reach))

    def draw_wisps(self):
        """A whisper drifts in as a wavering wisp with a fading tail, and puffs at the listener's ear.

        Drawn on the screen above speech bubbles, so the listener's reply never hides it."""
        now = pygame.time.get_ticks()
        self.wisps = [w for w in self.wisps if now - w[0] < WISP_MS + 500]
        if not self.wisps:
            return
        S, layer = self.S, self.wisp_layer
        layer.fill((0, 0, 0, 0))
        for start, name, (sx, sy) in self.wisps:
            p = self.world.by_name.get(name.lower())
            if not p:
                continue
            ex, ey = self.art_pos(p)
            ex, ey = ex + 3, ey - SPRITE_H + 4                 # the ear

            def at(t):
                t = max(0.0, min(1.0, t))
                e = t * t * (3 - 2 * t)                      # ease in and out
                dx, dy = ex - sx, ey - sy
                n = math.hypot(dx, dy) or 1
                wob = math.sin(t * 9 + start) * 7 * (1 - t)   # wavers, settling as it arrives
                return round((sx + dx * e - dy / n * wob) * S), round((sy + dy * e + dx / n * wob) * S)
            t = (now - start) / WISP_MS
            if t < 1:
                for k in range(14, 0, -1):                     # the tail, oldest and faintest first
                    pygame.draw.circle(layer, (*GHOST, int(170 * (1 - k / 15))), at(t - k * 0.03),
                                       max(1, int(S * (2.2 - k * 0.13))))
                head = at(t)
                pygame.draw.circle(layer, (*GHOST, 60), head, 7 * S)
                pygame.draw.circle(layer, (*GHOST, 140), head, 4 * S)
                pygame.draw.circle(layer, (245, 235, 255, 255), head, 2 * S)
            else:                                              # arrived: a soft puff
                k = (t - 1) * WISP_MS / 500
                pygame.draw.circle(layer, (*GHOST, int(220 * (1 - k))), (round(ex * S), round(ey * S)),
                                   int((3 + 9 * k) * S), max(1, S))
        self.screen.blit(layer, (0, self.HUD_H))

    def draw_sounds(self, fx, now):
        """An expanding wave: tiles it has reached glow faintly, the wavefront brightly."""
        self.sounds = [s for s in self.sounds if now - s[0] < SOUND_MS]
        for start, color, loud, reach in self.sounds:
            t = (now - start) / SOUND_MS
            front = loud * min(1.0, t / 0.6)            # spreads in the first 60%, then fades
            fade = 1.0 if t < 0.6 else 1 - (t - 0.6) / 0.4
            for (x, y), eff in reach.items():
                if eff > front:
                    continue
                alpha = 170 if front - eff < 1.2 and t < 0.6 else 40 + 50 * (1 - eff / (loud + 1))
                fx.fill((*color, int(alpha * fade)), (x * T, y * T, T, T))

    # --- simulation -------------------------------------------------------
    def start_ffwd(self):
        self.ffwd = self.world.turn
        self.control["paused"] = False
        self.selected = None
        self.ui_line("Fast-forward: skipping ahead until something happens (F3 again to stop).")

    def stop_ffwd(self, why):
        if self.ffwd is None:
            return
        skipped = self.world.turn - self.ffwd
        self.ffwd = None
        self.ui_line(f"Fast-forward stopped after {skipped // 60}h {skipped % 60:02d}m: {why}")

    def advance(self):
        if self.world.finished:
            self.control["paused"] = True
            self.control["reason"] = self.world.finished
        if self.control["paused"]:
            self.last_step = time.monotonic()
            return
        if self.ffwd is not None:
            self.fast_forward()
            return
        speed = self.control["speed"]
        steps = 0
        if speed <= 0:
            steps = 10
        elif time.monotonic() - self.last_step >= speed:
            steps = 1
        for _ in range(steps):
            for cmd in self.schedule.pop(self.world.turn, []):
                self.ui_line(f"> {cmd}")
                self.ghost.handle(cmd, self.control)
            self.prev_pos = {p.name: p.pos for p in self.world.people}
            if not self.world.step():
                break                       # waiting for an agent to finish thinking
            self.last_step = time.monotonic()
            if self.world.finished:
                break
            limit = self.control.get("turns", 0)
            if limit and self.world.turn >= limit:
                self.control["running"] = False
                self.control["reason"] = f"reached {limit} turns"
                break

    def fast_forward(self):
        """Run as many turns as fit in one frame, until something interesting is logged."""
        end = time.monotonic() + FFWD_FRAME_S
        while self.ffwd is not None and time.monotonic() < end:
            for cmd in self.schedule.pop(self.world.turn, []):
                self.ui_line(f"> {cmd}")
                self.ghost.handle(cmd, self.control)
            self.prev_pos = {p.name: p.pos for p in self.world.people}
            if not self.world.step():
                break                       # waiting for an agent to finish thinking
            self.last_step = time.monotonic()
            if self.world.finished:
                self.stop_ffwd(self.world.finished)
            elif self.ffwd is not None and self.world.turn - self.ffwd >= FFWD_MAX_TURNS:
                self.stop_ffwd("a whole day passed quietly.")

    def frac(self):
        speed = self.control["speed"]
        if speed <= 0 or self.control["paused"] or self.ffwd is not None:
            return 1.0
        return min(1.0, (time.monotonic() - self.last_step) / speed)

    def art_pos(self, p):
        """Feet position in art pixels, interpolated between turns."""
        f = self.frac()
        px_, py_ = self.prev_pos.get(p.name, p.pos)
        x = px_ + (p.pos[0] - px_) * f
        y = py_ + (p.pos[1] - py_) * f
        return x * T + T / 2, y * T + FOOT_Y

    def screen_pos(self, ax, ay):
        return ax * self.S, self.HUD_H + ay * self.S

    def draw_pos(self, p):
        return self.screen_pos(*self.art_pos(p))

    # --- input ------------------------------------------------------------
    def person_at(self, mx, my):
        best, best_d = None, None
        for p in self.world.living():
            sx, sy = self.draw_pos(p)
            cy = sy - 7 * self.S
            if abs(mx - sx) <= 6 * self.S and sy - 18 * self.S <= my <= sy + 3 * self.S:
                d = math.hypot(mx - sx, my - cy)
                if best is None or d < best_d:
                    best, best_d = p, d
        return best

    def handle_event(self, ev):
        if ev.type == pygame.QUIT:
            self.control["running"] = False
            self.control["reason"] = "window closed"
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            mx, my = ev.pos
            if mx < self.MAP_W and self.HUD_H <= my < self.HUD_H + self.MAP_H:
                best = self.person_at(mx, my)
                if best is not self.selected:
                    self.selected = best
                    if best:
                        self.quiet_ui = True
                        try:
                            self.ghost.handle(f"look {best.name}", self.control)
                        finally:
                            self.quiet_ui = False
        elif ev.type == pygame.MOUSEWHEEL:
            if pygame.mouse.get_pos()[0] >= self.MAP_W:
                self.side_scroll = max(0, self.side_scroll - ev.y * 51)
        elif ev.type == pygame.TEXTINPUT:
            self.input += ev.text
        elif ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_RETURN:
                self.submit()
            elif ev.key == pygame.K_BACKSPACE:
                self.input = self.input[:-1]
            elif ev.key == pygame.K_ESCAPE:
                if self.input:
                    self.input = ""
                else:
                    self.selected = None
            elif ev.key == pygame.K_F3 and not self.world.finished:
                if self.ffwd is None:
                    self.start_ffwd()
                else:
                    self.stop_ffwd("stopped by you.")
            elif ev.key == pygame.K_F4:
                self.full_feed = not self.full_feed
            elif ev.key == pygame.K_F2:
                self.reveal = not self.reveal
                self.ui_line("Secrets revealed: the murderer is outlined in red." if self.reveal else "Secrets hidden.")
            elif ev.key == pygame.K_TAB and self.world.finished:
                pass
            elif ev.key == pygame.K_TAB:
                self.control["paused"] = not self.control["paused"]
            elif ev.key == pygame.K_UP:
                self.control["speed"] = max(0.0, round(self.control["speed"] / 2, 3)) if self.control["speed"] > 0.02 else 0.0
            elif ev.key == pygame.K_DOWN:
                self.control["speed"] = min(2.0, self.control["speed"] * 2 if self.control["speed"] > 0 else 0.02)

    def submit(self):
        text = self.input.strip()
        self.input = ""
        if not text:
            return
        first = text.split()[0].lower()
        if first in COMMANDS:
            self.ghost.handle(text, self.control)
        elif self.selected:
            self.ghost.handle(f"whisper {self.selected.name} {text}", self.control)
        else:
            self.ui_line("Click a resident to whisper to them, or type a command (help).")

    # --- sprites ------------------------------------------------------------
    def sprite(self, p, facing, frame, variant=""):
        key = (p.name, facing, frame, variant)
        s = self.sprites.get(key)
        if s is None:
            base = px.person_sprite(p, facing, frame)
            if variant.startswith("lying"):
                s = pygame.transform.rotate(base, 90)
                if ":" in variant:
                    rgb = tuple(int(v) for v in variant.split(":")[1].split(","))
                    s = px.glow_outline(s, rgb)
            elif variant == "dead":
                s = pygame.transform.rotate(base, -90)
                s.fill((170, 160, 170), special_flags=pygame.BLEND_RGB_MULT)
            elif variant == "faded":
                s = base.copy()
                s.set_alpha(80)
            elif variant.startswith("glow:"):
                rgb = tuple(int(v) for v in variant[5:].split(","))
                s = px.glow_outline(base, rgb)
            else:
                s = base
            self.sprites[key] = s
        return s

    def update_facing(self, p):
        prev = self.prev_pos.get(p.name, p.pos)
        dx, dy = p.pos[0] - prev[0], p.pos[1] - prev[1]
        if dx or dy:
            if abs(dx) >= abs(dy):
                self.facing[p.name] = "right" if dx > 0 else "left"
            else:
                self.facing[p.name] = "down" if dy > 0 else "up"
        return self.facing.get(p.name, "down"), bool(dx or dy)

    # --- drawing ----------------------------------------------------------
    def draw(self):
        s = self.screen
        s.fill(BG)
        c = self.canvas
        c.blit(self.art.ground, (0, 0))
        self.draw_evidence(c)
        self.draw_world(c)
        self.draw_darkness(c)
        self.draw_fx(c)
        scaled = pygame.transform.scale(c, (self.MAP_W, self.MAP_H))
        s.blit(scaled, (0, self.HUD_H))
        self.draw_signs()
        self.draw_labels()
        self.draw_bubbles()
        self.draw_wisps()
        self.draw_hud()
        self.draw_side()
        self.draw_feed()
        self.draw_input()
        self.draw_banner()
        pygame.display.flip()

    def draw_world(self, c):
        """Rows from back to front: each row's walls and props, then the people standing in it."""
        rows = {}
        seen = {}
        if self.selected and not self.selected.alive:
            self.selected = None
        if self.selected:
            seen = {o.name: label for _, label, o in self.world.visible_to(self.selected)}
        for p in self.world.living():
            ax, ay = self.art_pos(p)
            rows.setdefault(min(self.GH - 1, max(0, int(ay // T))), []).append((ay, ax, p))
        crime = self.world.crime
        now = pygame.time.get_ticks()
        frac = self.frac()
        for row in range(self.GH):
            c.blit(self.art.rows[row], (0, row * T - STRIP_UP))
            for ay, ax, p in sorted(rows.get(row, []), key=lambda t: t[0]):
                facing, moving = self.update_facing(p)
                if p.asleep:
                    red = self.reveal and crime and p is crime.murderer
                    spr = self.sprite(p, "down", 0, "lying:255,40,40" if red else "lying")
                    c.blit(spr, (round(ax) - spr.get_width() // 2, round(ay) - spr.get_height() + 2))
                    continue
                frame = int(frac * 2) % 2 if moving and frac < 1 else 0
                variant = ""
                if self.selected is not None and p is not self.selected and p.name not in seen:
                    variant = "faded"
                if p is self.selected:
                    variant = "glow:255,255,255"
                elif self.reveal and crime and p is crime.murderer:
                    variant = "glow:255,40,40"
                else:
                    ring = self.rings.get(p.name)
                    if ring and ring[1] > now and self.world.turn - ring[2] <= BUBBLE_TURNS and (now // 200) % 2:
                        variant = "glow:" + ",".join(str(v) for v in ring[0])
                spr = self.sprite(p, facing, frame, variant)
                x0 = round(ax) - spr.get_width() // 2
                y0 = round(ay) - spr.get_height() + 1 + (1 if variant.startswith("glow") else 0)
                shadow = pygame.Surface((7, 3), pygame.SRCALPHA)
                pygame.draw.ellipse(shadow, (0, 0, 0, 80), (0, 0, 7, 3))
                c.blit(shadow, (round(ax) - 3, round(ay) - 1))
                c.blit(spr, (x0, y0))
                if p.arrested:
                    for k in (-3, 0, 3):
                        c.fill((180, 184, 196), (round(ax) + k, round(ay) - 15, 1, 15))
                    c.fill((180, 184, 196), (round(ax) - 4, round(ay) - 15, 9, 1))

    def draw_evidence(self, c):
        crime = self.world.crime
        if not crime:
            return
        for i, ev in enumerate(crime.evidence):
            if ev.details.get("removed"):
                continue
            ax, ay = ev.pos[0] * T + T // 2, ev.pos[1] * T + FOOT_Y
            if ev.kind == "blood":
                pool = self.blood.setdefault(i, px.blood_pool(px.seeded("blood", i)))
                c.blit(pool, (ax - 5, ay - 4))
            elif ev.kind == "body":
                victim = self.world.by_name[ev.victim.lower()]
                spr = self.sprite(victim, "down", 0, "dead")
                c.blit(spr, (ax - spr.get_width() // 2, ay - spr.get_height() + 3))
            elif ev.kind == "weapon":
                c.blit(px.weapon_sprite(ev.details.get("weapon", "knife")), (ax + 2, ay - 2))

    def draw_darkness(self, c):
        m = self.world.minute_of_day
        dark = darkness(m)
        if dark <= 0:
            return
        level = round(dark * 16)
        indoor = 6 * 60 <= m < 23 * 60
        key = (level, indoor)
        overlay = self.dark_cache.get(key)
        if overlay is None:
            alpha = int(MAX_DARK * level / 16)
            overlay = pygame.Surface((self.GW * T, self.GH * T), pygame.SRCALPHA)
            overlay.fill((10, 12, 40, alpha))
            hole = px.radial(34, alpha)
            for lx, ly in self.world.town.lamps:
                overlay.blit(hole, (lx * T + 5 - 34, ly * T + 4 - 34), special_flags=pygame.BLEND_RGBA_SUB)
            fire = px.radial(16, alpha)
            for fx, fy in self.art.fires:
                overlay.blit(fire, (fx - 16, fy - 16), special_flags=pygame.BLEND_RGBA_SUB)
            if indoor:
                for rect, _ in self.art.interiors:
                    overlay.fill((0, 0, 0, int(alpha * 0.78)), rect, special_flags=pygame.BLEND_RGBA_SUB)
            self.dark_cache[key] = overlay
        c.blit(overlay, (0, 0))
        k = dark
        for lx, ly in self.art.lamps:
            g = self.glow_lamp
            c.blit(g, (lx - 14, ly - 14), special_flags=pygame.BLEND_RGB_ADD)
            c.fill((255, 232, 150), (lx - 1, ly - 1, 3, 3))
        for fx, fy in self.art.fires:
            c.blit(self.glow_fire, (fx - 12, fy - 12), special_flags=pygame.BLEND_RGB_ADD)
        if indoor and k > 0.3:
            warm = (int(22 * k), int(14 * k), int(2 * k))
            for rect, _ in self.art.interiors:
                c.fill(warm, rect, special_flags=pygame.BLEND_RGB_ADD)

    def draw_fx(self, c):
        """Things the ghost always sees, even in the dark: perception, sleep, markers."""
        fx = self.fx
        fx.fill((0, 0, 0, 0))
        now = pygame.time.get_ticks()
        self.draw_sounds(fx, now)
        p = self.selected
        if p:
            ax, ay = self.art_pos(p)
            cx, cy = round(ax), round(ay) - 3
            pygame.draw.circle(fx, (250, 220, 90, 26), (cx, cy), int(TALK_RANGE * T))
            pygame.draw.circle(fx, (250, 220, 90, 120), (cx, cy), int(TALK_RANGE * T), 1)
            for _, _, other in self.world.visible_to(p):
                ox, oy = self.art_pos(other)
                pygame.draw.line(fx, (240, 240, 240, 90), (cx, round(ay) - 8), (round(ox), round(oy) - 8))
            bob = (now // 250) % 2
            hx, hy = round(ax), round(ay) - SPRITE_H - 4 + bob
            for k, wdt in enumerate((5, 3, 1)):
                fx.fill((255, 255, 255, 255), (hx - wdt // 2, hy + k, wdt, 1))
        for q in self.world.living():
            ax, ay = self.art_pos(q)
            x, y = round(ax), round(ay)
            if q.asleep:
                t = (now // 400 + hash(q.name)) % 6
                for gx, gy in px.Z_GLYPH:
                    fx.set_at((x + 4 + gx + t // 2, y - 10 - t + gy), (210, 214, 255, 230 - t * 30))
                continue
            if q.rumor:
                fx.fill((*GHOST, 255), (x + 3, y - SPRITE_H + 2, 2, 2))
            if q.injured:
                fx.fill((230, 50, 50, 255), (x - 4, y - SPRITE_H + 2, 3, 1))
                fx.fill((230, 50, 50, 255), (x - 3, y - SPRITE_H + 1, 1, 3))
        c.blit(fx, (0, 0))

    def draw_signs(self):
        for text, ax, ay in self.art.signs:
            img = self.txt(self.f_small, text, (240, 230, 200))
            sx, sy = ax * self.S - img.get_width() / 2, self.HUD_H + ay * self.S - img.get_height() - 2
            sy = max(self.HUD_H + 1, sy)
            plate = pygame.Rect(sx - 4, sy - 1, img.get_width() + 8, img.get_height() + 2)
            pygame.draw.rect(self.screen, (64, 44, 30), plate)
            pygame.draw.rect(self.screen, (28, 20, 16), plate, 1)
            self.screen.blit(img, (sx, sy))

    def _label(self, text, x, y, color):
        img = self.txt(self.f_small, text, color)
        bg = pygame.Surface((img.get_width() + 8, img.get_height() + 4), pygame.SRCALPHA)
        bg.fill((10, 8, 16, 190))
        left = min(max(2, x - bg.get_width() / 2), self.MAP_W - bg.get_width() - 2)
        self.screen.blit(bg, (left, y))
        self.screen.blit(img, (left + 4, y + 2))

    def draw_labels(self):
        crime = self.world.crime
        if crime:
            for ev in crime.evidence:
                if ev.kind == "body" and not ev.details.get("removed"):
                    sx, sy = self.screen_pos(ev.pos[0] * T + T / 2, ev.pos[1] * T + FOOT_Y)
                    self._label(ev.victim + ("" if ev.found else " (not found yet)"), sx, sy + 4, (255, 150, 140))
        if self.selected:
            seen = self.world.visible_to(self.selected)
            sx, sy = self.draw_pos(self.selected)
            self._label(self.selected.name, sx, sy + 3, (255, 255, 255))
            for _, label, o in seen:
                if label != "someone":
                    ox, oy = self.draw_pos(o)
                    self._label(label, ox, oy + 3, (250, 230, 160))
        mx, my = pygame.mouse.get_pos()
        if mx < self.MAP_W and self.HUD_H <= my < self.HUD_H + self.MAP_H:
            p = self.person_at(mx, my)
            if p and p is not self.selected:
                sx, sy = self.draw_pos(p)
                self._label(f"{p.name} ({p.job})", sx, sy - (SPRITE_H + 9) * self.S, (255, 255, 255))

    def draw_bubbles(self):
        now = pygame.time.get_ticks()
        by_name = {p.name: p for p in self.world.people}
        bubbles = dict(self.bubbles)
        dots = "." * (1 + (now // 400) % 3)
        for name, t in list(self.world.thinking.items()):   # agents at work right now
            if not t.q.secret or self.reveal:
                bubbles[name] = (f"thinking{dots}", TEXT, now + 1, True, self.world.turn)
        for name, (text, color, expires, thought, turn) in bubbles.items():
            if expires < now or name not in by_name or self.world.turn - turn > BUBBLE_TURNS:
                self.bubbles.pop(name, None)
                continue
            x, y = self.draw_pos(by_name[name])
            head = y - (SPRITE_H + 1) * self.S
            short = text if len(text) <= 46 else text[:44] + "…"
            img = self.txt(self.f_small, short, (24, 20, 28) if not thought else (20, 30, 70))
            w, h = img.get_width() + 14, img.get_height() + 10
            bx = min(max(2, x - w / 2), self.MAP_W - w - 2)
            by = max(self.HUD_H + 2, head - h - 6)
            fill = (246, 240, 224) if not thought else (206, 224, 255)
            rect = pygame.Rect(bx, by, w, h)
            pygame.draw.rect(self.screen, fill, rect)
            pygame.draw.rect(self.screen, (24, 20, 28), rect, 2)
            if thought:
                pygame.draw.rect(self.screen, fill, (x + 2, by + h + 2, 5, 5))
                pygame.draw.rect(self.screen, (24, 20, 28), (x + 2, by + h + 2, 5, 5), 1)
            else:
                pygame.draw.polygon(self.screen, fill, [(x - 5, by + h - 2), (x + 5, by + h - 2), (x, by + h + 6)])
                pygame.draw.line(self.screen, (24, 20, 28), (x - 5, by + h - 1), (x, by + h + 6), 2)
                pygame.draw.line(self.screen, (24, 20, 28), (x + 5, by + h - 1), (x, by + h + 6), 2)
            self.screen.blit(img, (bx + 7, by + 5))

    def draw_banner(self):
        if not self.world.finished:
            return
        text = f"The run is over: {self.world.finished}."
        img = self.txt(self.f_big, text, (255, 255, 255))
        w, h = img.get_width() + 40, img.get_height() + 24
        x, y = (self.MAP_W - w) / 2, self.HUD_H + 24
        box = pygame.Surface((w, h), pygame.SRCALPHA)
        box.fill((120, 20, 20, 230))
        self.screen.blit(box, (x, y))
        pygame.draw.rect(self.screen, (250, 200, 190), (x, y, w, h), 2)
        self.screen.blit(img, (x + 20, y + 12))

    def panel(self, rect):
        pygame.draw.rect(self.screen, PANEL, rect)
        pygame.draw.rect(self.screen, PANEL_EDGE, rect, 2)

    def draw_hud(self):
        s = self.screen
        self.panel(pygame.Rect(0, 0, self.WIN_W, self.HUD_H))
        dark = darkness(self.world.minute_of_day)
        icon = (250, 214, 90) if dark < 0.5 else (200, 210, 250)
        pygame.draw.circle(s, icon, (20, self.HUD_H // 2), 9)
        if dark >= 0.5:
            pygame.draw.circle(s, PANEL, (24, self.HUD_H // 2 - 3), 8)
        s.blit(self.txt(self.f_big, self.world.clock_text(), TEXT), (38, 10))
        waiting = [p.name for p in self.world.waiting_for()
                   if not self.world.thinking[p.name].q.secret or self.reveal]
        state = "FAST-FORWARD" if self.ffwd is not None else "PAUSED" if self.control["paused"] else (
            "fastest" if self.control["speed"] <= 0 else f"{self.control['speed']:.2f}s / minute")
        if waiting and not self.control["paused"]:
            state = f"waiting for {', '.join(waiting)} to think"
        elif self.world.waiting_for() and not self.control["paused"]:
            state = "waiting…"
        s.blit(self.txt(self.f, f"turn {self.world.turn}   {state}", DIM), (210, 13))
        hint = ("click a resident · type + Enter to whisper · Tab pause · Up/Down speed · F2 secrets · F3 skip ahead · "
                + ("F4 calm view" if self.full_feed else "F4 full feed") + " · Esc deselect")
        img = self.txt(self.f_small, hint, DIM)
        s.blit(img, (self.WIN_W - img.get_width() - 12, 14))

    def portrait(self, p, scale):
        spr = px.person_sprite(p, "down", 0)
        return pygame.transform.scale(spr, (spr.get_width() * scale, spr.get_height() * scale))

    def draw_side(self):
        s = self.screen
        x0, y = self.MAP_W + 14, self.HUD_H + 12
        self.panel(pygame.Rect(self.MAP_W, self.HUD_H, self.SIDE_W, self.MAP_H + self.FEED_H))
        width = self.SIDE_W - 28
        p = self.selected
        if not p:
            people = self.world.people
            asleep = sum(1 for q in people if q.asleep)
            believers = sum(1 for q in people if q.rumor)
            s.blit(self.txt(self.f_big, "Millbrook", TEXT), (x0, y))
            y += 34
            for line in [f"{sum(1 for q in people if q.alive)} alive, {asleep} asleep",
                         f"{believers} believe a rumor (purple dot)",
                         "", "You are the ghost. Click someone to see",
                         "through their eyes, then type to whisper."]:
                s.blit(self.txt(self.f, line, TEXT if line else DIM), (x0, y))
                y += 22
            crime = self.world.crime
            if crime:
                y += 6
                dead = [q.name for q in people if not q.alive]
                found = [e.victim for e in crime.evidence if e.kind == "body" and e.found]
                held = [q.name for q in people if q.arrested]
                s.blit(self.txt(self.f, "The case", (240, 120, 110)), (x0, y))
                y += 22
                rows = [f"dead: {', '.join(dead) or 'nobody'}",
                        f"bodies found: {', '.join(found) or 'none'}",
                        f"in a cell: {', '.join(held) or 'nobody'}",
                        f"police suspect: {', '.join(crime.last_top or []) or 'nobody yet'}",
                        f"clues: {len(crime.clues)}   DNA tests pending: {len(crime.dna_pending)}"]
                if self.reveal:
                    rows.append(f"[secret] murderer: {crime.murderer.name}, {crime.motive} ({crime.target.name})")
                for row in rows:
                    for ln in wrap(self.f_small, row, width):
                        s.blit(self.txt(self.f_small, ln, TEXT), (x0, y))
                        y += 17
            y += 12
            s.blit(self.txt(self.f, "Who wears what", DIM), (x0, y))
            y += 24
            col = 0
            for job in [*JOB_C, *sorted({p.job for p in self.world.people} - set(JOB_C))]:   # new jobs last
                dummy = SimpleNamespace(name=job, job=job, look="a slim figure in a grey jacket")
                img = self.portrait(dummy, 3)
                cx = x0 + col * 124
                s.blit(img, (cx, y))
                s.blit(self.txt(self.f_small, job, TEXT), (cx + 34, y + 30))
                col += 1
                if col == 3:
                    col, y = 0, y + 58
            return
        img = self.portrait(p, 4)
        s.blit(img, (x0, y))
        tx = x0 + img.get_width() + 12
        s.blit(self.txt(self.f_big, p.name, JOB_C.get(p.job, TEXT)), (tx, y + 8))
        for k, ln in enumerate(wrap(self.f, f"{p.trait} {p.job}", width - img.get_width() - 12)):
            s.blit(self.txt(self.f, ln, TEXT), (tx, y + 40 + k * 20))
        for k, ln in enumerate(wrap(self.f_small, p.look, width - img.get_width() - 12)):
            s.blit(self.txt(self.f_small, ln, DIM), (tx, y + 62 + k * 17))
        y += img.get_height() + 8
        activity = p.shown_activity(reveal=self.reveal)
        here = self.world.town.place_name(p.pos)
        goal_place = p.current[1] if p.current else ""
        where = f"on the way to {goal_place}" if p.path and goal_place and goal_place != "street" else f"in {here}"
        lines = [
            (f"home: {p.home}" + (f"   work: {p.workplace}" if p.workplace else ""), DIM),
            (f"now: {activity}, {where}", TEXT),
        ]
        if p.plan and (not p.plan.secret or self.reveal):
            lines.append((f"plan: {p.plan.reason}", (250, 200, 120)))
        if p.arrested:
            lines.append(("held in a cell at the Police Station", (240, 120, 110)))
        if p.injured:
            lines.append(("injured", (240, 120, 110)))
        if p.weapon and (p.job in ("officer", "detective") or self.reveal):
            lines.append((f"carries a {p.weapon}", DIM))
        if p.rumor:
            src = "a voice" if p.rumor_from == "voice" else p.rumor_from
            lines.append((f"believes (from {src}): \"{p.rumor}\"", GHOST))
        lines.append((f"friends: {', '.join(sorted(p.friends)) or 'none'}", DIM))
        for text, color in lines:
            for ln in wrap(self.f, text, width):
                s.blit(self.txt(self.f, ln, color), (x0, y))
                y += 20
        y += 4
        s.blit(self.txt(self.f, "credibility", DIM), (x0, y))
        pygame.draw.rect(s, (60, 56, 70), (x0 + 92, y + 3, 150, 10))
        pygame.draw.rect(s, (120, 210, 120), (x0 + 92, y + 3, int(150 * p.credibility), 10))
        pygame.draw.rect(s, (24, 20, 28), (x0 + 92, y + 3, 150, 10), 1)
        y += 26
        agent = self.minds.get(p.name) or {"calls": [], "n": [0, 0], "cost": [0.0, 0.0]}
        if not (getattr(p.mind, "slow", False) or any(not c["secret"] or self.reveal for c in agent["calls"])):
            agent = None                      # not an agent (secret calls alone must not give anything away)
        seen = self.world.visible_to(p)
        s.blit(self.txt(self.f, f"sees ({len(seen)}):", DIM), (x0, y))
        y += 20
        shown = 3 if agent else 12            # leave room for what the agent thought
        for d, label, other in seen[:shown]:
            s.blit(self.txt(self.f_small, f"· {label}  ({d:.0f} m)", (250, 230, 160)), (x0 + 6, y))
            y += 17
        if len(seen) > shown:
            s.blit(self.txt(self.f_small, f"· and {len(seen) - shown} more", DIM), (x0 + 6, y))
            y += 17
        if not seen:
            s.blit(self.txt(self.f_small, "· nobody" if not p.asleep else "· nothing (asleep)", DIM), (x0 + 6, y))
            y += 17
        if agent:
            self.draw_mind(p, agent, x0, y + 10, width)

    def mind_lines(self, call, width):
        """One agent call laid out as lines (font, text, color, height, indent), cached until it changes."""
        key = (call["id"], call["v"], width)
        lines = self.mind_cache.get(key)
        if lines is not None:
            return lines
        if len(self.mind_cache) > 50:
            self.mind_cache.clear()
        lines = []
        f, fs = self.f, self.f_small

        def add(text, color=TEXT, font=fs, bullet=False):
            dx = font.size("· ")[0] if bullet else 0
            for k, ln in enumerate(wrap(font, text, width - dx)):
                lines.append((font, ("· " if k == 0 else "") + ln if bullet else ln, color, font.get_linesize(),
                              0 if k == 0 else dx))

        def gap(h=6):
            lines.append((fs, "", TEXT, h, 0))
        w, model, think, err = call["wake"], call["model"], call["think"], call["error"]
        if call["secret"]:
            add("[secret] the murderer's own thoughts", NOTABLE_C["secret"])
        add(f"{w['clock']}: woken for a {w.get('reason', '?')} question", DIM)
        add(w["text"].split(": ", 1)[-1], TEXT, f)
        if model:
            read = sum(model.get(k) or 0 for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
            toks = f" · {read} in / {model.get('output_tokens') or 0} out tokens"
            cost = model.get("estimated_cost_usd")
            add(f"answered in {(model.get('duration_ms') or 0) / 1000:.1f} s"
                + (f" · about ${cost:.4f}" if cost else "") + toks, DIM)
        if err:
            add(f"failed ({err.get('error', '?')}); the script decided instead", NOTABLE_C["secret"])
        elif not model:
            add("still thinking…", KIND_C["think"])
        args = next((t.get("args") for t in call["tools"] if t.get("accepted")), None)
        if think:
            args = {"thought": think["text"], "feeling": think.get("feeling"), "reasoning": think.get("reasoning"),
                    "option": think.get("choice")}
        if args:
            gap()
            add(f"thought: {args.get('thought', '')}", KIND_C["think"], f)
            add(f"felt {args.get('feeling') or '?'} · chose {args.get('option') or '?'}", TEXT)
            if args.get("reasoning"):
                add(f"why: {args['reasoning']}", TEXT)
        for t in call["tools"]:
            if not t.get("accepted"):
                add(f"refused: choose('{(t.get('args') or {}).get('option', '')}'): {t.get('refusal')}",
                    NOTABLE_C["secret"])
        if model and model.get("said"):
            add(f"said: {model['said']}", TEXT)
        inbox = w.get("inbox") or []
        gap()
        total = w.get("inbox_items", len(inbox))
        add(f"perceived since last time ({total}" + (f", last {len(inbox)} shown" if total > len(inbox) else "") + "):",
            DIM, f)
        for item in inbox:
            add(item, (250, 230, 160), fs, True)
        if not inbox:
            add("· nothing new", DIM)
        if model and model.get("prompt"):
            gap()
            add("the prompt it read:", DIM, f)
            told, folded = {f"- {item}" for item in inbox}, False
            for para in model["prompt"].split("\n"):
                if para in told:                    # the perceptions listed above: one line for all of them
                    if not folded:
                        add(f"- (the {len(inbox)} perceptions above)", (190, 184, 170), fs)
                    folded = True
                elif para.strip():
                    add(para, (190, 184, 170), fs)
                else:
                    gap(5)
        self.mind_cache[key] = lines
        return lines

    def draw_mind(self, p, agent, x0, y, width):
        """What the agent behind this resident perceived, thought and cost; scrolls with the mouse wheel."""
        s = self.screen
        calls = [c for c in agent["calls"] if not c["secret"] or self.reveal]
        n, cost = agent["n"][0], agent["cost"][0]
        if self.reveal:
            n, cost = n + agent["n"][1], cost + agent["cost"][1]
        pygame.draw.line(s, PANEL_EDGE, (x0, y - 5), (x0 + width, y - 5))
        model = (calls[-1]["wake"].get("model") if calls else None) or "Claude"
        s.blit(self.txt(self.f, f"Agent mind ({model})", JOB_C["clerk"]), (x0, y))
        y += 20
        total = f"{n} call{'s' * (n != 1)} · about ${cost:.4f} in all"
        if self.reveal and agent["n"][1]:
            total += f" ({agent['n'][1]} secret)"
        t = self.world.thinking.get(p.name)
        if t and (not t.q.secret or self.reveal):
            total += f" · thinking now ({t.q.kind}, {self.world.turn - t.turn} min)"
        for ln in wrap(self.f_small, total, width):
            s.blit(self.txt(self.f_small, ln, DIM), (x0, y))
            y += 17
        y += 4
        bottom = self.HUD_H + self.MAP_H + self.FEED_H - 8
        if not calls:
            s.blit(self.txt(self.f_small, "No calls yet.", DIM), (x0, y))
            return
        lines = self.mind_lines(calls[-1], width)
        if self.scroll_for != (p.name, calls[-1]["id"]):   # a new resident or a new call starts at the top
            self.scroll_for, self.side_scroll = (p.name, calls[-1]["id"]), 0
        height = sum(line[3] for line in lines)
        room = bottom - y
        self.side_scroll = min(self.side_scroll, max(0, height - room + 18))
        clip = s.get_clip()
        s.set_clip(pygame.Rect(x0 - 4, y, width + 8, room))
        ly = y - self.side_scroll
        for font, text, color, h, dx in lines:
            if ly + h > y and ly < bottom and text:
                s.blit(self.txt(font, text, color), (x0 + dx, ly))
            ly += h
        s.set_clip(clip)
        if height > room:
            more = "scroll for more ▾" if ly > bottom else "▴ scroll up"
            img = self.txt(self.f_small, more, (10, 8, 16))
            tag = pygame.Rect(x0 + width - img.get_width() - 8, bottom - img.get_height() - 2, img.get_width() + 8,
                              img.get_height() + 2)
            pygame.draw.rect(s, (200, 190, 230), tag)
            s.blit(img, (tag.x + 4, tag.y + 1))

    def story_line(self):
        """Where the case stands, in one line (only what the town knows, plus the murderer under F2)."""
        crime, people = self.world.crime, self.world.people
        if not crime:
            return "A peaceful town tonight: there is no murderer."
        dead = sum(1 for q in people if not q.alive)
        found = [e.victim for e in crime.evidence if e.kind == "body" and e.found]
        held = [q.name for q in people if q.arrested]
        parts = [f"bodies found: {', '.join(found)}" if found else "no body found yet"]
        if dead > len(found):
            parts.append(f"{dead - len(found)} dead not yet found")
        if crime.case_open or found:
            parts.append(f"police suspect {', '.join(crime.last_top)}" if crime.last_top else "police have no suspect")
        if held:
            parts.append(f"in a cell: {', '.join(held)}")
        if self.reveal:
            parts.append(f"[secret] murderer: {crime.murderer.name}")
        return "Case: " + " · ".join(parts)

    def thinking_line(self):
        """Who is thinking right now; secret questions (the murderer's) only under F2."""
        now = []
        for name, t in list(self.world.thinking.items()):
            if t.q.secret and not self.reveal:
                continue
            mins = self.world.turn - t.turn
            now.append(f"{name} ({'secret ' if t.q.secret else ''}{t.q.kind}, {mins} min)")
        if now:
            return "Thinking now: " + ", ".join(now)
        agents = [p.name for p in self.world.people if getattr(p.mind, "slow", False) and p.alive]
        if agents:
            return f"Agents: {', '.join(agents)}, nobody is thinking right now."
        return "No agents in town: everyone follows the script."

    def draw_now(self, top):
        """The calm view: the case, who is thinking, and the last few notable moments."""
        s = self.screen
        x, width = 14, self.MAP_W - 28
        s.blit(self.txt(self.f, "Now", DIM), (x, top + 10))
        hint = self.txt(self.f_small, "F4: full feed", DIM)
        s.blit(hint, (self.MAP_W - hint.get_width() - 12, top + 12))
        y = top + 36
        step = 24
        s.blit(self.txt(self.f, self.fit(self.f, self.story_line(), width), (240, 160, 150)), (x, y))
        y += step
        s.blit(self.txt(self.f, self.fit(self.f, self.thinking_line(), width), KIND_C["think"]), (x, y))
        y += step
        rows = (top + self.FEED_H - 8 - y) // step
        ticks, lines = self.reply
        reply = lines and pygame.time.get_ticks() - ticks < REPLY_MS
        moments = [m for m in self.notable if not m[3] or self.reveal][-(rows - (1 if reply else 0)):]
        if not moments and not reply:
            s.blit(self.txt(self.f, "Nothing notable has happened yet.", DIM), (x, y))
        tx = x + self.f.size("Day 9 00:00")[0] + 14
        for clock, text, note, _ in moments:
            s.blit(self.txt(self.f_small, clock, DIM), (x, y + 2))
            s.blit(self.txt(self.f, self.fit(self.f, text, self.MAP_W - tx - 14), NOTABLE_C[note]), (tx, y))
            y += step
        if reply:
            answer = [ln for ln in lines if not ln.startswith("> ")] or lines   # the answer, not the echoed command
            more = f"   (F4: all {len(answer)} lines)" if len(answer) > 1 else ""
            text = self.fit(self.f, answer[0].strip(), width - self.f.size(more)[0]) + more
            s.blit(self.txt(self.f, text, KIND_C["ui"]), (x, y))

    def draw_feed(self):
        s = self.screen
        top = self.HUD_H + self.MAP_H
        rect = pygame.Rect(0, top, self.MAP_W, self.FEED_H)
        pygame.draw.rect(s, (18, 16, 24), rect)
        pygame.draw.rect(s, PANEL_EDGE, rect, 2)
        if not self.full_feed:
            self.draw_now(top)
            return
        hint = self.txt(self.f_small, "F4: calm view", DIM)
        s.blit(hint, (self.MAP_W - hint.get_width() - 12, top + 8))
        y = top + self.FEED_H - 8
        for kind, clock, text, secret in reversed(self.feed):
            if secret and not self.reveal:
                continue
            if secret:
                kind = "error"
            lines = wrap(self.f_small, text, self.MAP_W - 130)
            for ln in reversed(lines):
                y -= 17
                if y < top + 24:
                    return
                s.blit(self.txt(self.f_small, ln, KIND_C.get(kind, TEXT)), (108, y))
            s.blit(self.txt(self.f_small, clock, DIM), (12, y))

    def draw_input(self):
        s = self.screen
        top = self.WIN_H - self.INPUT_H
        self.panel(pygame.Rect(0, top, self.WIN_W, self.INPUT_H))
        prompt = f"whisper to {self.selected.name} ›" if self.selected else "command ›"
        p_img = self.txt(self.f, prompt, GHOST)
        s.blit(p_img, (12, top + 12))
        cursor = "_" if (pygame.time.get_ticks() // 500) % 2 else ""
        s.blit(self.txt(self.f, self.input + cursor, TEXT), (22 + p_img.get_width(), top + 12))

    # --- loop -------------------------------------------------------------
    def run(self, screenshot=None):
        frames = 0
        while self.control["running"]:
            for ev in pygame.event.get():
                self.handle_event(ev)
            self.advance()
            self.draw()
            frames += 1
            if screenshot and frames == screenshot[1]:
                pygame.image.save(self.screen, screenshot[0])
                self.control["running"] = False
                self.control["reason"] = "screenshot taken"
            self.clock.tick(60)
        pygame.quit()
