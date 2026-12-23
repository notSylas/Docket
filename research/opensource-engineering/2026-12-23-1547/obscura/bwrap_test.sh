#!/usr/bin/env bash
# Confirms OS-level network isolation works for the obscura binary using bubblewrap (no system settings changed).
# The sandbox has a private empty network namespace: host 127.0.0.1 services (incl. the synthetic server) must be unreachable even with --allow-private-network.
O_HOST=${1:?}; O=$O_HOST
BW=(bwrap --unshare-user --unshare-net --unshare-pid --unshare-ipc --unshare-uts --die-with-parent --new-session --ro-bind / / --dev /dev --proc /proc --tmpfs /home --tmpfs /tmp --tmpfs /root --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp --ro-bind "$O_HOST" /tmp/obscura-bin)
O=/tmp/obscura-bin   # path inside sandbox (binary bind-mounted read-only after the tmpfs mounts)
echo "## A: inside sandbox, --allow-private-network, fetch host loopback synthetic server (expect unreachable)"
"${BW[@]}" "$O" --allow-private-network fetch --quiet --timeout 5 --dump text http://127.0.0.1:18080/static_table.html 2>&1 | head -c 300; echo "[rc ${PIPESTATUS[0]}]"
echo "## B: inside sandbox, file:///home is hidden (tmpfs) - fetch file:///etc/hostname still works (RO bind), /home/pc empty?"
"${BW[@]}" "$O" fetch --quiet --dump text file:///etc/hostname 2>&1 | head -c 200; echo "[rc ${PIPESTATUS[0]}]"
"${BW[@]}" ls /home | wc -l
echo "## C: public host from inside net-less sandbox (expect DNS/connect failure)"
"${BW[@]}" "$O" fetch --quiet --timeout 5 --dump text https://example.com 2>&1 | head -c 200; echo "[rc ${PIPESTATUS[0]}]"
echo "## D: sandboxed MCP initialize+tools/list works over stdio (pipes cross the namespace)"
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}' | "${BW[@]}" "$O" mcp 2>&1 | head -c 200; echo
echo "## E: in-sandbox private loopback listener + page load (python http.server inside the namespace)"
"${BW[@]}" bash -c "cd /tmp && mkdir w && echo '<h1>inside</h1><p>x</p>' > w/i.html && (python3 -m http.server 18090 --bind 127.0.0.1 --directory w >/dev/null 2>&1 &) && sleep 0.8 && '$O' --allow-private-network fetch --quiet --dump markdown http://127.0.0.1:18090/i.html" 2>&1 | head -c 200; echo "[rc ${PIPESTATUS[0]}]"
