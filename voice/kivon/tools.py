"""Read-only typed tools. Weather: place names are looked up offline (GeoNames, CC BY 4.0); only coordinates are sent,
to MET Norway (api.met.no, data NLOD / CC BY 4.0). Calculator: arithmetic on an expression, nothing evaluated as code."""
import ast, datetime, json, operator, re, zoneinfo

from .common import now
from .net import fetch
from .places import resolve


class Tool:
    name = "tool"

    def run(self, args, cancel=None) -> dict:
        """-> AskResult-shaped dict."""
        raise NotImplementedError


SYMBOLS = {"clearsky": "clear", "fair": "mostly clear", "partlycloudy": "partly cloudy", "cloudy": "cloudy", "fog": "foggy"}


def describe(code: str) -> str:
    base = code.split("_")[0]
    if base in SYMBOLS:
        return SYMBOLS[base]
    return re.sub(r"(light|heavy)", r"\1 ", base).replace("showers", " showers").replace("and", " and ").replace("  ", " ").strip()


def when(series_time: str, zone) -> datetime.datetime:
    return datetime.datetime.fromisoformat(series_time.replace("Z", "+00:00")).astimezone(zone)


def one_day(series, day, zone) -> dict | None:
    """Temperature range, expected rain and the commonest sky for one local date, from forecast blocks that do not overlap."""
    temps, rain, skies, covered = [], 0.0, [], None
    for s in series:
        start = when(s["time"], zone)
        if start.date() != day:
            continue
        temps.append(s["data"]["instant"]["details"]["air_temperature"])
        for block, hours in (("next_1_hours", 1), ("next_6_hours", 6)):
            if block in s["data"] and (covered is None or start >= covered):
                rain += s["data"][block].get("details", {}).get("precipitation_amount", 0.0)
                skies.append(s["data"][block]["summary"]["symbol_code"])
                covered = start + datetime.timedelta(hours=hours)
                break
    if not temps:
        return None
    return {"low": min(temps), "high": max(temps), "rain_mm": rain, "sky": describe(max(set(skies), key=skies.count)) if skies else "unknown sky"}


class Weather(Tool):
    name = "weather"

    def run(self, args, cancel=None):
        place = args["place"] if not isinstance(args["place"], str) else resolve(args["place"])
        if place is None:
            return {"answer": "I didn't catch which place you mean. Which city?", "abstained": True, "citations": [],
                    "abstention_reason": "NEED_PLACE"}
        url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={place.lat:.3f}&lon={place.lon:.3f}"
        _, _, body = fetch(url, "weather", cancel)
        data = json.loads(body)["properties"]
        zone = zoneinfo.ZoneInfo(place.zone)
        utc = datetime.datetime.now(datetime.timezone.utc)
        series = data["timeseries"]
        label = f"{place.name}, {place.region}"
        today = utc.astimezone(zone).date()
        from .intent import day_offset  # imported here: intent builds on the router, which builds on this module
        ahead_days = day_offset(args.get("day", "now"), today)
        if ahead_days:
            date = today + datetime.timedelta(days=ahead_days)
            d = one_day(series, date, zone)
            if d is None:
                return {"answer": "The forecast does not reach that day.", "abstained": True, "citations": []}
            wet = f"Rain is expected, about {d['rain_mm']:.0f} millimetres" if d["rain_mm"] >= 1 else \
                "A little rain is possible" if d["rain_mm"] > 0 else "No rain is forecast"
            name = "Tomorrow" if ahead_days == 1 else f"On {date:%A %d %B}"
            answer = (f"{name} in {label}: {wet}. {d['low']:.0f} to {d['high']:.0f} degrees Celsius, {d['sky'] if d['sky'].startswith("mostly") else "mostly " + d['sky']} [1].")
        else:
            step = min(series, key=lambda s: abs(when(s["time"], zone) - utc))
            d = step["data"]["instant"]["details"]
            ahead = step["data"].get("next_1_hours") or step["data"].get("next_6_hours") or {}
            sky = describe(ahead.get("summary", {}).get("symbol_code", "")) or "unknown sky"
            answer = (f"{label}: {d['air_temperature']:.0f} degrees Celsius, {sky}, humidity {d['relative_humidity']:.0f} percent. "
                      f"Forecast for {when(step['time'], zone):%H:%M} [1].")
        if place.note:
            answer += f" Note: {place.note}."
        return {"answer": answer, "abstained": False, "citations": [{
            "label": "[1]", "chunk_id": url, "excerpt": f"model updated {data['meta']['updated_at']}",
            "source_display_name": f"MET Norway forecast <{url}> (retrieved {now()})"}]}


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def expression(text: str) -> str | None:
    """The arithmetic in a request, or None. Indian and international grouping commas are accepted."""
    t = text.lower().strip().rstrip("?.! ")
    t = re.sub(r"^(?:please\s+)?(?:what(?:'s| is)|calculate|compute|how much is)\s+", "", t)
    t = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+", r"\1/100*", t)
    for words, op in (("multiplied by", "*"), ("divided by", "/"), ("times", "*"), ("into", "*"), ("plus", "+"),
                      ("minus", "-"), ("to the power of", "**"), ("x", "*")):
        t = re.sub(rf"(?<=[\d)])\s*\b{words}\b\s*(?=[\d(-])", op, t)
    return t if re.fullmatch(r"[\d\s.+\-*/()%]+", t) and re.search(r"\d\s*(\*\*|[+\-*/%])\s*[\d(-]", t) else None


def evaluate(expr: str) -> float:
    def ev(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, (ast.BinOp, ast.UnaryOp)) and type(n.op) in _OPS:
            vals = [ev(n.left), ev(n.right)] if isinstance(n, ast.BinOp) else [ev(n.operand)]
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow) and abs(vals[1]) > 100:
                raise ValueError("exponent too large")
            out = _OPS[type(n.op)](*vals)
            if abs(out) > 1e18:
                raise ValueError("result too large")
            return out
        raise ValueError("not arithmetic")
    return ev(ast.parse(expr, mode="eval").body)


class Calculator(Tool):
    name = "calculator"

    def run(self, args, cancel=None):
        try:
            v = evaluate(args["expression"])
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as e:
            why = "Division by zero has no value." if isinstance(e, ZeroDivisionError) else "I can't calculate that."
            return {"answer": why, "abstained": True, "citations": []}
        shown = f"{int(v):,}" if abs(v - round(v)) < 1e-9 else f"{v:,.4f}".rstrip("0")
        exact = abs(v - float(f"{v:.4f}")) < 1e-9
        return {"answer": f"The result is {'' if exact else 'approximately '}{shown}.", "abstained": False, "citations": []}
