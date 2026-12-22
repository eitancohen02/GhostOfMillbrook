"""The town map: a grid of streets, walls, floors and doors, plus light and line of sight."""

import math
from collections import deque
from dataclasses import dataclass, field

W, H = 44, 24                          # today's map (seed runs and the demo use it)
BIG = (60, 32)                         # the game manager's maps: room for districts and open space
STREET, WALL, FLOOR, DOOR = " ", "#", ".", "+"

DAY_START, DAY_END = 6 * 60, 19 * 60   # daylight 06:00-19:00
INDOOR_LIGHTS_OFF = 23 * 60            # houses and shops lit until 23:00
LAMP_RADIUS = 3.0

# name, kind, x, y, w, h, door side ("top"/"bottom"), walled
LAYOUT = [
    ("House 1", "home", 1, 1, 7, 5, "bottom", True),
    ("House 2", "home", 9, 1, 7, 5, "bottom", True),
    ("House 3", "home", 17, 1, 7, 5, "bottom", True),
    ("House 4", "home", 25, 1, 7, 5, "bottom", True),
    ("House 5", "home", 33, 1, 7, 5, "bottom", True),
    ("Police Station", "work", 1, 8, 10, 6, "top", True),
    ("Tavern", "public", 12, 8, 10, 6, "top", True),
    ("Bakery", "work", 23, 8, 8, 6, "top", True),
    ("Clinic", "work", 32, 8, 10, 6, "top", True),
    ("Smithy", "work", 1, 16, 8, 6, "top", True),
    ("Town Hall", "work", 10, 16, 9, 6, "top", True),
    ("Market", "public", 20, 16, 8, 6, "top", False),   # open-air square
    ("House 6", "home", 29, 16, 6, 6, "top", True),
    ("House 7", "home", 36, 16, 7, 6, "top", True),
]

CODES = {"Police Station": "P", "Tavern": "T", "Bakery": "B", "Clinic": "C",
         "Smithy": "S", "Town Hall": "H", "Market": "M"}

LAMPS = [(5, 7), (16, 7), (27, 7), (38, 7), (5, 15), (16, 15), (27, 15), (38, 15), (22, 22)]

# what a map must hold (the game manager may lay these out anew, see layout_problems)
PUBLIC = {"Police Station": "work", "Tavern": "public", "Bakery": "work", "Clinic": "work",
          "Smithy": "work", "Town Hall": "work", "Market": "public"}
MIN_SIZE = {"Police Station": (10, 6), "Tavern": (10, 6), "Bakery": (8, 6), "Clinic": (10, 6),
            "Smithy": (8, 6), "Town Hall": (9, 6), "Market": (8, 6), "home": (6, 5), "place": (7, 5)}
MAX_SIZE = (16, 9)
MAX_HOUSES = 9

# new kinds of places the game manager may add (a church, a school...): how each one looks
PLACE_STYLES = {"chapel": "pale stone, pews and an altar (a church, shrine, chapel)",
                "school": "timber, rows of desks and a blackboard (a school, library, meeting room)",
                "workshop": "brick, workbenches and crates (a mill, carpenter, tailor, printer)",
                "shop": "plaster, a counter and shelves (an apothecary, a general store, a post office)",
                "garden": "open ground with flower beds and benches (a park, graveyard, orchard); never walled"}
MAX_PLACES = 3


def layout_size(town_map):
    """Grid size of a manager map (older saved setups without one used today's size)."""
    return tuple(town_map.get("size", (W, H)))


def make_layout(buildings, places=()):
    """Turn the manager's buildings ({name, x, y, w, h, door}) into LAYOUT rows.
    `places` are the manager's new kinds of places (see manager.py), which are staffed work places."""
    open_ = {p["name"] for p in places if not p["walled"]} | {"Market"}
    rows = []
    for b in buildings:
        name = b["name"]
        kind = PUBLIC.get(name) or ("work" if any(p["name"] == name for p in places) else "home")
        rows.append((name, kind, int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"]),
                     b.get("door", "top"), name not in open_))
    return rows


def layout_problems(layout, size=BIG, places=()):
    """Everything wrong with a layout, as short sentences (empty if it is usable)."""
    gw, gh = size
    problems = []
    names = [r[0] for r in layout]
    extra = [p["name"] for p in places]
    for n in [*PUBLIC, *extra]:
        if names.count(n) != 1:
            problems.append(f"there must be exactly one {n} ({names.count(n)} given)")
    houses = [n for n in names if n not in PUBLIC and n not in extra]
    for n in houses:
        if not (n.startswith("House ") and n[6:].isdigit() and 1 <= int(n[6:]) <= MAX_HOUSES):
            problems.append(f"'{n}' is not allowed: houses are named House 1 to House {MAX_HOUSES}")
    if len(set(houses)) != len(houses):
        problems.append("each house name may be used once")
    if not houses:
        problems.append("the town needs at least one house")
    boxes = []
    for name, kind, x, y, w, h, side, walled in layout:
        mw, mh = MIN_SIZE.get(name, MIN_SIZE["place" if name in extra else "home"])
        if w < mw or h < mh:
            problems.append(f"{name} is {w}x{h}, smaller than the minimum {mw}x{mh}")
        if w > MAX_SIZE[0] or h > MAX_SIZE[1]:
            problems.append(f"{name} is {w}x{h}, larger than the maximum {MAX_SIZE[0]}x{MAX_SIZE[1]}")
        if x < 1 or y < 1 or x + w > gw - 1 or y + h > gh - 1:
            problems.append(f"{name} at x={x}, y={y}, {w}x{h} must stay inside x 1..{gw - 2}, y 1..{gh - 2}")
        if side not in ("top", "bottom"):
            problems.append(f"{name}'s door must be on the top or bottom side")
        boxes.append((name, x, y, w, h))
    for i, (a, ax, ay, aw, ah) in enumerate(boxes):
        for b, bx, by, bw, bh in boxes[i + 1:]:   # a street at least one tile wide between buildings
            if ax - 1 < bx + bw and bx - 1 < ax + aw and ay - 1 < by + bh and by - 1 < ay + ah:
                problems.append(f"{a} and {b} overlap or touch; leave at least one street tile between them")
    if problems:
        return problems
    town = Town(layout, size, places)
    for b in town.buildings.values():
        if b.walled:
            ox, oy = b.door[0], b.door[1] + (-1 if b.door[1] == b.y else 1)
            if not town.in_bounds((ox, oy)) or town.grid[oy][ox] != STREET:
                problems.append(f"{b.name}'s door does not open onto a street")
    if problems:
        return problems
    start = town.buildings["Town Hall"].door
    for b in town.buildings.values():
        goal = b.door or b.tiles[0]
        if goal != start and not town.path(start, goal):
            problems.append(f"{b.name} cannot be reached from the Town Hall")
    return problems


@dataclass
class Building:
    name: str
    kind: str
    x: int
    y: int
    w: int
    h: int
    walled: bool
    door: tuple = None
    tiles: list = field(default_factory=list)  # interior floor tiles
    place: dict = None    # for a new kind of place: the manager's description (style, hours, staff...)


class Town:
    def __init__(self, layout=None, size=None, places=()):
        self.layout = layout or LAYOUT
        self.w, self.h = size or (W, H)
        self.grid = [[STREET] * self.w for _ in range(self.h)]
        self.buildings = {}
        self.inside = {}  # (x, y) -> Building, for interior tiles
        for name, kind, x, y, w, h, side, walled in self.layout:
            b = Building(name, kind, x, y, w, h, walled)
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    edge = xx in (x, x + w - 1) or yy in (y, y + h - 1)
                    if edge and walled:
                        self.grid[yy][xx] = WALL
                    else:
                        self.grid[yy][xx] = FLOOR
                        b.tiles.append((xx, yy))
                        self.inside[(xx, yy)] = b
            if walled:
                dx = x + w // 2
                dy = y if side == "top" else y + h - 1
                self.grid[dy][dx] = DOOR
                b.door = (dx, dy)
            self.buildings[name] = b
        self.codes = dict(CODES)
        for p in places:
            self.buildings[p["name"]].place = p
            self.codes[p["name"]] = self._new_code(p["name"])
        self.street_tiles = [(x, y) for y in range(self.h) for x in range(self.w) if self.grid[y][x] == STREET]
        if self.layout is LAYOUT:
            self.lamps = list(LAMPS)
            self.paved = {(x, y) for x, y in self.street_tiles if 6 <= y <= 7 or 14 <= y <= 15}
        else:
            self.lamps, self.paved = self._lamps_and_roads()

    def _lamps_and_roads(self):
        """For a new map: a lamp outside each door (not too close to another), and paved
        roads from every door to the Town Hall."""
        lamps = []
        hall = self.buildings["Town Hall"].door
        paved = set()
        for b in self.buildings.values():
            goal = b.door or b.tiles[0]
            paved.update(p for p in self.path(hall, goal) if self.grid[p[1]][p[0]] == STREET)
            if not b.door:
                continue
            out = 1 if b.door[1] != b.y else -1
            for dx in (-2, 2, -1, 1):
                spot = (b.door[0] + dx, b.door[1] + out)
                if (self.in_bounds(spot) and self.grid[spot[1]][spot[0]] == STREET
                        and all(math.dist(spot, l) >= 5 for l in lamps)):
                    lamps.append(spot)
                    break
        return lamps, paved

    def _new_code(self, name):
        """A map letter for a new place that no other building uses: its initials first."""
        used = set(self.codes.values())
        words = name.upper().split()
        for c in [w[0] for w in words[::-1]] + [c for c in name.upper()] + [chr(c) for c in range(65, 91)]:
            if c.isalpha() and c.isascii() and c not in used:
                return c
        return "?"

    # --- geometry -------------------------------------------------------
    def in_bounds(self, p):
        return 0 <= p[0] < self.w and 0 <= p[1] < self.h

    def walkable(self, p):
        return self.in_bounds(p) and self.grid[p[1]][p[0]] != WALL

    def building_at(self, p):
        return self.inside.get(tuple(p))

    def place_name(self, p):
        b = self.building_at(p)
        if b:
            return b.name
        if self.grid[p[1]][p[0]] == DOOR:
            return "a doorway"
        return "the street"

    def path(self, start, goal):
        """Shortest walkable path (8 directions) from start to goal, excluding start."""
        start, goal = tuple(start), tuple(goal)
        if start == goal:
            return []
        prev = {start: None}
        queue = deque([start])
        while queue:
            cur = queue.popleft()
            if cur == goal:
                break
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (cur[0] + dx, cur[1] + dy)
                    if nxt in prev or not self.walkable(nxt):
                        continue
                    # no cutting corners through walls on diagonals
                    if dx and dy and not (self.walkable((cur[0] + dx, cur[1])) and self.walkable((cur[0], cur[1] + dy))):
                        continue
                    prev[nxt] = cur
                    queue.append(nxt)
        if goal not in prev:
            return []
        steps = []
        node = goal
        while node != start:
            steps.append(node)
            node = prev[node]
        return steps[::-1]

    @staticmethod
    def line(a, b):
        """Grid cells on the line from a to b (Bresenham), excluding both ends."""
        (x0, y0), (x1, y1) = a, b
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        cells = []
        while (x0, y0) != (x1, y1):
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy
            if (x0, y0) != (x1, y1):
                cells.append((x0, y0))
        return cells

    def walls_between(self, a, b):
        return sum(1 for (x, y) in self.line(a, b) if self.grid[y][x] == WALL)

    # --- light ------------------------------------------------------------
    def is_lit(self, p, minute_of_day):
        b = self.building_at(p)
        indoors = b is not None and b.walled
        if indoors:
            return DAY_START <= minute_of_day < INDOOR_LIGHTS_OFF
        if DAY_START <= minute_of_day < DAY_END:
            return True
        return any(math.dist(p, lamp) <= LAMP_RADIUS for lamp in self.lamps)

    # --- display ----------------------------------------------------------
    def render(self, people):
        rows = [row[:] for row in self.grid]
        for lamp in self.lamps:
            rows[lamp[1]][lamp[0]] = "*"
        # building initials in the top-left interior tile
        for b in self.buildings.values():
            code = self.codes.get(b.name, b.name[-1])
            tx, ty = b.tiles[0]
            rows[ty][tx] = code
        counts = {}
        for p in people:
            counts[p.pos] = counts.get(p.pos, 0) + 1
        for (x, y), n in counts.items():
            rows[y][x] = "@" if n == 1 else str(min(n, 9))
        legend = "  @=person (digit = several)  *=lamp  +=door  1-9=houses  P=Police T=Tavern B=Bakery C=Clinic S=Smithy H=Town Hall M=Market"
        legend += "".join(f" {self.codes[b.name]}={b.name}" for b in self.buildings.values() if b.place)
        return "\n".join("".join(r) for r in rows) + "\n" + legend
