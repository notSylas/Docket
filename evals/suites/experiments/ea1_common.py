"""E-A1 shared definitions: question sets, roles, prefix variants, timing gateway, metrics.

Retrieval-only experiment (docs/research/upgrade/23-next-generation-retrieval-assessment.md).
Pre-registration: ea1_preregistration.md (committed BEFORE any run). Product code is not modified;
prefix variants are applied by patching the index-text function inside this process only.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path

SUITES = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get("EA1_WORK", str(Path.home() / "docket-ea1")))

# group -> corpus directory (one ingested index per group, shared by its question sets)
GROUPS = {
    "syn": SUITES / "corpus-synthetic",
    "g1c": SUITES / "corpus-synthetic-g1",
    "cuad": SUITES / "external" / "cuad" / "corpus",
    "g4": SUITES / "corpus-synthetic-g4",
    "g4h": SUITES / "corpus-synthetic-g4-hostile",
    "g6": SUITES / "corpus-synthetic-g6",
    "orig": SUITES / "corpus-design-docs",
}


@dataclass(frozen=True)
class QSet:
    name: str
    gold: str
    group: str
    role: str  # dev | heldout | guard
    split: str | None = None  # only questions with this split label; None = all


# Roles are fixed in ea1_preregistration.md before any run.
QSETS = [
    QSet("ext-dev", "gold-extended.yaml", "syn", "dev", "dev"),
    QSet("g2t", "gold-g2-tarnwick.yaml", "syn", "dev"),
    QSet("g1-dev", "gold-g1.yaml", "g1c", "dev", "dev"),
    QSet("g2b", "gold-g2-brindle.yaml", "g1c", "dev"),
    QSet("cuad", "gold-cuad.yaml", "cuad", "dev"),
    QSet("ext-test", "gold-extended.yaml", "syn", "heldout", "test"),
    QSet("g1-test", "gold-g1.yaml", "g1c", "heldout", "test"),
    QSet("g4a", "gold-g4-adversarial.yaml", "g4", "heldout"),
    QSet("g4h", "gold-g4-hostile.yaml", "g4h", "heldout"),
    QSet("g6", "gold-g6.yaml", "g6", "heldout"),
    QSet("cuad-scale", "gold-cuad-scale.yaml", "cuad", "heldout"),
    QSet("orig", "gold.yaml", "orig", "guard"),
]

VARIANTS = ["full_reindexed", "no_prefix", "file_only", "heading_only", "no_context_line"]


def load_questions(qset: QSet):
    from docket.eval.schema import QuestionType, load_gold_set

    gold = load_gold_set(SUITES / qset.gold)
    out = []
    for q in gold.questions:
        if not (q.answerable and q.gold_spans) or q.type is QuestionType.FOLLOW_UP:
            continue
        if qset.split is not None and (q.split.value if q.split else None) != qset.split:
            continue
        out.append(q)
    return out


# ------------------------------------------------------------------ variants

def variant_fn(name: str):
    """Replacement for docket.infra.index.context.index_text_for_chunk (same signature)."""
    from docket.infra.index import context as C

    def parts(file_path, locator_json, heading):
        path = C._heading_path(locator_json)
        if not path and heading:
            path = [heading]
        return file_path, path, C._context(locator_json)

    if name == "full_reindexed":
        return C.index_text_for_chunk
    if name == "no_prefix":
        return lambda fp, loc, h, t: t
    if name == "file_only":
        return lambda fp, loc, h, t: C.build_index_text(fp, [], t, ())
    if name == "heading_only":
        def f(fp, loc, h, t):
            _, path, ctx = parts(fp, loc, h)
            return C.build_index_text(None, path, t, ctx)
        return f
    if name == "no_context_line":
        def f(fp, loc, h, t):
            fp2, path, _ = parts(fp, loc, h)
            return C.build_index_text(fp2, path, t, ())
        return f
    raise ValueError(name)


# ------------------------------------------------------------- timing gateway

class GpuLedger:
    """Cumulative seconds spent in Ollama calls (embedding + generation) across ALL E-A1 runs."""

    path = WORK / "gpu_ledger.json"

    @classmethod
    def total(cls) -> float:
        try:
            return float(json.loads(cls.path.read_text())["seconds"])
        except Exception:  # noqa: BLE001
            return 0.0

    @classmethod
    def add(cls, label: str, seconds: float) -> None:
        d = {"seconds": 0.0, "entries": []}
        try:
            d = json.loads(cls.path.read_text())
        except Exception:  # noqa: BLE001
            pass
        d["seconds"] += seconds
        d["entries"].append({"label": label, "seconds": round(seconds, 1), "at": time.strftime("%F %T")})
        cls.path.write_text(json.dumps(d, indent=1))


def timed_gateway():
    from docket.infra.inference.gateway import OllamaGateway

    class Timed(OllamaGateway):
        embed_seconds = 0.0

        def embed(self, text):
            t = time.perf_counter()
            try:
                return super().embed(text)
            finally:
                Timed.embed_seconds += time.perf_counter() - t

        def embed_batch(self, texts):
            t = time.perf_counter()
            try:
                return super().embed_batch(texts)
            finally:
                Timed.embed_seconds += time.perf_counter() - t

    return Timed()


def refuse_unless_scratch() -> None:
    dd = os.environ.get("DOCKET_DATA_DIR", "")
    if not dd or not dd.startswith(str(WORK)):
        raise SystemExit(f"refusing: DOCKET_DATA_DIR must be inside {WORK} (got {dd!r})")


# -------------------------------------------------------------------- metrics

def span_flags(spans, texts):
    from docket.eval.scoring import span_hits

    return span_hits(spans, texts)


def question_metrics(spans: list[str], texts: list[str]) -> dict:
    """Per-question retrieval metrics over an ordered candidate list."""
    from docket.eval.scoring import normalize_text

    hay = [normalize_text(t) for t in texts]
    ns = [normalize_text(s) for s in spans]
    rel = [sum(1 for s in ns if s in h) for h in hay]  # spans contained per chunk (graded relevance)

    def covered(k):
        return [any(s in h for h in hay[:k]) for s in ns]

    m: dict = {}
    for k in (5, 10, 12):
        c = covered(k)
        m[f"recall@{k}"] = sum(c) / len(ns)
        m[f"any@{k}"] = any(c)
        m[f"all@{k}"] = all(c)
    first = next((i for i, r in enumerate(rel) if r > 0), None)
    m["mrr"] = 1.0 / (first + 1) if first is not None else 0.0
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rel[:10]))
    ideal = sorted(rel, reverse=True)[:10]
    idcg = sum(r / math.log2(i + 2) for i, r in enumerate(ideal))
    m["ndcg@10"] = dcg / idcg if idcg > 0 else 0.0
    pool = covered(len(hay))
    m["pool_any"] = any(pool)
    m["pool_all"] = all(pool)
    return m


def source_metrics(src_names: list[str], gold_docs: list[str], k: int = 12) -> dict:
    gold = {Path(d).name.lower() for d in gold_docs}
    top = [Path(s).name.lower() for s in src_names[:k]]
    return {
        "src_precision@12": (sum(1 for s in top if s in gold) / len(top)) if top else 0.0,
        "top1_in_gold_doc": bool(top and top[0] in gold),
    }


# ----------------------------------------------------------------- statistics

def exact_mcnemar(gained: int, lost: int) -> float:
    n = gained + lost
    if n == 0:
        return 1.0
    k = min(gained, lost)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact CI for k/n (here: share of discordant pairs that are gains)."""
    if n == 0:
        return (0.0, 1.0)

    def cdf(x, nn, p):
        return sum(math.comb(nn, i) * p**i * (1 - p) ** (nn - i) for i in range(x + 1))

    def solve(f, lo=0.0, hi=1.0):
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) else (lo, mid)
        return (lo + hi) / 2

    lower = 0.0 if k == 0 else solve(lambda p: 1 - cdf(k - 1, n, p) < alpha / 2)
    upper = 1.0 if k == n else solve(lambda p: cdf(k, n, p) > alpha / 2)
    return (lower, upper)


def holm(pvals: dict[str, float]) -> dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    adj, running = {}, 0.0
    for i, (name, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adj[name] = running
    return adj


def paired_bootstrap(deltas: list[float], n_boot: int = 10000, seed: int = 0) -> tuple[float, float, float]:
    import random

    rng = random.Random(seed)
    n = len(deltas)
    if n == 0:
        return (0.0, 0.0, 0.0)
    samples = sorted(sum(deltas[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return (sum(deltas) / n, samples[int(0.025 * n_boot)], samples[int(0.975 * n_boot) - 1])
