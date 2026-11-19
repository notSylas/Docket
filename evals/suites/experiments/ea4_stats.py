"""E-A4 statistics: exact paired tests, valid paired-difference intervals, contract-clustered inference.

Pure functions (stdlib only) shared by the power analysis and the (frozen) report. See ea4_preregistration.md.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict


def exact_mcnemar(b: int, c: int) -> float:
    """Two-sided exact McNemar p: 2 * P(Bin(b+c, 1/2) <= min(b, c)), capped at 1."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


def midp_mcnemar(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k)) / 2**n + 0.5 * math.comb(n, k) / 2**n
    return min(1.0, 2 * tail)


def asymptotic_mcnemar(b: int, c: int) -> float:
    if b + c == 0:
        return 1.0
    chi = (b - c) ** 2 / (b + c)
    return math.erfc(math.sqrt(chi / 2))


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact interval for the share of discordant pairs that are gains; excludes 0.5 iff exact p < alpha."""
    if n == 0:
        return (0.0, 1.0)

    def cdf(x, p):
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(x + 1))

    def bisect(f):
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) else (lo, mid)
        return (lo + hi) / 2

    lower = 0.0 if k == 0 else bisect(lambda p: 1 - cdf(k - 1, p) < alpha / 2)
    upper = 1.0 if k == n else bisect(lambda p: cdf(k, p) > alpha / 2)
    return (lower, upper)


def _score_stat(b: int, c: int, n: int, d: float) -> float:
    """Tango-type score statistic for H0: p10 - p01 = d, using the constrained MLE of p01."""
    lo, hi = max(0.0, -d) + 1e-12, (1 - d) / 2 - 1e-12
    if hi <= lo:
        return float("inf")

    def ll(q):
        return b * math.log(q + d) + c * math.log(q) + (n - b - c) * math.log(1 - 2 * q - d)

    a, z = lo, hi
    for _ in range(80):  # golden-section on a concave function
        m1, m2 = a + (z - a) * 0.382, a + (z - a) * 0.618
        a, z = (m1, z) if ll(m1) < ll(m2) else (a, m2)
    q = (a + z) / 2
    var = 2 * q + d - d * d
    return (b - c - n * d) ** 2 / (n * var) if var > 0 else float("inf")


def tango_interval(b: int, c: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Score (Tango-type) CI for the paired difference p10 - p01. Handles zero cells; asymptotic, so it can be
    anti-conservative when b + c is small (it is the interval counterpart of the asymptotic McNemar test)."""
    d0 = (b - c) / n
    crit = z * z

    def invert(lo, hi, upper):
        for _ in range(70):
            mid = (lo + hi) / 2
            s = _score_stat(b, c, n, mid)
            inside = s <= crit
            if upper:
                lo, hi = (mid, hi) if inside else (lo, mid)
            else:
                lo, hi = (lo, mid) if inside else (mid, hi)
        return (lo + hi) / 2

    return (invert(-1 + 1e-9, d0, False), invert(d0, 1 - 1e-9, True))


def percentile_bootstrap(deltas: list[float], n_boot: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(deltas)
    s = sorted(sum(deltas[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return (s[int(0.025 * n_boot)], s[int(0.975 * n_boot) - 1])


def cluster_bootstrap(deltas_by_cluster: dict, n_boot: int = 10000, seed: int = 0) -> tuple[float, float]:
    """Contract-clustered percentile bootstrap of the mean paired difference (sensitivity only)."""
    rng = random.Random(seed)
    cl = list(deltas_by_cluster.values())
    total = sum(len(c) for c in cl)
    out = []
    for _ in range(n_boot):
        sample = [cl[rng.randrange(len(cl))] for _ in cl]
        cnt = sum(len(c) for c in sample)
        out.append(sum(sum(c) for c in sample) / cnt if cnt else 0.0)
    out.sort()
    return (out[int(0.025 * n_boot)], out[int(0.975 * n_boot) - 1])


def clustered_signflip_p(cluster_nets: list[int]) -> float:
    """Exact two-sided sign-flip (randomization) test on per-contract net differences (gains - losses).
    Contracts with net 0 carry no information. Exact by dynamic programming over integer sums."""
    w = [abs(x) for x in cluster_nets if x != 0]
    if not w:
        return 1.0
    obs = abs(sum(cluster_nets))
    total = sum(w)
    dist = {0: 1}
    for x in w:  # distribution of sum(eps_i * w_i), eps = +-1, shifted by +total to stay non-negative
        new: dict[int, int] = defaultdict(int)
        for s, cnt in dist.items():
            new[s + x] += cnt
            new[s - x] += cnt
        dist = new
    tail = sum(cnt for s, cnt in dist.items() if abs(s) >= obs)
    return min(1.0, tail / 2 ** len(w))
