# Observation contract (`View` in `kernel/visual.rs`)

| field | meaning |
|---|---|
| `id` | `view-<browser session>-<version>-<picture hash prefix>` |
| `turn`, `conversation` | the request that took it |
| `application`, `browser_session`, `page`, `url`, `title`, `version` | what was looked at |
| `captured_ms`, `width`, `height`, `scale`, `coordinate_space` | screenshot pixels, origin top left, scale 1.0 (1100×750) |
| `sha256`, `image` | the picture; re-hashed before every use |
| `text`, `elements[ref,kind,effect,name,box,covered,required,filled]` | page data from the adapter |
| `ocr[text,box,score]`, `ocr_ms`, `pictures`, `regions[name,box,effect]` | read from the picture; image areas; drawn controls |
| `provenance`, `highlighted` | how it was obtained; what the last answer pointed at |

Rules: capture is refused if the page changes while being captured; references and points are valid for one version only; the view is dropped when the browser session ends; one view is kept at a time and only one picture file exists per session. `GET /v1/kernel/view` has no per-conversation check (same as `/v1/kernel/web`): the local socket is the boundary.

A kernel-level sample is not stored; `observation-sample.json` is an adapter-level capture plus OCR.
