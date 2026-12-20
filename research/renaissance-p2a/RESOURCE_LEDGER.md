# Resource ledger

| Item | Amount |
|---|---|
| Real local-model generations | 16 of 16 authorised (smoke 4, regression 6, fresh 6); `evidence/real-ledger.jsonl` |
| M11 allowance | 87 of 100 used |
| Gmail (22) and historical (98) reserves | untouched |
| Downloads | npm packages only (24 installed; `node_modules` 73 MB); no models |
| New Rust dependencies downloaded | none; built offline |
| External or paid inference | none |
| Shared model server | requests went to the already running Qwen4 server, which was not started or stopped |

Pinned: `@tauri-apps/api` 2.11.1, `react` and `react-dom` 19.3.1, `vite` 8.4.4, `@vitejs/plugin-react` 6.3.1,
`typescript` 5.9.3, `tauri` 2.11.6. Lockfiles are in the tree. `npm audit` reported 0 vulnerabilities. Install scripts are
disabled. Licences are permissive apart from MPL-2.0 in the build-time CSS compiler.
