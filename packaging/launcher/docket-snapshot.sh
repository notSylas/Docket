# Sourced by the launchers. Succeeds when `backup`/`restore` with these arguments is one `docketd` does itself:
# folder snapshots. `.zip` archives, other option spellings and DOCKET_BACKUP_EXECUTION=python stay with Python.
docket_native_snapshot() {  # COMMAND [ARGUMENTS...]
  local cmd="$1" arg source=""; shift
  [ "${DOCKET_BACKUP_EXECUTION:-rust}" = rust ] || return 1
  for arg in "$@"; do
    case "$arg" in
      --force|--incremental-from) ;;
      --help|--*=*|*.[zZ][iI][pP]) return 1 ;;
      --*) return 1 ;;
      *) source="$arg" ;;
    esac
  done
  [ "$cmd" = backup ] || [ -d "$source" ]
}
