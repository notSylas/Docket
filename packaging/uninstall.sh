#!/usr/bin/env bash
# Removes a Docket installation. By default it removes ONLY the installation folder (program files, private Python environment,
# launchers, menu entry) and leaves your library, conversations, memory and settings untouched.
#
#   docket-uninstall [--prefix DIR] [--dry-run]                       remove the installation
#   docket-uninstall --remove-data --confirm-delete-my-data           ALSO delete Docket's own data (listed first)
#
# Docket's data is the saved provider settings (config folder), the library (index, extracted text and copies of what was imported), the kernel records (conversations,
# memory, reminders), the state folder (logs, diagnostics) and the Gmail sign-in saved in your keyring. Your original documents
# are never touched: Docket only reads them.
set -euo pipefail
SELF="$(readlink -f "${BASH_SOURCE[0]}")"
PREFIX="$(dirname "$(dirname "$SELF")")"; DRY=0; RMDATA=0; CONFIRM=0
while [ $# -gt 0 ]; do case "$1" in
  --prefix) PREFIX="$(readlink -f "${2:?--prefix needs a folder}")"; shift 2 ;;
  --dry-run) DRY=1; shift ;; --remove-data) RMDATA=1; shift ;; --confirm-delete-my-data) CONFIRM=1; shift ;;
  -h|--help) sed -n 2,12p "$0"; exit 0 ;; *) echo "error: unknown option $1" >&2; exit 2 ;; esac; done
die() { echo "docket-uninstall: $*" >&2; exit 1; }
safe() { case "$(readlink -f "$1")" in ""|/|"$(readlink -f "$HOME")"|/home|/usr|/etc|/var|/tmp|/opt) return 1 ;; esac; return 0; }

# Only a folder that is recognisably a Docket installation is ever removed.
[ -f "$PREFIX/MANIFEST.json" ] && [ -f "$PREFIX/venv/pyvenv.cfg" ] && [ -x "$PREFIX/bin/docketd" ] || die "$PREFIX does not look like a Docket installation; nothing removed."
safe "$PREFIX" || die "refusing to remove $PREFIX"

DATA="${DOCKET_DATA_DIR:-$HOME/.local/share/docket}"
# What Docket writes into a library. Removing data removes these and nothing else, so a library placed in a folder that
# holds other things does not take them with it.
LIBRARY=(docket.sqlite3 docket.sqlite3-wal docket.sqlite3-shm docket.sqlite3-journal docket.sqlite3.migrate.lock library-writer.lock
         index_manifest.json preferences.json .docket-kernel-scratch lancedb evidence_store feedback imports connectors removals
         kernel .kernel .alpha schema-backups formula_review)
data_paths() { local n; safe "$DATA" || return 0; for n in "${LIBRARY[@]}"; do [ ! -e "$DATA/$n" ] || printf '%s\n' "$DATA/$n"; done; }
# The saved Gmail sign-in is kept in the keyring under the folder the service was given for its records.
KERNEL="${DOCKET_KERNEL_DIR:-$DATA/kernel}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/docket"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications/docket.desktop"
SOCK="${DOCKET_SOCKET:-${XDG_RUNTIME_DIR:+$XDG_RUNTIME_DIR/docket/docketd.sock}}"

# Refuse while something from this installation is running (its program would be deleted underneath it).
# (ps, not /proc/PID/exe: the service hides its /proc entries from other processes)
running=()
while read -r pid args; do
  case "$args" in
    "bash $PREFIX/bin/docket-uninstall"*|"$PREFIX/bin/docket-uninstall"*) ;;
    "$PREFIX/bin/"*|"$PREFIX/venv/"*|"bash $PREFIX/bin/"*) running+=("$pid") ;;
  esac
done < <(ps -eo pid=,args=)
if [ "${#running[@]}" -gt 0 ]; then
  die "processes from this installation are running (pid ${running[*]}). Close Docket (or run $PREFIX/bin/docket-stop) and try again."
fi

echo "Will remove the installation: $PREFIX ($(du -sh "$PREFIX" 2>/dev/null | cut -f1))"
# A menu entry is ours if it records this prefix, or a prefix that no longer holds an installation (the folder was moved).
menu_is_ours() {
  [ -f "$APPS" ] || return 1
  local rec; rec="$(sed -n 's/^X-Docket-Prefix=//p' "$APPS" | head -1)"
  [ -n "$rec" ] && { [ "$rec" = "$PREFIX" ] || [ ! -x "$rec/bin/docketd" ]; }
}
menu_is_ours && echo "Will remove the menu entry: $APPS"
# Links this installation made (INSTALL-RECORD); a link is removed only if it still points into this prefix.
LINKS=()
if [ -f "$PREFIX/INSTALL-RECORD" ]; then
  while read -r kind path; do
    [ "$kind" = link ] && [ -L "$path" ] && case "$(readlink "$path")" in "$PREFIX"/*) LINKS+=("$path"); echo "Will remove the link: $path" ;; esac
  done < "$PREFIX/INSTALL-RECORD"
fi
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/docket"
if [ "$RMDATA" = 1 ]; then
  while IFS= read -r p; do echo "Will DELETE your Docket data: $p ($(du -sh "$p" 2>/dev/null | cut -f1))"; done < <(data_paths)
  for p in "$STATE" "$CONF"; do [ -e "$p" ] && echo "Will DELETE your Docket data: $p ($(du -sh "$p" 2>/dev/null | cut -f1))"; done
  echo "Will DELETE your Docket data: the saved Gmail sign-in in your keyring, if there is one (library $KERNEL)"
  [ -n "$SOCK" ] && [ -S "$SOCK" ] && echo "(a socket is present at $SOCK; it is not removed while a service answers on it)"
  if [ "$CONFIRM" != 1 ]; then
    echo "Nothing was removed. To delete the data as well, repeat with:  --remove-data --confirm-delete-my-data" >&2; exit 2
  fi
else
  echo "Your data stays where it is: $DATA (and $STATE, $CONF). To delete it as well: --remove-data --confirm-delete-my-data"
fi
[ "$DRY" = 1 ] && { echo "Dry run: nothing removed."; exit 0; }

menu_is_ours && rm -f "$APPS"
for l in "${LINKS[@]}"; do rm -f "$l"; done
# Move out of the folder before deleting it.
cd /
if [ "$RMDATA" = 1 ] && [ "$CONFIRM" = 1 ]; then
  if [ -x "$PREFIX/bin/docket-record-key" ] && ! "$PREFIX/bin/docket-record-key" --gmail delete "$KERNEL"; then
    echo "The saved Gmail sign-in could not be removed from your keyring (application=docket, purpose=gmail-sign-in)." >&2
    echo "Remove it in your password manager, and withdraw access under myaccount.google.com/connections." >&2
  fi
  while IFS= read -r p; do rm -rf --one-file-system -- "$p" && echo "Deleted $p"; done < <(data_paths)
  if [ -d "$DATA" ] && safe "$DATA"; then
    rmdir "$DATA" 2>/dev/null && echo "Deleted $DATA" || echo "Kept $DATA: it still holds files Docket did not make."
  fi
  for p in "$STATE" "$CONF"; do safe "$p" && [ -e "$p" ] && rm -rf --one-file-system -- "$p" && echo "Deleted $p"; done
fi
rm -rf --one-file-system -- "$PREFIX"
echo "Removed $PREFIX"
# Kept on purpose, because other copies of Docket may use them.
echo "Not removed, if you used them:"
echo "  the record encryption key in your desktop keyring (application=docket, purpose=record-key; see your password manager)"
echo "  the internet search container: docker rm -f kivon-searxng"
