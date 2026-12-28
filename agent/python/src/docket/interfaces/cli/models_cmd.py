"""`docket models list|verify|install`. The JSON shapes are documented in docs/MODELS.md (the desktop reads them)."""
from __future__ import annotations

import json
import sys

import typer

from docket.inference.models import manager

app = typer.Typer(help="Models Docket needs that are not in the package: list, verify, install.")


def _size(n) -> str:
    if n is None:
        return "?"
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def _print_report(data, brief=False) -> None:
    for feature in data["features"]:
        word = {"ready": "READY", "needs_install": "NOT INSTALLED", "unknown": "CANNOT CHECK"}[feature["status"]]
        typer.echo(f"{word:14} {feature['title']}" + ("" if feature["ready"] else f"   ->  {feature['action']}"))
    if brief:
        return
    typer.echo("")
    for row in data["components"]:
        optional = "" if row["required"] else " (optional)"
        typer.echo(f"{row['status']:10} {row['id']:24} {_size(row.get('size_bytes')):>9}  {row['title']}{optional}")
        if row.get("license"):
            typer.echo(f"{'':36}licence {row['license']}; revision {row['revision']}")
        if row.get("note") and row["status"] != "installed":
            typer.echo(f"{'':36}{row['note']}")
    typer.echo("\nFolders: " + ", ".join(f"{k}={v}" for k, v in data["roots"].items() if v))


@app.command("list")
def list_command(
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
    brief: bool = typer.Option(False, "--brief", help="Only the per-feature readiness lines."),
    no_server: bool = typer.Option(False, "--no-server", help="Do not ask the model server."),
) -> None:
    """What is needed, what is installed and which features work now. Reads only."""
    data = manager.report(server=not no_server)
    if as_json:
        typer.echo(json.dumps(data, indent=2))
    else:
        _print_report(data, brief)


@app.command("verify")
def verify_command(
    profile: str | None = typer.Option(None, "--profile", help="documents, voice or core."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Re-read every installed model file and compare its SHA-256. Exit 1 if a required file of a profile is missing or
    wrong (without --profile: only if something installed is wrong)."""
    data = manager.report(verify=True)
    if profile:
        if profile not in manager.PROFILES:
            typer.echo(f"unknown profile '{profile}'; choose one of: {', '.join(manager.PROFILES)}", err=True)
            raise typer.Exit(2)
        data["components"] = [c for c in data["components"] if c["profile"] == profile]
    bad = [c for c in data["components"]
           if c["status"] == "corrupt" or (profile and c["required"] and c["status"] != "installed")]
    data["ok"] = not bad
    if as_json:
        typer.echo(json.dumps(data, indent=2))
    else:
        for c in data["components"]:
            typer.echo(f"{c['status']:10} {c['id']}")
            for f in c.get("files", []):
                if f["status"] != "installed" and (profile or f["status"] == "corrupt"):
                    typer.echo(f"             {f['status']}: {f['path']}")
        if bad:
            typer.echo("Repair with: docket models install --profile " + (profile or bad[0]["profile"]))
    if bad:
        raise typer.Exit(1)


@app.command("install")
def install_command(
    profile: str = typer.Option(..., "--profile", help="documents, voice or core."),
    from_dirs: list[str] = typer.Option([], "--from", help="Offline: take files only from this folder (repeatable)."),
    optional: bool = typer.Option(False, "--optional", help="Also the optional components of the profile."),
    component: list[str] = typer.Option([], "--component", help="Also this optional component (repeatable)."),
    yes: bool = typer.Option(False, "--yes", help="Confirm the downloads that are listed."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would happen; change nothing."),
    as_json: bool = typer.Option(False, "--json", help="One JSON object per line: plan, progress events, result."),
) -> None:
    """Install a profile: reuse copies on this computer first; download only after confirmation.
    Exit 0 done, 1 something could not be installed, 2 confirmation needed or bad arguments."""
    def out(event):
        if as_json:
            typer.echo(json.dumps(event))
            sys.stdout.flush()

    try:
        chosen = manager.select(profile, optional=optional, ids=component)
        plan = manager.plan(chosen, from_dirs=from_dirs)
    except manager.ModelError as error:
        out(dict(event="result", ok=False, error=str(error)))
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from None
    todo = [i for i in plan["items"] if i["action"] != "present"]
    out(dict(event="plan", **plan))
    if not as_json:
        for i in todo:
            typer.echo(f"{i['action']:12} {_size(None if i['action'] == 'pull' else i['size']):>9}  {i['component']}: {i['name']}"
                       + (f"  <- {i['source']}" if i["source"] else f"  <- {i['url']}" if i["action"] != "unavailable"
                          else f"  ({i['reason']})"))
        typer.echo(f"To download: {_size(plan['download_bytes'])}. To copy from this computer: {_size(plan['copy_bytes'])}. "
                   f"Already present: {len(plan['items']) - len(todo)}.")
        if any(i["action"] == "pull" for i in plan["items"]):
            typer.echo("Models fetched by the model server are not counted: their size is known only when it fetches them.")
    if dry_run:
        return
    if not todo:
        out(dict(event="result", ok=True, failed=[]))
        if not as_json:
            typer.echo("Everything in this profile is installed.")
        return
    if plan["needs_confirmation"] and not yes:
        question = (f"Download {_size(plan['download_bytes'])} from the addresses listed above?" if plan["download_bytes"]
                    else "Fetch what is listed above?")
        if as_json or not sys.stdin.isatty():
            out(dict(event="result", ok=False, needs_confirmation=True, download_bytes=plan["download_bytes"]))
            typer.echo(question + " Nothing was done. Run again with --yes, or use --from DIR.", err=True)
            raise typer.Exit(2)
        if not typer.confirm(question, default=False):
            typer.echo("Cancelled. Nothing was downloaded.")
            raise typer.Exit(2)

    shown: dict = {}

    def emit(event):
        out(event)
        if as_json:
            return
        if event["event"] == "progress":
            tenth = int(10 * event["done"] / max(1, event["total"]))
            if shown.get(event["name"]) != tenth:
                shown[event["name"]] = tenth
                typer.echo(f"  {event['name']}: {tenth * 10}%")
        elif event["event"] == "error":
            typer.echo(f"  FAILED {event['name']}: {event['error']}", err=True)

    result = manager.install(chosen, plan, emit=emit)
    out(dict(event="result", **result))
    if not as_json:
        for item in result["failed"]:
            typer.echo(f"NOT INSTALLED {item['component']}: {item['name']}: {item['error']}", err=True)
        _print_report(manager.report(), brief=True)
    if not result["ok"]:
        raise typer.Exit(1)
