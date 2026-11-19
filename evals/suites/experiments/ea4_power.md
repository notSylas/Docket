# E-A4 power analysis (simulation)

Assumptions are stated, not measured for E-A4. Generative model and decision rule are in the module docstring of `ea4_power.py`. Expected overall activation under the designed style mix: 0.50. Simulation reps per cell: 2000; deterministic seeds.

## Evidence used to set plausible rates

| source | gains / losses | note |
|---|---|---|
| E-A1 dev CUAD (12 contracts) | 4 / 0 | overlaps E-A2 contracts |
| E-A2 CUAD-200 | 5 / 0 of 23 | all 23 plans active; gain rate given active 0.22 |
| E-A3 independent | 5 / 0 of 72 | 43 active (conditional gain 0.116), 29 inactive (0 changes) |
Conditional gain rates tried: 0.08 (pessimistic), 0.116 (E-A3), 0.17 (E-A1/E-A2 average given activation). Conditional loss rates: 0, 0.01, 0.02, 0.04 (no loss was ever observed in 14 activations-with-change, but 0 of 43 active plans in E-A3 is compatible with a true loss rate up to about 8% at 95% confidence).

## P(pre-registered CONFIRMED statistical rule) by sample size

Rule: question-level exact p < 0.05 AND contract-clustered exact sign-flip p < 0.05 AND net >= max(6, 3% of N) AND losses <= max(3, 2% of N) and <= one third of gains. In parentheses, P(question-level exact p < 0.05 alone).

| conditional gain q | conditional loss l | expected net (pp) | N=150 | N=188 | N=240 | N=280 |
|---|---|---|---|---|---|---|
| 0.116 | 0.0 | 5.8 | 0.84 (0.87) | 0.95 (0.96) | 0.97 (0.99) | 0.98 (1.00) |
| 0.116 | 0.01 | 5.3 | 0.66 (0.70) | 0.79 (0.82) | 0.89 (0.92) | 0.94 (0.95) |
| 0.116 | 0.02 | 4.8 | 0.49 (0.54) | 0.59 (0.65) | 0.74 (0.80) | 0.81 (0.87) |
| 0.08 | 0.0 | 4.0 | 0.51 (0.55) | 0.73 (0.76) | 0.75 (0.92) | 0.80 (0.96) |
| 0.08 | 0.01 | 3.5 | 0.32 (0.36) | 0.50 (0.54) | 0.56 (0.67) | 0.62 (0.76) |
| 0.17 | 0.01 | 8.0 | 0.91 (0.93) | 0.96 (0.98) | 0.99 (1.00) | 0.99 (1.00) |

## Type I error check (no true effect: gain = loss rate)

| q = l | N=150 | N=188 | N=240 | N=280 |
|---|---|---|---|---|
| 0.03 | 0.004 | 0.006 | 0.002 | 0.003 |
| 0.06 | 0.008 | 0.009 | 0.013 | 0.010 |

## Minimum detectable effect (80% power for the full rule, conditional loss l = 0.01)

| N | smallest conditional gain q | marginal net gain it implies (pp of all questions) | expected gains / losses |
|---|---|---|---|
| 150 | 0.17 | 8.0 | 12.8 / 0.7 |
| 188 | 0.12 | 5.5 | 11.3 / 0.9 |
| 240 | 0.12 | 5.5 | 14.5 / 1.2 |
| 280 | 0.10 | 4.5 | 14.0 / 1.4 |

## Reading the table

- 150 questions is not automatically enough: at the E-A3 point estimate with one loss in 100 activations, the full rule is met less often than the usual 80% target; the table above states how often.
- Because KAG-lite only acts when it activates, the designed style mix (about half of the questions without a usable company name) dilutes the marginal gain to roughly 5.8 pp even when its conditional gain equals E-A3's. The study is powered for this diluted effect, deliberately: it exposes the activation weakness instead of hiding it.
- Contract clustering costs little power because discordance is rare and contracts rarely hold two discordant questions; the contract-level sign-flip test equals the question-level test whenever every discordant question comes from a different contract.
- None of this guarantees the result; it states the probability of a conclusive outcome if the assumed rates are right.
