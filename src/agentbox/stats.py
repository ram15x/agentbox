"""Small, exact statistics for comparing agent runs (standard library only)."""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Sequence


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion k/n."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def fisher_exact(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher exact test p-value for the 2x2 table [[a, b], [c, d]]
    (rows: variants, columns: pass/fail). Sums all tables with probability <= the observed one."""
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2

    def weight(x: int) -> int:  # integer numerator of the hypergeometric probability
        return math.comb(r1, x) * math.comb(r2, c1 - x)

    lo, hi = max(0, c1 - r2), min(r1, c1)
    w_obs = weight(a)
    # Exact integer arithmetic, divided once: the result is the same on every Python version
    # (float sum() changed behaviour in 3.12, which made 1.0 come out as 0.9999999999999999 on 3.10).
    total = sum(weight(x) for x in range(lo, hi + 1) if weight(x) <= w_obs)
    return min(1.0, total / math.comb(n, c1))


def permutation_test(x: Sequence[float], y: Sequence[float], rounds: int = 20000, seed: int = 0) -> float:
    """Two-sided permutation test on the difference of means. Exact when the number of
    splits is small enough, otherwise Monte Carlo with a fixed seed (reproducible)."""
    x, y = list(x), list(y)
    if not x or not y:
        return 1.0
    pooled = x + y
    nx = len(x)
    observed = abs(sum(x) / nx - sum(y) / len(y))
    total = sum(pooled)
    n = len(pooled)
    if math.comb(n, nx) <= rounds:
        hits = count = 0
        for idx in itertools.combinations(range(n), nx):
            sx = sum(pooled[i] for i in idx)
            diff = abs(sx / nx - (total - sx) / (n - nx))
            hits += diff >= observed - 1e-12
            count += 1
        return hits / count
    rng = random.Random(seed)
    hits = 0
    for _ in range(rounds):
        rng.shuffle(pooled)
        sx = sum(pooled[:nx])
        hits += abs(sx / nx - (total - sx) / (n - nx)) >= observed - 1e-12
    return (hits + 1) / (rounds + 1)


def median(v: Sequence[float]) -> float | None:
    s = sorted(v)
    if not s:
        return None
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2
