"""Standard formulas for the context builder. Pure functions, deterministic, no model, no extra packages.

- bm25: Okapi BM25 (k1=1.2, b=0.75), idf = ln(1 + (N - df + 0.5) / (df + 0.5)).
- forgetting: Ebbinghaus-style exponential curve, risk = 1 - exp(-dt / T).
- decayed counts: exponentially weighted counts, value * 0.5 ** (dt / half_life) + weight.
- beta_rate: Beta-Binomial with a Beta(1, 1) prior; posterior mean and the central 90 % credible interval.
- knapsack: 0/1 knapsack, exact dynamic programming when small, else greedy by value density.
See docs/features/context-builder.md for worked examples.
"""
import functools
import math
import re

K1, B = 1.2, 0.75
HALF_LIFE = 3 * 24 * 3600
_WORD = re.compile(r"[a-z0-9][a-z0-9_-]*")
STOP = frozenset("""a an the and or of to in on for with by is are be been it its this that these those from as at
all so we you i me my our your he she they them his her their was were will would can could should do does did
not no yes if then than but into out up down over just also only very more most some any each which who what when
where why how there here about after before again""".split())


def terms(text):
    return [w for w in _WORD.findall((text or "").lower()) if w not in STOP and len(w) > 1]


class BM25:
    """Document frequencies from a corpus (the channel's recent messages plus the candidates)."""

    def __init__(self, corpus, k1=K1, b=B):
        self.k1, self.b = k1, b
        docs = [set(terms(d)) for d in corpus]
        self.n = len(docs)
        self.avgdl = (sum(len(terms(d)) for d in corpus) / self.n) if self.n else 1.0
        self.df = {}
        for d in docs:
            for t in d:
                self.df[t] = self.df.get(t, 0) + 1

    def idf(self, term):
        df = self.df.get(term, 0)
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def score(self, query, doc):
        words = terms(doc)
        if not words:
            return 0.0
        tf = {}
        for w in words:
            tf[w] = tf.get(w, 0) + 1
        norm = self.k1 * (1 - self.b + self.b * len(words) / (self.avgdl or 1))
        return sum(self.idf(q) * tf[q] * (self.k1 + 1) / (tf[q] + norm) for q in set(terms(query)) if q in tf)


def forgetting(dt, period):
    """How likely the agent lost an item delivered dt seconds ago, with T = its compaction interval. 0..1."""
    if dt is None or dt == math.inf:
        return 1.0
    if period is None or period <= 0:
        return 1.0
    return 1.0 - math.exp(-max(0.0, dt) / period)


def decay(entry, now, half_life=HALF_LIFE):
    """[value, ts] -> its value now."""
    if not entry:
        return 0.0
    value, ts = entry
    return value * 0.5 ** (max(0.0, now - ts) / half_life)


def bump(counts, key, now, weight=1.0, half_life=HALF_LIFE):
    counts[key] = [round(decay(counts.get(key), now, half_life) + weight, 4), now]
    return counts[key][0]


# --- Beta distribution ---

def _betacf(a, b, x):
    """Continued fraction for the regularized incomplete beta (Numerical Recipes, Lentz's method)."""
    tiny, qab, qap, qam = 1e-300, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def beta_cdf(x, a, b):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1 - x) / b


def beta_quantile(p, a, b):
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if beta_cdf(mid, a, b) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def beta_rate(successes, trials, prior=(1.0, 1.0), level=0.90):
    """Posterior of a rate after `successes` of `trials` (may be decayed, so not whole numbers).

    {"mean", "low", "high", "n"}; "weak" is decided by the caller: high < 0.6. Counts are rounded to 0.1 first, as
    they are shown, so the same reading is computed once (the overview asks every 3 seconds)."""
    trials = round(max(0.0, float(trials)), 1)
    successes = round(min(max(0.0, float(successes)), trials), 1)
    return dict(_beta_rate(successes, trials, tuple(prior), level))


@functools.lru_cache(maxsize=4096)
def _beta_rate(successes, trials, prior, level):
    a, b = prior[0] + successes, prior[1] + trials - successes
    tail = (1 - level) / 2
    return {"mean": round(a / (a + b), 3), "low": round(beta_quantile(tail, a, b), 3),
            "high": round(beta_quantile(1 - tail, a, b), 3), "n": trials}


def weak(rate, bar=0.6):
    return bool(rate) and rate["high"] < bar


def strong(rate, bar=0.8):
    return bool(rate) and rate["low"] >= bar


# --- Selection ---

def knapsack(items, budget, unit=100):
    """items: [(key, size, value)]. The keys whose sizes fit `budget` with the most total value.

    Exact DP over size units of `unit` characters (sizes rounded up, so the result never exceeds the budget) when
    there are at most 60 items and at most 120 units; otherwise greedy by value per character. Ties: earlier first."""
    items = [(k, max(1, int(s)), float(v)) for k, s, v in items if v > 0]
    cap = budget // unit
    if len(items) <= 60 and cap <= 120:
        w = [-(-s // unit) for _, s, _ in items]
        best = [[0.0] * (cap + 1) for _ in range(len(items) + 1)]
        for i, (_, _, v) in enumerate(items, 1):
            for c in range(cap + 1):
                best[i][c] = best[i - 1][c]
                if w[i - 1] <= c and best[i - 1][c - w[i - 1]] + v > best[i][c] + 1e-12:
                    best[i][c] = best[i - 1][c - w[i - 1]] + v
        chosen, c = [], cap
        for i in range(len(items), 0, -1):
            if best[i][c] != best[i - 1][c]:
                chosen.append(items[i - 1][0])
                c -= w[i - 1]
        order = {k: n for n, (k, _, _) in enumerate(items)}
        return sorted(chosen, key=order.get)
    chosen, used = [], 0
    for k, s, v in sorted(items, key=lambda x: -x[2] / x[1]):
        if used + s <= budget:
            chosen.append(k)
            used += s
    return chosen
