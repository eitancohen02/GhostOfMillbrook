"""The town map: a grid of streets, walls, floors and doors, plus light and line of sight."""

import math
from collections import deque
from dataclasses import dataclass, field

W, H = 44, 24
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


class Town:
    def __init__(self):
        self.grid = [[STREET] * W for _ in range(H)]
        self.buildings = {}
        self.inside = {}  # (x, y) -> Building, for interior tiles
        for name, kind, x, y, w, h, side, walled in LAYOUT:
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
        self.street_tiles = [(x, y) for y in range(H) for x in range(W) if self.grid[y][x] == STREET]

    # --- geometry -------------------------------------------------------
    @staticmethod
    def in_bounds(p):
        return 0 <= p[0] < W and 0 <= p[1] < H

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
        return any(math.dist(p, lamp) <= LAMP_RADIUS for lamp in LAMPS)

    # --- display ----------------------------------------------------------
    def render(self, people):
        rows = [row[:] for row in self.grid]
        for lamp in LAMPS:
            rows[lamp[1]][lamp[0]] = "*"
        # building initials in the top-left interior tile
        for b in self.buildings.values():
            code = CODES.get(b.name, b.name[-1])
            tx, ty = b.tiles[0]
            rows[ty][tx] = code
        counts = {}
        for p in people:
            counts[p.pos] = counts.get(p.pos, 0) + 1
        for (x, y), n in counts.items():
            rows[y][x] = "@" if n == 1 else str(min(n, 9))
        legend = "  @=person (digit = several)  *=lamp  +=door  1-7=houses  P=Police T=Tavern B=Bakery C=Clinic S=Smithy H=Town Hall M=Market"
        return "\n".join("".join(r) for r in rows) + "\n" + legend
