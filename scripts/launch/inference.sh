# Sourced by docket.sh, kernel.sh and alpha.sh: which model server and models a source checkout uses. One rule for all.

# The models used when nothing chooses others (the launchers' one definition of them).
DOCKET_DEFAULT_GEN_MODEL="qwen3.5:9b-q4_K_M"
DOCKET_DEFAULT_EMBED_MODEL="qwen3-embedding:0.6b"

# The settings file: DOCKET_CONFIG_FILE, else <config>/docket/provider.env; none when isolated without a named file.
docket_config_file() {
  if [ -n "${DOCKET_CONFIG_FILE:-}" ]; then printf '%s\n' "$DOCKET_CONFIG_FILE"
  elif [ "${DOCKET_ISOLATED:-}" != 1 ]; then printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/docket/provider.env"; fi
}

# The model and server keys of that file, as KEY=VALUE lines. Parsed, never sourced.
docket_config_lines() {
  local f k v; f="$(docket_config_file)"
  [ -n "$f" ] && [ -f "$f" ] || return 0
  while IFS='=' read -r k v || [ -n "$k" ]; do
    case "$k" in
      OLLAMA_HOST|DOCKET_INFERENCE_HOST|DOCKET_INFERENCE_PROVIDER|DOCKET_GEN_MODEL|DOCKET_EMBED_MODEL|DOCKET_REASONING|DOCKET_ALLOW_REMOTE_INFERENCE|DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE|DOCKET_ALLOW_REMOTE_PLANNER|DOCKET_INFERENCE_AUTH_ENV|DOCKET_INFERENCE_AUTH_FILE) ;;
      *) continue ;;
    esac
    v="${v%\"}"; v="${v#\"}"
    [ -z "$v" ] || printf '%s=%s\n' "$k" "$v"
  done < "$f"
}

docket_config_value() { docket_config_lines | sed -n "s/^$1=//p" | tail -n 1; }

# Export what the file says for every name the environment leaves unset or empty. The two opt-ins to send text elsewhere are
# not exported: a launcher asks docket_opted_in for them, so that a shell variable alone never switches them on.
docket_load_config() {
  local k v
  while IFS='=' read -r k v; do
    case "$k" in ""|DOCKET_ALLOW_*) continue ;; esac
    [ -n "${!k:-}" ] || export "$k=$v"
  done < <(docket_config_lines)
}

docket_truthy() { case "${1,,}" in 1|true|yes|on|t|y) return 0 ;; esac; return 1; }

# An opt-in counts when the file gives it and nothing set in the shell says otherwise.
docket_opted_in() {
  local saved; saved="$(docket_config_value "$1")"
  docket_truthy "$saved" && docket_truthy "${!1:-$saved}"
}

# The server's address as a URL: `host`, `host:port` and `http(s)://host[:port][/path]` are accepted, as the service accepts
# them. 0.0.0.0 is the address an Ollama server listens on, not one to send to: it becomes 127.0.0.1.
docket_model_url() {
  local raw="${1:-http://127.0.0.1:11434}" scheme rest authority path=""
  case "$raw" in
    *://*) scheme="${raw%%://*}"; rest="${raw#*://}" ;;
    *) scheme=""; rest="$raw" ;;
  esac
  authority="${rest%%/*}"; [ "$authority" = "$rest" ] || path="/${rest#*/}"
  case "$authority" in 0.0.0.0|0.0.0.0:*) authority="127.0.0.1${authority#0.0.0.0}" ;; esac
  if [ -z "$scheme" ]; then
    scheme=http
    case "$authority" in *]:*) ;; *]) authority="$authority:11434" ;; *:*) ;; *) authority="$authority:11434" ;; esac
  fi
  printf '%s://%s%s\n' "$scheme" "$authority" "${path%/}"
}

# `ip:port` when the URL names this machine, nothing otherwise. The conversation planner and memory search take only this.
docket_loopback_addr() {
  local rest="${1#*://}" port=80 host
  case "$1" in https://*) port=443 ;; esac
  rest="${rest%%/*}"
  case "$rest" in
    \[*\]:*) host="${rest%]:*}]"; port="${rest##*]:}" ;;
    \[*\]) host="$rest" ;;
    *:*) host="${rest%:*}"; port="${rest##*:}" ;;
    *) host="$rest" ;;
  esac
  case "$host" in localhost) host=127.0.0.1 ;; esac
  case "$host" in 127.*|\[::1\]) ;; *) return 0 ;; esac
  # A name such as 127.example.org is not this machine.
  case "$host" in 127.*[!0-9.]*) return 0 ;; esac
  printf '%s:%s\n' "$host" "$port"
}

# The server documents are answered with. An explicit choice (--ollama) comes first. KERNEL_MODEL_ADDR (an evaluation's
# counting gate, or --qwen4) comes before whatever the shell has configured, because it must receive everything.
docket_configured_url() {
  docket_model_url "${KERNEL_INFERENCE_HOST:-${KERNEL_MODEL_ADDR:-${DOCKET_INFERENCE_HOST:-${OLLAMA_HOST:-}}}}"
}

# Is a model server there? With a token configured any HTTP answer counts: the check itself carries none.
docket_model_answers() {
  local fail=-f
  [ -z "${DOCKET_INFERENCE_AUTH_ENV:-}${DOCKET_INFERENCE_AUTH_FILE:-}" ] || fail=
  curl -sS $fail -m 5 -o /dev/null "$1/api/tags" 2>/dev/null
}
