# Visual architecture

```mermaid
flowchart TD
    U[User: typed, desktop or voice] --> K[Trusted kernel in docketd]
    K -->|capture| B[Sandboxed headless browser, synthetic portal, no network]
    B -->|picture + elements + boxes + drawn regions| K
    K -->|picture file, hash checked| O[Sandboxed OCR, CPU, no network]
    K -->|picture or OCR text + question| M[Local model: a reading only]
    M --> K
    K -->|answer, highlight, evidence| D[Desktop preview]
    K -->|press one named drawn control| B
    K -->|any change| A[Existing approval, journal, verification]
```

- Off unless `DOCKET_KERNEL_VISION=ocr|image` (`app/kernel.sh ... --web --vision image`).
- The model returns text. It never supplies element references, coordinates or approvals.
- Code: `app/docketd/src/kernel/visual.rs`; adapter operations `capture` and `click_at` in `app/browser/worker.py`; `app/visual/`; preview in `app/docket-app`.
- With vision off, goals, prompt and routing are as before. With it on, three deterministic routes are added: looking phrases, exact link names / drawn control names, and "type X in the Y box".
