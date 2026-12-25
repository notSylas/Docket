# Sourced by kernel.sh: what a source checkout builds before it starts.

# The installed protocol-buffer compiler worth using instead of building one from source: PROTOC, else `protoc` on PATH,
# of version 27 or newer (27.2 is the one checked, docs/development/RUST_PERFORMANCE.md). Prints nothing otherwise.
docket_system_protoc() {
  local compiler="${PROTOC:-$(command -v protoc || true)}" version
  [ -n "$compiler" ] && version="$("$compiler" --version 2>/dev/null)" || return 0
  [[ "$version" =~ ^libprotoc\ ([0-9]+) ]] && [ "${BASH_REMATCH[1]}" -ge 27 ] && command -v "$compiler"
  return 0
}

# The arguments of the release build for the chosen window (`web` or `egui`): the egui app only when it is the one used.
docket_build_args() {
  printf -- '-p docketd -p docket-proto'
  [ "${1:-egui}" = web ] || printf -- ' -p docket-app'
  [ -z "${2:-}" ] || printf -- ' --no-default-features'   # without the vendored protoc
  printf '\n'
}
