"""One spoken request through the INSTALLED voice program on a private virtual microphone and speaker (PKG45).

Run by the package suite under services/voice/.venv (numpy and the synthetic voice used to speak the request; the program
under test uses only what was installed into its prefix). Usage: voice_run.py PREFIX OUTDIR, environment = the scratch
installation's. Prints one JSON line. The model is scripted; the speech is synthetic; no real device exists in the graph.
"""
import json, os, pathlib, signal, subprocess, sys, time

QA = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(QA), str(QA / "voice")]
import audio  # noqa: E402
import harness as H  # noqa: E402

REPLY = "The warranty lasts twenty four months."


def main(prefix: pathlib.Path, out: pathlib.Path):
    result = {"started": False}
    base = dict(os.environ)
    stack = audio.AudioStack(out / "audio").start()
    model = H.Model()
    procs = []
    try:
        endpoint = f"http://127.0.0.1:{model.srv.server_port}"
        env = dict(base, OLLAMA_HOST=endpoint, DOCKET_KERNEL_MODEL="scripted")
        daemon = subprocess.Popen([str(prefix / "bin/docket-daemon")], env=env, stdout=open(out / "daemon.log", "w"),
                                  stderr=subprocess.STDOUT, start_new_session=True)
        procs.append(daemon)
        for _ in range(200):
            if subprocess.run(["curl", "-fsS", "--unix-socket", base["DOCKET_SOCKET"], "http://localhost/v1/status"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(0.1)
        speaker = H.Speaker(None)
        spk = H.Recorder(stack, f"{audio.SINK}.monitor", H.OUT_RATE)
        mic = H.Recorder(stack, audio.MIC, H.IN_RATE)
        feed = H.Feeder(stack)
        events = out / "voice.events.jsonl"
        voice_env = dict(env, **{k: v for k, v in stack.env.items() if k in
                                 ("XDG_RUNTIME_DIR", "PULSE_SERVER", "PULSE_COOKIE", "DBUS_SESSION_BUS_ADDRESS")})
        voice = subprocess.Popen([str(prefix / "bin/docket-voice"), "--mic", audio.MIC_DESC, "--speaker", audio.SINK_DESC,
                                  "--log", str(events)], env=voice_env, stdin=subprocess.PIPE,
                                 stdout=open(out / "voice.out", "w"), stderr=subprocess.STDOUT, start_new_session=True)
        procs.insert(0, voice)

        def seen(kind):
            if not events.exists():
                return []
            rows = [json.loads(l) for l in events.read_text().splitlines() if l.endswith("}")]
            return [r for r in rows if r.get("event") == kind]

        def wait(kind, seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end and voice.poll() is None:
                if seen(kind):
                    return seen(kind)[0]
                time.sleep(0.1)
            return None

        began = time.monotonic()
        start = wait("session_start", 120)
        if start:
            result.update(started=True, startup_s=round(time.monotonic() - began, 1),
                          stt=start["data"].get("stt"), tts=start["data"].get("tts"))
            time.sleep(2)
            model.will(H.reply(REPLY))
            t0 = time.monotonic()
            feed.say(speaker("Hey Kivon, how long does the warranty last?"))
            wait("turn_end", 60)
            time.sleep(4)
            heard = seen("transcript")
            result.update(transcript=heard[0]["data"].get("raw_transcript") if heard else None,
                          spoken=[e["data"].get("spoken") for e in seen("speak")],
                          audible_chunks=len(spk.sounding(t0)), model_calls=len(model.seen))
            H.save_clip(out / "packaged-voice.ogg", mic, spk, t0 - 0.3, time.monotonic())
            try:
                voice.stdin.write(b"q\n")
                voice.stdin.flush()
                result["exit"] = voice.wait(20)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                result["exit"] = None
        else:
            result["exit"] = voice.poll()
        for recorder in (feed, spk, mic):
            recorder.close()
    finally:
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
                try:
                    p.wait(15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
        model.srv.shutdown()
        stack.stop()
        log = out / "voice.out"
        result["said"] = log.read_text(errors="replace")[-900:] if log.exists() else ""
        print("RESULT " + json.dumps(result), flush=True)


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]))
