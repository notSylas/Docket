"""E-B2 audit, phase 2: source-identity diagnosis and a CPU-only IDENTITY REPLAY of proposed deterministic rules.

This is a replay of identity decisions on the recorded questions (no retrieval, no embedding, no model). It is NOT a benchmark result and
does not change any frozen artifact. The proposed resolver wraps the frozen router (eb2_router.RouterIndex) as post-processing, so the
frozen code is never modified.
  python eb2a_identity.py [--out eb2a_identity_numbers.json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("EB2_REPO", HERE.parents[2]))
WORK = Path(os.environ.get("EB2_WORK", Path.home() / "docket-eb2"))
sys.path.insert(0, str(REPO / "backend" / "src"))
sys.path.insert(0, str(HERE))
from sqlalchemy import create_engine, text  # noqa: E402

import eb2_router as R  # noqa: E402
from docket.eval.scoring import normalize_text  # noqa: E402
from docket.services.query.signals import EligibleFile, extract_signals  # noqa: E402


def engine_for(d: Path):
    return create_engine(f"sqlite:///file:{d / 'docket.sqlite3'}?mode=ro&immutable=1&uri=true")


def base(n: str) -> str:
    return Path(n).name.lower()


COPY_SUFFIX = re.compile(r"\(\d+\)(?=\.[A-Za-z0-9]{1,5}$)|\bcopy\b", re.I)
TYPE_WORDS = {"agreement", "contract", "arrangement", "pact", "licence", "license"}
LEAD = {"does", "can", "is", "are", "what", "when", "from", "how", "under", "if", "which", "whose", "do", "who", "the", "a", "an", "quote", "may",
        "must", "was", "were", "has", "have", "will", "would", "should", "for", "in", "on", "at", "of", "with", "to", "by"}


@dataclass
class Resolution:
    mode: str                      # explicit | inferred | none
    reason: str
    version_ids: list[str] = field(default_factory=list)      # versions the scoped leg may use (canonical members only)
    shadow: dict[str, list[str]] = field(default_factory=dict)  # canonical version -> byte-identical shadow versions (recorded, not searched)
    named: list[str] = field(default_factory=list)             # versions the question names explicitly (strict rule)
    rules: list[str] = field(default_factory=list)             # rule names fired (trace; no document text)
    score: float = 0.0


class Resolver:
    """Deterministic identity rules over the frozen router. `eligible` is the ACTIVE+READY set; `all_names` (optional) maps version id ->
    file name for versions that exist but are NOT eligible (revoked, superseded, failed) so a named-but-unavailable source can be detected."""

    def __init__(self, ix: R.RouterIndex, eligible: set[str], ineligible_names: dict[str, str] | None = None, title_cov_min: float = 0.60):
        self.ix, self.eligible = ix, eligible
        self.title_cov_min = title_cov_min
        self.ineligible = ineligible_names or {}
        self.by_vid = {d.version_id: d for d in ix.docs.values()}
        self._memo: dict[str, list[str]] = {}

    # ---- rule E: explicit selection, strict full-file-name match with longest-match containment (production extract_signals semantics)
    def explicit(self, question: str) -> list[str]:
        if question in self._memo:
            return list(self._memo[question])
        files = [EligibleFile(name=d.file_name, version_id=d.version_id) for d in self.ix.docs.values() if d.version_id in self.eligible]
        ids = list(extract_signals(question, files).scope_version_ids)
        if not ids:
            ids = self._verbatim(question)
        self._memo[question] = ids
        return list(ids)

    def _verbatim(self, question: str) -> list[str]:
        """Fallback for file names that the production stem matcher cannot express (commas, parentheses, '..ext'): the verbatim full file name,
        extension included, at alphanumeric boundaries; longest match wins (a match inside a longer match is dropped); exactly one name must remain."""
        qlow = question.lower()
        spans: dict[str, tuple[int, int]] = {}
        for d in self.ix.docs.values():
            if d.version_id not in self.eligible:
                continue
            n = d.file_name.lower()
            i = qlow.find(n)
            while i >= 0:
                a, b = i, i + len(n)
                if (a == 0 or not qlow[a - 1].isalnum()) and (b >= len(qlow) or not qlow[b].isalnum()):
                    spans[d.file_name] = (a, b)
                    break
                i = qlow.find(n, i + 1)
        keep = [k for k, sp in spans.items() if not any(o != sp and o[0] <= sp[0] and sp[1] <= o[1] for o in spans.values())]
        if len(keep) != 1:
            return []
        return [d.version_id for d in self.ix.docs.values() if d.file_name == keep[0] and d.version_id in self.eligible]

    def named_unavailable(self, question: str) -> list[str]:
        if not self.ineligible:
            return []
        files = [EligibleFile(name=n, version_id=v) for v, n in self.ineligible.items()]
        return list(extract_signals(question, files).scope_version_ids)

    # ---- rule T: coverage of the question's own title phrase by the matched title (guards short shared fragments)
    @staticmethod
    def title_phrase_coverage(question: str, matched_title_tokens: list[str]) -> float:
        words = re.findall(r"[A-Za-z0-9']+", question)
        idx = next((i for i, w in enumerate(words) if R.norm_tokens(w) and R.norm_tokens(w)[0] == "agreement" or w.lower() in TYPE_WORDS), None)
        if idx is None:
            return 1.0
        j = idx - 1
        phrase = []
        while j >= 0 and words[j].lower() not in LEAD:
            phrase.append(words[j])
            j -= 1
        content = [t for w in phrase for t in R.norm_tokens(w) if t not in R.STOP and t != "agreement"]
        if not content:
            return 1.0
        hit = sum(1 for t in content if t in set(matched_title_tokens))
        return hit / len(content)

    def resolve(self, question: str, scope: set[str] | None = None, explicit_ids: list[str] | None = None) -> Resolution:
        # rule E0: caller-supplied explicit selection (named_ids / scope_ids) always wins; inference is skipped, never widens
        if explicit_ids:
            return Resolution("explicit", "caller scope", [v for v in explicit_ids if scope is None or v in scope], rules=["E0"])
        ex = [v for v in self.explicit(question) if scope is None or v in scope]
        if ex:                                  # rule E1: question quotes a file name (strict) -> explicit, inference skipped
            return Resolution("explicit", "file name in question", ex, named=ex, rules=["E1"])
        un = self.named_unavailable(question)
        if un:                                  # rule E2: named source exists but is revoked/superseded/not ready -> never substitute a duplicate
            return Resolution("none", "named source unavailable", rules=["E2"])
        r = self.ix.route(question, scope)
        if not r.active:
            return Resolution("none", r.reason, rules=["R0"])
        rules = ["R1"]
        title_only = all(set(s) == {"title"} for s in r.signals.values()) and bool(r.signals)
        if title_only:                          # rule T: title-only routes need the matched title to cover the question's own title phrase
            d0 = next(d for d in self.ix.docs.values() if d.file_name == r.names[0])
            cov = max((self.title_phrase_coverage(question, t) for t in d0.titles), default=0.0)
            rules.append(f"T{cov:.2f}")
            if cov < self.title_cov_min:
                return Resolution("none", "title does not cover the question's title phrase", rules=rules + ["T-reject"], score=r.score)
        # rule D: byte-identical duplicates (same content hash, distinct version ids) collapse to ONE canonical copy; shadows recorded
        groups: dict[str, list] = defaultdict(list)
        for v in r.version_ids:
            d = self.by_vid.get(v)
            if d:
                groups[d.chash].append(d)
        canon, shadow = [], {}
        for g in groups.values():
            g.sort(key=lambda d: (bool(COPY_SUFFIX.search(d.file_name)), len(d.file_name), d.version_id))
            canon.append(g[0].version_id)
            if len(g) > 1:
                shadow[g[0].version_id] = [d.version_id for d in g[1:]]
                rules.append("D")
        return Resolution("inferred", "routed", canon, shadow, [], rules, r.score)


def dedupe(info: dict, ids: list[str], named: set[str]) -> list[str]:
    """Frozen eb2_arms._dedupe logic re-implemented over a preloaded (content_hash, version) map (replay only)."""
    best: dict[str, str] = {}
    for cid in ids:
        h, v = info.get(cid, (cid, None))
        if h not in best or (v in named and info[best[h]][1] not in named):
            best[h] = cid
    keep = set(best.values())
    seen, out = set(), []
    for cid in ids:
        h = info.get(cid, (cid, None))[0]
        if cid in keep and h not in seen:
            seen.add(h)
            out.append(cid)
    return out


def fuse_replay(eng) -> list[dict]:
    """Replay of eb2_arms._fuse for the duplicate-filename questions with (a) the frozen 'named' set (both copies flagged) and (b) the strict set
    (only the quoted copy). Inputs are the recorded arm-A pool ids and the recorded B/C scoped ids (which were already de-duplicated under the
    frozen rule, so the replay is an approximation: it cannot restore a scoped chunk the frozen dedupe already dropped)."""
    from docket.eval.scoring import normalize_text as nt
    from docket.services.documents import kag
    data = json.load(open(WORK / "out" / "conf.json"))
    with eng.connect() as c:
        info = {r[0]: (r[1], r[2]) for r in c.execute(text("select id, content_hash, evidence_version_id from chunks"))}
        vname = {r[0]: Path(r[1]).name.lower() for r in c.execute(text("select id, file_path from evidence_versions"))}
    out = []
    for q in data["questions"]:
        if not (q.get("duplicate_control") and q["style"] == "filename"):
            continue
        r = q["res"]
        gids = [x["id"] for x in r["A"]["pool"]]
        txt = {x["id"]: x["text"] for arm in ("A", "B", "C") for x in r[arm]["pool"]}
        span = nt(q["gold"][0][0])
        named_vid = {v for v, n in vname.items() if n == base(q["named_file"])}
        both = {v for v, n in vname.items() if n in {base(x) for x in r["route"]["names"]}}
        row = {"id": q["id"]}
        for arm in ("B", "C"):
            sids = r[arm]["scoped"]
            rec12 = [x["id"] for x in r[arm]["pool"][:12]]
            for label, named in (("frozen_both_named", both), ("strict_named_only", named_vid)):
                fused_all = kag.fuse(gids, sids, 90)
                keep = set(dedupe(info, [cc for cc, _ in fused_all], named))
                fused = [cc for cc, _ in fused_all if cc in keep][:30]
                def has_gold(ids):
                    return any(vname.get(info.get(cc, (0, None))[1]) == base(q["named_file"]) and span in nt(txt.get(cc, "")) for cc in ids[:12] if cc in txt)
                row[f"{arm}_{label}_gold_in_12"] = has_gold(fused)
            row[f"{arm}_recorded_gold_in_12"] = any(base(x["src"]) == base(q["named_file"]) and span in nt(x["text"]) for x in r[arm]["pool"][:12])
            row[f"{arm}_replay_matches_recorded_final12"] = (rec12 == [cc for cc, _ in kag.fuse(gids, sids, 90) if cc in set(dedupe(info, [cc2 for cc2, _ in kag.fuse(gids, sids, 90)], both))][:12])
        out.append(row)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "eb2a_identity_numbers.json"))
    a = ap.parse_args()
    out: dict = {}
    sets = {"conf": (WORK / "conf-data", WORK / "out" / "conf.json"), "dev": (WORK / "dev-data", WORK / "out" / "dev.json")}
    for nm, (ddir, cj) in sets.items():
        eng = engine_for(ddir)
        with eng.connect() as c:
            elig = {r[0] for r in c.execute(text("select ev.id from evidence_versions ev join sources s on s.id=ev.source_id where s.status='ACTIVE' and ev.status='READY'"))}
        ix = R.RouterIndex(eng, elig)
        rs = Resolver(ix, elig)
        data = json.load(open(cj))
        by_hash: dict[str, list] = defaultdict(list)
        for d in ix.docs.values():
            by_hash[d.chash].append(d)
        dup_groups = {h: [d.file_name for d in g] for h, g in by_hash.items() if len(g) > 1}
        res: dict = {"dup_groups": len(dup_groups), "dup_group_examples": list(dup_groups.values())[:6]}
        # ---- frozen "named file" rule vs strict rule (production extract_signals semantics)
        defect = []
        counts = Counter()
        for q in data["questions"]:
            qlow = q["question"].lower()
            frozen = {d.file_name for d in ix.docs.values() if d.file_name.lower() in qlow or (len(re.sub(r"\.[A-Za-z0-9]{1,5}$", "", d.file_name)) >= 12 and re.sub(r"\.[A-Za-z0-9]{1,5}$", "", d.file_name).lower() in qlow)}
            ex_ids = set(rs.explicit(q["question"]))
            strict = {d.file_name for d in ix.docs.values() if d.version_id in ex_ids}
            counts["frozen_named>0"] += bool(frozen)
            counts["strict_named>0"] += bool(strict)
            if frozen != strict:
                defect.append({"id": q["id"], "style": q["style"], "frozen": sorted(frozen), "strict": sorted(strict)})
            if len(frozen) > 1:
                counts["frozen_named>1"] += 1
        res["named_rule"] = dict(counts)
        res["named_rule_disagreements"] = [{"id": d["id"], "style": d["style"], "frozen_n": len(d["frozen"]), "strict_n": len(d["strict"])} for d in defect]
        # ---- replay: frozen router outcome vs resolver outcome (identity only)
        rows = []
        for q in data["questions"]:
            gd = {base(x) for x in q["gold_docs"]}
            fr = q["res"]["route"]
            fro = "inactive" if not fr["active"] else ("correct" if {base(n) for n in fr["names"]} & gd else "wrong")
            if q.get("duplicate_control") and q.get("style") == "filename" and q.get("named_file") and fr["active"]:
                fro = "correct" if base(q["named_file"]) in {base(n) for n in fr["names"]} else fro
            r2 = rs.resolve(q["question"])
            if r2.mode == "explicit":
                names = {rs.by_vid[v].file_name.lower() for v in r2.version_ids if v in rs.by_vid}
                nw = "explicit-correct" if (names & gd and (not q.get("named_file") or base(q["named_file"]) in names)) else "explicit-wrong"
            elif r2.mode == "inferred":
                names = {rs.by_vid[v].file_name.lower() for v in r2.version_ids}
                shadow_names = {rs.by_vid[s].file_name.lower() for ss in r2.shadow.values() for s in ss}
                nw = "inferred-correct" if (names | shadow_names) & gd and (names & gd or True) else "inferred-wrong"
                # a canonical copy that is not a gold copy while a shadow is: valid for unnamed duplicates (both copies gold), not for named ones
                if nw == "inferred-correct" and not (names & gd):
                    nw = "inferred-correct-via-shadow"
            else:
                nw = "inactive"
            rows.append({"id": q["id"], "style": q["style"], "dup": bool(q.get("duplicate_control")), "frozen": fro, "v2": nw, "rules": r2.rules,
                         "shadow": sum(len(s) for s in r2.shadow.values())})
        c1 = Counter(r["frozen"] for r in rows)
        c2 = Counter(r["v2"] for r in rows)
        res["replay_frozen_identity"] = dict(c1)
        res["replay_v2_identity"] = dict(c2)
        res["replay_v2_rules"] = dict(Counter(x for r in rows for x in r["rules"] if not x.startswith("T0") and not x.startswith("T1")))
        res["replay_changes"] = [{"id": r["id"], "style": r["style"], "frozen": r["frozen"], "v2": r["v2"], "rules": r["rules"]} for r in rows
                                 if (r["frozen"], r["v2"]) not in {("correct", "inferred-correct"), ("inactive", "inactive"), ("correct", "explicit-correct")}]
        sweep = {}
        for thr in (0.5, 0.6, 0.67, 0.8):
            r_ = Resolver(ix, elig, None, thr)
            r_._memo = rs._memo
            cnt = Counter()
            for q in data["questions"]:
                gd = {base(x) for x in q["gold_docs"]}
                o = r_.resolve(q["question"])
                if o.mode == "inferred":
                    nm_ = {r_.by_vid[v].file_name.lower() for v in o.version_ids} | {r_.by_vid[x].file_name.lower() for ss in o.shadow.values() for x in ss}
                    cnt["inferred-correct" if nm_ & gd else "inferred-wrong"] += 1
                elif o.mode == "none":
                    cnt["inactive"] += 1
                else:
                    cnt["explicit"] += 1
            sweep[str(thr)] = dict(cnt)
        res["title_cov_sweep"] = sweep
        if nm == 'conf':
            res['fuse_replay'] = fuse_replay(eng)
        out[nm] = res
    json.dump(out, open(a.out, "w"), indent=1)
    for nm in out:
        o = out[nm]
        print(nm, "dup groups", o["dup_groups"], o["named_rule"], "\n frozen", o["replay_frozen_identity"], "\n v2", o["replay_v2_identity"], "\n rules", o["replay_v2_rules"])
        for ch in o["replay_changes"][:60]:
            print("  ", ch)


if __name__ == "__main__":
    main()
