"""Which place a spoken request means. Entirely offline: GeoNames (CC BY 4.0) world cities, plus every Indian locality
and state. A neighbourhood is only accepted near the city named with it; spelling may differ there (Miapur / Mianpur)."""
import difflib, math, re, unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache

from .common import ROOT

NEAR_KM = 40


@dataclass(frozen=True)
class Place:
    name: str
    region: str          # Indian state, else country code
    lat: float
    lon: float
    population: int
    zone: str
    kind: str = "city"   # city | locality | state
    note: str = ""


def key(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()


# Words that are part of asking, even though some are also village names somewhere.
NOT_PLACES = set("""a about actually again also am an and any are as at be because been but by can cant could couldnt current
currently day degree degrees did do does dont else for forecast from get give going had has have hello hey hi hot cold how
i if in is it its just kivon know like me mean might more my no not now of ok okay on one or our out over please precise
prediction rain raining rainy right say see so some sunny tell temperature than thanks that the then there this those to
today tomorrow tonight umbrella us very want was we weather week what when where whether which who why will windy with
would you your city state area near warm humid humidity cloudy snow time want need check morning evening night""".split())


def _rows(name):
    with (ROOT / "models/geonames" / name).open(encoding="utf-8") as f:
        for line in f:
            yield line.rstrip("\n").split("\t")


@lru_cache(1)
def index():
    """-> (name -> [Place], Indian state name -> Place, Indian places)"""
    admin = {c[10]: c[2].removeprefix("State of ").removeprefix("Union Territory of ") for c in _rows("IN.txt") if c[7] == "ADM1"}
    names: dict[str, list] = {}
    indian, seen = [], set()

    def add(c, kind, alternates):
        region = admin.get(c[10], "India") if c[8] == "IN" else c[8]
        p = Place(c[1], region, float(c[4]), float(c[5]), int(c[14] or 0), c[17], kind)
        for k in {key(c[1]), key(c[2]), *map(key, alternates)} - {""}:
            names.setdefault(k, []).append(p)
        return p
    for c in _rows("cities15000.txt"):
        seen.add(c[0])
        p = add(c, "city", c[3].split(","))
        if c[8] == "IN":
            indian.append(p)
    districts = []
    for c in _rows("IN.txt"):
        if c[6] == "P" and c[0] not in seen:
            indian.append(add(c, "locality", ()))
        elif c[7] == "ADM2":
            districts.append(c)
    for c in districts:  # "Coorg" is a district; it is only used where no town has the name
        own = [c[1], c[2], c[2].removesuffix(" District")]
        for name in {*own, *c[3].split(",")}:
            if key(name) and key(name) not in names:
                region = admin.get(c[10], "India")
                names[key(name)] = [Place(name.removesuffix(" District"), region, float(c[4]), float(c[5]), 0, c[17], "district",
                                          "that is a district, so this is its centre")]
    states = {}
    for code, state in admin.items():
        cities = [p for p in indian if p.region == state]
        if cities:
            big = max(cities, key=lambda p: p.population)
            states[key(state)] = replace(big, kind="state", note=f"{state} is a whole state, so this is its largest city")
    return names, states, indian


def km(a: Place, b: Place) -> float:
    x = math.radians(b.lon - a.lon) * math.cos(math.radians((a.lat + b.lat) / 2))
    return 6371 * math.hypot(x, math.radians(b.lat - a.lat))


def grams(words):
    """Longest first, never overlapping, never made only of request words."""
    used = [False] * len(words)
    for size in (3, 2, 1):
        for i in range(len(words) - size + 1):
            part = words[i:i + size]
            text = " ".join(part)
            if not any(used[i:i + size]) and len(text) >= 3 and not any(key(w) in NOT_PLACES for w in (part[0], part[-1])):
                yield i, size, key(text), used


def mentioned(text: str):
    """-> (states, {name: candidates}, leftover words that look like a name)"""
    names, states, _ = index()
    words = re.findall(r"[^\W\d_][\w'-]*", text.replace("'s ", " "))
    found_states, found, used = [], {}, [False] * len(words)
    for size in (3, 2, 1):
        for i in range(len(words) - size + 1):
            part = words[i:i + size]
            k = key(" ".join(part))
            if any(used[i:i + size]) or len(k) < 3 or key(part[0]) in NOT_PLACES or key(part[-1]) in NOT_PLACES:
                continue
            # A state name is often misheard slightly ("Talangana"), and there are few enough to match loosely.
            close = difflib.get_close_matches(k, list(states), 1, 0.85) if len(k) >= 5 else []
            city = max((p for p in names.get(k, []) if p.population >= 100_000), key=lambda p: p.population, default=None)
            if close and not city:
                found_states.append(states[close[0]])
            elif k in names:
                found[k] = names[k]
            else:
                continue
            used[i:i + size] = [True] * size
    unknown = [w for i, w in enumerate(words) if not used[i] and w[0].isupper() and key(w) not in NOT_PLACES and len(w) > 2]
    return found_states, found, unknown


def resolve(text: str) -> Place | None:
    states, found, unknown = mentioned(text)
    _, _, indian = index()
    cities = {k: max(v, key=lambda p: p.population) for k, v in found.items() if any(p.kind == "city" for p in v)}
    if states:  # prefer places inside the state that was named
        region = states[0].region
        cities = {k: max([p for p in found[k] if p.region == region] or [c], key=lambda p: p.population) for k, c in cities.items()}
    anchor = max(cities.values(), key=lambda p: p.population, default=None)
    if anchor is None:
        inside = [p for v in found.values() for p in v if not states or p.region == states[0].region]
        if inside:
            return max(inside, key=lambda p: p.population)
        return states[0] if states else None
    # Anything else named alongside a city is looked for around that city.
    near = [p for p in indian if km(p, anchor) <= NEAR_KM]
    extra = [k for k in found if found[k] is not None and max(found[k], key=lambda p: p.population) != anchor] + [key(w) for w in unknown]
    for word in extra:
        close = difflib.get_close_matches(word, [key(p.name) for p in near], 1, 0.84)
        if close:
            spot = min((p for p in near if key(p.name) == close[0]), key=lambda p: km(p, anchor))
            if spot.name != anchor.name:
                said = word.title()
                return replace(spot, name=said, note="" if key(spot.name) == word else f"matched to {spot.name} on the map")
    return anchor
