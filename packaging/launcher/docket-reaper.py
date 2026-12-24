"""Process-lifetime guard for a Docket service started by a launcher (stdlib only; run with `python -I`).

It outlives the launcher. While the launcher and the service both live it only records the service's descendants (document
worker, window, helpers: some of them run in their own process groups, so a group signal alone would miss them). When the
launcher or the service is gone, however it died (SIGKILL included), it ends everything it recorded, sweeps the service's
process group, removes the socket and pid file, and exits. It never signals a pid whose start time changed (pid reuse), and
never anything it did not see descend from the service.
"""
import argparse, os, signal, socket, sys, time


def start_time(pid):
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            raw = f.read().decode("utf-8", "replace")
        rest = raw[raw.rindex(")") + 2:].split()
        return None if rest[0] in ("Z", "X") else rest[19]  # a zombie is dead; field 22 (starttime) counted after the name
    except (OSError, ValueError, IndexError):
        return None


def ppid_map():
    out = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                raw = f.read().decode("utf-8", "replace")
            rest = raw[raw.rindex(")") + 2:].split()
            out[int(name)] = (int(rest[1]), rest[19])  # ppid, starttime
        except (OSError, ValueError, IndexError):
            continue
    return out


def descendants(root):
    table = ppid_map()
    kids = {}
    for pid, (pp, st) in table.items():
        kids.setdefault(pp, []).append((pid, st))
    found, stack = {}, [root]
    while stack:
        for pid, st in kids.get(stack.pop(), []):
            if pid not in found:
                found[pid] = st
                stack.append(pid)
    return found


def alive(pid, st):
    return st is not None and start_time(pid) == st


def send(pid, st, sig):
    if alive(pid, st):
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def identity(path):
    """Which file is at this path now (a re-bound socket is a new one), or None."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino, st.st_ctime_ns


def listening(path):
    """Whether something still accepts on this socket. Only a refused connection or a missing path says no."""
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(1.0)
    try:
        s.connect(path)
        return True
    except (ConnectionRefusedError, FileNotFoundError):
        return False
    except OSError:
        return True
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--launcher", type=int, required=True)
    ap.add_argument("--service", type=int, required=True)
    ap.add_argument("--socket", default="")
    ap.add_argument("--pidfile", default="")
    a = ap.parse_args()
    lst, sst = start_time(a.launcher), start_time(a.service)
    if lst is None or sst is None:
        return 0
    seen, bound = {}, None
    while alive(a.launcher, lst) and alive(a.service, sst):
        seen.update(descendants(a.service))
        if a.socket:
            bound = identity(a.socket) or bound
        time.sleep(0.4)
    seen.update(descendants(a.service))
    members = dict(seen)
    members[a.service] = sst
    for sig, grace in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 1.0)):
        for pid, st in members.items():
            send(pid, st, sig)
        # the service's own process group (it was started with setsid): catches children forked since the last look
        # A leader pid now held by another process means that group number is no longer the service's.
        if start_time(a.service) in (None, sst):
            try:
                os.killpg(a.service, sig)
            except OSError:
                pass
        end = time.time() + grace
        while time.time() < end and any(alive(p, s) for p, s in members.items()):
            time.sleep(0.05)
        if not any(alive(p, s) for p, s in members.items()):
            break
    if a.pidfile and os.path.exists(a.pidfile):
        try:
            with open(a.pidfile) as f:
                recorded = f.readline().strip()
            if recorded == str(a.service):
                os.unlink(a.pidfile)
        except OSError:
            pass
    if a.socket and not alive(a.service, sst):
        try:
            # A restarted service may own this path by now: remove only our own dead endpoint, never one that answers.
            now = identity(a.socket)
            if now is not None and (bound is None or now == bound) and not listening(a.socket):
                os.unlink(a.socket)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
