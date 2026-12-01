#!/usr/bin/env python3
"""Capture only Docket's framebuffer, using synthetic existing task events.

Requires a debug docket-app build and a graphical Linux session. Example:
  python3 tools/capture_orb.py --binary /tmp/docket-orb-target/debug/docket-app \
    --output /tmp/docket-orb-demo --theme porcelain --state searching
Optional --record encodes 105 Docket-only framebuffer frames with ffmpeg.
No desktop capture, model calls, production daemon, or user library access.
"""
import argparse
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socketserver
import subprocess
import tempfile
import threading
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--theme', choices=['obsidian', 'porcelain'], default='obsidian')
    parser.add_argument('--state', choices=['working', 'searching', 'generating', 'completed', 'cancelled', 'reduced', 'sequence'], default='generating')
    parser.add_argument('--record', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    base = args.output.resolve() / f'{args.theme}-{args.state}-720'
    fixture = Path(__file__).resolve().parents[1] / 'src/ui/fixtures/status-c6.json'
    status = json.loads(fixture.read_text())
    status['capabilities'] = ['status.v2', 'tasks.v1']
    stopped = threading.Event()
    connected = threading.Event()

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def reply(self, value, code=200):
            body = json.dumps(value).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path.endswith('/cancel'):
                stopped.set()
                self.reply({'task_id': 'orb-demo', 'state': 'cancelling', 'accepted': True})
            else:
                self.reply({'task_id': 'orb-demo', 'state': 'queued'}, 202)

        def do_GET(self):
            if self.path == '/v1/status':
                self.reply(status)
            elif self.path == '/v1/sources':
                self.reply({'sources': [{'id': 'demo', 'display_name': 'Demo library', 'path': '/synthetic', 'status': 'active', 'files': 3, 'readiness': 'ready'}]})
            elif self.path.endswith('/events'):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                connected.set()
                seq = 0

                def event(kind, **fields):
                    nonlocal seq
                    seq += 1
                    data = dict(task_id='orb-demo', seq=seq, at_ms=seq*100, type=kind, **fields)
                    self.wfile.write(f'event: {kind}\ndata: {json.dumps(data)}\n\n'.encode())
                    self.wfile.flush()

                try:
                    if args.state == 'sequence':
                        for phase in ['retrieving', 'reading', 'answering', 'validating', 'done']:
                            event('phase', phase=phase)
                            time.sleep(1.2)
                    elif args.state != 'working':
                        event('phase', phase='retrieving' if args.state == 'searching' else 'answering')
                    if args.state in ('completed', 'sequence'):
                        time.sleep(0.5)
                        event('result', result={'answer': 'The demo comparison is complete. This is synthetic presentation data.', 'citations': [], 'abstained': False})
                        return
                    if args.state == 'cancelled':
                        time.sleep(0.8)
                        event('state', state='cancelled')
                        return
                    for _ in range(120):
                        if stopped.wait(0.1):
                            event('state', state='cancelled')
                            return
                except (BrokenPipeError, ConnectionResetError):
                    pass
            else:
                self.reply({}, 404)

    with tempfile.TemporaryDirectory(prefix='docket-orb-capture-') as scratch:
        scratch = Path(scratch)
        socket = scratch / 'demo.sock'
        motion = scratch / 'motion'
        motion.write_text('true' if args.state == 'reduced' else 'false')
        server = Server(str(socket), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = dict(os.environ, DOCKET_SOCKET=str(socket), DOCKETD_BIN='/nonexistent-demo-daemon',
                   DOCKET_DATA_DIR=str(scratch / 'data'), XDG_CONFIG_HOME=str(scratch / 'config'),
                   DOCKET_UI_PREFS=str(scratch / 'theme'), DOCKET_MOTION_PREFS=str(motion),
                   DOCKET_APP_SIZE='720x720', DOCKET_APP_THEME=args.theme,
                   DOCKET_APP_AUTOASK='Compare the figures in the demo documents.',
                   DOCKET_APP_SHOT=str(base.with_suffix('.ppm')),
                   DOCKET_APP_SHOT_AFTER='0.3' if args.record else '3',
                   DOCKET_APP_SHOT_FRAMES='105' if args.record else '1')
        with base.with_suffix('.log').open('w') as log:
            process = subprocess.Popen([str(args.binary.resolve())], env=env, stdout=log, stderr=log)
            try:
                if not connected.wait(8):
                    raise RuntimeError(f'Docket did not connect: see {base.with_suffix(".log")}')
                process.wait(timeout=20)
                if process.returncode:
                    raise RuntimeError(f'Docket exited {process.returncode}; see {base.with_suffix(".log")}')
                if args.record:
                    frames = sorted(base.parent.glob(base.name + '-[0-9][0-9][0-9][0-9].ppm'))
                    if len(frames) != 105:
                        raise RuntimeError(f'Expected 105 native frames, got {len(frames)}')
                    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', '15',
                                    '-i', str(base) + '-%04d.ppm', '-c:v', 'libx264',
                                    '-pix_fmt', 'yuv420p', str(base.with_suffix('.mp4'))], check=True)
                    print(base.with_suffix('.mp4'))
                else:
                    if not base.with_suffix('.ppm').is_file():
                        raise RuntimeError('No native framebuffer captured')
                    print(base.with_suffix('.ppm'))
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait()
                server.shutdown()
                server.server_close()


if __name__ == '__main__':
    main()
