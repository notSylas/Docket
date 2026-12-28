# Models and engines that are not in the package

Docket's package holds programs only: no model weights, no speech engines. `docket models` shows what each feature needs,
reuses copies already on the computer, and downloads only when you say so.

```
docket models list                      # what works now, what is missing (reads only)
docket models verify [--profile P]      # re-read installed files and compare SHA-256
docket models install --profile documents [--from DIR] [--yes] [--optional] [--component ID] [--dry-run]
docket models install --profile voice     --from DIR
docket models install --profile core      # asks your local Ollama to pull the configured models, if missing
docket doctor                           # the whole setup, including these
```

Profiles: `documents` (PDF layout, tables, OCR, tokenizer), `voice` (speech models and the Python speech engines),
`core` (the answering and embedding models held by Ollama).

## Rules the installer follows
1. A file already installed and matching its SHA-256 is left alone.
2. A copy found on this computer (by name, size and SHA-256) is copied: `--from` folders, `DOCKET_MODEL_SOURCES`
   (colon-separated folders), `~/.cache/huggingface/hub`, `~/.cache/docket/models`.
3. Otherwise it may be downloaded, only after the size and addresses are shown and you confirm (`--yes` when there is no
   terminal). With `--from`, nothing is ever requested from the network.
4. Downloads collect in `<file>.part` and resume on the next run; a file is used only after its checksum matches.

## Offline installation
On a computer that has the files, gather them in any folder layout (a Hugging Face cache, the `models/` folder of a voice
development tree, a Python `site-packages`, or wheels made with `pip download`), carry it over, then:

```
docket models install --profile documents --from /media/usb/docket-models
docket models install --profile voice     --from /media/usb/docket-models
```

`--from` searches subfolders. Python speech packages may be given as wheels (`pip download --no-deps name==version`) or as
an installed `site-packages` folder; the pinned names and versions are in `docket models list --json`.

Ollama models are not installed from a folder. Offline, copy the Ollama model directory (`~/.ollama/models`, or
`/usr/share/ollama/.ollama/models` for the system service) from a machine that has them, and check with `ollama list`.

## Where files go
| Kind | Folder |
|---|---|
| PDF layout, table and tokenizer models | `PREFIX/models/hf` (`HF_HOME`) |
| OCR models | the installed `rapidocr` package's `models` folder |
| speech models and engines | `PREFIX/voice` (`VOICE_RD_ROOT`), including its own `.venv` layered over Docket's |
| Ollama models | Ollama's own store |

Uninstalling Docket removes everything under PREFIX. Ollama's models stay.

## Inventory, sources and licences
`docket models list --json` carries for every component its licence, where that licence statement was found, the source,
the revision, and each file's size and SHA-256 (measured from the copies on the build machine). `UNKNOWN` means the build
machine holds no evidence; check before redistributing. Docket redistributes none of these files. A component without a
verified download address can only be installed with `--from`. Addresses were checked on 2026-12-24 with header requests
only: the large Hugging Face and ModelScope files report the same SHA-256 as recorded here, the small text files the same
size, and every pinned Python version exists on PyPI. Voice also needs the system packages `libasound2t64`,
`libspeexdsp1` and `libwebrtc-audio-processing1`. The GPU speech recogniser (whisper.cpp) is not part of the package and
is not managed here; the packaged voice program uses the CPU recogniser.

## JSON for the desktop (`schema: 1`)

`docket models list --json` and `verify --json` (verify adds `"ok": bool` and hashes files):

```json
{
  "schema": 1,
  "verified": false,
  "roots": {"prefix": "/…|null", "hf": "/…", "ocr": "/…|null", "voice": "/…|null"},
  "features": [
    {"id": "pdf_text|pdf_scanned|voice|answering", "title": "…", "ready": false,
     "status": "ready|needs_install|unknown", "missing": ["component ids"], "action": "command to run, or null"}
  ],
  "components": [
    {"id": "…", "title": "…", "kind": "files|python|ollama|program|system", "profile": "documents|voice|core",
     "required": true, "status": "installed|missing|partial|corrupt|unknown", "size_bytes": 0,
     "license": "…", "license_source": "…", "source": "…", "revision": "…", "note": "…",
     "downloadable": true,
     "files": [{"path": "relative", "size": 0, "sha256": "…", "url": "…|null", "status": "…"}],
     "packages": [{"name": "…", "version": "…", "installed_size": 0, "license": "…", "status": "…"}]}
  ]
}
```
`files` is present for kind `files`, `packages` for `python`, `name` (the configured model) for `ollama`; `program` and `system`
rows carry only id, title, kind, profile, required, status and note. `unknown` means the model server did not answer.
`size_bytes` is absent for `program` and `system`.

`docket models install … --json` prints one JSON object per line:

```
{"event": "plan", "schema": 1, "offline": bool, "download_bytes": n, "copy_bytes": n, "needs_confirmation": bool,
 "items": [{"component": "…", "name": "…", "size": n, "action": "present|copy|download|pull|unavailable",
            "source": "…|null", "url": "…|null", "reason": "…(unavailable only)"}], "unavailable": […]}
{"event": "start",    "component": "…", "name": "…", "action": "…", "size": n}
{"event": "progress", "component": "…", "name": "…", "done": n, "total": n}
{"event": "done",     "component": "…", "name": "…"}
{"event": "error",    "component": "…", "name": "…", "error": "…"}
{"event": "result",   "ok": bool, "failed": […], "needs_confirmation": true (only when nothing was done for lack of --yes),
 "download_bytes": n (with needs_confirmation)}
```
Exit status: 0 done, 1 something was not installed or verify failed, 2 confirmation needed or bad arguments.
Desktop use: run `list --json`; to install, run `install --profile P --json --dry-run`, show `download_bytes` and the
items, then run `install --profile P --json --yes` after the person agrees.
