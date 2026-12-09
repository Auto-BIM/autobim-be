"""Wall junctions (design.md §5): how far each wall end is extended (+) or trimmed (-), and where
other walls rest on a wall.

A junction is a wall end whose centerline point lies on another wall's centerline (1 mm), after
the end snap: an end off by up to half the thinner wall's thickness (L, end to end) or half the other
wall's thickness (T, end to centerline) is moved onto the junction first (_snap_ends), except where
3+ walls end near one point (_crowded).
Deterministic: walls are ordered by thickness (thick first), then ID length, then ID (w2 < w10).
"Within 1 mm" is always the straight-line distance: between two ends, and from an end to a centerline.
- End on the interior of another wall (T, +): trimmed until it no longer overlaps that wall.
- Ends meeting at one point (L, corners, 3+ walls): the first wall is the master and is extended
  backwards over the node so its square end reaches the outer corner of the others (half their
  thickness when perpendicular, the exact corner distance otherwise, capped for acute angles).
  Every other wall is trimmed until it no longer overlaps the walls before it (as they are at
  this node; a wall already trimmed away there is skipped), so the walls of a node touch each
  other.
- No mitre. Oblique joints leave a wedge gap. Below 90° the master's square end sticks out past
  the outer faces. 3+ walls leave a mitre hole between neighbouring arms, at most
  t_max / sin(θ_min / 2) wide (t_max: thickest wall of the node, θ_min: smallest angle between
  neighbouring arms; 120° Y: t / 2). Nearly straight ends (> ~179.4°) butt with a ~1 mm gap.
- Walls folded back onto another (< ~0.6°, e.g. one wall recognised twice) are cut up to its far
  end. A wall is never trimmed below MIN_LEN: a wall that lies wholly inside the others (e.g. a
  300 mm stub in an acute wedge) leaves a MIN_LEN sliver at its far tip that touches nothing,
  but it no longer keeps its neighbours away.
- Zones: wall-local intervals (end-face corners projected on the wall's axis) where the end face
  of a later wall touches it. Openings never cut there. An opening that spans a zone is cut
  around it, so 3D and DXF show it split while plan.json keeps its width (a 900 mm door over a T
  junction: 390 + 390 mm). At oblique joints that is only part of
  the wedge gap; a wall touching only another wall's end keeps a stretch of that end.
- Walls crossing in the middle of both (a `+` of through walls, no end inside the other's strip): `wall_crossings`. The lower-priority wall (thinner, then later ID) is emptied
  over the higher one's strip so the crossing is filled once. Perpendicular: no gap, no
  overlap. Oblique: no overlap, a wedge gap (no mitre). IDs and Plan values are unchanged.
"""

from __future__ import annotations

import math

from app.schemas.plan import Point2D, Wall

TOL = 1.0  # mm
MIN_LEN = 1.0  # mm
_PARALLEL = 0.01  # |sin| below this (~0.6°) a wall pointing the same way is 'folded back'
_SNAP_SIN = 0.8  # end snap only for nearly perpendicular joints (~53..127 degrees)
_MAX_GROW = 3.0  # acute corners: the master's extension is capped at this many thicknesses


def _key(w: Wall) -> tuple[float, int, str]:
    return (-w.thickness, len(w.id), w.id)  # thick first; shorter IDs first (w2 < w10)


def unit(w: Wall) -> tuple[float, float]:
    """Unit vector along a wall's centerline, start -> end."""
    return (w.end.x - w.start.x) / w.length, (w.end.y - w.start.y) / w.length


def _touches(p: tuple[float, float], w: Wall, tol: float | None = None) -> bool:
    """p lies within TOL (straight-line distance, like the endpoint clustering) of w's centerline."""
    ux, uy = unit(w)
    dx, dy = p[0] - w.start.x, p[1] - w.start.y
    s = min(max(dx * ux + dy * uy, 0.0), w.length)
    return math.hypot(dx - ux * s, dy - uy * s) <= (TOL if tol is None else tol)


def _angle(d: tuple[float, float], master_dir: tuple[float, float]) -> tuple[float, float]:
    """(sin, cos) of the angle between two outward directions; sin >= 0."""
    return abs(d[0] * master_dir[1] - d[1] * master_dir[0]), d[0] * master_dir[0] + d[1] * master_dir[1]


def _outward(w: Wall, i: int) -> tuple[float, float]:
    ux, uy = unit(w)
    return (ux, uy) if i == 0 else (-ux, -uy)


def _seg_dist(p, w: Wall) -> float:
    """Straight-line distance from p to w's centerline segment."""
    ux, uy = unit(w)
    dx, dy = p[0] - w.start.x, p[1] - w.start.y
    s = min(max(dx * ux + dy * uy, 0.0), w.length)
    return math.hypot(dx - ux * s, dy - uy * s)


def _line_hit(p, u, q, v):
    """Intersection of the lines p + u*s and q + v*t as (s, t); None unless nearly perpendicular."""
    sin = u[0] * v[1] - u[1] * v[0]
    if abs(sin) < _SNAP_SIN:
        return None
    dx, dy = q[0] - p[0], q[1] - p[1]
    return (dx * v[1] - dy * v[0]) / sin, (dx * u[1] - dy * u[0]) / sin


def _crowded(walls: list[Wall]) -> set[tuple[str, int]]:
    """Ends at a node where 3+ walls end: chains of ends within max(TOL, thicker wall's thickness)."""
    left = [(w, i, p) for w in walls for i, p in enumerate(((w.start.x, w.start.y), (w.end.x, w.end.y)))]
    out: set[tuple[str, int]] = set()
    while left:
        group = [left.pop()]
        for a, _, p in group:  # grows while iterating: connected ends join the group
            near = [e for e in left if math.dist(p, e[2]) <= max(TOL, a.thickness, e[0].thickness)]
            group += near
            left = [e for e in left if e not in near]
        if len({w.id for w, _, _ in group}) >= 3:
            out |= {(w.id, i) for w, i, _ in group}
    return out


def _snap_ends(walls: list[Wall]):
    """(snapped walls, moves). moves: wall ID -> [start, end] amount the snapped wall is longer by at
    that end (negative: shorter). The plan's walls are untouched; only copies get their ends moved.

    An end that is off by up to half the thinner wall's thickness is moved along its own line,
    only where the two walls are nearly perpendicular (|sin| >= 0.8, ~53..127 degrees).
    L: an end within max(TOL, thinner/2) of another wall's end -> both go to the intersection of the
    two centerlines. T: otherwise an end within max(TOL, other/2) of another wall's centerline ->
    onto that centerline (the other wall's end within TOL of that point follows; if the point lies
    past the other wall's end, that end follows too, giving an exact L). Moves longer than that
    radius or half the wall are refused, and a wall is never folded to less than half its length.
    Where 3+ walls end near one point (_crowded) no end is moved: snapping them pairwise overlapped
    more than not snapping. Those, oblique and nearly straight joints keep the TOL rule unchanged."""
    ordered = sorted(walls, key=_key)
    pts = {w.id: [(w.start.x, w.start.y), (w.end.x, w.end.y)] for w in ordered}
    moved = {w.id: [0.0, 0.0] for w in ordered}
    done = _crowded(ordered)  # ends that must not move

    def shift(w: Wall, i: int, n) -> float | None:
        """Growth of wall w when end i moves along its line to node n; None if more than half the wall or it would fold."""
        d = _outward(w, i)
        o = (pts[w.id][i][0] - n[0]) * d[0] + (pts[w.id][i][1] - n[1]) * d[1]
        other = pts[w.id][1 - i]
        return o if abs(o) <= w.length / 2 and math.dist(n, other) >= w.length / 2 else None  # never fold the wall into a point

    def put(w: Wall, i: int, n) -> bool:
        o = shift(w, i, n)
        if o is not None:
            moved[w.id][i], pts[w.id][i] = o, n
            done.add((w.id, i))
        return o is not None

    for w in ordered:
        for i in (0, 1):
            if (w.id, i) in done:
                continue
            p = pts[w.id][i]
            u = unit(w)
            ends = sorted(((math.dist(p, pts[b.id][j]), b, j) for b in ordered if b.id != w.id
                          for j in (0, 1) if (b.id, j) not in done and
                          math.dist(p, pts[b.id][j]) <= max(TOL, min(w.thickness, b.thickness) / 2)),
                          key=lambda e: e[0])
            for dist, b, j in ends:  # L: both ends to the intersection of the two centerlines
                hit = _line_hit((w.start.x, w.start.y), u, (b.start.x, b.start.y), unit(b))
                if hit is None:
                    continue
                n = (w.start.x + u[0] * hit[0], w.start.y + u[1] * hit[0])
                r = max(TOL, min(w.thickness, b.thickness) / 2)
                if (math.dist(p, n) <= r and math.dist(pts[b.id][j], n) <= r and shift(b, j, n) is not None
                        and put(w, i, n) and put(b, j, n)):
                    break
            else:
                ts = sorted(((_seg_dist(p, b), b) for b in ordered if b.id != w.id), key=lambda e: e[0])
                for dist, b in ts:  # T: w's end onto b's centerline
                    if dist > max(TOL, b.thickness / 2):
                        break
                    hit = _line_hit((w.start.x, w.start.y), u, (b.start.x, b.start.y), unit(b))
                    slack = max(TOL, w.thickness / 2)  # near b's end the intersection may lie just past it
                    if hit is None or not -slack <= hit[1] <= b.length + slack:
                        continue
                    n = (w.start.x + u[0] * hit[0], w.start.y + u[1] * hit[0])
                    if math.dist(p, n) > max(TOL, b.thickness / 2):
                        continue
                    if not 0 <= hit[1] <= b.length:  # past b's end: b's end follows (exact L), else no snap
                        k = 0 if hit[1] < 0 else 1
                        if (b.id, k) in done or shift(b, k, n) is None:
                            continue
                        if put(w, i, n):
                            put(b, k, n)
                            break
                        continue
                    if put(w, i, n):
                        for k in (0, 1):  # n is on b's line: b's end within TOL follows
                            if (b.id, k) not in done and math.dist(pts[b.id][k], n) <= TOL:
                                put(b, k, n)
                        break
    snapped = [w.model_copy(update={"start": Point2D(x=pts[w.id][0][0], y=pts[w.id][0][1]),
                                    "end": Point2D(x=pts[w.id][1][0], y=pts[w.id][1][1])}) for w in walls]
    return snapped, moved


def _clear(d, t, axis, rect_t, lo, hi):
    """Cut from a wall end (outward direction d, thickness t, at the node) so that it no longer
    overlaps a rectangle of thickness rect_t spanning [lo, hi] along `axis` (node-relative).

    Exact: the rectangle is clipped to the wall's strip |q·n| <= t/2 and the cut is the largest
    q·d of what is left. This covers leaving the rectangle's strip, running past its end, and
    walls folded back onto it (cut up to the rectangle's far end)."""
    ax, ay = axis
    h = rect_t / 2
    poly = [(lo * ax + h * ay, lo * ay - h * ax), (hi * ax + h * ay, hi * ay - h * ax),
            (hi * ax - h * ay, hi * ay + h * ax), (lo * ax - h * ay, lo * ay + h * ax)]
    nx, ny = -d[1], d[0]
    for sgn in (1, -1):  # clip to sgn * q·n <= t/2
        out = []
        for k, a in enumerate(poly):
            b = poly[(k + 1) % len(poly)]
            fa = sgn * (a[0] * nx + a[1] * ny) - t / 2
            fb = sgn * (b[0] * nx + b[1] * ny) - t / 2
            if fa <= 1e-9:
                out.append(a)
            if (fa > 1e-9) != (fb > 1e-9):
                r = fa / (fa - fb)
                out.append((a[0] + (b[0] - a[0]) * r, a[1] + (b[1] - a[1]) * r))
        poly = out
        if not poly:
            return 0.0
    return max(0.0, max(q[0] * d[0] + q[1] * d[1] for q in poly))


class Zones(list):
    """One wall's zones. `cuts`: intervals a crossing wall fills (`wall_crossings`), left empty
    here. They travel with the zones so every caller that passes zones on gets them."""

    def __init__(self, zones=(), cuts=()):
        super().__init__(zones)
        self.cuts = list(cuts)


def wall_junctions(
    walls: list[Wall],
) -> tuple[dict[str, tuple[float, float]], dict[str, list[tuple[float, float]]]]:
    """Same result as before, in the plan's own wall coordinates; ends that are off by up to half a
    wall thickness are snapped first (see _snap_ends). plan.json is not changed."""
    snapped, moved = _snap_ends(walls)
    ext, zones = _junctions(snapped)

    def back(k, spans):  # snapped wall-local s -> the plan wall's s
        return [(a - moved[k][0], b - moved[k][0]) for a, b in spans]

    return (
        {k: (e0 + moved[k][0], e1 + moved[k][1]) for k, (e0, e1) in ext.items()},
        {k: Zones(back(k, v), back(k, v.cuts)) for k, v in zones.items()},
    )


def _junctions(
    walls: list[Wall],
) -> tuple[dict[str, tuple[float, float]], dict[str, list[tuple[float, float]]]]:
    """(extensions, zones). Extensions: wall ID -> (extension at start, at end) in mm along the
    centerline. Zones: wall ID -> wall-local s intervals (from the wall's start) where other walls'
    end faces rest on this wall (their final end corners projected on this wall's axis);
    openings must not cut there, so corners and branch roots stay supported. Each list is a `Zones`
    that also carries that wall's crossing cuts."""
    ordered = sorted(walls, key=_key)
    ext = {w.id: [0.0, 0.0] for w in ordered}
    ends = [(w, i, (w.start.x, w.start.y) if i == 0 else (w.end.x, w.end.y))
            for w in ordered for i in (0, 1)]

    clusters: list[list[tuple[Wall, int, tuple[float, float]]]] = []
    for e in ends:
        # ponytail: each end joins the first cluster whose first end is within TOL (no chaining)
        for c in clusters:
            if math.dist(c[0][2], e[2]) <= TOL:
                c.append(e)
                break
        else:
            clusters.append([e])

    def outward(w: Wall, i: int) -> tuple[float, float]:
        ux, uy = unit(w)
        return (ux, uy) if i == 0 else (-ux, -uy)

    nodes = []  # (cluster, through walls)
    for c in clusters:
        member_ids = {w.id for w, _, _ in c}
        through = [b for b in ordered if b.id not in member_ids and _touches(c[0][2], b)]
        nodes.append((c, through))

    # Pass 1: the master of every plain corner grows over the node (depends on angles only).
    for c, through in nodes:
        if through or len(c) < 2:
            continue
        mw, mi, _ = c[0]
        md = outward(mw, mi)
        for w, i, _ in c[1:]:
            sin, cos = _angle(outward(w, i), md)
            if sin > 1e-6 and (cos < 0 or sin >= _PARALLEL):  # not folded back; near-straight -> ~0
                corner = (w.thickness / 2 + mw.thickness / 2 * cos) / sin
                ext[mw.id][mi] = max(
                    ext[mw.id][mi], min(corner, _MAX_GROW * max(w.thickness, mw.thickness))
                )

    # Pass 2: every other wall is trimmed to clear the through walls and the earlier members
    # (thickest/lowest ID first) at its node. An earlier member counts as it really is at this
    # node (its trim here is final); extents at other nodes are not final yet, so nominal.
    for c, through in nodes:
        if not through and len(c) < 2:
            continue
        for j, (w, i, _) in enumerate(c):
            if not through and j == 0:
                continue
            d, trim = outward(w, i), 0.0
            for b in through:
                bx, by = unit(b)
                s0 = (c[0][2][0] - b.start.x) * bx + (c[0][2][1] - b.start.y) * by
                lo = -(s0 + max(ext[b.id][0], 0.0))
                hi = b.length + max(ext[b.id][1], 0.0) - s0
                trim = max(trim, _clear(d, w.thickness, (bx, by), b.thickness, lo, hi))
            for mw, mi, _ in c[:j]:
                lo, hi = -ext[mw.id][mi], mw.length + max(ext[mw.id][1 - mi], 0.0)
                if hi - lo < MIN_LEN:
                    continue  # trimmed away at this node: nothing left to clear
                trim = max(trim, _clear(d, w.thickness, outward(mw, mi), mw.thickness, lo, hi))
            ext[w.id][i] = -trim

    out = {}
    for w in walls:
        e0, e1 = ext[w.id]
        target = min(MIN_LEN, w.length)
        if w.length + e0 + e1 < target:  # trimmed away: keep a sliver, never restore the overlap
            neg = min(e0, 0.0) + min(e1, 0.0)
            f = (target - w.length) / neg if neg < 0 else 0.0
            e0, e1 = min(e0, 0.0) * f, min(e1, 0.0) * f
        out[w.id] = (e0, e1)

    # Zones: where the end faces of later walls touch a wall (see pass 2): the end-face corners
    # projected on that wall's axis. Openings must not cut there.
    def rest(b: Wall, w: Wall, i: int, p) -> list[float]:
        """Projections on b's axis of w's end-face corners, if that face touches b's solid."""
        bx, by = unit(b)
        d, k, h = outward(w, i), -out[w.id][i], w.thickness / 2
        loc = []
        for sgn in (-1, 1):
            x = p[0] + d[0] * k - d[1] * h * sgn - b.start.x
            y = p[1] + d[1] * k + d[0] * h * sgn - b.start.y
            loc.append((x * bx + y * by, -x * by + y * bx))
        lo, hi = -out[b.id][0], b.length + out[b.id][1]

        def dist(u: float) -> float:  # from the point at fraction u along the face to b's solid
            x, y = loc[0][0] + (loc[1][0] - loc[0][0]) * u, loc[0][1] + (loc[1][1] - loc[0][1]) * u
            return math.hypot(max(0.0, lo - x, x - hi), max(0.0, abs(y) - b.thickness / 2))

        a, c = 0.0, 1.0
        for _ in range(40):  # ponytail: ternary search, the distance is convex along the face
            m1, m2 = a + (c - a) / 3, c - (c - a) / 3
            a, c = (a, m2) if dist(m1) < dist(m2) else (m1, c)
        return [s_ for s_, _ in loc] if dist((a + c) / 2) <= TOL else []

    zones: dict[str, list[tuple[float, float]]] = {w.id: [] for w in walls}
    for c, through in nodes:
        for b, members in [(b, c) for b in through] + [(c[k][0], c[k + 1:]) for k in range(len(c))]:
            lo, hi = -out[b.id][0], b.length + out[b.id][1]
            for w, i, p in members:  # one zone per wall (a swallowed sliver must not widen another's)
                proj = rest(b, w, i, p)
                if not proj or max(proj) <= min(proj):
                    continue
                z0, z1 = min(proj), max(proj)
                if z1 <= lo + TOL:  # touches only b's end face: keep a stretch of it as wide as the face
                    z0, z1 = lo, lo + z1 - z0
                elif z0 >= hi - TOL:
                    z0, z1 = hi - (z1 - z0), hi
                zones[b.id].append((z0, z1))
    cuts, rests = wall_crossings(walls)
    return out, {i: Zones(z + rests.get(i, []), cuts.get(i, [])) for i, z in zones.items()}


def wall_crossings(
    walls: list[Wall],
) -> tuple[dict[str, list[tuple[float, float]]], dict[str, list[tuple[float, float]]]]:
    """(cuts, zones). Cuts: wall ID -> wall-local s intervals to leave empty. Two walls whose
    centerlines meet in the interior of both empty the lower-priority wall over the higher one's
    strip: |s - s*| <= (t_hi/2 + t_lo/2 |cos|) / |sin|. Pairs with an end within
    max(TOL, thickness / 2) of the other's centerline are skipped: touching ends are
    `wall_junctions`' job, ends buried in the strip are left to the end snap. Zones: the matching interval
    on the higher wall, where its openings must not cut (the other wall rests there). A wall a
    single crossing would empty entirely is left alone."""
    ordered = sorted(walls, key=_key)
    found = []  # (higher wall, lower wall, interval on higher, interval on lower)
    for k, a in enumerate(ordered):
        for b in ordered[k + 1:]:
            (ax, ay), (bx, by) = unit(a), unit(b)
            sin = ax * by - ay * bx
            if abs(sin) < _PARALLEL or any(
                _touches(p, o, max(TOL, o.thickness / 2)) for p, o in [((a.start.x, a.start.y), b), ((a.end.x, a.end.y), b),
                                            ((b.start.x, b.start.y), a), ((b.end.x, b.end.y), a)]
            ):
                continue
            dx, dy = b.start.x - a.start.x, b.start.y - a.start.y
            sa, sb = (dx * by - dy * bx) / sin, (dx * ay - dy * ax) / sin  # crossing on a, on b
            if 0 < sa < a.length and 0 < sb < b.length:
                cos = abs(ax * bx + ay * by)
                ha = (b.thickness / 2 + a.thickness / 2 * cos) / abs(sin)
                hb = (a.thickness / 2 + b.thickness / 2 * cos) / abs(sin)
                found.append((a, b, (sa - ha, sa + ha), (sb - hb, sb + hb)))
    # ponytail: only a single crossing covering a whole wall is checked, not several together
    emptied = {b.id for _, b, _, (lo, hi) in found if lo <= 0 and hi >= b.length}
    cuts: dict[str, list[tuple[float, float]]] = {}
    zones: dict[str, list[tuple[float, float]]] = {}
    for a, b, za, cb in found:
        if b.id not in emptied:
            cuts.setdefault(b.id, []).append(cb)
            zones.setdefault(a.id, []).append(za)
    return cuts, zones
