# Sourced by docket.sh and kernel.sh: which model server a source checkout talks to. One rule for both.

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
