"""Surrogate-assisted design optimiser.

Each real evaluation is CAD build + mesh + FEM (seconds). The loop:
  1. evaluate the baseline plus a space-filling sample of the design variables,
  2. fit a radial-basis surrogate to every metric that matters (log-transformed when positive),
  3. search the cheap surrogate for the lightest design that meets all constraints (with a safety margin),
  4. evaluate that candidate (and a perturbation of the current best) for real, add them to the data,
  5. repeat until the budget is spent or the best design stops improving,
  6. re-run the winner at full mesh fidelity and report whether it still passes.
Only real FEM results are ever reported as results; the surrogate just decides where to look next.
"""
import csv
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time

import numpy as np

from .worker import PREFIX

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Worker:
    def __init__(self):
        self.p = None
        self.q = queue.Queue()
        self.start()

    def start(self):
        env = dict(os.environ, PYTHONPATH=SCRIPTS + os.pathsep + os.environ.get("PYTHONPATH", ""))
        self.p = subprocess.Popen([sys.executable, "-m", "forgelib.worker"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env)
        self.q = queue.Queue()
        threading.Thread(target=self._reader, args=(self.p, self.q), daemon=True).start()

    @staticmethod
    def _reader(p, q):
        for line in p.stdout:
            if line.startswith(PREFIX):
                q.put(line[len(PREFIX):])
        q.put(None)

    def run(self, job, timeout):
        try:
            self.p.stdin.write(json.dumps(job) + "\n")
            self.p.stdin.flush()
            line = self.q.get(timeout=timeout)
            if line is None:
                raise RuntimeError("worker exited")
            return json.loads(line)
        except Exception as exc:  # noqa: BLE001 - timeout or crash: restart and report as a failed point
            self.kill()
            self.start()
            return {"ok": False, "error": "worker failure (%s: %s)" % (type(exc).__name__, exc), "metrics": {}}

    def kill(self):
        try:
            self.p.kill()
        except Exception:  # noqa: BLE001
            pass


class Space:
    def __init__(self, variables):
        self.v = variables
        self.lo = np.array([float(v["lo"]) for v in variables])
        self.hi = np.array([float(v["hi"]) for v in variables])
        self.log = [v.get("scale") == "log" for v in variables]
        self.int = [v.get("type") == "int" for v in variables]
        self.names = [v["name"] for v in variables]

    def decode(self, u):
        x = np.empty(len(u))
        for i, ui in enumerate(np.clip(u, 0, 1)):
            x[i] = self.lo[i] * (self.hi[i] / self.lo[i]) ** ui if self.log[i] else self.lo[i] + ui * (self.hi[i] - self.lo[i])
            if self.int[i]:
                x[i] = round(x[i])
        return x

    def encode(self, x):
        u = np.empty(len(x))
        for i, xi in enumerate(x):
            if self.log[i]:
                u[i] = math.log(xi / self.lo[i]) / math.log(self.hi[i] / self.lo[i])
            else:
                u[i] = (xi - self.lo[i]) / (self.hi[i] - self.lo[i]) if self.hi[i] > self.lo[i] else 0.0
        return np.clip(u, 0, 1)

    def params(self, x):
        return {n: (int(v) if t else float(v)) for n, v, t in zip(self.names, x, self.int)}


def _violation(metrics, cons, margin=0.0):
    """Normalised sum of constraint violations (0 = feasible). margin tightens limits."""
    tot, detail = 0.0, []
    for c in cons:
        g = metrics.get(c["metric"])
        lim = float(c["value"])
        if g is None:
            tot += 1e3
            detail.append((c["metric"], None, lim, 1e3))
            continue
        scale = max(abs(lim), 1e-9)
        if c["op"] in ("<=", "<"):
            v = max(0.0, (g - (lim - margin * abs(lim))) / scale)
        else:
            v = max(0.0, ((lim + margin * abs(lim)) - g) / scale)
        tot += v
        detail.append((c["metric"], g, lim, v))
    return tot, detail


def _fit(U, y):
    from scipy.interpolate import RBFInterpolator
    y = np.asarray(y, float)
    use_log = bool(np.all(y > 0))
    z = np.log(y) if use_log else y
    try:
        rbf = RBFInterpolator(U, z, kernel="thin_plate_spline", smoothing=1e-8)
    except Exception:  # noqa: BLE001 - degenerate sample: fall back to a linear kernel
        rbf = RBFInterpolator(U, z, kernel="linear", smoothing=1e-8)
    return (lambda X: np.exp(rbf(X))) if use_log else (lambda X: rbf(X))


def _elasticities(U_x, Y, keys, names):
    """Slope of ln(metric) vs ln(variable): 'if I make this 1% bigger the metric changes by this %'."""
    out = {}
    X = np.asarray(U_x, float)
    if np.any(X <= 0):
        return out
    A = np.column_stack([np.ones(len(X)), np.log(X)])
    for k in keys:
        y = np.array([row.get(k, np.nan) for row in Y], float)
        ok = np.isfinite(y) & (y > 0)
        if ok.sum() < len(names) + 2:
            continue
        coef, *_ = np.linalg.lstsq(A[ok], np.log(y[ok]), rcond=None)
        pred = A[ok] @ coef
        ss_res = float(((np.log(y[ok]) - pred) ** 2).sum())
        ss_tot = float(((np.log(y[ok]) - np.log(y[ok]).mean()) ** 2).sum()) or 1.0
        out[k] = {"r2": 1 - ss_res / ss_tot, **{n: float(c) for n, c in zip(names, coef[1:])}}
    return out


def check_config(cfg, params=None):
    """Refuse a configuration the search would misread, before any time is spent on it. params: the design's PARAMS, when known."""
    for c in cfg.get("constraints", []):
        if c.get("op") not in ("<=", "<", ">=", ">"):
            raise ValueError("constraint on %s: op must be <=, <, >= or >, got %r" % (c.get("metric"), c.get("op")))
    if cfg["objective"].get("sense", "min") not in ("min", "max"):
        raise ValueError("objective.sense must be min or max, got %r" % cfg["objective"]["sense"])
    for v in cfg["variables"]:
        lo, hi = float(v["lo"]), float(v["hi"])
        if not lo < hi:
            raise ValueError("variable %s: lo (%g) must be below hi (%g)" % (v["name"], lo, hi))
        if v.get("scale") == "log" and lo <= 0:
            raise ValueError("variable %s: a log scale needs lo above 0" % v["name"])
        if params and v["name"] not in params:
            raise ValueError("variable %s is not a parameter of the design; it has: %s" % (v["name"], ", ".join(params)))


def optimize(design, cfg, out_dir, log=print):
    from scipy.optimize import differential_evolution
    from scipy.stats import qmc
    from .meshing import validate_tet_count

    check_config(cfg)
    os.makedirs(out_dir, exist_ok=True)
    sp = Space(cfg["variables"])
    d = len(cfg["variables"])
    obj = cfg["objective"]
    sign = 1.0 if obj.get("sense", "min") == "min" else -1.0
    cons = cfg.get("constraints", [])
    bud = cfg.get("budget", {})
    max_evals = int(bud.get("max_evals", 40))
    if max_evals < 1:
        raise ValueError("budget.max_evals must be positive")
    n0 = min(max_evals, max(1, int(bud.get("init_samples", max(8, 3 * d + 2)))))
    patience = int(bud.get("patience", 4))
    jobs = max(1, int(bud.get("jobs", 2)))
    timeout = float(bud.get("timeout_s", 300))
    max_tets = bud.get("max_tets", 12000)
    tet_limit = bud.get("tet_limit")
    validate_tet_count("budget.max_tets", max_tets)
    if tet_limit is not None:
        validate_tet_count("budget.tet_limit", tet_limit)
    mesh_options = {"max_tets": int(max_tets), "tet_limit": int(tet_limit) if tet_limit is not None else None}
    h_search = float(cfg.get("h_scale_search", 1.5))
    h_final = float(cfg.get("h_scale_final", 1.0))
    seed = int(cfg.get("seed", 1))
    rng = np.random.default_rng(seed)
    keys = [obj["metric"]] + [c["metric"] for c in cons]

    workers = [Worker() for _ in range(min(jobs, max_evals, max(n0, 2)))]
    X, U, Y, rows, failed = [], [], [], [], []

    def run_batch(us, tag, h_scale):
        jobs_ = []
        for u in us[:max_evals - len(rows)]:
            x = sp.decode(u)
            jobs_.append((sp.encode(x), x))
        results = [None] * len(jobs_)
        lock = threading.Lock()
        nxt = [0]

        def loop(w):
            while True:
                with lock:
                    i = nxt[0]
                    nxt[0] += 1
                if i >= len(jobs_):
                    return
                results[i] = w.run({"design": design, "params": sp.params(jobs_[i][1]),
                                    "h_scale": h_scale, **mesh_options}, timeout)
        ths = [threading.Thread(target=loop, args=(w,)) for w in workers[:max(1, min(jobs, len(jobs_)))]]
        [t.start() for t in ths]
        [t.join() for t in ths]
        for (u, x), res in zip(jobs_, results):
            n = len(rows) + 1
            if res.get("ok"):
                m = res["metrics"]
                absent = [k for k in keys if k not in m]
                if absent:
                    res = {"ok": False, "error": "metric %s not produced (available: %s)" % (", ".join(absent), ", ".join(sorted(m)))}
            if res.get("ok"):
                viol, _ = _violation(m, cons)
                X.append(x); U.append(u); Y.append(m)
                rows.append({"n": n, "source": tag, **{k: float(v) for k, v in zip(sp.names, x)}, "objective": m[obj["metric"]],
                             "violation": viol, "feasible": viol <= 1e-9, "seconds": res.get("seconds", 0),
                             **{k: m.get(k) for k in keys}})
                log("  #%02d %-9s %s -> %s=%.4g  %s" % (n, tag, ", ".join("%s=%.3g" % (a, b) for a, b in zip(sp.names, x)),
                                                      obj["metric"], m[obj["metric"]], "OK" if viol <= 1e-9 else "violates (%.3f)" % viol))
            else:
                failed.append(u)
                rows.append({"n": n, "source": tag, **{k: float(v) for k, v in zip(sp.names, x)}, "objective": None,
                             "violation": None, "feasible": False, "error": str(res.get("error"))[:400]})
                log("  #%02d %-9s %s -> FAILED: %s" % (n, tag, ", ".join("%s=%.3g" % (a, b) for a, b in zip(sp.names, x)), str(res.get("error"))[:120]))

    def r_ok(i):
        return _violation(Y[i], cons)[0] <= 1e-9

    t_start = time.time()
    try:
        log("Initial sample: baseline + %d space-filling points (coarse mesh x%.2f)" % (n0 - 1, h_search))
        u0 = sp.encode(np.array([float(v.get("init", (v["lo"] + v["hi"]) / 2)) for v in cfg["variables"]]))
        lhs = qmc.LatinHypercube(d=d, seed=seed).random(n0 - 1)
        run_batch([u0] + list(lhs), "init", h_search)
        stall, it = 0, 0
        best_obj = None
        if not Y:
            raise RuntimeError("every design of the initial sample failed: %s" % rows[0]["error"])
        while len(rows) < max_evals:
            it += 1
            if len(Y) < d + 2:
                log("Too few successful evaluations (%d) to fit a surrogate; stopping." % len(Y))
                break
            Uarr = np.array(U)
            frac = len(rows) / max_evals
            margin = max(0.01, 0.06 * (1.0 - frac))
            fobj = _fit(Uarr, [y[obj["metric"]] for y in Y])
            fcon = {c["metric"]: _fit(Uarr, [y[c["metric"]] for y in Y]) for c in cons}
            fref = max(abs(float(np.median([y[obj["metric"]] for y in Y]))), 1e-9)
            Fu = np.array(failed) if failed else None

            def pen(Z):
                Zt = np.atleast_2d(Z.T) if Z.ndim == 2 else Z[None, :]
                f = sign * fobj(Zt) / fref
                v = np.zeros(len(Zt))
                for c in cons:
                    g = fcon[c["metric"]](Zt)
                    lim = float(c["value"])
                    sc = max(abs(lim), 1e-9)
                    v += np.maximum(0.0, (g - (lim - margin * abs(lim))) / sc) if c["op"] in ("<=", "<") \
                        else np.maximum(0.0, ((lim + margin * abs(lim)) - g) / sc)
                tot = f + 100.0 * v
                if Fu is not None:
                    dist = np.min(np.linalg.norm(Zt[:, None, :] - Fu[None, :, :], axis=2), axis=1)
                    tot = tot + 5.0 * np.maximum(0.0, 0.08 - dist)
                return tot if Z.ndim == 2 else tot[0]
            cands = []
            for s in range(2):
                r = differential_evolution(pen, [(0, 1)] * d, maxiter=80, popsize=14, tol=1e-7, seed=seed + 10 * it + s,
                                           polish=False, vectorized=True, updating="deferred")
                cands.append(np.clip(r.x, 0, 1))
            if X and any(r_ok(i) for i in range(len(Y))):
                bi = min((i for i in range(len(Y)) if r_ok(i)), key=lambda i: sign * Y[i][obj["metric"]])
                cands[1] = np.clip(U[bi] + rng.normal(0, 0.06, d), 0, 1)
            picked = []
            for c in cands[:jobs if jobs > 1 else 1]:
                x = sp.decode(c)
                c = sp.encode(x)
                dmin = np.min(np.linalg.norm(Uarr - c, axis=1)) if len(Uarr) else 1.0
                if dmin < 0.01:
                    c = np.clip(c + rng.normal(0, 0.05, d), 0, 1)
                picked.append(c)
            run_batch(picked, "surrogate", h_search)
            feas = [i for i in range(len(Y)) if r_ok(i)]
            if feas:
                cur = min(sign * Y[i][obj["metric"]] for i in feas)
                if best_obj is None or cur < best_obj - 0.005 * abs(best_obj):
                    best_obj, stall = cur, 0
                else:
                    stall += 1
                if stall >= patience:
                    log("No improvement above 0.5%% for %d rounds: converged." % patience)
                    break
            elif len(rows) >= 0.6 * max_evals:
                log("No feasible design after %d evaluations; constraints may be unreachable within the variable bounds." % len(rows))
        log("Search finished: %d evaluations in %.0fs" % (len(rows), time.time() - t_start))

        feas = [i for i in range(len(Y)) if r_ok(i)]
        pool = feas if feas else list(range(len(Y)))
        if not pool:
            raise RuntimeError("no successful evaluations; check the design builds and meshes (run `forge.py eval` once by hand)")
        bi = min(pool, key=lambda i: sign * Y[i][obj["metric"]]) if feas else min(pool, key=lambda i: _violation(Y[i], cons)[0])
        xb = X[bi]
        log("Verifying best design at full mesh fidelity (x%.2f)..." % h_final)
        vdir = os.path.join(out_dir, "best")
        fine = workers[0].run({"design": design, "params": sp.params(xb), "h_scale": h_final,
                               "out": vdir, "render": True, **mesh_options}, timeout * 3)
        fm = fine.get("metrics", {}) if fine.get("ok") else {}
        fviol, fdetail = _violation(fm, cons) if fm else (None, [])
        best = {"params": sp.params(xb), "feasible_search_fidelity": bool(feas),
                "metrics_search_fidelity": {k: Y[bi].get(k) for k in keys},
                "metrics_full_fidelity": {k: fm.get(k) for k in keys} if fm else None,
                "feasible_full_fidelity": (fviol is not None and fviol <= 1e-9),
                "constraint_check": [{"metric": a, "value": b, "limit": c, "violation": e} for a, b, c, e in fdetail],
                "files": fine.get("files", {}), "warnings": fine.get("warnings", []), "error": fine.get("error")}
        with open(os.path.join(out_dir, "best.json"), "w") as fh:
            json.dump(best, fh, indent=2)
        allkeys = sorted({k for r in rows for k in r})
        with open(os.path.join(out_dir, "history.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=allkeys)
            w.writeheader()
            for r in rows:
                w.writerow(r)
        sens = _elasticities(np.array(X), Y, keys, sp.names)
        with open(os.path.join(out_dir, "sensitivity.json"), "w") as fh:
            json.dump(sens, fh, indent=2)
        _plot(rows, obj["metric"], sign, os.path.join(out_dir, "convergence.png"))
        return best, rows, sens
    finally:
        for w in workers:
            w.kill()


def _plot(rows, metric, sign, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ok = [r for r in rows if r.get("objective") is not None]
    if not ok:
        return
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=110)
    xs = [r["n"] for r in ok]
    ys = [r["objective"] for r in ok]
    feas = [r["feasible"] for r in ok]
    ax.scatter([x for x, f in zip(xs, feas) if not f], [y for y, f in zip(ys, feas) if not f], c="#c0504d", s=18, label="violates a constraint")
    ax.scatter([x for x, f in zip(xs, feas) if f], [y for y, f in zip(ys, feas) if f], c="#2e7d4f", s=22, label="meets all constraints")
    best, trace = None, []
    for r in ok:
        if r["feasible"] and (best is None or sign * r["objective"] < sign * best):
            best = r["objective"]
        trace.append(best)
    ax.step([x for x, t in zip(xs, trace) if t is not None], [t for t in trace if t is not None], where="post", c="#1f4e79", label="best feasible so far")
    ax.set_xlabel("evaluation #")
    ax.set_ylabel(metric)
    ax.legend(fontsize=8, frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
