"""Procedural pixel art for Millbrook, in an oblique (3/4, "1.5D") top-down view.

Everything is painted in code at a low art resolution (T art pixels per tile) and later
scaled up by a whole number, so pixels stay crisp. The ground is seen from above; walls,
people, lamps and trees show their front face and reach up into the row behind them.
Buildings are cut away (no roofs, low south walls) so the ghost can see inside.

Residents are drawn from their description: "a tall figure in a red coat" is tall and
wears a red coat, so the player can check a witness's words with their own eyes.
"""

import hashlib
import math
import random

import pygame

from .town import DOOR, FLOOR, STREET, WALL

T = 10            # art pixels per tile
WALL_H = 10       # tall walls (north and side)
LOW_H = 3         # cut-away south walls
STRIP_UP = 22     # how far tall things reach above their own row
SPRITE_W, SPRITE_H = 10, 20
FOOT_Y = 8        # feet sit this many art pixels below the top of their tile


def seeded(*keys):
    digest = hashlib.md5(repr(keys).encode()).hexdigest()
    return random.Random(int(digest[:12], 16))


def shade(c, k):
    return tuple(max(0, min(255, int(v * k))) for v in c[:3])


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# --- palettes ------------------------------------------------------------------
CLOTH = {
    "red": (178, 52, 52), "green": (64, 128, 70), "grey": (128, 128, 132),
    "blue": (56, 88, 168), "brown": (120, 80, 48), "black": (44, 42, 50),
    "yellow": (214, 178, 60), "white": (226, 224, 216),
}
SKINS = [(242, 204, 170), (226, 180, 140), (196, 144, 104), (150, 102, 70), (112, 76, 52)]
HAIRS = [(40, 30, 26), (96, 60, 34), (150, 82, 40), (214, 178, 110), (70, 46, 30)]
JOB_SHIRT = {
    "officer": (58, 76, 140), "detective": (110, 96, 80), "barkeep": (150, 140, 120),
    "cook": (220, 220, 214), "baker": (226, 222, 210), "doctor": (232, 236, 240),
    "nurse": (214, 230, 238), "smith": (110, 96, 84), "clerk": (150, 150, 170),
    "mayor": (110, 60, 120), "merchant": (160, 120, 70), "laborer": (130, 110, 90),
    "retired": (140, 130, 120), "drifter": (110, 120, 90),
}
PANTS = (54, 52, 66)
SHOES = (34, 26, 22)
OUTLINE = (24, 20, 26)

STYLES = {
    "home": dict(wall=(222, 204, 168), beam=(112, 74, 46), top=(132, 92, 62), floor="planks", fc=(156, 112, 72)),
    "Police Station": dict(wall=(150, 158, 172), beam=(52, 72, 124), top=(84, 90, 104), floor="flags", fc=(126, 132, 144)),
    "Tavern": dict(wall=(156, 108, 66), beam=(86, 54, 32), top=(104, 66, 40), floor="planks", fc=(116, 78, 48)),
    "Bakery": dict(wall=(236, 230, 214), beam=(176, 92, 66), top=(150, 74, 52), floor="tiles", fc=(198, 132, 94)),
    "Clinic": dict(wall=(232, 234, 230), beam=(196, 64, 64), top=(156, 166, 176), floor="checker", fc=(222, 232, 232)),
    "Smithy": dict(wall=(104, 98, 96), beam=(60, 56, 56), top=(72, 66, 64), floor="stone", fc=(88, 82, 80)),
    "Town Hall": dict(wall=(212, 192, 146), beam=(150, 116, 64), top=(140, 116, 80), floor="flags", fc=(178, 168, 148)),
    "Market": dict(floor="paving", fc=(190, 168, 122)),
}

COBBLE = (112, 104, 94)
GRASS = (84, 126, 62)

# new kinds of places (town.PLACE_STYLES): the game manager picks one of these looks
PLACE_ART = {
    "chapel": dict(wall=(214, 210, 198), beam=(96, 92, 110), top=(124, 120, 130), floor="flags", fc=(168, 162, 150), face="stone"),
    "school": dict(wall=(178, 112, 84), beam=(92, 60, 40), top=(110, 72, 50), floor="planks", fc=(176, 136, 92), face="timber"),
    "workshop": dict(wall=(150, 92, 72), beam=(82, 62, 52), top=(96, 70, 60), floor="stone", fc=(120, 108, 96), face="stone"),
    "shop": dict(wall=(228, 218, 192), beam=(64, 112, 92), top=(90, 120, 100), floor="tiles", fc=(184, 160, 126), face="lines"),
    "garden": dict(wall=(150, 150, 150), beam=(90, 90, 90), top=(110, 110, 110), floor="garden", fc=GRASS, face="stone"),
}
PLACE_SHIRTS = [(150, 70, 70), (70, 110, 150), (90, 130, 80), (150, 120, 60), (120, 80, 140), (60, 120, 120)]


def style_of(b):
    if b.kind == "home":
        return STYLES["home"]
    return STYLES.get(b.name) or PLACE_ART[b.place["style"] if b.place else "shop"]


# =================================================================================
class TownArt:
    """Static layers: the ground, one strip of tall things per row, and light sources."""

    def __init__(self, town):
        self.town = town
        W, H = self.W, self.H = town.w, town.h
        self.ground = pygame.Surface((W * T, H * T))
        self.rows = [pygame.Surface((W * T, T + STRIP_UP), pygame.SRCALPHA) for _ in range(H)]
        self.lamps = [(lx * T + 5, ly * T + FOOT_Y - 13) for lx, ly in town.lamps]   # lantern centres
        self.fires = []       # (x, y) art coords of ovens and forges
        self.interiors = []   # (rect, building) for indoor light
        self.signs = []       # (text, art_x, art_y) labels above doors
        self._grass = set()
        self._paint_ground()
        self._paint_furniture()
        self._paint_walls()
        self._paint_props()

    # --- helpers -----------------------------------------------------------------
    def rfill(self, row, color, rect):
        """Fill a rect given in absolute art coords into a row strip."""
        if 0 <= row < self.H:
            x, y, w, h = rect
            self.rows[row].fill(color, (x, y - (row * T - STRIP_UP), w, h))

    def rpx(self, row, color, x, y):
        self.rfill(row, color, (x, y, 1, 1))

    # --- ground ------------------------------------------------------------------
    def _paint_ground(self):
        town, g = self.town, self.ground
        W, H = self.W, self.H
        built = {(x, y) for y in range(H) for x in range(W) if town.grid[y][x] != STREET}
        for y in range(H):
            for x in range(W):
                ch = town.grid[y][x]
                ox, oy = x * T, y * T
                rng = seeded("g", x, y)
                if ch == STREET:
                    near = any((x + dx, y + dy) in built for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                    if near or (x, y) in town.paved:
                        self._cobble(g, ox, oy, rng)
                    else:
                        self._grass.add((x, y))
                        self._grass_tile(g, ox, oy, rng)
                elif ch in (FLOOR, DOOR):
                    b = town.building_at((x, y))
                    if b is None:   # a door tile: the threshold
                        b = next(bb for bb in town.buildings.values() if bb.door == (x, y))
                    self._floor(g, b, x, y, rng)
                else:
                    g.fill((40, 34, 32), (ox, oy, T, T))
        # soft shadow along the foot of every tall wall
        for y in range(H):
            for x in range(W):
                if town.grid[y][x] == WALL and y + 1 < H and town.grid[y + 1][x] != WALL:
                    b = self._building_of_wall(x, y)
                    if b and y != b.y + b.h - 1:
                        continue
                    shadow = pygame.Surface((T, 3), pygame.SRCALPHA)
                    shadow.fill((0, 0, 0, 50))
                    g.blit(shadow, (x * T, (y + 1) * T))

    def _cobble(self, g, ox, oy, rng):
        g.fill(shade(COBBLE, 0.72), (ox, oy, T, T))
        for row in range(0, T, 5):
            off = rng.randint(0, 3)
            for col in range(-off, T, 5):
                c = shade(COBBLE, rng.uniform(0.9, 1.12))
                g.fill(c, (ox + max(col, 0), oy + row, min(4, 4 + min(col, 0)), 4))
                if col >= 0:
                    g.fill(shade(c, 1.15), (ox + col, oy + row, 3, 1))
        if rng.random() < 0.08:
            g.fill((96, 124, 70), (ox + rng.randint(1, 8), oy + rng.randint(1, 8), 1, 1))

    def _grass_tile(self, g, ox, oy, rng):
        g.fill(GRASS, (ox, oy, T, T))
        for _ in range(9):
            c = shade(GRASS, rng.choice([0.8, 0.88, 1.12, 1.2]))
            g.fill(c, (ox + rng.randint(0, 9), oy + rng.randint(0, 9), 1, rng.choice([1, 2])))
        if rng.random() < 0.18:
            fx, fy = ox + rng.randint(1, 8), oy + rng.randint(1, 8)
            g.fill(rng.choice([(236, 220, 90), (240, 240, 240), (220, 120, 160)]), (fx, fy, 1, 1))

    def _floor(self, g, b, x, y, rng):
        st = style_of(b)
        ox, oy, fc, kind = x * T, y * T, st["fc"], st["floor"]
        if kind == "planks":
            for i, row in enumerate(range(0, T, 3)):
                c = shade(fc, 1.0 + 0.06 * ((x * 3 + i) % 3 - 1))
                g.fill(c, (ox, oy + row, T, 3))
                g.fill(shade(fc, 0.72), (ox, oy + row + 2, T, 1))
                seam = (x * 7 + i * 4) % T
                g.fill(shade(fc, 0.68), (ox + seam, oy + row, 1, 2))
        elif kind == "flags":
            g.fill(shade(fc, 0.78), (ox, oy, T, T))
            for (sx, sy) in ((0, 0), (5, 0), (0, 5), (5, 5)):
                g.fill(shade(fc, rng.uniform(0.94, 1.08)), (ox + sx, oy + sy, 4, 4))
            if b.name == "Town Hall" and x == b.x + b.w // 2:
                g.fill((150, 40, 52), (ox + 1, oy, 8, T))
                g.fill((196, 160, 70), (ox + 1, oy, 1, T))
                g.fill((196, 160, 70), (ox + 8, oy, 1, T))
        elif kind == "tiles":
            g.fill(shade(fc, 0.8), (ox, oy, T, T))
            for (sx, sy) in ((0, 0), (5, 0), (0, 5), (5, 5)):
                g.fill(shade(fc, 1.04 if (sx + sy) % 10 else 0.96), (ox + sx, oy + sy, 4, 4))
        elif kind == "checker":
            for (sx, sy) in ((0, 0), (5, 0), (0, 5), (5, 5)):
                g.fill(fc if (sx + sy) % 10 == 0 else (176, 214, 210), (ox + sx, oy + sy, 5, 5))
        elif kind == "stone":
            g.fill(fc, (ox, oy, T, T))
            for _ in range(6):
                g.fill(shade(fc, rng.choice([0.7, 0.85, 1.15])), (ox + rng.randint(0, 8), oy + rng.randint(0, 8), 2, 1))
        elif kind == "garden":
            self._grass_tile(g, ox, oy, rng)
            if x == b.x + b.w // 2:     # a gravel path down the middle
                g.fill((196, 180, 146), (ox + 2, oy, 6, T))
                g.fill((170, 154, 120), (ox + 2, oy + rng.randint(0, 8), 2, 1))
        elif kind == "paving":
            g.fill(shade(fc, 0.84), (ox, oy, T, T))
            for row in range(0, T, 5):
                off = 2 if (y + row // 5) % 2 else 0
                for col in range(-off, T, 5):
                    g.fill(shade(fc, rng.uniform(0.95, 1.08)), (ox + max(col, 0), oy + row, 4 + min(col, 0), 4))

    def _building_of_wall(self, x, y):
        for b in self.town.buildings.values():
            if b.walled and b.x <= x < b.x + b.w and b.y <= y < b.y + b.h:
                return b
        return None

    # --- furniture (flat, painted on the ground) --------------------------------
    def _paint_furniture(self):
        g = self.ground
        for b in self.town.buildings.values():
            ix, iy = (b.x + 1, b.y + 1) if b.walled else (b.x, b.y)
            iw, ih = (b.w - 2, b.h - 2) if b.walled else (b.w, b.h)
            px = lambda tx, dx=0: (ix + tx) * T + dx
            py = lambda ty, dy=0: (iy + ty) * T + dy
            if b.kind == "home":
                hue = seeded("home", b.name).choice([(170, 60, 60), (60, 100, 160), (80, 140, 90), (150, 110, 60)])
                for tx in (0, iw - 1):
                    self._bed(g, px(tx, 1), py(0, 1), hue)
                self._rug(g, px(iw // 2 - 1, 2), py(ih - 1, 1), 2 * T - 4, T - 3, shade(hue, 0.9))
                self._table(g, px(iw // 2, 1), py(max(ih - 2, 0), 3))
            elif b.name == "Tavern":
                for tx, ty in ((1, 2), (4, 1), (6, 3)):
                    if tx < iw and ty < ih:
                        self._table(g, px(tx, 1), py(ty, 2), round_=True)
                for tx in range(0, iw):
                    self._counter(g, px(tx), py(0, 1), (110, 70, 40))
                self._barrel(g, px(iw - 1, 2), py(ih - 1, 1))
            elif b.name == "Bakery":
                for tx in range(2, iw):
                    self._counter(g, px(tx), py(1, 3), (170, 120, 80))
                for k, tx in enumerate(range(2, iw)):
                    g.fill((214, 160, 90), (px(tx, 2 + k % 3), py(1, 3), 3, 2))
            elif b.name == "Police Station":
                self._desk(g, px(1, 1), py(1, 2))
                self._desk(g, px(3, 1), py(1, 2))
                cx = px(iw - 2)
                g.fill((70, 70, 80), (cx, py(0), 2 * T, ih * T))
                for k in range(0, 2 * T, 3):
                    g.fill((40, 40, 48), (cx + k, py(0), 1, ih * T))
                g.fill((58, 58, 66), (cx, py(0), 1, ih * T))
            elif b.name == "Clinic":
                for tx in (0, 2, 4, 6):
                    if tx < iw:
                        self._bed(g, px(tx, 1), py(0, 1), (230, 230, 230), cross=True)
                self._desk(g, px(iw - 1, 0), py(ih - 1, 1))
            elif b.name == "Smithy":
                self._anvil(g, px(2, 2), py(2, 3))
                self._barrel(g, px(iw - 1, 2), py(ih - 1, 1), water=True)
            elif b.name == "Town Hall":
                for tx in range(1, iw - 1):
                    if tx != iw // 2 - 0:
                        self._counter(g, px(tx), py(1, 2), (128, 84, 48))
            elif b.name == "Market":
                pass  # stalls are tall props
            elif b.place:
                self._place_furniture(g, b, iw, ih, px, py)
            if b.walled:
                self.interiors.append((pygame.Rect(ix * T, b.y * T, iw * T, (ih + 1) * T), b))

    def _place_furniture(self, g, b, iw, ih, px, py):
        """Default furniture for a new kind of place, by its style."""
        style = b.place["style"]
        mid = iw // 2
        if style == "chapel":
            g.fill((236, 232, 222), (px(mid, -4), py(0, 2), 2 * T - 2, 5))     # altar cloth
            g.fill((150, 40, 52), (px(mid, 2), py(0, 2), 4, 5))
            for ty in range(1, ih):
                for tx in range(0, iw):
                    if tx != mid:
                        g.fill((112, 74, 44), (px(tx), py(ty, 3), T, 3))   # pews, an aisle down the middle
                        g.fill((80, 52, 30), (px(tx), py(ty, 6), T, 1))
        elif style == "school":
            self._desk(g, px(mid, 0), py(0, 2))
            for ty in range(2, ih, 2):
                for tx in range(0, iw, 2):
                    g.fill((150, 108, 66), (px(tx, 2), py(ty, 2), 6, 3))
                    g.fill((100, 70, 42), (px(tx, 2), py(ty, 5), 6, 1))
        elif style == "workshop":
            for tx in range(0, iw - 1):
                self._counter(g, px(tx), py(0, 1), (130, 96, 62))
            for tx, ty in ((1, 2), (iw - 2, ih - 1)):
                if ty < ih:
                    g.fill((150, 112, 70), (px(tx, 1), py(ty, 1), 7, 7))   # crates
                    g.fill((110, 80, 50), (px(tx, 1), py(ty, 4), 7, 1))
            self._barrel(g, px(iw - 1, 2), py(ih - 1, 1))
        elif style == "shop":
            for tx in range(1, iw - 1):
                self._counter(g, px(tx), py(1, 3), (120, 140, 110))
            for k, tx in enumerate(range(1, iw - 1)):
                g.fill([(200, 80, 60), (90, 140, 190), (220, 190, 80)][k % 3], (px(tx, 3), py(1, 3), 3, 2))
        elif style == "garden":
            rng = seeded("garden", b.name)
            for tx in range(0, iw):
                if abs(tx - mid) > 1 and rng.random() < 0.7:
                    g.fill((96, 70, 46), (px(tx, 1), py(0, 1), 8, 6))           # flower beds
                    for k in range(4):
                        g.fill(rng.choice([(236, 220, 90), (220, 90, 120), (240, 240, 240), (170, 110, 220)]),
                               (px(tx, 2 + rng.randint(0, 5)), py(0, 2 + rng.randint(0, 3)), 1, 1))
            for ty in range(2, ih, 2):
                for tx in (mid - 1, mid + 1):
                    if 0 <= tx < iw:
                        g.fill((128, 88, 52), (px(tx, 2), py(ty, 3), 6, 2))   # benches beside the path
                        g.fill((90, 60, 36), (px(tx, 2), py(ty, 5), 1, 2))
                        g.fill((90, 60, 36), (px(tx, 7), py(ty, 5), 1, 2))

    def _bed(self, g, x, y, hue, cross=False):
        g.fill((86, 56, 34), (x, y, 8, 10))
        g.fill((236, 232, 222), (x + 1, y + 1, 6, 3))
        g.fill(hue, (x + 1, y + 4, 6, 5))
        g.fill(shade(hue, 0.78), (x + 1, y + 8, 6, 1))
        if cross:
            g.fill((200, 50, 50), (x + 3, y + 5, 2, 3))
            g.fill((200, 50, 50), (x + 2, y + 6, 4, 1))

    def _rug(self, g, x, y, w, h, c):
        g.fill(c, (x, y, w, h))
        g.fill(shade(c, 1.25), (x + 1, y + 1, w - 2, 1))
        g.fill(shade(c, 1.25), (x + 1, y + h - 2, w - 2, 1))

    def _table(self, g, x, y, round_=False):
        top, side = (150, 104, 62), (100, 66, 38)
        if round_:
            pygame.draw.circle(g, side, (x + 4, y + 4), 4)
            pygame.draw.circle(g, top, (x + 4, y + 3), 4)
            g.fill((220, 200, 150), (x + 3, y + 2, 2, 2))
        else:
            g.fill(top, (x, y, 8, 4))
            g.fill(side, (x, y + 4, 8, 2))
        g.fill((120, 80, 50), (x - 2, y + 2, 2, 3))
        g.fill((120, 80, 50), (x + 8, y + 2, 2, 3))

    def _counter(self, g, x, y, c):
        g.fill(shade(c, 1.15), (x, y, T, 4))
        g.fill(shade(c, 0.75), (x, y + 4, T, 3))

    def _desk(self, g, x, y):
        g.fill((140, 98, 58), (x, y, 9, 4))
        g.fill((96, 64, 36), (x, y + 4, 9, 2))
        g.fill((236, 232, 220), (x + 2, y + 1, 3, 2))

    def _barrel(self, g, x, y, water=False):
        g.fill((112, 74, 40), (x, y, 6, 7))
        g.fill((70, 64, 60), (x, y + 2, 6, 1))
        g.fill((70, 64, 60), (x, y + 5, 6, 1))
        g.fill((70, 120, 170) if water else (140, 96, 56), (x + 1, y, 4, 2))

    def _anvil(self, g, x, y):
        g.fill((60, 60, 66), (x, y, 8, 3))
        g.fill((44, 44, 50), (x + 2, y + 3, 4, 3))
        g.fill((110, 110, 120), (x + 1, y, 6, 1))

    # --- walls (tall, in row strips) ----------------------------------------------
    def _paint_walls(self):
        town = self.town
        for b in town.buildings.values():
            if not b.walled:
                continue
            st = style_of(b)
            for y in range(b.y, b.y + b.h):
                for x in range(b.x, b.x + b.w):
                    if town.grid[y][x] not in (WALL, DOOR):
                        continue
                    south = y == b.y + b.h - 1
                    north = y == b.y
                    if town.grid[y][x] == DOOR:
                        if south:
                            continue  # a gap in the low wall
                        self._door(y, x * T, st)
                        continue
                    h = LOW_H if south else WALL_H
                    top_y = y * T - h
                    self.rfill(y, st["top"], (x * T, top_y, T, T))
                    self.rfill(y, shade(st["top"], 1.22), (x * T, top_y, T, 1))
                    self.rfill(y, shade(st["top"], 0.8), (x * T, top_y + T - 1, T, 1))
                    self._face(y, x, b, st, h, north)
            # the inner face of the north wall: decorations
            self._decorate(b, st)
            if b.kind != "home":
                dx, dy = b.door
                self.signs.append((b.name, dx * T + 5, b.y * T - WALL_H - 2))
            else:
                self.signs.append((b.name.replace("House ", "#"), (b.x + b.w / 2) * T, b.y * T - WALL_H - 2))

    def _face(self, row, x, b, st, h, north):
        ox, oy = x * T, row * T + T - h
        self.rfill(row, st["wall"], (ox, oy, T, h))
        face = st.get("face")
        if b.kind == "home" or b.name == "Tavern" or face == "timber":
            self.rfill(row, st["beam"], (ox, oy, T, 1))
            self.rfill(row, st["beam"], (ox + (0 if x % 2 else 5), oy, 1, h))
            if h > 4:
                self.rfill(row, shade(st["wall"], 0.9), (ox, oy + h - 3, T, 3))  # wainscot
                self.rfill(row, st["beam"], (ox, oy + h - 3, T, 1))
        elif b.name in ("Smithy", "Police Station", "Town Hall") or face == "stone":
            for r in range(0, h, 3):
                off = 0 if (r // 3) % 2 else 2
                for c in range(-off, T, 5):
                    self.rfill(row, shade(st["wall"], 0.82), (ox + max(c, 0), oy + r, 1, 3))
                self.rfill(row, shade(st["wall"], 0.82), (ox, oy + r, T, 1))
            if b.name == "Police Station":
                self.rfill(row, st["beam"], (ox, oy + 1, T, 2))
        elif b.name in ("Bakery", "Clinic") or face == "lines":
            for r in range(1, h, 3):
                self.rfill(row, shade(st["wall"], 0.9), (ox, oy + r, T, 1))
            self.rfill(row, st["beam"], (ox, oy + h - 2, T, 2) if h > 4 else (ox, oy, T, 1))
        self.rfill(row, shade(st["wall"], 0.62), (ox, oy + h - 1, T, 1))

    def _door(self, row, ox, st):
        top_y = row * T - WALL_H
        self.rfill(row, st["top"], (ox, top_y, T, T))
        self.rfill(row, shade(st["top"], 1.22), (ox, top_y, T, 1))
        oy = row * T + T - WALL_H
        self.rfill(row, st["beam"], (ox, oy, T, WALL_H))
        self.rfill(row, (28, 22, 20), (ox + 2, oy + 1, 6, WALL_H - 1))
        self.rfill(row, (126, 84, 48), (ox + 2, oy + 1, 2, WALL_H - 1))   # door leaf, ajar
        self.rpx(row, (220, 190, 90), ox + 3, oy + 5)

    def _decorate(self, b, st):
        row, oy = b.y, b.y * T + T - WALL_H
        rng = seeded("deco", b.name)
        inner = [x for x in range(b.x + 1, b.x + b.w - 1) if self.town.grid[b.y][x] == WALL]

        def window(x):
            ox = x * T
            self.rfill(row, OUTLINE, (ox + 2, oy + 2, 6, 5))
            self.rfill(row, (88, 120, 158), (ox + 3, oy + 3, 4, 3))
            self.rfill(row, (150, 190, 220), (ox + 3, oy + 3, 2, 1))
            self.rfill(row, st["beam"], (ox + 1, oy + 7, 8, 1))

        if b.kind == "home":
            for x in inner[1::3]:
                window(x)
            x = inner[0]
            self.rfill(row, (110, 80, 50), (x * T + 3, oy + 2, 4, 4))   # a picture
            self.rfill(row, rng.choice([(90, 140, 90), (160, 100, 80), (90, 110, 160)]), (x * T + 4, oy + 3, 2, 2))
        elif b.name == "Tavern":
            for x in inner[:3]:
                ox = x * T
                self.rfill(row, (90, 58, 34), (ox, oy + 4, T, 1))
                for k in range(0, T, 2):
                    self.rfill(row, rng.choice([(90, 150, 80), (150, 60, 50), (200, 170, 80)]), (ox + k, oy + 2, 1, 2))
            for x in inner[4::3]:
                window(x)
        elif b.name == "Bakery":
            ox = inner[0] * T
            self.rfill(row, (150, 70, 50), (ox + 1, oy + 1, 2 * T - 2, WALL_H - 1))
            self.rfill(row, (30, 20, 18), (ox + 5, oy + 4, T, 5))
            self.rfill(row, (240, 150, 50), (ox + 7, oy + 6, 6, 3))
            self.rfill(row, (255, 220, 120), (ox + 9, oy + 7, 2, 1))
            self.fires.append((ox + 10, oy + 7))
            for x in inner[3::3]:
                window(x)
        elif b.name == "Smithy":
            ox = inner[0] * T
            self.rfill(row, (60, 54, 52), (ox + 1, oy + 2, 8, 8))
            self.rfill(row, (230, 110, 40), (ox + 2, oy + 6, 6, 3))
            self.rfill(row, (255, 210, 100), (ox + 4, oy + 7, 2, 1))
            self.fires.append((ox + 5, oy + 7))
            for k, x in enumerate(inner[2:5]):
                self.rfill(row, (70, 70, 76), (x * T + 4, oy + 1, 1, 5))   # hanging tools
                self.rfill(row, (110, 110, 118), (x * T + 3, oy + 5 + k % 2, 3, 2))
        elif b.name == "Police Station":
            ox = inner[0] * T
            self.rfill(row, (150, 110, 70), (ox + 1, oy + 2, 8, 6))   # notice board
            for k in range(3):
                self.rfill(row, (236, 232, 220), (ox + 2 + k * 2, oy + 3 + k % 2, 2, 3))
            self.rfill(row, (200, 60, 60), (ox + 4, oy + 3, 1, 1))
            for x in inner[2::3]:
                window(x)
                for k in range(3, 8, 2):
                    self.rfill(row, (50, 50, 56), (x * T + k, oy + 2, 1, 5))
        elif b.name == "Clinic":
            ox = inner[len(inner) // 2] * T
            self.rfill(row, (200, 50, 50), (ox + 3, oy + 1, 4, 8))
            self.rfill(row, (200, 50, 50), (ox + 1, oy + 3, 8, 4))
            for x in inner[0:1] + inner[-1:]:
                window(x)
        elif b.place:
            self._place_decor(b, st, row, oy, inner, window)
        elif b.name == "Town Hall":
            for x in inner[::2]:
                ox = x * T
                self.rfill(row, (150, 40, 52), (ox + 3, oy, 4, 7))
                self.rfill(row, (214, 180, 80), (ox + 4, oy + 2, 2, 2))
            ox = inner[len(inner) // 2] * T
            pygame.draw.circle(self.rows[row], (240, 236, 220), (ox + 5, oy + 4 - (row * T - STRIP_UP)), 3)
            self.rpx(row, OUTLINE, ox + 5, oy + 3)
            self.rpx(row, OUTLINE, ox + 6, oy + 4)

    def _place_decor(self, b, st, row, oy, inner, window):
        """The inner north wall of a new kind of place, by its style."""
        style = b.place["style"]
        mid = inner[len(inner) // 2]
        if style == "chapel":
            for x in inner[::2]:
                if x == mid:
                    continue
                ox = x * T                                            # tall stained glass
                self.rfill(row, OUTLINE, (ox + 2, oy + 1, 6, 8))
                for k, c in enumerate([(180, 60, 70), (70, 100, 180), (210, 180, 70), (80, 150, 100)]):
                    self.rfill(row, c, (ox + 3 + (k % 2) * 2, oy + 2 + (k // 2) * 3, 2, 3))
            ox = mid * T
            self.rfill(row, (214, 180, 80), (ox + 4, oy + 1, 2, 8))       # a gilt cross
            self.rfill(row, (214, 180, 80), (ox + 2, oy + 3, 6, 2))
        elif style == "school":
            ox = inner[max(0, len(inner) // 2 - 1)] * T
            self.rfill(row, (110, 80, 50), (ox, oy + 1, 3 * T, 7))        # blackboard
            self.rfill(row, (44, 70, 56), (ox + 1, oy + 2, 3 * T - 2, 5))
            for k in range(4):
                self.rfill(row, (230, 230, 220), (ox + 3 + k * 6, oy + 3 + k % 2, 4, 1))
            for x in inner[:1] + inner[-1:]:
                window(x)
        elif style == "workshop":
            for k, x in enumerate(inner[1:4]):
                self.rfill(row, (70, 70, 76), (x * T + 4, oy + 1, 1, 5))   # hanging tools
                self.rfill(row, (120, 100, 70), (x * T + 3, oy + 5 + k % 2, 3, 2))
            for x in inner[5::3]:
                window(x)
        elif style == "shop":
            for x in inner[1:-1]:
                ox = x * T
                for r in (2, 6):
                    self.rfill(row, (110, 78, 48), (ox, oy + r + 2, T, 1))   # shelves of jars
                    for k in range(0, T - 1, 3):
                        self.rfill(row, seeded("jar", x, r, k).choice([(170, 70, 60), (80, 130, 170), (200, 180, 80),
                                                                     (110, 160, 100)]), (ox + k + 1, oy + r, 2, 2))
            for x in inner[:1] + inner[-1:]:
                window(x)

    # --- tall props: lamps, trees, market stalls -------------------------------
    def _paint_props(self):
        for lx, ly in self.town.lamps:
            ox, foot = lx * T + 5, ly * T + FOOT_Y
            shadow = pygame.Surface((7, 3), pygame.SRCALPHA)
            pygame.draw.ellipse(shadow, (0, 0, 0, 70), (0, 0, 7, 3))
            self.ground.blit(shadow, (ox - 3, foot - 1))
            self.rfill(ly, (40, 40, 46), (ox - 1, foot - 2, 3, 2))
            self.rfill(ly, (54, 54, 62), (ox, foot - 13, 1, 12))
            self.rfill(ly, (40, 40, 46), (ox - 2, foot - 16, 5, 1))
            self.rfill(ly, (40, 40, 46), (ox - 2, foot - 12, 5, 1))
            self.rfill(ly, (250, 214, 120), (ox - 1, foot - 15, 3, 3))
            self.rfill(ly, (40, 40, 46), (ox - 1, foot - 17, 3, 1))
        rng = seeded("trees")
        for (x, y) in sorted(self._grass):
            if y >= 2 and rng.random() < 0.22:
                self._tree(x, y, seeded("tree", x, y))
        for b in self.town.buildings.values():
            if b.place and not b.walled:       # open places get a sign on a post, and gardens a tree
                self.signs.append((b.name, (b.x + b.w / 2) * T, b.y * T - 2))
                if b.place["style"] == "garden":
                    for tx in (b.x, b.x + b.w - 1):
                        self._tree(tx, b.y + b.h - 1, seeded("tree", b.name, tx))
        market = self.town.buildings["Market"]
        for k, (tx, ty) in enumerate(((1, 1), (5, 1), (1, 4), (5, 4))):
            self._stall(market.x + tx, market.y + ty, [(190, 60, 60), (60, 120, 170), (200, 160, 50), (80, 150, 90)][k])

    def _tree(self, x, y, rng):
        ox, foot = x * T + 5 + rng.randint(-2, 2), y * T + FOOT_Y
        shadow = pygame.Surface((12, 4), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 70), (0, 0, 12, 4))
        self.ground.blit(shadow, (ox - 6, foot - 2))
        self.rfill(y, (92, 62, 40), (ox - 1, foot - 6, 3, 6))
        surf, top = self.rows[y], y * T - STRIP_UP
        leaf = rng.choice([(58, 110, 60), (70, 124, 58), (52, 100, 70)])
        pygame.draw.circle(surf, shade(leaf, 0.75), (ox, foot - 11 - top), 7)
        pygame.draw.circle(surf, leaf, (ox - 1, foot - 12 - top), 6)
        pygame.draw.circle(surf, shade(leaf, 1.2), (ox - 2, foot - 14 - top), 3)
        for _ in range(4):
            self.rpx(y, shade(leaf, 1.35), ox + rng.randint(-4, 3), foot - 12 + rng.randint(-4, 3))

    def _stall(self, x, y, awning):
        ox, foot = x * T, y * T + FOOT_Y
        self.rfill(y, (120, 82, 50), (ox, foot - 5, T, 4))         # counter
        self.rfill(y, (90, 60, 36), (ox, foot - 1, T, 1))
        for k, c in enumerate([(200, 60, 50), (220, 190, 60), (100, 160, 70)]):
            self.rfill(y, c, (ox + 1 + k * 3, foot - 6, 2, 1))      # goods
        self.rfill(y, (80, 56, 34), (ox, foot - 14, 1, 9))          # posts
        self.rfill(y, (80, 56, 34), (ox + T - 1, foot - 14, 1, 9))
        for k in range(0, T + 2, 2):
            c = awning if (k // 2) % 2 == 0 else (236, 232, 220)
            self.rfill(y, c, (ox - 1 + k, foot - 17, 2, 4))
        self.rfill(y, shade(awning, 0.7), (ox - 1, foot - 13, T + 2, 1))


# =================================================================================
def parse_look(look):
    words = look.split()
    return words[1], words[-2], words[-1]   # height, colour, garment


def person_sprite(p, facing="down", frame=0):
    """A resident drawn from their look and job. facing: down/up/left/right."""
    height, colour, garment = parse_look(p.look)
    rng = seeded("person", p.name)
    skin = rng.choice(SKINS)
    hair = (176, 172, 168) if p.job == "retired" else rng.choice(HAIRS)
    cloth = CLOTH.get(colour, (150, 150, 150))
    shirt = JOB_SHIRT.get(p.job) or seeded("job", p.job).choice(PLACE_SHIRTS)   # new jobs get their own colour
    body_c = cloth if garment in ("coat", "cloak", "jacket") else shirt

    s = pygame.Surface((SPRITE_W, SPRITE_H), pygame.SRCALPHA)
    put = lambda c, x, y, w=1, h=1: s.fill(c, (x, y, w, h))
    cx = 5
    legs = {"tall": 5, "short": 3, "stocky": 3}.get(height, 4)
    torso = {"tall": 6, "short": 4}.get(height, 5)
    half = {"slim": 1, "stocky": 3, "broad-shouldered": 2}.get(height, 2)
    stoop = 1 if height == "stooped" else 0
    side = facing in ("left", "right")
    bob = 1 if frame == 1 else 0

    foot = SPRITE_H - 1
    hip = foot - legs                     # last torso row is hip
    top = hip - torso + 1 + bob           # first torso row
    # legs and shoes
    if side:
        spots = [(cx - 1, 2)] if frame == 0 else [(cx - 2, 1), (cx + 1, 1)]
        for lx, lw in spots:
            put(PANTS, lx, hip + 1, lw, legs - 1)
            put(SHOES, lx, foot, lw + (1 if facing == "right" and lw == 2 else 0), 1)
    else:
        lw = 2 if half >= 2 else 1
        for i, lx in enumerate((cx - half, cx + half - lw + 1)):
            lift = 1 if (frame == 1 and i == 0) else 0
            put(PANTS, lx, hip + 1, lw, legs - 1 - lift)
            put(shade(PANTS, 0.8), lx + lw - 1, hip + 1, 1, legs - 1 - lift)
            put(SHOES, lx, foot - lift, lw, 1)
    # body
    left, width = cx - half, 2 * half + 1
    if side:
        left, width = cx - 1, 3 + (1 if half >= 2 else 0)
    put(body_c, left, top, width, torso + (0 if bob else 0))
    put(shade(body_c, 1.18), left, top, 1, torso)
    put(shade(body_c, 0.78), left + width - 1, top, 1, torso)
    if garment in ("coat", "cloak"):
        put(body_c, left, hip + 1, width, 2)
        put(shade(body_c, 0.78), left + width - 1, hip + 1, 1, 2)
        if garment == "cloak" and not side:
            put(shade(body_c, 0.85), left - 1, top + 2, 1, torso + 1)
            put(shade(body_c, 0.85), left + width, top + 2, 1, torso + 1)
    if height == "broad-shouldered" and not side:
        put(body_c, left - 1, top, width + 2, 2)
    # arms
    arm_c = shade(body_c, 0.88)
    if p.job == "smith":
        arm_c = skin
    if side:
        ax = cx + (1 if facing == "right" else -1) * (0 if frame == 0 else 1)
        put(arm_c, ax, top + 1, 1, 3)
        put(skin, ax, top + 4, 1, 1)
    else:
        for ax in (left - 1, left + width):
            put(arm_c, ax, top + 1, 1, 3)
            put(skin, ax, top + 4, 1, 1)
    # garment details on the front
    front = facing == "down"
    if garment == "apron" and front:
        put(cloth, cx - 1, top + 2, 3, torso + 1)
    if garment == "jacket" and front:
        put(shade(cloth, 1.35), left, top, width, 1)
        put(shirt, cx, top + 1, 1, torso - 1)
    if garment == "scarf":
        put(cloth, left, top, width, 1)
        if not facing == "up":
            put(cloth, cx + (0 if front else 1), top + 1, 1, 3)
    if p.job == "smith" and front and garment != "apron":
        put((70, 52, 40), cx - 1, top + 2, 3, torso)
    if p.job == "mayor" and front:
        for k in range(torso):
            put((150, 60, 170), left + min(k, width - 1), top + k, 1, 1)
        put((230, 200, 80), cx, top, 1, 1)
    if p.job == "merchant" and front:
        for k in range(torso):
            put((90, 60, 34), left + width - 1 - min(k, width - 1), top + k, 1, 1)
        put((120, 84, 48), left + width, hip - 1, 2, 2)
    if p.job == "officer" and front:
        put((240, 210, 80), cx + 1, top + 1, 1, 1)
    if p.job == "barkeep":
        put((236, 236, 230), left, top, 2, 2)
    if p.job == "drifter" and front:
        put(shade(body_c, 0.7), left + 1, top + 2, 1, 1)
        put(shade(body_c, 1.3), left + width - 2, top + 3, 1, 1)
    # head (5 wide x 4 tall), shifted by stoop and facing
    hx = cx - 2 + (stoop if facing != "left" else -stoop)
    if side:
        hx += 1 if facing == "right" else -1
    hy = top - 4 + stoop
    put(skin, hx, hy, 5, 4)
    put(shade(skin, 0.85), hx + 4, hy, 1, 4)
    if facing == "up":
        put(hair, hx, hy, 5, 4)
        put(shade(hair, 0.8), hx, hy + 3, 5, 1)
    else:
        put(hair, hx, hy, 5, 1)
        if side:
            put(hair, hx + (0 if facing == "right" else 3), hy, 2, 3)
            ex = hx + (3 if facing == "right" else 1)
            put(OUTLINE, ex, hy + 2, 1, 1)
        else:
            put(hair, hx, hy + 1, 1, 2)
            put(hair, hx + 4, hy + 1, 1, 2)
            put(OUTLINE, hx + 1, hy + 2, 1, 1)
            put(OUTLINE, hx + 3, hy + 2, 1, 1)
            if p.job == "clerk":
                put((150, 150, 160), hx + 1, hy + 2, 3, 1)
                put(OUTLINE, hx + 1, hy + 2, 1, 1)
                put(OUTLINE, hx + 3, hy + 2, 1, 1)
    # headwear: a hat from their look wins over a job hat
    hat = None
    if garment == "hat":
        hat = ("brim", cloth)
    else:
        hat = {
            "officer": ("cap", (52, 70, 136)), "detective": ("brim", (96, 72, 52)),
            "baker": ("toque", (246, 246, 240)), "cook": ("toque", (246, 246, 240)),
            "nurse": ("nurse", (246, 246, 240)), "laborer": ("cap", (120, 92, 60)),
            "mayor": ("top", (40, 36, 44)),
        }.get(p.job)
    if hat:
        kind, c = hat
        if kind == "brim":
            put(c, hx - 1, hy, 7, 1)
            put(c, hx + 1, hy - 2, 3, 2)
            put(shade(c, 0.7), hx + 1, hy - 1, 3, 1)
        elif kind == "cap":
            put(c, hx, hy - 1, 5, 2)
            put(shade(c, 0.6), hx + (1 if not side else (2 if facing == "right" else -1)), hy + 1, 4, 1)
        elif kind == "toque":
            put(c, hx, hy - 1, 5, 1)
            put(c, hx + 1, hy - 4, 3, 3)
            put(shade(c, 0.85), hx + 3, hy - 4, 1, 3)
        elif kind == "nurse":
            put(c, hx, hy - 1, 5, 1)
            put((200, 50, 50), hx + 2, hy - 1, 1, 1)
        elif kind == "top":
            put(c, hx - 1, hy, 7, 1)
            put(c, hx, hy - 3, 5, 3)
            put((150, 60, 170), hx, hy - 1, 5, 1)
    if p.job == "doctor" and facing != "up":
        put((210, 214, 220), hx + 2, hy, 1, 1)
    if p.job == "retired":
        cane_x = left + width + 1 if facing != "left" else left - 2
        put((110, 76, 44), cane_x, top + 3, 1, foot - top - 3)
    # one-pixel dark outline around the whole figure
    return outlined(s)


def outlined(s, color=OUTLINE):
    mask = pygame.mask.from_surface(s)
    out = pygame.Surface(s.get_size(), pygame.SRCALPHA)
    w, h = s.get_size()
    for x in range(w):
        for y in range(h):
            if not mask.get_at((x, y)) and any(
                    0 <= x + dx < w and 0 <= y + dy < h and mask.get_at((x + dx, y + dy))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                out.set_at((x, y), color)
    out.blit(s, (0, 0))
    return out


def glow_outline(s, color):
    """The sprite's outline pixels recoloured: for selection and reveal highlights."""
    mask = pygame.mask.from_surface(s)
    out = pygame.Surface((s.get_width() + 2, s.get_height() + 2), pygame.SRCALPHA)
    for x, y in mask.outline():
        for dx, dy in ((0, 1), (2, 1), (1, 0), (1, 2)):
            out.set_at((x + dx, y + dy), color)
    out.blit(s, (1, 1))
    return out


def radial_rgb(radius, color):
    """An additive glow: colour fading to black at the edge (blit with BLEND_RGB_ADD)."""
    size = radius * 2 + 1
    surf = pygame.Surface((size, size))
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - radius, y - radius) / radius
            if d < 1:
                k = (1 - d) ** 2
                surf.set_at((x, y), tuple(int(c * k) for c in color))
    return surf


def radial(radius, alpha, color=(0, 0, 0)):
    """A circle whose alpha falls off from the centre: for light holes and glows."""
    size = radius * 2 + 1
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - radius, y - radius) / radius
            if d < 1:
                a = int(alpha * (1 - d * d))
                surf.set_at((x, y), (*color, a))
    return surf


BLOOD = [(1, 0), (2, 0), (3, 0), (0, 1), (1, 1), (2, 1), (3, 1), (4, 1), (5, 1), (1, 2), (2, 2), (3, 2),
         (4, 2), (5, 2), (6, 2), (2, 3), (3, 3), (4, 3), (7, 3), (3, 4), (6, 4)]


def blood_pool(rng):
    s = pygame.Surface((10, 7), pygame.SRCALPHA)
    for (x, y) in BLOOD:
        s.set_at((x + rng.randint(0, 1), y + rng.randint(0, 1)), (110 + rng.randint(0, 30), 12, 18))
    return s


def weapon_sprite(kind):
    s = pygame.Surface((7, 4), pygame.SRCALPHA)
    if kind == "knife":
        s.fill((200, 204, 212), (0, 1, 4, 1))
        s.fill((236, 240, 244), (0, 1, 2, 1))
        s.fill((100, 64, 36), (4, 1, 3, 2))
    elif kind == "hammer":
        s.fill((100, 64, 36), (0, 2, 5, 1))
        s.fill((80, 80, 90), (4, 0, 3, 4))
    elif kind == "gun":
        s.fill((50, 50, 56), (0, 1, 5, 2))
        s.fill((80, 60, 40), (4, 2, 2, 2))
    return s


Z_GLYPH = [(0, 0), (1, 0), (2, 0), (1, 1), (0, 2), (1, 2), (2, 2)]
