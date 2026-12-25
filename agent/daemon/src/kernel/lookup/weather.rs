//! Weather from MET Norway (port of voice/kivon/tools.py `Weather`; data NLOD / CC BY 4.0). Only coordinates are sent.

use super::net::{now, Net};
use super::places::Place;
use chrono::{DateTime, NaiveDate, Utc};
use chrono_tz::Tz;
use serde_json::{json, Value};

fn describe(code: &str) -> String {
    let base = code.split('_').next().unwrap_or("");
    match base {
        "clearsky" => "clear".into(),
        "fair" => "mostly clear".into(),
        "partlycloudy" => "partly cloudy".into(),
        "cloudy" => "cloudy".into(),
        "fog" => "foggy".into(),
        _ => base
            .replace("light", "light ")
            .replace("heavy", "heavy ")
            .replace("showers", " showers")
            .replace("and", " and ")
            .replace("  ", " ")
            .trim()
            .to_string(),
    }
}

fn time(step: &Value) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(step["time"].as_str()?)
        .ok()
        .map(|t| t.with_timezone(&Utc))
}

struct Day {
    low: f64,
    high: f64,
    rain_mm: f64,
    sky: String,
}

/// Temperature range, expected rain and the commonest sky for one local date, from forecast blocks that do not overlap.
fn one_day(series: &[Value], day: NaiveDate, zone: Tz) -> Option<Day> {
    let (mut temps, mut rain, mut skies, mut covered) = (vec![], 0.0, vec![], None);
    for s in series {
        let start = time(s)?;
        if start.with_timezone(&zone).date_naive() != day {
            continue;
        }
        temps.push(s["data"]["instant"]["details"]["air_temperature"].as_f64()?);
        for (block, hours) in [("next_1_hours", 1), ("next_6_hours", 6)] {
            let block = &s["data"][block];
            if !block.is_null() && covered.is_none_or(|c| start >= c) {
                rain += block["details"]["precipitation_amount"]
                    .as_f64()
                    .unwrap_or(0.0);
                skies.push(block["summary"]["symbol_code"].as_str()?.to_string());
                covered = Some(start + chrono::Duration::hours(hours));
                break;
            }
        }
    }
    let mut common: Option<(usize, &String)> = None;
    for s in &skies {
        let n = skies.iter().filter(|o| *o == s).count();
        if common.is_none_or(|(most, _)| n > most) {
            common = Some((n, s));
        }
    }
    Some(Day {
        low: temps.iter().copied().reduce(f64::min)?,
        high: temps.iter().copied().reduce(f64::max)?,
        rain_mm: rain,
        sky: common.map_or("unknown sky".into(), |c| describe(c.1)),
    })
}

/// The answer from a forecast, or `None` when the forecast is not in the shape MET Norway sends.
pub fn say(
    body: &[u8],
    place: &Place,
    tomorrow: bool,
    utc: DateTime<Utc>,
    url: &str,
    retrieved: &str,
) -> Option<Value> {
    let data: Value = serde_json::from_slice(body).ok()?;
    let data = &data["properties"];
    let zone: Tz = place.zone.parse().ok()?;
    let series = data["timeseries"].as_array()?;
    let label = format!("{}, {}", place.name, place.region);
    let mut answer = if tomorrow {
        let date = utc.with_timezone(&zone).date_naive().succ_opt()?;
        let Some(d) = one_day(series, date, zone) else {
            return Some(
                json!({"answer": "The forecast does not reach that day.", "abstained": true, "citations": []}),
            );
        };
        let wet = if d.rain_mm >= 1.0 {
            format!("Rain is expected, about {:.0} millimetres", d.rain_mm)
        } else if d.rain_mm > 0.0 {
            "A little rain is possible".into()
        } else {
            "No rain is forecast".into()
        };
        let mostly = if d.sky.starts_with("mostly") {
            ""
        } else {
            "mostly "
        };
        format!(
            "Tomorrow in {label}: {wet}. {:.0} to {:.0} degrees Celsius, {mostly}{} [1].",
            d.low, d.high, d.sky
        )
    } else {
        let step = series
            .iter()
            .filter_map(|s| Some((s, time(s)?)))
            .min_by_key(|(_, t)| (*t - utc).abs())?;
        let d = &step.0["data"]["instant"]["details"];
        let ahead = [
            &step.0["data"]["next_1_hours"],
            &step.0["data"]["next_6_hours"],
        ]
        .into_iter()
        .find(|a| !a.is_null());
        let mut sky = describe(
            ahead
                .and_then(|a| a["summary"]["symbol_code"].as_str())
                .unwrap_or(""),
        );
        if sky.is_empty() {
            sky = "unknown sky".into();
        }
        format!(
            "{label}: {:.0} degrees Celsius, {sky}, humidity {:.0} percent. Forecast for {} [1].",
            d["air_temperature"].as_f64()?,
            d["relative_humidity"].as_f64()?,
            step.1.with_timezone(&zone).format("%H:%M"),
        )
    };
    if !place.note.is_empty() {
        answer.push_str(&format!(" Note: {}.", place.note));
    }
    let updated = data["meta"]["updated_at"].as_str()?;
    Some(json!({"answer": answer, "abstained": false, "citations": [{
        "label": "[1]", "chunk_id": url, "excerpt": format!("model updated {updated}"),
        "source_display_name": format!("MET Norway forecast <{url}> (retrieved {retrieved})")}]}))
}

pub fn url(place: &Place) -> String {
    format!(
        "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={:.3}&lon={:.3}",
        place.lat, place.lon
    )
}

pub async fn run(net: &Net, place: &Place, tomorrow: bool) -> Option<Value> {
    let url = url(place);
    let page = net.fetch(&url, "weather").await.ok()?;
    say(&page.body, place, tomorrow, Utc::now(), &url, &now())
}
