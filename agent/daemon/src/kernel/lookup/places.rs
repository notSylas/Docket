//! Which place a spoken request means (port of voice/kivon/places.py). Entirely offline: GeoNames (CC BY 4.0) world cities,
//! plus every Indian locality and state. A neighbourhood is only accepted near the city named with it; spelling may differ
//! there (Miapur / Mianpur). The lists are read for each question and not kept, as the helper did.

use regex::Regex;
use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::rc::Rc;
use std::sync::LazyLock;
use unicode_normalization::UnicodeNormalization;

const NEAR_KM: f64 = 40.0;

#[derive(Debug, Clone, PartialEq)]
pub struct Place {
    pub name: String,
    /// Indian state, else country code.
    pub region: String,
    pub lat: f64,
    pub lon: f64,
    pub population: i64,
    pub zone: String,
    pub kind: &'static str,
    pub note: String,
}

pub fn key(s: &str) -> String {
    let ascii: String = if s.is_ascii() {
        s.to_string()
    } else {
        s.nfkd().filter(char::is_ascii).collect()
    };
    ascii.to_ascii_lowercase().trim().to_string()
}

/// Words that are part of asking, even though some are also village names somewhere.
static NOT_PLACES: LazyLock<HashSet<&str>> = LazyLock::new(|| {
    "a about actually again also am an and any are as at be because been but by can cant could couldnt current
currently day degree degrees did do does dont else for forecast from get give going had has have hello hey hi hot cold how
i if in is it its just kivon know like me mean might more my no not now of ok okay on one or our out over please precise
prediction rain raining rainy right say see so some sunny tell temperature than thanks that the then there this those to
today tomorrow tonight umbrella us very want was we weather week what when where whether which who why will windy with
would you your city state area near warm humid humidity cloudy snow time want need check morning evening night"
        .split_whitespace()
        .collect()
});

static WORDS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[^\W\d_][\w'-]*").expect("fixed"));

pub struct Index {
    names: HashMap<String, Vec<Rc<Place>>>,
    /// In the order of the list, which decides between equals.
    states: Vec<(String, Rc<Place>)>,
    indian: Vec<Rc<Place>>,
}

fn rows(text: &str) -> impl Iterator<Item = Vec<&str>> {
    text.lines()
        .map(|l| l.split('\t').collect::<Vec<_>>())
        .filter(|c| c.len() >= 18)
}

/// The first of the largest, as Python's `max` gives.
fn largest<'a>(of: impl IntoIterator<Item = &'a Rc<Place>>) -> Option<&'a Rc<Place>> {
    of.into_iter().fold(None, |best, p| match best {
        Some(b) if p.population <= b.population => Some(b),
        _ => Some(p),
    })
}

impl Index {
    pub fn load(dir: &Path) -> std::io::Result<Self> {
        let cities = std::fs::read_to_string(dir.join("cities15000.txt"))?;
        let india = std::fs::read_to_string(dir.join("IN.txt"))?;
        Ok(Self::build(&cities, &india))
    }

    pub fn build(cities: &str, india: &str) -> Self {
        let admin: Vec<(&str, &str)> = rows(india)
            .filter(|c| c[7] == "ADM1")
            .map(|c| {
                let name = c[2].strip_prefix("State of ").unwrap_or(c[2]);
                (
                    c[10],
                    name.strip_prefix("Union Territory of ").unwrap_or(name),
                )
            })
            .collect();
        let by_code: HashMap<&str, &str> = admin.iter().copied().collect();
        let mut names: HashMap<String, Vec<Rc<Place>>> = HashMap::new();
        let mut indian = Vec::new();
        let mut seen = HashSet::new();
        let mut add = |c: &[&str], kind: &'static str, alternates: &[&str]| -> Option<Rc<Place>> {
            let region = if c[8] == "IN" {
                by_code.get(c[10]).copied().unwrap_or("India")
            } else {
                c[8]
            };
            let p = Rc::new(Place {
                name: c[1].to_string(),
                region: region.to_string(),
                lat: c[4].parse().ok()?,
                lon: c[5].parse().ok()?,
                population: c[14].parse().unwrap_or(0),
                zone: c[17].to_string(),
                kind,
                note: String::new(),
            });
            let keys: HashSet<String> = [c[1], c[2]]
                .iter()
                .chain(alternates)
                .map(|n| key(n))
                .filter(|k| !k.is_empty())
                .collect();
            for k in keys {
                names.entry(k).or_default().push(p.clone());
            }
            Some(p)
        };
        for c in rows(cities) {
            seen.insert(c[0]);
            let alternates: Vec<&str> = c[3].split(',').collect();
            if let Some(p) = add(&c, "city", &alternates) {
                if c[8] == "IN" {
                    indian.push(p);
                }
            }
        }
        let mut districts = Vec::new();
        for c in rows(india) {
            if c[6] == "P" && !seen.contains(c[0]) {
                indian.extend(add(&c, "locality", &[]));
            } else if c[7] == "ADM2" {
                districts.push(c);
            }
        }
        // "Coorg" is a district; it is only used where no town has the name.
        for c in districts {
            let own = [c[1], c[2], c[2].strip_suffix(" District").unwrap_or(c[2])];
            for name in own.into_iter().chain(c[3].split(',')) {
                let k = key(name);
                if k.is_empty() || names.contains_key(&k) {
                    continue;
                }
                let (Ok(lat), Ok(lon)) = (c[4].parse(), c[5].parse()) else {
                    continue;
                };
                let place = Place {
                    name: name.strip_suffix(" District").unwrap_or(name).to_string(),
                    region: by_code.get(c[10]).copied().unwrap_or("India").to_string(),
                    lat,
                    lon,
                    population: 0,
                    zone: c[17].to_string(),
                    kind: "district",
                    note: "that is a district, so this is its centre".into(),
                };
                names.insert(k, vec![Rc::new(place)]);
            }
        }
        let mut states: Vec<(String, Rc<Place>)> = Vec::new();
        for (_, state) in &admin {
            let Some(big) = largest(indian.iter().filter(|p| p.region == *state)) else {
                continue;
            };
            let place = Rc::new(Place {
                kind: "state",
                note: format!("{state} is a whole state, so this is its largest city"),
                ..(**big).clone()
            });
            match states.iter_mut().find(|(k, _)| *k == key(state)) {
                Some(s) => s.1 = place,
                None => states.push((key(state), place)),
            }
        }
        Self {
            names,
            states,
            indian,
        }
    }

    /// (states, what was found by name in the order found, leftover words that look like a name)
    #[allow(clippy::type_complexity)]
    fn mentioned(&self, text: &str) -> (Vec<Rc<Place>>, Vec<(String, &[Rc<Place>])>, Vec<String>) {
        let text = text.replace("'s ", " ");
        let words: Vec<&str> = WORDS.find_iter(&text).map(|m| m.as_str()).collect();
        let asked = |w: &str| NOT_PLACES.contains(key(w).as_str());
        let mut states = Vec::new();
        let mut found: Vec<(String, &[Rc<Place>])> = Vec::new();
        let mut used = vec![false; words.len()];
        for size in [3, 2, 1] {
            for i in 0..(words.len() + 1).saturating_sub(size) {
                let part = &words[i..i + size];
                let k = key(&part.join(" "));
                if used[i..i + size].iter().any(|u| *u)
                    || k.len() < 3
                    || asked(part[0])
                    || asked(part[size - 1])
                {
                    continue;
                }
                // A state name is often misheard slightly ("Talangana"), and there are few enough to match loosely.
                let close = if k.len() >= 5 {
                    closest(&k, self.states.iter().map(|s| s.0.as_str()), 0.85)
                } else {
                    None
                };
                let city = largest(
                    self.names
                        .get(&k)
                        .into_iter()
                        .flatten()
                        .filter(|p| p.population >= 100_000),
                );
                if let (Some(c), None) = (close, city) {
                    states.extend(self.states.iter().find(|s| s.0 == c).map(|s| s.1.clone()));
                } else if let Some(places) = self.names.get(&k) {
                    match found.iter_mut().find(|f| f.0 == k) {
                        Some(f) => f.1 = places,
                        None => found.push((k, places)),
                    }
                } else {
                    continue;
                }
                used[i..i + size].iter_mut().for_each(|u| *u = true);
            }
        }
        let unknown = words
            .iter()
            .zip(&used)
            .filter(|(w, used)| {
                !**used
                    && w.chars().next().is_some_and(char::is_uppercase)
                    && !asked(w)
                    && w.chars().count() > 2
            })
            .map(|(w, _)| w.to_string())
            .collect();
        (states, found, unknown)
    }

    pub fn resolve(&self, text: &str) -> Option<Place> {
        let (states, found, unknown) = self.mentioned(text);
        let region = states.first().map(|s| s.region.as_str());
        let mut cities: Vec<Rc<Place>> = Vec::new();
        for (_, places) in &found {
            if !places.iter().any(|p| p.kind == "city") {
                continue;
            }
            let inside = region.and_then(|r| largest(places.iter().filter(|p| p.region == r)));
            cities.extend(inside.or_else(|| largest(places.iter())).cloned());
        }
        let Some(anchor) = largest(cities.iter()) else {
            let inside = found
                .iter()
                .flat_map(|f| f.1)
                .filter(|p| region.is_none_or(|r| p.region == r));
            return largest(inside).or(states.first()).map(|p| (**p).clone());
        };
        // Anything else named alongside a city is looked for around that city.
        let near: Vec<(&Rc<Place>, String)> = self
            .indian
            .iter()
            .filter(|p| km(p, anchor) <= NEAR_KM)
            .map(|p| (p, key(&p.name)))
            .collect();
        let extra = found
            .iter()
            .filter(|f| largest(f.1.iter()).is_some_and(|p| **p != **anchor))
            .map(|f| f.0.clone())
            .chain(unknown.iter().map(|w| key(w)));
        for word in extra {
            let Some(close) = closest(&word, near.iter().map(|n| n.1.as_str()), 0.84) else {
                continue;
            };
            let spot = near
                .iter()
                .filter(|n| n.1 == close)
                .map(|n| n.0)
                .min_by(|a, b| km(a, anchor).total_cmp(&km(b, anchor)));
            let Some(spot) = spot else { continue };
            if spot.name != anchor.name {
                let note = if key(&spot.name) == word {
                    String::new()
                } else {
                    format!("matched to {} on the map", spot.name)
                };
                return Some(Place {
                    name: title(&word),
                    note,
                    ..(**spot).clone()
                });
            }
        }
        Some((**anchor).clone())
    }
}

fn title(s: &str) -> String {
    let mut start = true;
    s.chars()
        .flat_map(|c| {
            let out: Vec<char> = if start {
                c.to_uppercase().collect()
            } else {
                c.to_lowercase().collect()
            };
            start = !c.is_alphabetic();
            out
        })
        .collect()
}

fn km(a: &Place, b: &Place) -> f64 {
    let x = (b.lon - a.lon).to_radians() * ((a.lat + b.lat) / 2.0).to_radians().cos();
    6371.0 * x.hypot((b.lat - a.lat).to_radians())
}

/// The characters two words share in matching runs (Python's `difflib.SequenceMatcher`, for short words).
fn matching(a: &[char], b: &[char]) -> usize {
    let mut best = (0, 0, 0);
    let mut previous = vec![0; b.len() + 1];
    for (i, x) in a.iter().enumerate() {
        let mut row = vec![0; b.len() + 1];
        for j in 0..b.len() {
            if *x == b[j] {
                row[j + 1] = previous[j] + 1;
                if row[j + 1] > best.2 {
                    best = (i + 1 - row[j + 1], j + 1 - row[j + 1], row[j + 1]);
                }
            }
        }
        previous = row;
    }
    let (i, j, n) = best;
    if n == 0 {
        return 0;
    }
    n + matching(&a[..i], &b[..j]) + matching(&a[i + n..], &b[j + n..])
}

/// The one `difflib.get_close_matches` would give: the best ratio at or above the cut, the later word on a tie.
fn closest<'a>(word: &str, among: impl Iterator<Item = &'a str>, cutoff: f64) -> Option<&'a str> {
    let w: Vec<char> = word.chars().collect();
    let mut best: Option<(f64, &str)> = None;
    for other in among {
        let total = w.len() + other.chars().count();
        // No ratio can reach the cut when the lengths are too far apart.
        if total == 0 || (2.0 * w.len().min(other.len()) as f64) < cutoff * total as f64 {
            continue;
        }
        let o: Vec<char> = other.chars().collect();
        let ratio = 2.0 * matching(&o, &w) as f64 / total as f64;
        if ratio >= cutoff && best.is_none_or(|(r, s)| ratio > r || (ratio == r && other > s)) {
            best = Some((ratio, other));
        }
    }
    best.map(|b| b.1)
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;

    #[allow(clippy::too_many_arguments)]
    fn row(
        id: u32,
        name: &str,
        alt: &str,
        lat: f64,
        lon: f64,
        class: &str,
        code: &str,
        admin: &str,
        pop: u32,
    ) -> String {
        format!("{id}\t{name}\t{name}\t{alt}\t{lat}\t{lon}\t{class}\t{code}\tIN\t\t{admin}\t\t\t\t{pop}\t\t\tAsia/Kolkata\t2026-01-01\n")
    }

    pub fn fixture() -> (String, String) {
        let cities = row(
            1,
            "Hyderabad",
            "Haidarabad",
            17.38,
            78.45,
            "P",
            "PPLA",
            "40",
            6_800_000,
        ) + &row(
            2, "Pune", "Poona", 18.52, 73.85, "P", "PPL", "16", 3_100_000,
        );
        let india = row(
            10,
            "State of Telangana",
            "",
            17.8,
            79.1,
            "A",
            "ADM1",
            "40",
            0,
        )
        .replace(
            "State of Telangana\tState of Telangana",
            "Telangana\tState of Telangana",
        ) + &row(
            11,
            "State of Maharashtra",
            "",
            19.0,
            75.0,
            "A",
            "ADM1",
            "16",
            0,
        ) + &row(3, "Mianpur", "", 17.49, 78.35, "P", "PPL", "40", 0)
            + &row(
                4,
                "Kodagu District",
                "Coorg",
                12.4,
                75.7,
                "A",
                "ADM2",
                "19",
                0,
            );
        (cities, india)
    }

    #[test]
    fn cities_neighbourhoods_states_and_districts_are_found() {
        let (c, i) = fixture();
        let index = Index::build(&c, &i);
        let name = |t: &str| index.resolve(t).map(|p| (p.name, p.note));
        let plain = |n: &str| Some((n.to_string(), String::new()));
        assert_eq!(name("weather in Hyderabad"), plain("Hyderabad"));
        assert_eq!(
            name("temperature in Hyderabad, Miyapur"),
            Some(("Miyapur".into(), "matched to Mianpur on the map".into()))
        );
        assert_eq!(
            name("weather in Talangana").map(|p| p.0).as_deref(),
            Some("Hyderabad")
        );
        assert_eq!(
            name("weather in Coorg"),
            Some((
                "Coorg".into(),
                "that is a district, so this is its centre".into()
            ))
        );
        assert_eq!(name("what is the weather like"), None);
    }
}
