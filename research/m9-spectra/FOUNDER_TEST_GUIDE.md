# Founder test guide

Test data only. From the `Local_Agent-spectra` folder:

```
research/m9-spectra/start.sh
```

Close the window to stop. `research/m9-spectra/start.sh ocr` uses text read from the picture instead of the picture. This script was smoke-tested with `ocr --no-app` and stop; the full `image` run with the window was not.

Try, in order:
1. `What am I looking at?` (before opening: it should refuse to capture your screen)
2. `Open the browser.` then `open the visits chart` then `Explain the chart.`
3. `open the dashboard`, `open the control board`, `press the Filter button`, then open the Browser menu to see the marked preview
4. `open the dashboard`, `open the export`, `Where is the Retry export button?`
5. `open the dashboard`, `open the site request`, `Which fields are missing?`, `type Dock 2 in the Location box`, ask again

Voice (second terminal): `app/kernel.sh voice --data ~/docket-m9-scratch`. Your microphone and speakers were not tested.

Known to fail: "Which month had the fewest…" may be sent to your documents; "what changed?" straight after a press says nothing changed.
