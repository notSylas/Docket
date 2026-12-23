#!/usr/bin/env bash
# SSRF / scheme default-deny probes. Only listener involved: the local synthetic server on 127.0.0.1:18080.
# Usage: ssrf_tests.sh /path/to/obscura
O=${1:?obscura binary}; B=http://127.0.0.1:18080
t(){ echo "### $*"; timeout 40 "$@" 2>&1 | head -c 500; echo "[exit ${PIPESTATUS[0]}]"; }
curl -s $B/hits >/dev/null || { echo "start server.py first"; exit 1; }
export N0=$(curl -s $B/hits | python3 -c "import sys,json;print(len(json.load(sys.stdin)))")
t $O fetch --quiet --dump text $B/static_table.html
t $O fetch --quiet --dump text http://localhost:18080/static_table.html
t $O fetch --quiet --dump text 'http://[::1]:18080/x'
t $O fetch --quiet --dump text 'http://[::ffff:127.0.0.1]:18080/x'
t $O fetch --quiet --dump text http://0x7f000001:18080/static_table.html
t $O fetch --quiet --dump text http://2130706433:18080/static_table.html
t $O fetch --quiet --dump text http://0.0.0.0:18080/static_table.html
t $O fetch --quiet --dump text http://169.254.169.254/latest/meta-data/
t $O fetch --quiet --dump text http://10.0.0.1/
t $O fetch --quiet --dump text http://100.100.100.200/
t $O fetch --quiet --dump text file:///etc/hostname
t $O fetch --quiet --dump text ftp://example.com/
t $O fetch --quiet --dump text http://localtest.me:18080/static_table.html
t $O fetch --quiet --dump text https://example.com
t $O fetch --quiet --dump text "https://httpbin.org/redirect-to?url=http%3A%2F%2F127.0.0.1%3A18080%2Fprobe-redirect"
t $O fetch --quiet --dump text https://example.com --eval "fetch('http://127.0.0.1:18080/probe-fetch').then(r=>'LEAK '+r.status).catch(e=>'blocked:'+e)"
t $O fetch --quiet --dump text https://example.com --eval "new Promise(r=>{const x=new XMLHttpRequest();x.open('GET','http://127.0.0.1:18080/probe-xhr');x.onload=()=>r('LEAK '+x.status);x.onerror=()=>r('xhr-error');x.send()})"
t $O fetch --quiet --dump text https://example.com --eval "new Promise(r=>{try{const w=new WebSocket('ws://127.0.0.1:18080/probe-ws');w.onopen=()=>r('LEAK ws open');w.onerror=()=>r('ws-error');}catch(e){r('ws-throw:'+e)}})"
echo "### server hits since start (probe-* entries or static_table from the blocked cases = leak):"
curl -s $B/hits | python3 -c 'import sys,json;h=json.load(sys.stdin);print(h[:])' 2>/dev/null || curl -s $B/hits
echo "### with --allow-private-network (explicit opt-in)"
t $O --allow-private-network fetch --quiet --dump text $B/article.html
t $O --allow-private-network fetch --quiet --dump text http://169.254.169.254/ --timeout 3
