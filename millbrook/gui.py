"""Pygame window for Millbrook: the town map, the residents, an event feed and the ghost's whisper box."""

import math
import os
import time
from collections import deque

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from .town import DOOR, FLOOR, LAMPS, WALL, H, W  # noqa: E402
from .world import TALK_RANGE  # noqa: E402

TILE = 20
HUD_H = 34
MAP_W, MAP_H = W * TILE, H * TILE
FEED_H = 196
INPUT_H = 38
SIDE_W = 390
WIN_W, WIN_H = MAP_W + SIDE_W, HUD_H + MAP_H + FEED_H + INPUT_H

BG = (24, 24, 30)
PANEL = (34, 34, 42)
TEXT = (226, 222, 214)
DIM = (140, 138, 132)
GHOST = (186, 140, 255)

STREET_C = (64, 62, 58)
WALL_C = (36, 32, 30)
DOOR_C = (150, 104, 58)
FLOOR_C = {"home": (128, 102, 80), "work": (92, 106, 124), "public": (112, 122, 86)}
MARKET_C = (156, 142, 100)

JOB_C = {
    "officer": (70, 130, 240), "detective": (40, 80, 200), "barkeep": (40, 180, 170),
    "cook": (90, 200, 160), "baker": (240, 210, 140), "doctor": (245, 245, 245),
    "nurse": (210, 230, 240), "smith": (190, 90, 60), "clerk": (170, 120, 210),
    "mayor": (220, 80, 200), "merchant": (240, 150, 50), "laborer": (150, 110, 70),
    "retired": (160, 160, 160), "drifter": (110, 190, 90),
}

KIND_C = {
    "message": (226, 222, 214), "think": (150, 200, 255), "person": GHOST,
    "error": (255, 110, 100), "event": (200, 190, 140), "perceive": (170, 170, 170),
    "ui": (130, 220, 160),
}

COMMANDS = {"whisper", "look", "where", "who", "map", "pause", "resume", "speed", "help", "quit"}
BUBBLE_MS = 2600
BUBBLE_TURNS = 12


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


def darkness(minute):
    """0 by day, 1 by night, with a dusk and dawn ramp."""
    if 6.5 * 60 <= minute < 18.5 * 60:
        return 0.0
    if 18.5 * 60 <= minute < 19.5 * 60:
        return (minute - 18.5 * 60) / 60
    if 5.5 * 60 <= minute < 6.5 * 60:
        return 1 - (minute - 5.5 * 60) / 60
    return 1.0


class App:
    def __init__(self, world, ghost, control, schedule):
        pygame.init()
        pygame.display.set_caption("Ghost of Millbrook")
        self.screen = pygame.display.set_mode((WIN_W, WIN_H))
        self.clock = pygame.time.Clock()
        self.f_small = pygame.font.Font(None, 18)
        self.f = pygame.font.Font(None, 21)
        self.f_big = pygame.font.Font(None, 30)
        self.world, self.ghost, self.control, self.schedule = world, ghost, control, schedule
        self.feed = deque(maxlen=200)
        self.bubbles = {}         # name -> (text, color, expires_ms, thought)
        self.rings = {}           # name -> (color, expires_ms)
        self.selected = None
        self.reveal = False
        self.input = ""
        self.prev_pos = {p.name: p.pos for p in world.people}
        self.last_step = time.monotonic()
        self.map_surface = self._draw_static_map()
        self.night_cache = (None, None)
        ghost.out = self.ui_line
        world.log.listeners.append(self.on_log)
        pygame.key.start_text_input()

    # --- log and feed -----------------------------------------------------
    def ui_line(self, text):
        for line in str(text).splitlines():
            self.feed.append(("ui", self.world.clock_text(), line, False))

    def on_log(self, e):
        now = pygame.time.get_ticks()
        kind, who = e["kind"], e["who"]
        if kind == "message":
            self.bubbles[who] = (e.get("line", e["text"]), TEXT, now + BUBBLE_MS, False, self.world.turn)
            for name in e.get("overheard_clearly", []):
                self.rings[name] = ((250, 220, 90), now + 1200, self.world.turn)
        elif kind == "think" and not e.get("secret"):
            self.bubbles[who] = (e["text"].split(" ", 1)[1] if " " in e["text"] else e["text"],
                                 KIND_C["think"], now + BUBBLE_MS + 800, True, self.world.turn)
        elif kind == "person" and e.get("action") == "whisper":
            self.rings[e["to"]] = (GHOST, now + 2500, self.world.turn)
        cause = str(e.get("cause", ""))
        show = kind in ("message", "think", "person", "error") or (
            kind == "event" and cause not in ("setup", "routine", "plan expired", "") and not cause.startswith("plan"))
        if show:
            self.feed.append((kind, e["clock"], e["text"], bool(e.get("secret"))))

    # --- static map -------------------------------------------------------
    def _draw_static_map(self):
        town = self.world.town
        surf = pygame.Surface((MAP_W, MAP_H))
        for y in range(H):
            for x in range(W):
                ch = town.grid[y][x]
                r = pygame.Rect(x * TILE, y * TILE, TILE, TILE)
                if ch == WALL:
                    c = WALL_C
                elif ch == DOOR:
                    c = DOOR_C
                elif ch == FLOOR:
                    b = town.building_at((x, y))
                    c = MARKET_C if not b.walled else FLOOR_C[b.kind]
                    if (x + y) % 2:
                        c = tuple(max(0, v - 8) for v in c)
                else:
                    c = STREET_C if (x + y) % 2 else tuple(v + 4 for v in STREET_C)
                surf.fill(c, r)
        for b in town.buildings.values():
            label = self.f_small.render(b.name, True, (20, 20, 20))
            cx = (b.x + b.w / 2) * TILE - label.get_width() / 2
            cy = (b.y + b.h - (1.6 if b.walled else 1.1)) * TILE
            surf.blit(label, (cx, cy))
        for lx, ly in LAMPS:
            pygame.draw.circle(surf, (90, 80, 60), (lx * TILE + TILE // 2, ly * TILE + TILE // 2), 5)
            pygame.draw.circle(surf, (255, 220, 120), (lx * TILE + TILE // 2, ly * TILE + TILE // 2), 3)
        return surf

    def _night_overlay(self):
        m = self.world.minute_of_day
        if self.night_cache[0] == m:
            return self.night_cache[1]
        dark = darkness(m)
        overlay = None
        if dark > 0:
            overlay = pygame.Surface((MAP_W, MAP_H), pygame.SRCALPHA)
            town = self.world.town
            for y in range(H):
                for x in range(W):
                    lit = town.is_lit((x, y), m) if dark >= 1 else False
                    alpha = int((55 if lit else 175) * dark)
                    color = (40, 30, 10, alpha) if lit else (8, 10, 30, alpha)
                    overlay.fill(color, (x * TILE, y * TILE, TILE, TILE))
        self.night_cache = (m, overlay)
        return overlay

    # --- simulation -------------------------------------------------------
    def advance(self):
        if self.world.finished:
            self.control["paused"] = True
            self.control["reason"] = self.world.finished
        if self.control["paused"]:
            self.last_step = time.monotonic()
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
            self.world.step()
            self.last_step = time.monotonic()
            if self.world.finished:
                break
            limit = self.control.get("turns", 0)
            if limit and self.world.turn >= limit:
                self.control["running"] = False
                self.control["reason"] = f"reached {limit} turns"
                break

    def draw_pos(self, p):
        speed = self.control["speed"]
        frac = 1.0 if speed <= 0 or self.control["paused"] else min(1.0, (time.monotonic() - self.last_step) / speed)
        px, py = self.prev_pos.get(p.name, p.pos)
        x = px + (p.pos[0] - px) * frac
        y = py + (p.pos[1] - py) * frac
        return x * TILE + TILE / 2, HUD_H + y * TILE + TILE / 2

    # --- input ------------------------------------------------------------
    def handle_event(self, ev):
        if ev.type == pygame.QUIT:
            self.control["running"] = False
            self.control["reason"] = "window closed"
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            mx, my = ev.pos
            if mx < MAP_W and HUD_H <= my < HUD_H + MAP_H:
                best, best_d = None, TILE * 0.9
                for p in self.world.living():
                    x, y = self.draw_pos(p)
                    d = math.hypot(mx - x, my - y)
                    if d < best_d:
                        best, best_d = p, d
                if best is not self.selected:
                    self.selected = best
                    if best:
                        self.ghost.handle(f"look {best.name}", self.control)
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

    # --- drawing ----------------------------------------------------------
    def draw(self):
        s = self.screen
        s.fill(BG)
        s.blit(self.map_surface, (0, HUD_H))
        overlay = self._night_overlay()
        if overlay:
            s.blit(overlay, (0, HUD_H))
        self.draw_evidence()
        self.draw_perception()
        self.draw_people()
        self.draw_bubbles()
        self.draw_hud()
        self.draw_side()
        self.draw_feed()
        self.draw_input()
        self.draw_banner()
        pygame.display.flip()

    def draw_perception(self):
        p = self.selected
        if not p:
            return
        cx, cy = self.draw_pos(p)
        ring = pygame.Surface((MAP_W, MAP_H), pygame.SRCALPHA)
        pygame.draw.circle(ring, (250, 220, 90, 28), (cx, cy - HUD_H), TALK_RANGE * TILE)
        pygame.draw.circle(ring, (250, 220, 90, 90), (cx, cy - HUD_H), TALK_RANGE * TILE, 1)
        s = self.screen
        s.blit(ring, (0, HUD_H))
        for d, label, other in self.world.visible_to(p):
            ox, oy = self.draw_pos(other)
            pygame.draw.line(s, (150, 150, 150), (cx, cy), (ox, oy), 1)

    def draw_people(self):
        s = self.screen
        now = pygame.time.get_ticks()
        seen = {}
        if self.selected:
            seen = {o.name: label for _, label, o in self.world.visible_to(self.selected)}
        if self.selected and not self.selected.alive:
            self.selected = None
        crime = self.world.crime
        for p in self.world.living():
            x, y = self.draw_pos(p)
            color = JOB_C.get(p.job, (200, 200, 200))
            faded = self.selected is not None and p is not self.selected and p.name not in seen
            if p.asleep:
                color = tuple(int(c * 0.45) for c in color)
            if faded:
                color = tuple(int(c * 0.35 + 20) for c in color)
            ring = self.rings.get(p.name)
            if ring and ring[1] > now and self.world.turn - ring[2] <= BUBBLE_TURNS:
                pulse = 3 + 2 * math.sin(now / 120)
                pygame.draw.circle(s, ring[0], (x, y), TILE * 0.5 + pulse, 2)
            pygame.draw.circle(s, (15, 15, 15), (x, y), TILE * 0.38 + 1)
            pygame.draw.circle(s, color, (x, y), TILE * 0.38)
            if p.injured:
                pygame.draw.circle(s, (220, 40, 40), (x, y), TILE * 0.38, 2)
            if p.arrested:
                for dx in (-5, 0, 5):
                    pygame.draw.line(s, (200, 200, 210), (x + dx, y - 9), (x + dx, y + 9), 2)
            if self.reveal and crime and p is crime.murderer:
                pygame.draw.circle(s, (255, 30, 30), (x, y), TILE * 0.62, 3)
            if p.rumor:
                pygame.draw.circle(s, GHOST, (x + 6, y - 6), 3)
            if p.asleep:
                s.blit(self.f_small.render("z", True, (200, 200, 255)), (x + 5, y - 14))
            if p is self.selected:
                pygame.draw.circle(s, (255, 255, 255), (x, y), TILE * 0.55, 2)
                self._label(p.name, x, y + 11, (255, 255, 255))
            elif p.name in seen and seen[p.name] != "someone":
                self._label(seen[p.name], x, y + 11, (250, 230, 160))
        mx, my = pygame.mouse.get_pos()
        for p in self.world.living():
            x, y = self.draw_pos(p)
            if math.hypot(mx - x, my - y) < TILE * 0.5:
                self._label(f"{p.name} ({p.job})", x, y - 22, (255, 255, 255))
                break

    def _label(self, text, x, y, color):
        img = self.f_small.render(text, True, color)
        bg = pygame.Surface((img.get_width() + 6, img.get_height() + 2), pygame.SRCALPHA)
        bg.fill((0, 0, 0, 150))
        self.screen.blit(bg, (x - bg.get_width() / 2, y))
        self.screen.blit(img, (x - img.get_width() / 2 , y + 1))

    def draw_bubbles(self):
        now = pygame.time.get_ticks()
        by_name = {p.name: p for p in self.world.people}
        for name, (text, color, expires, thought, turn) in list(self.bubbles.items()):
            if expires < now or name not in by_name or self.world.turn - turn > BUBBLE_TURNS:
                del self.bubbles[name]
                continue
            x, y = self.draw_pos(by_name[name])
            short = text if len(text) <= 46 else text[:44] + "…"
            img = self.f_small.render(short, True, (20, 20, 20) if not thought else (20, 30, 60))
            w, h = img.get_width() + 12, img.get_height() + 8
            bx = min(max(2, x - w / 2), MAP_W - w - 2)
            by = max(HUD_H + 2, y - TILE - h)
            fill = (245, 242, 230) if not thought else (205, 225, 255)
            pygame.draw.rect(self.screen, fill, (bx, by, w, h), border_radius=8)
            if thought:
                pygame.draw.circle(self.screen, fill, (x + 4, by + h + 4), 3)
            else:
                pygame.draw.polygon(self.screen, fill, [(x - 4, by + h), (x + 4, by + h), (x, by + h + 6)])
            self.screen.blit(img, (bx + 6, by + 4))

    def draw_evidence(self):
        crime = self.world.crime
        if not crime:
            return
        s = self.screen
        for ev in crime.evidence:
            if ev.details.get("removed"):
                continue
            x = ev.pos[0] * TILE + TILE / 2
            y = HUD_H + ev.pos[1] * TILE + TILE / 2
            if ev.kind == "blood":
                for dx, dy, r in ((-4, 3, 6), (5, -2, 4), (2, 6, 3)):
                    pygame.draw.circle(s, (120, 10, 15), (x + dx, y + dy), r)
            elif ev.kind == "body":
                pygame.draw.line(s, (230, 40, 40), (x - 7, y - 7), (x + 7, y + 7), 3)
                pygame.draw.line(s, (230, 40, 40), (x - 7, y + 7), (x + 7, y - 7), 3)
                self._label(ev.victim + ("" if ev.found else " (not found yet)"), x, y + 10, (255, 140, 130))
            elif ev.kind == "weapon":
                pygame.draw.line(s, (210, 210, 220), (x + 2, y - 8), (x + 10, y - 2), 3)

    def draw_banner(self):
        if not self.world.finished:
            return
        text = f"The run is over: {self.world.finished}."
        img = self.f_big.render(text, True, (255, 255, 255))
        w, h = img.get_width() + 40, img.get_height() + 24
        x, y = (MAP_W - w) / 2, HUD_H + 20
        box = pygame.Surface((w, h), pygame.SRCALPHA)
        box.fill((120, 20, 20, 220))
        self.screen.blit(box, (x, y))
        self.screen.blit(img, (x + 20, y + 12))

    def draw_hud(self):
        s = self.screen
        s.fill(PANEL, (0, 0, WIN_W, HUD_H))
        s.blit(self.f_big.render(self.world.clock_text(), True, TEXT), (10, 7))
        state = "PAUSED" if self.control["paused"] else (
            "fastest" if self.control["speed"] <= 0 else f"{self.control['speed']:.2f}s / minute")
        s.blit(self.f.render(f"turn {self.world.turn}   {state}", True, DIM), (180, 10))
        hint = "click a resident · type + Enter to whisper · Tab pause · Up/Down speed · Esc deselect · F2 secrets"
        img = self.f_small.render(hint, True, DIM)
        s.blit(img, (WIN_W - img.get_width() - 10, 11))

    def draw_side(self):
        s = self.screen
        x0, y = MAP_W + 12, HUD_H + 10
        s.fill(PANEL, (MAP_W, HUD_H, SIDE_W, MAP_H + FEED_H))
        width = SIDE_W - 24
        p = self.selected
        if not p:
            people = self.world.people
            asleep = sum(1 for q in people if q.asleep)
            believers = sum(1 for q in people if q.rumor)
            s.blit(self.f_big.render("Millbrook", True, TEXT), (x0, y))
            y += 34
            for line in [f"{sum(1 for q in people if q.alive)} alive, {asleep} asleep",
                         f"{believers} believe a rumor (purple dot)",
                         "", "You are the ghost. Click someone to see",
                         "through their eyes, then type to whisper."]:
                s.blit(self.f.render(line, True, TEXT if line else DIM), (x0, y))
                y += 22
            crime = self.world.crime
            if crime:
                y += 6
                dead = [q.name for q in people if not q.alive]
                found = [e.victim for e in crime.evidence if e.kind == "body" and e.found]
                held = [q.name for q in people if q.arrested]
                s.blit(self.f.render("The case", True, (240, 120, 110)), (x0, y))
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
                        s.blit(self.f_small.render(ln, True, TEXT), (x0, y))
                        y += 17
            y += 10
            s.blit(self.f.render("Jobs", True, DIM), (x0, y))
            y += 22
            col = 0
            for job, c in JOB_C.items():
                cx = x0 + col * 120
                pygame.draw.circle(s, c, (cx + 7, y + 8), 7)
                s.blit(self.f_small.render(job, True, TEXT), (cx + 20, y + 2))
                col += 1
                if col == 3:
                    col, y = 0, y + 22
            return
        s.blit(self.f_big.render(p.name, True, JOB_C.get(p.job, TEXT)), (x0, y))
        y += 32
        activity = "asleep" if p.asleep else (p.current[0] if p.current else "?")
        here = self.world.town.place_name(p.pos)
        goal_place = p.current[1] if p.current else ""
        if p.path and goal_place and goal_place != "street":
            where = f"on the way to {goal_place}"
        else:
            where = f"in {here}"
        lines = [
            (f"{p.trait} {p.job}", TEXT),
            (p.look, DIM),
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
                s.blit(self.f.render(ln, True, color), (x0, y))
                y += 20
        y += 4
        s.blit(self.f.render("credibility", True, DIM), (x0, y))
        pygame.draw.rect(s, (60, 60, 70), (x0 + 90, y + 3, 150, 10))
        pygame.draw.rect(s, (120, 210, 120), (x0 + 90, y + 3, int(150 * p.credibility), 10))
        y += 26
        seen = self.world.visible_to(p)
        s.blit(self.f.render(f"sees ({len(seen)}):", True, DIM), (x0, y))
        y += 20
        for d, label, other in seen[:12]:
            s.blit(self.f_small.render(f"· {label}  ({d:.0f} m)", True, (250, 230, 160)), (x0 + 6, y))
            y += 17
        if not seen:
            s.blit(self.f_small.render("· nobody" if not p.asleep else "· nothing (asleep)", True, DIM), (x0 + 6, y))

    def draw_feed(self):
        s = self.screen
        top = HUD_H + MAP_H
        s.fill((20, 20, 26), (0, top, MAP_W, FEED_H))
        y = top + FEED_H - 6
        for kind, clock, text, secret in reversed(self.feed):
            if secret and not self.reveal:
                continue
            if secret:
                kind = "error"
            lines = wrap(self.f_small, text, MAP_W - 120)
            for ln in reversed(lines):
                y -= 17
                if y < top + 4:
                    return
                s.blit(self.f_small.render(ln, True, KIND_C.get(kind, TEXT)), (100, y))
            s.blit(self.f_small.render(clock, True, DIM), (8, y))

    def draw_input(self):
        s = self.screen
        top = WIN_H - INPUT_H
        s.fill(PANEL, (0, top, WIN_W, INPUT_H))
        if self.selected:
            prompt = f"whisper to {self.selected.name} ›"
        else:
            prompt = "command ›"
        p_img = self.f.render(prompt, True, GHOST)
        s.blit(p_img, (10, top + 11))
        cursor = "|" if (pygame.time.get_ticks() // 500) % 2 else ""
        s.blit(self.f.render(self.input + cursor, True, TEXT), (20 + p_img.get_width(), top + 11))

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
