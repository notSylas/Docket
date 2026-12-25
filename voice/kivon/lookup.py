"""One live question for the Docket daemon: the question on standard input, one AskResult-shaped JSON object on standard
output. Only the question leaves the machine (search engines, or coordinates to MET Norway), never documents or mail.
Weather needs no model; other questions go search -> fetch -> claims checked against quoted page text (web.py)."""
import json, pathlib, re, subprocess, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from kivon.places import resolve  # noqa: E402
from kivon.tools import Weather  # noqa: E402
from kivon.web import SearchUnavailable, provider, refuse, research  # noqa: E402

WEATHER = re.compile(r"\b(weather|temp\w{0,4}ture|forecast|humidity|umbrella|how (hot|cold|warm|humid) is it|rain|raining|rainy)\b", re.I)


def searched(query: str) -> dict:
    try:
        return research(query, provider())
    except SearchUnavailable:
        script = pathlib.Path(__file__).with_name("searxng.sh")
        if subprocess.run(["bash", str(script), "start"], capture_output=True, timeout=60).returncode != 0:
            return refuse("Web search is not available: the local search service (SearXNG, in Docker) could not be started.", "NO_SEARCH")
        for attempt in range(20):
            time.sleep(1)
            try:
                return research(query, provider())
            except SearchUnavailable:
                pass
        return refuse("Web search is not available: the search service or its search engines did not answer.", "NO_SEARCH")


def answer(question: str) -> dict:
    if WEATHER.search(question):
        place = resolve(question)
        if place is not None:
            day = "tomorrow" if re.search(r"\btomorrow\b", question, re.I) else "now"
            return Weather().run({"place": place, "day": day})
    return searched(question)


if __name__ == "__main__":
    question = sys.stdin.read().strip()[:500]
    try:
        out = answer(question)
    except Exception as e:  # noqa: BLE001 -- the daemon is told in one sentence, never with a traceback
        why = "the model call limit is reached" if "cap reached" in str(e) else type(e).__name__
        out = refuse(f"I couldn't look that up: {why}.", "LOOKUP_FAILED")
    print(json.dumps(out))
