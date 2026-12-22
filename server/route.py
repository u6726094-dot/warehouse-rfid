"""Pick-route optimisation: shortest walk dock -> every stop -> dock.

1. Real walking distance between stops = breadth-first search on the floor grid
   (straight-line distance would walk through racks).
2. Visiting order: exact dynamic programming (Held-Karp) up to EXACT_LIMIT
   stops; above that, nearest neighbour improved by 2-opt and single-stop moves.
"""
from collections import deque

EXACT_LIMIT = 11


def bfs(layout, start):
    dist, prev = {start: 0}, {start: None}
    q = deque([start])
    while q:
        x, y = q.popleft()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n not in dist and layout.walkable(*n):
                dist[n], prev[n] = dist[(x, y)] + 1, (x, y)
                q.append(n)
    return dist, prev


def tour_length(d, order):
    path = [0, *order, 0]
    return sum(d[a][b] for a, b in zip(path, path[1:]))


def held_karp(d):
    n = len(d) - 1
    best = {(1 << i, i): (d[0][i + 1], None) for i in range(n)}
    for mask in range(1, 1 << n):
        for last in range(n):
            if (mask, last) not in best:
                continue
            cost = best[(mask, last)][0]
            for nxt in range(n):
                if mask & (1 << nxt):
                    continue
                key, c = (mask | 1 << nxt, nxt), cost + d[last + 1][nxt + 1]
                if key not in best or c < best[key][0]:
                    best[key] = (c, last)
    full = (1 << n) - 1
    last = min(range(n), key=lambda i: best[(full, i)][0] + d[i + 1][0])
    order, mask = [], full
    while last is not None:
        order.append(last + 1)
        mask, last = mask & ~(1 << last), best[(mask, last)][1]
    return order[::-1]


def heuristic(d):
    left, order, cur = set(range(1, len(d))), [], 0
    while left:
        cur = min(left, key=lambda j: (d[cur][j], j))
        order.append(cur)
        left.remove(cur)
    improved = True
    while improved:
        improved = False
        n = len(order)
        candidates = (order[:i] + order[i:j][::-1] + order[j:]
                      for i in range(n) for j in range(i + 2, n + 1))
        moves = (rest[:j] + [order[i]] + rest[j:]
                 for i in range(n)
                 for rest in [order[:i] + order[i + 1:]]
                 for j in range(n))
        for cand in (*candidates, *moves):
            if tour_length(d, cand) < tour_length(d, order):
                order, improved = cand, True
                break
    return order


def plan(layout, location_codes):
    codes = list(dict.fromkeys(location_codes))  # unique, keeps request order
    if not codes:
        return {"order": [], "path": [], "distance_m": 0, "unoptimised_m": 0, "exact": True}
    points = [layout.dock] + [layout.locations[c] for c in codes]
    searches = [bfs(layout, p) for p in points]
    for code, p in zip(codes, points[1:]):
        if p not in searches[0][0]:
            raise ValueError(f"location {code} cannot be reached from the dock")
    d = [[s[0][p] for p in points] for s in searches]
    exact = len(codes) <= EXACT_LIMIT
    order = held_karp(d) if exact else heuristic(d)

    path, seq = [layout.dock], [0, *order, 0]
    for a, b in zip(seq, seq[1:]):
        prev, cell, leg = searches[a][1], points[b], []
        while cell != points[a]:
            leg.append(cell)
            cell = prev[cell]
        path += leg[::-1]
    return {
        "order": [codes[i - 1] for i in order],
        "path": path,
        "distance_m": tour_length(d, order) * layout.cell_m,
        "unoptimised_m": tour_length(d, range(1, len(points))) * layout.cell_m,
        "exact": exact,
    }
