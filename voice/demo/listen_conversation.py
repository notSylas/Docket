"""Blind voice rating (run through demo/listen.sh). Scores go to samples/conversation_blind/scores.csv.

While a clip plays:  Space = next clip    s = stop listening and rate now    q = save and quit
At "natural 1-5":    r = replay    k = skip this voice    q = save and quit
Every voice is saved as soon as you finish it; run it again to continue where you stopped."""
import csv, pathlib, select, subprocess, sys, termios, tty

ROOT = pathlib.Path(__file__).resolve().parents[1] / "samples/conversation_blind"
CLIPS = ("s1_greeting", "s2_short_fact", "s3_financial", "s4_summary", "s5_clarify", "s6_apology", "s7_proactive", "s8_long")
HEADER = ["voice", "natural_1to5", "clear_1to5", "pronunciation_1to5", "pace_rhythm_1to5", "tiring_to_listen_to_yn", "would_use_yn", "notes"]


class Quit(Exception):
    pass


def play(voice):
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    tty.setcbreak(fd)  # single keys, no Enter needed, while audio plays
    try:
        for clip in CLIPS:
            print(f"   playing {clip:<9} (Space = next, s = rate now)", end="\r", flush=True)
            player = subprocess.Popen(["paplay", str(ROOT / voice / f"{clip}.wav")])
            try:
                while player.poll() is None:
                    if select.select([fd], [], [], 0.05)[0]:
                        key = sys.stdin.read(1)
                        if key == "q":
                            raise Quit
                        if key == "s":
                            return
                        break  # any other key: next clip
            finally:
                if player.poll() is None:
                    player.kill()
                player.wait()
    finally:
        print()
        # keys pressed during playback must not be taken as answers
        termios.tcsetattr(fd, termios.TCSAFLUSH, before)


def rate(voice):
    """-> a finished row for this voice."""
    while True:
        play(voice)
        n = input("natural 1-5 (r = replay, k = skip voice, q = quit): ").strip().lower()
        while n not in ("1", "2", "3", "4", "5", "r", "k", "q"):
            n = input("Please type 1 to 5, or r, k, q: ").strip().lower()
        if n == "q":
            raise Quit
        if n == "k":
            return [voice, "skipped", "", "", "", "", "", ""]
        if n != "r":
            return [voice, n, input("clear 1-5: "), input("pronunciation (names, numbers, money) 1-5: "), input("pace and rhythm 1-5: "), input("tiring to listen to over a long answer y/n: "), input("would you use it y/n: "), input("notes: ")]


def main():
    partial, done = ROOT / "scores.new", ROOT / "scores.csv"
    if not partial.exists():
        partial.write_text(",".join(HEADER) + "\n")
    rated = {line.split(",", 1)[0] for line in partial.read_text().splitlines()[1:]}
    voices = sorted(p.name for p in ROOT.glob("V*") if p.is_dir())
    try:
        for voice in voices:
            if voice in rated:
                continue
            print(f"== {voice} of {len(voices)}" + (f"  ({len(rated)} already saved)" if rated else ""))
            row = rate(voice)
            with partial.open("a", newline="") as f:
                csv.writer(f, lineterminator="\n").writerow(row)
            rated.add(voice)
    except (Quit, KeyboardInterrupt, EOFError):
        print("\nSaved so far in samples/conversation_blind/scores.new. Run demo/listen.sh again to continue.")
        return
    partial.replace(done)
    print("All done. Saved samples/conversation_blind/scores.csv")


if __name__ == "__main__":
    main()
