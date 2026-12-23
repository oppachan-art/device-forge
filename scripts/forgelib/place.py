"""Placement by simulated annealing (several restarts, best kept).

Cost = weighted half-perimeter wirelength (ground nets count little: the pour carries them)
     + decoupling-capacitor distance to the supply pin it serves
     + connector / hinted parts pulled to a board edge
     + hard penalties: courtyard overlap (with the rule part_gap), pads too close to the board edge, mounting-hole keep-outs.
Locked parts (board.json place.REF.locked = true) never move; hints {REF: {"edge": "left|right|top|bottom|any"}} pull a part to an edge.
Parts rotate in 90 degree steps. The result is written back into the board (x, y, rot) and a report dict is returned.
"""
import math
import random
import time

from . import calc


class _Problem:
    def __init__(self, b):
        self.b = b
        self.refs = b.refs()
        self.n = len(self.refs)
        self.idx = {r: i for i, r in enumerate(self.refs)}
        r = b.rules
        self.gap = r["part_gap"]
        self.W, self.H = b.width, b.height
        corner = b.d["outline"].get("r", 0.0) * (1 - 0.7071)
        self.e = r["edge_clearance"] + 0.05 + corner
        # rotation tables
        self.rt = []
        for ref in self.refs:
            fp = b.fp(ref)
            tab = []
            for q in range(4):
                pads = fp.pads_at(0.0, 0.0, 90 * q)
                off = {p["num"]: (p["x"], p["y"]) for p in pads}
                court = fp.court_at(0.0, 0.0, 90 * q)
                pb = (min(p["x"] - p["w"] / 2 for p in pads), min(p["y"] - p["h"] / 2 for p in pads),
                      max(p["x"] + p["w"] / 2 for p in pads), max(p["y"] + p["h"] / 2 for p in pads))
                tab.append((off, court, pb))
            self.rt.append(tab)
        # nets
        nl = b.nl
        ground = set(b.ground_nets())
        self.net_pins, self.net_w = [], []
        self.part_nets = [set() for _ in range(self.n)]
        for name, pins in nl["nets"].items():
            lst = []
            for pin in pins:
                ref, _, num = pin.partition(".")
                if ref in self.idx:
                    lst.append((self.idx[ref], num))
            if len(lst) < 2:
                continue
            k = len(self.net_pins)
            self.net_pins.append(lst)
            self.net_w.append(0.2 if name in ground else (0.6 if name in nl.get("rails", {}) else 1.0))
            for i, _ in lst:
                self.part_nets[i].add(k)
        # decoupling: every IC supply pin group wants a small capacitor close by, and every capacitor on a supply net wants to be
        # close to some IC supply pin on that net
        self.cap_terms, self.ic_terms = [], []
        self.part_decaps = [[] for _ in range(self.n)]
        caps = {}
        for ref, p in nl["parts"].items():
            if p.get("kind") != "cap" or ref not in self.idx:
                continue
            nets = {num: b.net_of(ref, num) for num in p["pins"]}
            sup = [num for num, n in nets.items() if n and n not in ground]
            gnd = [num for num, n in nets.items() if n in ground]
            if len(sup) != 1 or len(gnd) != 1:
                continue
            farads = calc.capacitance(p.get("value"))
            small = farads is not None and farads <= 220e-9
            caps.setdefault(nets[sup[0]], []).append((self.idx[ref], sup[0], small))
        for net, clist in caps.items():
            groups = []
            for iref, ip in nl["parts"].items():
                if ip.get("kind") in ("res", "cap", "led", "diode", "conn") or iref not in self.idx:
                    continue
                nums = [num for num, d in ip["pins"].items() if d["type"] == "pwr_in" and b.net_of(iref, num) == net]
                if nums:
                    groups.append((self.idx[iref], nums))
            if not groups:
                continue
            small = [(ci, cn) for ci, cn, sm in clist if sm] or [(ci, cn) for ci, cn, sm in clist]
            for ci, cn, sm in clist:
                k = len(self.cap_terms)
                self.cap_terms.append((ci, cn, groups, 1.0))
                self.part_decaps[ci].append(("c", k))
                for gi, _ in groups:
                    self.part_decaps[gi].append(("c", k))
            for gi, nums in groups:
                k = len(self.ic_terms)
                self.ic_terms.append((gi, nums, small, 2.5))
                self.part_decaps[gi].append(("i", k))
                for ci, _ in small:
                    self.part_decaps[ci].append(("i", k))
        # edge preferences
        self.edge = []
        for ref in self.refs:
            h = b.d["hints"].get(ref, {}).get("edge")
            p = nl["parts"][ref]
            if h is None and (p.get("kind") == "conn" or p.get("external")):
                h = "any"
            self.edge.append(h)
        self.fixed = [bool(b.d["place"].get(r, {}).get("locked")) and b.placement(r) is not None for r in self.refs]
        self.holes = [(h["x"], h["y"], h["keepout"] / 2.0 + 0.2) for h in b.d["holes"]]
        self.X, self.Y, self.Q = [0.0] * self.n, [0.0] * self.n, [0] * self.n
        for i, ref in enumerate(self.refs):
            pl = b.placement(ref)
            if pl:
                self.X[i], self.Y[i], self.Q[i] = pl[0], pl[1], (pl[2] // 90) % 4
        self.R = [self.rect(i) for i in range(self.n)]
        self.corner = b.d["outline"].get("r", 0.0) * (1 - 0.7071)

    def refresh(self, i):
        self.R[i] = self.rect(i)

    def refresh_all(self):
        self.R = [self.rect(i) for i in range(self.n)]

    # ---- cost terms ------------------------------------------------------------------------
    def rect(self, i):
        c = self.rt[i][self.Q[i]][1]
        return (self.X[i] + c[0], self.Y[i] + c[1], self.X[i] + c[2], self.Y[i] + c[3])

    def hpwl(self, k):
        xs, ys = [], []
        X, Y, Q, rt = self.X, self.Y, self.Q, self.rt
        for i, num in self.net_pins[k]:
            o = rt[i][Q[i]][0][num]
            xs.append(X[i] + o[0])
            ys.append(Y[i] + o[1])
        return self.net_w[k] * ((max(xs) - min(xs)) + (max(ys) - min(ys)))

    def overlap(self, i, j):
        a, b = self.rect(i), self.rect(j)
        g = self.gap
        ow = min(a[2], b[2]) - max(a[0], b[0]) + g
        oh = min(a[3], b[3]) - max(a[1], b[1]) + g
        if ow <= 0 or oh <= 0:
            return 0.0
        return 40.0 * min(ow, oh)

    def bounds(self, i):
        pb = self.rt[i][self.Q[i]][2]
        x0, y0, x1, y1 = self.X[i] + pb[0], self.Y[i] + pb[1], self.X[i] + pb[2], self.Y[i] + pb[3]
        e = self.e
        pen = max(0.0, e - x0) + max(0.0, x1 - (self.W - e)) + max(0.0, e - y0) + max(0.0, y1 - (self.H - e))
        cx0, cy0, cx1, cy1 = self.rect(i)
        ce = self.corner
        pen += max(0.0, ce - cx0) + max(0.0, cx1 - (self.W - ce)) + max(0.0, ce - cy0) + max(0.0, cy1 - (self.H - ce))
        for hx, hy, hr in self.holes:
            dx = max(cx0 - hx, 0.0, hx - cx1)
            dy = max(cy0 - hy, 0.0, hy - cy1)
            d = math.hypot(dx, dy)
            if d < hr:
                pen += hr - d
        return 60.0 * pen

    def edge_pref(self, i):
        h = self.edge[i]
        if h is None:
            return 0.0
        x0, y0, x1, y1 = self.rect(i)
        d = {"left": x0, "right": self.W - x1, "bottom": y0, "top": self.H - y1}
        if h == "any":
            v = min(d.values())
        else:
            v = d[h]
        return 3.0 * max(0.0, v)

    def _pin(self, i, num):
        o = self.rt[i][self.Q[i]][0][num]
        return self.X[i] + o[0], self.Y[i] + o[1]

    def decap(self, term):
        kind, k = term
        if kind == "c":
            ci, cn, groups, w = self.cap_terms[k]
            cx, cy = self._pin(ci, cn)
            best = 1e9
            for gi, nums in groups:
                for num in nums:
                    px, py = self._pin(gi, num)
                    best = min(best, abs(px - cx) + abs(py - cy))
            return w * best
        gi, nums, small, w = self.ic_terms[k]
        best = 1e9
        for ci, cn in small:
            cx, cy = self._pin(ci, cn)
            for num in nums:
                px, py = self._pin(gi, num)
                best = min(best, abs(px - cx) + abs(py - cy))
        return w * best

    def local(self, S):
        """Cost of everything that depends on the parts in S (the cached rectangles of S are refreshed first)."""
        c = 0.0
        nets, dec = set(), set()
        R, g, n = self.R, self.gap, self.n
        for i in S:
            R[i] = self.rect(i)
            nets |= self.part_nets[i]
            dec.update(self.part_decaps[i])
            c += self.bounds(i) + self.edge_pref(i)
        for k in sorted(nets):                          # sorted: float sums must not depend on set order, or runs differ between processes
            c += self.hpwl(k)
        for k in sorted(dec):
            c += self.decap(k)
        for i in S:
            a0, a1, a2, a3 = R[i]
            for j in range(n):
                if j == i or (j in S and j < i):
                    continue
                b0, b1, b2, b3 = R[j]
                ow = (a2 if a2 < b2 else b2) - (a0 if a0 > b0 else b0) + g
                if ow <= 0:
                    continue
                oh = (a3 if a3 < b3 else b3) - (a1 if a1 > b1 else b1) + g
                if oh <= 0:
                    continue
                c += 40.0 * (ow if ow < oh else oh)
        return c

    def parts(self):
        out = {"hpwl": 0.0, "overlap": 0.0, "bounds": 0.0, "decap": 0.0, "edge": 0.0}
        for k in range(len(self.net_pins)):
            out["hpwl"] += self.hpwl(k)
        for i in range(self.n):
            out["bounds"] += self.bounds(i)
            out["edge"] += self.edge_pref(i)
            for j in range(i + 1, self.n):
                out["overlap"] += self.overlap(i, j)
        seen = set()
        for i in range(self.n):
            for t in self.part_decaps[i]:
                if t not in seen:
                    seen.add(t)
                    out["decap"] += self.decap(t)
        out["total"] = sum(out.values())
        return out

    def total(self):
        return self.parts()["total"]


def _anneal(P, rng, iters, t0, t1):
    movable = [i for i in range(P.n) if not P.fixed[i]]
    if not movable:
        return
    W, H, e = P.W, P.H, P.e
    for i in movable:
        P.X[i] = rng.uniform(e + 2, max(e + 2.1, W - e - 2))
        P.Y[i] = rng.uniform(e + 2, max(e + 2.1, H - e - 2))
        P.Q[i] = rng.randrange(4)
    P.refresh_all()
    cooling = (t1 / t0) ** (1.0 / max(1, iters))
    T = t0
    for _ in range(iters):
        r = rng.random()
        i = rng.choice(movable)
        S = (i,)
        old = (P.X[i], P.Y[i], P.Q[i])
        old_j = None
        if r < 0.10 and len(movable) > 1:
            j = rng.choice(movable)
            if j != i:
                S = (i, j)
                old_j = (P.X[j], P.Y[j], P.Q[j])
        before = P.local(S)
        if len(S) == 2:
            j = S[1]
            P.X[i], P.Y[i], P.X[j], P.Y[j] = P.X[j], P.Y[j], P.X[i], P.Y[i]
        elif r < 0.50:
            s = max(0.3, 0.35 * (T / t0) * max(W, H))
            P.X[i] += rng.gauss(0, s)
            P.Y[i] += rng.gauss(0, s)
        elif r < 0.62:
            P.Q[i] = (P.Q[i] + rng.choice((1, 3, 2))) % 4
        elif r < 0.84 and P.part_nets[i]:
            # jump next to a part it is wired to (this is what puts decoupling capacitors beside their supply pin)
            k = rng.choice(sorted(P.part_nets[i]))
            others = [(j, num) for (j, num) in P.net_pins[k] if j != i]
            if others:
                j, num = rng.choice(others)
                o = P.rt[j][P.Q[j]][0][num]
                P.X[i] = P.X[j] + o[0] + rng.gauss(0, 2.0)
                P.Y[i] = P.Y[j] + o[1] + rng.gauss(0, 2.0)
                if rng.random() < 0.5:
                    P.Q[i] = rng.randrange(4)
        elif r < 0.92 and P.edge[i]:
            pb = P.rt[i][P.Q[i]][2]
            side = P.edge[i] if P.edge[i] != "any" else rng.choice(("left", "right", "bottom", "top"))
            P.X[i] = rng.uniform(e, W - e)
            P.Y[i] = rng.uniform(e, H - e)
            if side == "left":
                P.X[i] = e - pb[0]
            elif side == "right":
                P.X[i] = W - e - pb[2]
            elif side == "bottom":
                P.Y[i] = e - pb[1]
            else:
                P.Y[i] = H - e - pb[3]
        else:
            P.X[i] = rng.uniform(e, W - e)
            P.Y[i] = rng.uniform(e, H - e)
        after = P.local(S)
        d = after - before
        if d > 0 and rng.random() >= math.exp(-d / T):
            P.X[i], P.Y[i], P.Q[i] = old
            P.refresh(i)
            if old_j is not None:
                j = S[1]
                P.X[j], P.Y[j], P.Q[j] = old_j
                P.refresh(j)
        T *= cooling


def _legalise(P, grid=0.1):
    """Push overlapping parts apart and pull strays back inside, then snap to the grid and nudge what the snapping broke."""
    P.refresh_all()
    g = P.gap + 0.08
    for _ in range(400):
        moved = False
        for i in range(P.n):
            for j in range(i + 1, P.n):
                a, b = P.R[i], P.R[j]
                ow = min(a[2], b[2]) - max(a[0], b[0]) + g
                oh = min(a[3], b[3]) - max(a[1], b[1]) + g
                if ow <= 0 or oh <= 0:
                    continue
                fi, fj = P.fixed[i], P.fixed[j]
                if fi and fj:
                    continue
                share_i = 0.0 if fi else (1.0 if fj else 0.5)
                share_j = 1.0 - share_i if not fj else 0.0
                if ow < oh:
                    s_ = 1.0 if (a[0] + a[2]) >= (b[0] + b[2]) else -1.0
                    P.X[i] += s_ * ow * share_i
                    P.X[j] -= s_ * ow * share_j
                else:
                    s_ = 1.0 if (a[1] + a[3]) >= (b[1] + b[3]) else -1.0
                    P.Y[i] += s_ * oh * share_i
                    P.Y[j] -= s_ * oh * share_j
                P.refresh(i)
                P.refresh(j)
                moved = True
        for i in range(P.n):
            if P.fixed[i]:
                continue
            pb = P.rt[i][P.Q[i]][2]
            c = P.rt[i][P.Q[i]][1]
            lo_x = max(P.e - pb[0], P.corner - c[0])
            hi_x = min(P.W - P.e - pb[2], P.W - P.corner - c[2])
            lo_y = max(P.e - pb[1], P.corner - c[1])
            hi_y = min(P.H - P.e - pb[3], P.H - P.corner - c[3])
            nx, ny = min(max(P.X[i], lo_x), hi_x), min(max(P.Y[i], lo_y), hi_y)
            if abs(nx - P.X[i]) > 1e-9 or abs(ny - P.Y[i]) > 1e-9:
                P.X[i], P.Y[i] = nx, ny
                P.refresh(i)
                moved = True
        if not moved:
            break
    for i in range(P.n):
        if P.fixed[i]:
            continue
        P.X[i] = round(P.X[i] / grid) * grid
        P.Y[i] = round(P.Y[i] / grid) * grid
    P.refresh_all()
    for _ in range(40):
        bad = [i for i in range(P.n) if not P.fixed[i] and (P.bounds(i) > 0 or P.local((i,)) - P.bounds(i) - P.edge_pref(i) - sum(P.hpwl(k) for k in P.part_nets[i]) - sum(P.decap(t) for t in P.part_decaps[i]) > 1e-9)]
        if not bad:
            break
        for i in bad:
            base = P.local((i,))
            best = (base, P.X[i], P.Y[i])
            for dx in (-0.5, -0.2, 0, 0.2, 0.5):
                for dy in (-0.5, -0.2, 0, 0.2, 0.5):
                    ox, oy = P.X[i], P.Y[i]
                    P.X[i], P.Y[i] = ox + dx, oy + dy
                    c = P.local((i,))
                    if c < best[0] - 1e-9:
                        best = (c, P.X[i], P.Y[i])
                    P.X[i], P.Y[i] = ox, oy
            P.X[i], P.Y[i] = best[1], best[2]
            P.refresh(i)


def place(b, iters_per_part=3000, restarts=3, seed=1, log=None):
    log = log or (lambda s: None)
    P = _Problem(b)
    if P.n == 0:
        raise ValueError("netlist has no parts")
    area = 0.0
    for i in range(P.n):
        c = P.rt[i][0][1]
        area += (c[2] - c[0]) * (c[3] - c[1])
    util = area / (P.W * P.H) * 100
    warnings = []
    if util > 80:
        warnings.append("parts need %.0f%% of the board area: they will not fit; enlarge the board" % util)
    elif util > 45:
        warnings.append("parts cover %.0f%% of the board (courtyards): routing will be tight, consider a bigger board" % util)
    t0 = time.time()
    iters = min(60000, max(2000, iters_per_part * max(1, sum(1 for f in P.fixed if not f))))
    best = None
    rng = random.Random(seed)
    for r in range(restarts):
        _anneal(P, random.Random(rng.random()), iters, t0=4.0, t1=0.02)
        _legalise(P)
        c = P.parts()
        log("  restart %d: cost %.1f (wire %.1f, overlap %.1f, bounds %.1f, decap %.1f, edge %.1f)" % (
            r + 1, c["total"], c["hpwl"], c["overlap"], c["bounds"], c["decap"], c["edge"]))
        key = (c["overlap"] + c["bounds"] > 1e-6, c["total"])
        if best is None or key < best[0]:
            best = (key, list(P.X), list(P.Y), list(P.Q), c)
    _, P.X, P.Y, P.Q, c = best
    for i, ref in enumerate(P.refs):
        b.set_place(ref, P.X[i], P.Y[i], 90 * P.Q[i], locked=None)
    legal = c["overlap"] + c["bounds"] < 1e-6
    if not legal:
        why = ["locked part %s does not fit where you put it: it is outside the usable board area or inside a mounting-hole keep-out" % P.refs[i]
               for i in range(P.n) if P.fixed[i] and P.bounds(i) > 1e-6]
        why += ["locked parts %s and %s overlap" % (P.refs[i], P.refs[j]) for i in range(P.n) for j in range(i + 1, P.n)
                if P.fixed[i] and P.fixed[j] and P.overlap(i, j) > 1e-6]
        warnings += why or ["no overlap-free placement found: enlarge the board or loosen part_gap"]
    rep = {"legal": legal, "cost": c, "utilisation_pct": util, "seconds": time.time() - t0, "warnings": warnings}
    b.log("placed %d parts: wire-cost %.1f mm, legal=%s" % (P.n, c["hpwl"], legal))
    return rep
