"""E-A4 power and minimum-detectable-effect analysis (simulation; no retrieval data is used).

  python ea4_power.py --md ea4_power.md        (stdlib + numpy; deterministic seeds)

Generative model, built from E-A1..E-A3 observations (stated assumptions, not facts about E-A4):
- Questions are drawn in the pre-registered style mix. KAG-lite activates with a style-specific probability taken from
  E-A3 where measured (named 0.72, exact filename 0.84, title-only 0.18); unmeasured styles get stated assumptions.
- An activated question is a gain with conditional probability q and a loss with conditional probability l; an
  inactive question never changes (observed in E-A3: 0 changes among 29 inactive).
- Contracts hold up to 2 questions (80% of contracts hold 2). Activation is correlated within a contract (entity coverage
  is a property of the contract): the second question shares the first one's activation with probability rho.
  q varies by contract (Beta, concentration 8), so discordance clusters.
- Decision rule simulated = the pre-registered CONFIRMED statistical rule (see ea4_preregistration.md).
"""
from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

import numpy as np

import ea4_stats as S

# style mix (per 156 designed questions) and activation assumptions
STYLES = {"named_plain": (30, 0.72), "named_family": (36, 0.60), "company_unnamed_dated": (30, 0.15),
          "title_only": (30, 0.18), "exact_filename": (30, 0.84)}
RHO = 0.6
KAPPA = 8.0
PAIR_FRACTION = 0.8


def decision_ok(b: int, c: int, n: int, cluster_nets: list[int]) -> tuple[bool, bool]:
    """(question-level significance only, full pre-registered statistical CONFIRMED rule)."""
    p_q = S.exact_mcnemar(b, c)
    net = b - c
    sig_q = p_q < 0.05 and b > c
    ok = (sig_q and S.clustered_signflip_p(cluster_nets) < 0.05 and net >= max(6, math.ceil(0.03 * n))
          and c <= max(3, math.floor(0.02 * n)) and c <= b / 3)
    return sig_q, ok


def simulate(n: int, q: float, l: float, reps: int, seed: int, act_scale: float = 1.0) -> dict:
    rng = np.random.default_rng(seed)
    w = np.array([v[0] for v in STYLES.values()], float)
    acts = np.array([min(1.0, v[1] * act_scale) for v in STYLES.values()])
    w /= w.sum()
    hit_q = hit_all = 0
    gains_tot = losses_tot = 0
    for _ in range(reps):
        n_pairs = int(round(n * PAIR_FRACTION / 2))
        n_single = n - 2 * n_pairs
        sizes = [2] * n_pairs + [1] * n_single
        b = c = 0
        nets = []
        for m in sizes:
            st = rng.choice(len(w), p=w)
            a0 = rng.random() < acts[st]
            qc = rng.beta(q * KAPPA, (1 - q) * KAPPA) if q > 0 else 0.0
            net = 0
            for j in range(m):
                if j == 0:
                    act = a0
                    sty = st
                else:
                    sty = rng.choice(len(w), p=w)
                    act = a0 if rng.random() < RHO else (rng.random() < acts[sty])
                if act:
                    u = rng.random()
                    if u < qc:
                        b += 1
                        net += 1
                    elif u < qc + l:
                        c += 1
                        net -= 1
            nets.append(net)
        sig_q, ok = decision_ok(b, c, n, nets)
        hit_q += sig_q
        hit_all += ok
        gains_tot += b
        losses_tot += c
    return {"p_sig_question": hit_q / reps, "p_confirmed": hit_all / reps, "mean_gains": gains_tot / reps, "mean_losses": losses_tot / reps}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", required=True)
    ap.add_argument("--reps", type=int, default=1500)
    a = ap.parse_args()
    exp_act = sum(v[0] * v[1] for v in STYLES.values()) / sum(v[0] for v in STYLES.values())
    L = ["# E-A4 power analysis (simulation)\n",
         "Assumptions are stated, not measured for E-A4. Generative model and decision rule are in the module docstring of `ea4_power.py`. "
         f"Expected overall activation under the designed style mix: {exp_act:.2f}. Simulation reps per cell: {a.reps}; deterministic seeds.\n",
         "## Evidence used to set plausible rates\n",
         "| source | gains / losses | note |\n|---|---|---|",
         "| E-A1 dev CUAD (12 contracts) | 4 / 0 | overlaps E-A2 contracts |",
         "| E-A2 CUAD-200 | 5 / 0 of 23 | all 23 plans active; gain rate given active 0.22 |",
         "| E-A3 independent | 5 / 0 of 72 | 43 active (conditional gain 0.116), 29 inactive (0 changes) |",
         "Conditional gain rates tried: 0.08 (pessimistic), 0.116 (E-A3), 0.17 (E-A1/E-A2 average given activation). Conditional loss rates: 0, 0.01, 0.02, 0.04 (no loss was ever observed in 14 activations-with-change, but 0 of 43 active plans in E-A3 is compatible with a true loss rate up to about 8% at 95% confidence).\n"]
    sizes = [150, 188, 240, 280]
    scen = [(0.116, 0.0), (0.116, 0.01), (0.116, 0.02), (0.08, 0.0), (0.08, 0.01), (0.17, 0.01)]
    L.append("## P(pre-registered CONFIRMED statistical rule) by sample size\n")
    L.append("Rule: question-level exact p < 0.05 AND contract-clustered exact sign-flip p < 0.05 AND net >= max(6, 3% of N) AND losses <= max(3, 2% of N) and <= one third of gains. "
             "In parentheses, P(question-level exact p < 0.05 alone).\n")
    L.append("| conditional gain q | conditional loss l | expected net (pp) | " + " | ".join(f"N={n}" for n in sizes) + " |\n|---|---|---|" + "---|" * len(sizes))
    res = {}
    for q, l in scen:
        row = []
        for n in sizes:
            r = simulate(n, q, l, a.reps, seed=hash((q, l, n)) % 2**31)
            res[(q, l, n)] = r
            row.append(f"{r['p_confirmed']:.2f} ({r['p_sig_question']:.2f})")
        L.append(f"| {q} | {l} | {100*exp_act*(q-l):.1f} | " + " | ".join(row) + " |")
    L.append("")
    L.append("## Type I error check (no true effect: gain = loss rate)\n")
    L.append("| q = l | " + " | ".join(f"N={n}" for n in sizes) + " |\n|---|" + "---|" * len(sizes))
    for ql in (0.03, 0.06):
        L.append(f"| {ql} | " + " | ".join(f"{simulate(n, ql, ql, a.reps, seed=7 + n)['p_confirmed']:.3f}" for n in sizes) + " |")
    L.append("\n## Minimum detectable effect (80% power for the full rule, conditional loss l = 0.01)\n")
    L.append("| N | smallest conditional gain q | marginal net gain it implies (pp of all questions) | expected gains / losses |\n|---|---|---|---|")
    for n in sizes:
        found = None
        for q in [0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.17, 0.20, 0.25]:
            r = simulate(n, q, 0.01, a.reps, seed=11 + n)
            if r["p_confirmed"] >= 0.8:
                found = (q, r)
                break
        L.append(f"| {n} | " + (f"{found[0]:.2f} | {100*exp_act*(found[0]-0.01):.1f} | {found[1]['mean_gains']:.1f} / {found[1]['mean_losses']:.1f} |" if found else "> 0.25 | n/a | n/a |"))
    L.append("\n## Reading the table\n")
    L.append("- 150 questions is not automatically enough: at the E-A3 point estimate with one loss in 100 activations, the full rule is met less often than the usual 80% target; the table above states how often.\n"
             "- Because KAG-lite only acts when it activates, the designed style mix (about half of the questions without a usable company name) dilutes the marginal gain to roughly "
             f"{100*exp_act*0.116:.1f} pp even when its conditional gain equals E-A3's. The study is powered for this diluted effect, deliberately: it exposes the activation weakness instead of hiding it.\n"
             "- Contract clustering costs little power because discordance is rare and contracts rarely hold two discordant questions; the contract-level sign-flip test equals the question-level test whenever every discordant question comes from a different contract.\n"
             "- None of this guarantees the result; it states the probability of a conclusive outcome if the assumed rates are right.\n")
    Path(a.md).write_text("\n".join(L))
    print("\n".join(L))


if __name__ == "__main__":
    main()
