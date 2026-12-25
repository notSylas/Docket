//! A presentation as `pptx_wrapper.PptxParser` (python-pptx) reads it, chunked as `pptx_chunker.py` does.

use serde_json::{json, Map, Value};

use super::package::{Node, Ns, Package};
use super::text::{float_repr, pack_parts, split_to_fit, strip, Writer, SPLIT_WORK};
use super::{refuse, Counter, Options, Parsed, Recipe, Refusal, PPTX_PARSER};

const MAX_SLIDES: usize = 500;
const MAX_POINTS: usize = 2_000;
const MAX_TEXT: usize = 1 << 20;
const MAX_LABELS: usize = 64 << 10;
const TABLE: &str = "http://schemas.openxmlformats.org/drawingml/2006/table";
const CHART: &str = "http://schemas.openxmlformats.org/drawingml/2006/chart";

/// `TextFrame.text`: paragraphs joined by newlines, a line break as a vertical tab.
fn frame_text(body: Option<&Node>) -> Result<String, Refusal> {
    let Some(body) = body else {
        return Ok(String::new());
    };
    let mut paragraphs = Vec::new();
    let mut length = 0;
    for paragraph in body.children(Ns::Drawing, "p") {
        let mut text = String::new();
        for child in &paragraph.kids {
            if child.is(Ns::Drawing, "br") {
                text.push('\u{b}');
            } else if child.is(Ns::Drawing, "r") || child.is(Ns::Drawing, "fld") {
                if let Some(t) = child.child(Ns::Drawing, "t") {
                    text.push_str(&t.text);
                } else if child.is(Ns::Drawing, "r") {
                    return Err(refuse("a text run without text"));
                }
            }
        }
        length += text.len() + 1;
        if length > MAX_TEXT {
            return Err(refuse("a shape over the length limit"));
        }
        paragraphs.push(text);
    }
    Ok(paragraphs.join("\n"))
}

#[derive(Default)]
struct Slide {
    /// (shape id, shape name, text)
    texts: Vec<(i64, String, String)>,
    tables: Vec<(i64, String, Vec<Vec<String>>)>,
    /// (shape id, shape name, chart part)
    charts: Vec<(i64, String, String)>,
}

/// The non-visual properties every kind of shape carries.
fn identity(shape: &Node) -> Result<(i64, String, &Node), Refusal> {
    let bad = || refuse("a shape without an id and name");
    let holder = shape
        .kids
        .iter()
        .find(|k| k.ns == Ns::Presentation && k.name.starts_with("nv"))
        .ok_or_else(bad)?;
    let properties = holder.child(Ns::Presentation, "cNvPr").ok_or_else(bad)?;
    if properties
        .attr("hidden")
        .is_some_and(|h| h == "1" || h == "true")
    {
        return Err(refuse("a hidden shape"));
    }
    let id = properties
        .attr("id")
        .and_then(|v| v.parse().ok())
        .ok_or_else(bad)?;
    let name = properties.attr("name").ok_or_else(bad)?;
    Ok((id, name.to_string(), holder))
}

fn table_rows(table: &Node) -> Result<Vec<Vec<String>>, Refusal> {
    let mut rows = Vec::new();
    for row in table.children(Ns::Drawing, "tr") {
        let mut cells = Vec::new();
        for cell in row.children(Ns::Drawing, "tc") {
            let text = frame_text(cell.child(Ns::Drawing, "txBody"))?;
            let covered = ["hMerge", "vMerge"]
                .iter()
                .any(|a| cell.attr(a).is_some_and(|v| v == "1" || v == "true"));
            if covered && !strip(&text).is_empty() {
                return Err(refuse("text hidden under a merged table cell"));
            }
            cells.push(text);
        }
        if rows
            .first()
            .is_some_and(|f: &Vec<String>| f.len() != cells.len())
        {
            return Err(refuse("a table with uneven rows"));
        }
        rows.push(cells);
    }
    Ok(rows)
}

fn shapes(tree: &Node, rels: &[super::package::Rel], slide: &mut Slide) -> Result<(), Refusal> {
    for shape in &tree.kids {
        if shape.ns == Ns::Compat || (shape.ns == Ns::Presentation && shape.name == "contentPart") {
            return Err(refuse("alternate content or ink on a slide"));
        }
        if shape.ns != Ns::Presentation {
            continue;
        }
        match shape.name.as_str() {
            "grpSp" => {
                identity(shape)?;
                shapes(shape, rels, slide)?;
            }
            "graphicFrame" => {
                let (id, name, _) = identity(shape)?;
                let data = shape.path(&[(Ns::Drawing, "graphic"), (Ns::Drawing, "graphicData")]);
                let data = data.ok_or_else(|| refuse("a frame without content"))?;
                match data.attr("uri") {
                    Some(TABLE) => {
                        let table = data
                            .child(Ns::Drawing, "tbl")
                            .ok_or_else(|| refuse("an empty table frame"))?;
                        slide.tables.push((id, name, table_rows(table)?));
                    }
                    Some(CHART) => {
                        let rel = data
                            .child(Ns::Chart, "chart")
                            .and_then(|c| c.attr_ns(Ns::Relationships, "id"));
                        let target = rels
                            .iter()
                            .find(|r| Some(r.id.as_str()) == rel)
                            .and_then(|r| r.target.clone())
                            .ok_or_else(|| refuse("a chart without its part"))?;
                        slide.charts.push((id, name, target));
                    }
                    // SmartArt and embedded objects hold no readable text, and Python records each one as unread.
                    _ => return Err(refuse("a shape whose content cannot be read")),
                }
            }
            "sp" => {
                let (id, name, holder) = identity(shape)?;
                let placeholder = holder
                    .path(&[(Ns::Presentation, "nvPr"), (Ns::Presentation, "ph")])
                    .is_some();
                let geometry = shape.child(Ns::Presentation, "spPr").is_some_and(|p| {
                    p.child(Ns::Drawing, "prstGeom").is_some()
                        || p.child(Ns::Drawing, "custGeom").is_some()
                });
                let text_box = holder
                    .child(Ns::Presentation, "cNvSpPr")
                    .and_then(|c| c.attr("txBox"))
                    .is_some_and(|v| v == "1" || v == "true");
                // python-pptx cannot classify any other auto shape and fails the whole file.
                if !(placeholder || geometry || text_box) {
                    return Err(refuse("a shape of an unrecognised kind"));
                }
                let text = frame_text(shape.child(Ns::Presentation, "txBody"))?;
                if !strip(&text).is_empty() {
                    slide.texts.push((id, name, text));
                }
            }
            "pic" | "cxnSp" => return Err(refuse("a shape whose content cannot be read")),
            _ => {}
        }
    }
    Ok(())
}

fn tree(root: &Node) -> Result<&Node, Refusal> {
    root.path(&[(Ns::Presentation, "cSld"), (Ns::Presentation, "spTree")])
        .ok_or_else(|| refuse("a slide without a shape tree"))
}

fn notes_text(root: &Node) -> Result<String, Refusal> {
    let mut bodies = Vec::new();
    for shape in &tree(root)?.kids {
        let kind = shape
            .kids
            .iter()
            .find(|k| k.ns == Ns::Presentation && k.name.starts_with("nv"))
            .and_then(|h| h.path(&[(Ns::Presentation, "nvPr"), (Ns::Presentation, "ph")]))
            .and_then(|p| p.attr("type"));
        if kind == Some("body") {
            bodies.push(shape);
        }
    }
    let [body] = bodies[..] else {
        return Err(refuse("speaker notes without one body placeholder"));
    };
    if !body.is(Ns::Presentation, "sp") {
        return Err(refuse("speaker notes in an unexpected shape"));
    }
    frame_text(body.child(Ns::Presentation, "txBody"))
}

struct Chart {
    kind: &'static str,
    title: Option<String>,
    categories: Vec<String>,
    series: Vec<(String, Vec<Option<f64>>)>,
}

const PLOTS: [&str; 16] = [
    "area3DChart",
    "areaChart",
    "bar3DChart",
    "barChart",
    "bubbleChart",
    "doughnutChart",
    "line3DChart",
    "lineChart",
    "ofPieChart",
    "pie3DChart",
    "pieChart",
    "radarChart",
    "scatterChart",
    "stockChart",
    "surface3DChart",
    "surfaceChart",
];

fn value_of<'n>(node: &'n Node, name: &str) -> Option<&'n str> {
    node.child(Ns::Chart, name).and_then(|n| n.attr("val"))
}

/// `PlotTypeInspector.chart_type` for bar, line, area, pie and doughnut plots.
fn chart_type(plot: &Node) -> Result<&'static str, Refusal> {
    let other = || refuse("a chart type that is not supported");
    let pick = |names: [&'static str; 3], standard: &str| {
        // An absent grouping means the plot's own default.
        let grouping = value_of(plot, "grouping").unwrap_or(standard);
        match grouping {
            g if g == standard => Ok(names[0]),
            "stacked" => Ok(names[1]),
            "percentStacked" => Ok(names[2]),
            _ => Err(other()),
        }
    };
    let series: Vec<&Node> = plot.children(Ns::Chart, "ser").collect();
    let exploded = series
        .iter()
        .any(|s| s.child(Ns::Chart, "explosion").is_some());
    Ok(match plot.name.as_str() {
        "barChart" => match value_of(plot, "barDir").unwrap_or("col") {
            "bar" => pick(
                ["BAR_CLUSTERED", "BAR_STACKED", "BAR_STACKED_100"],
                "clustered",
            )?,
            "col" => pick(
                ["COLUMN_CLUSTERED", "COLUMN_STACKED", "COLUMN_STACKED_100"],
                "clustered",
            )?,
            _ => return Err(other()),
        },
        "areaChart" => pick(["AREA", "AREA_STACKED", "AREA_STACKED_100"], "standard")?,
        "lineChart" => {
            let unmarked = series.iter().any(|s| {
                s.path(&[(Ns::Chart, "marker"), (Ns::Chart, "symbol")])
                    .and_then(|n| n.attr("val"))
                    == Some("none")
            });
            if unmarked {
                pick(["LINE", "LINE_STACKED", "LINE_STACKED_100"], "standard")?
            } else {
                pick(
                    [
                        "LINE_MARKERS",
                        "LINE_MARKERS_STACKED",
                        "LINE_MARKERS_STACKED_100",
                    ],
                    "standard",
                )?
            }
        }
        "pieChart" if exploded => "PIE_EXPLODED",
        "pieChart" => "PIE",
        "doughnutChart" if exploded => "DOUGHNUT_EXPLODED",
        "doughnutChart" => "DOUGHNUT",
        _ => return Err(other()),
    })
}

fn count(node: &Node) -> Result<usize, Refusal> {
    let mut found = Vec::new();
    node.descendants(Ns::Chart, "ptCount", &mut found);
    let Some(first) = found.first() else {
        return Ok(0);
    };
    first
        .attr("val")
        .and_then(|v| v.parse().ok())
        .filter(|n| *n <= MAX_POINTS)
        .ok_or_else(|| refuse("a chart over the point limit"))
}

/// The `c:pt` values under `node`, by their index.
fn points(node: &Node, total: usize) -> Result<Vec<Option<&str>>, Refusal> {
    let mut found = Vec::new();
    node.descendants(Ns::Chart, "pt", &mut found);
    let mut out = vec![None; total];
    for point in found {
        let index: usize = point
            .attr("idx")
            .and_then(|v| v.parse().ok())
            .ok_or_else(|| refuse("an unreadable chart point"))?;
        let value = point.child(Ns::Chart, "v").map_or("", |v| v.text.as_str());
        if let Some(slot) = out.get_mut(index) {
            if slot.replace(value).is_some() {
                return Err(refuse("two chart points with one index"));
            }
        }
    }
    Ok(out)
}

fn chart(root: &Node) -> Result<Chart, Refusal> {
    if root.contains(Ns::Chart, "multiLvlStrRef") {
        return Err(refuse("a chart with grouped categories"));
    }
    let body = root
        .child(Ns::Chart, "chart")
        .ok_or_else(|| refuse("an empty chart"))?;
    let area = body
        .child(Ns::Chart, "plotArea")
        .ok_or_else(|| refuse("an empty chart"))?;
    let plots: Vec<&Node> = area
        .kids
        .iter()
        .filter(|k| k.ns == Ns::Chart && PLOTS.contains(&k.name.as_str()))
        .collect();
    let first = plots
        .first()
        .ok_or_else(|| refuse("a chart without a plot"))?;
    let kind = chart_type(first)?;
    let title = match body.path(&[(Ns::Chart, "title"), (Ns::Chart, "tx"), (Ns::Chart, "rich")]) {
        Some(rich) => Some(strip(&frame_text(Some(rich))?).to_string()).filter(|t| !t.is_empty()),
        None => None,
    };
    // Each plot, and each scatter or bubble series, has its own categories in Python: only a chart where they are all
    // the same is read here.
    if area.contains(Ns::Chart, "xVal") {
        return Err(refuse("a chart with its own X values"));
    }
    let domain = |plot: &Node| -> Result<Vec<String>, Refusal> {
        let cat = plot
            .child(Ns::Chart, "ser")
            .and_then(|s| s.child(Ns::Chart, "cat"));
        match cat {
            Some(cat) => Ok(points(cat, count(cat)?)?
                .into_iter()
                .map(|p| p.unwrap_or("").to_string())
                .collect()),
            None => Ok(Vec::new()),
        }
    };
    let shared = domain(first)?;
    for plot in &plots[1..] {
        if domain(plot)? != shared {
            return Err(refuse("a chart whose plots have different categories"));
        }
    }
    let mut categories = Vec::new();
    let mut series = Vec::new();
    let mut total_points = 0;
    let mut label_bytes = 0usize;
    for (index, plot) in plots.iter().enumerate() {
        chart_type(plot)?;
        let mut list: Vec<(u32, &Node)> = Vec::new();
        for ser in plot.children(Ns::Chart, "ser") {
            let order = value_of(ser, "order")
                .and_then(|v| v.parse().ok())
                .ok_or_else(|| refuse("a chart series without an order"))?;
            list.push((order, ser));
        }
        list.sort_by_key(|s| s.0);
        if index == 0 {
            let mut total = 0;
            for ser in plot.children(Ns::Chart, "ser") {
                if let Some(cat) = ser.child(Ns::Chart, "cat") {
                    total = count(cat)?;
                    break;
                }
            }
            let first_series = plot
                .child(Ns::Chart, "ser")
                .and_then(|s| s.child(Ns::Chart, "cat"));
            categories = match first_series {
                Some(cat) => points(cat, total)?
                    .into_iter()
                    .map(|p| p.unwrap_or("").to_string())
                    .collect(),
                None => vec![String::new(); total],
            };
            label_bytes = categories.iter().map(String::len).sum();
            if label_bytes > MAX_LABELS {
                return Err(refuse("chart categories over the length limit"));
            }
        }
        for (_, ser) in list {
            let mut names = Vec::new();
            if let Some(tx) = ser.child(Ns::Chart, "tx") {
                tx.descendants(Ns::Chart, "pt", &mut names);
            }
            let name = names
                .iter()
                .filter_map(|p| p.child(Ns::Chart, "v"))
                .map(|v| v.text.clone())
                .find(|t| !t.is_empty())
                .unwrap_or_default();
            let mut values = Vec::new();
            if let Some(val) = ser.child(Ns::Chart, "val") {
                for point in points(val, count(val)?)? {
                    values.push(match point {
                        None => None,
                        Some(text) => Some(
                            text.trim_matches([' ', '\t', '\n'])
                                .parse::<f64>()
                                .ok()
                                .filter(|f| f.is_finite())
                                .ok_or_else(|| refuse("an unreadable chart value"))?,
                        ),
                    });
                }
            }
            total_points += values.len();
            // Every series line repeats the categories.
            if total_points > MAX_POINTS * 4
                || series.len() >= 100
                || label_bytes * series.len() > MAX_TEXT
            {
                return Err(refuse("a chart over the series limit"));
            }
            series.push((name, values));
        }
    }
    Ok(Chart {
        kind,
        title,
        categories,
        series,
    })
}

fn chart_text(slide: usize, shape: &str, chart: &Chart) -> Result<String, Refusal> {
    let label = chart.title.as_deref().unwrap_or(shape);
    let mut lines = vec![format!("Slide: {slide} | Chart: {label} ({})", chart.kind)];
    let mut length = 0;
    if !chart.categories.is_empty() {
        lines.push(format!("Categories: {}", chart.categories.join(", ")));
    }
    for (name, values) in &chart.series {
        let name = if name.is_empty() { "Series" } else { name };
        let pairs: Vec<String> = (0..chart.categories.len().max(values.len()))
            .map(|i| {
                let value = values
                    .get(i)
                    .copied()
                    .flatten()
                    .map_or_else(|| "[no value]".to_string(), float_repr);
                match chart.categories.get(i) {
                    Some(category) => format!("{category}={value}"),
                    None => value,
                }
            })
            .collect();
        let line = format!("{name}: {}", pairs.join(", "));
        length += line.len();
        if length > MAX_TEXT {
            return Err(refuse("a chart over the length limit"));
        }
        lines.push(line);
    }
    Ok(lines.join("\n"))
}

fn parts(text: String, kind: &str, options: &Options) -> Result<Vec<String>, Refusal> {
    if options.fits(&text) {
        return Ok(vec![text]);
    }
    if matches!(options.counter, Counter::Bounded) {
        return Err(refuse("a unit that may need splitting, and no tokenizer"));
    }
    let (header, body) = text.split_once('\n').unwrap_or((text.as_str(), ""));
    let mut body = body.to_string();
    if kind == "chart_data" {
        let mut lines = Vec::new();
        let mut work = SPLIT_WORK;
        for line in body.split('\n') {
            if options.fits(&format!("{header}\n{line}")) {
                lines.push(line.to_string());
                continue;
            }
            let (label, rest) = line.split_once(": ").unwrap_or((line, ""));
            let pairs: Vec<&str> = rest.split(", ").collect();
            for group in pack_parts(
                &pairs,
                ", ",
                options,
                &format!("{header}\n{label}:"),
                &mut work,
            )? {
                lines.push(format!("{label}: {}", group.join(", ")));
            }
        }
        body = lines.join("\n");
    }
    Ok(split_to_fit(&body, options, header)?
        .into_iter()
        .map(|part| format!("{header}\n{part}"))
        .collect())
}

fn locator(slide: usize, shape: Option<(i64, &str)>) -> Map<String, Value> {
    let mut out = Map::new();
    out.insert("slide".into(), slide.into());
    if let Some((id, name)) = shape {
        out.insert("shape_id".into(), id.into());
        out.insert("shape_name".into(), name.into());
    }
    out
}

pub(super) fn parse(bytes: &[u8], options: &Options) -> Result<Parsed, Refusal> {
    let mut package = Package::open(bytes)?;
    let main = package
        .rels("")?
        .into_iter()
        .find(|r| r.kind == "officeDocument")
        .and_then(|r| r.target)
        .ok_or_else(|| refuse("no presentation part"))?;
    let types = package.xml("[Content_Types].xml")?;
    let plain = types.children(Ns::Package, "Override").any(|o| {
        o.attr("PartName").map(|p| p.trim_start_matches('/')) == Some(main.as_str())
            && o.attr("ContentType")
                .is_some_and(|c| c.ends_with("presentationml.presentation.main+xml"))
    });
    let presentation = package.xml(&main)?;
    if !plain || !presentation.is(Ns::Presentation, "presentation") {
        return Err(refuse("not a plain .pptx presentation"));
    }
    let rels = package.rels(&main)?;
    let ids: Vec<Option<&str>> = presentation
        .child(Ns::Presentation, "sldIdLst")
        .map(|l| {
            l.children(Ns::Presentation, "sldId")
                .map(|s| s.attr_ns(Ns::Relationships, "id"))
                .collect()
        })
        .unwrap_or_default();
    if ids.len() > MAX_SLIDES {
        return Err(refuse("more slides than the limit"));
    }
    let mut writer = Writer::default();
    for (number, id) in ids.into_iter().enumerate().map(|(i, id)| (i + 1, id)) {
        let path = rels
            .iter()
            .find(|r| Some(r.id.as_str()) == id && r.kind == "slide")
            .and_then(|r| r.target.clone())
            .ok_or_else(|| refuse("a slide without its part"))?;
        let root = package.xml(&path)?;
        if root.attr("show").is_some_and(|s| s == "0" || s == "false") {
            return Err(refuse("a hidden slide"));
        }
        let slide_rels = package.rels(&path)?;
        let mut slide = Slide::default();
        shapes(tree(&root)?, &slide_rels, &mut slide)?;
        let heading = format!("Slide {number}");

        for (id, name, text) in &slide.texts {
            let text = format!("Slide: {number} | Shape: {name}\n{text}");
            writer.emit(
                &heading,
                "slide_text",
                &locator(number, Some((*id, name))),
                parts(text, "slide_text", options)?,
            )?;
        }
        for (id, name, rows) in &slide.tables {
            let header = (rows.len() > 1).then(|| &rows[0]);
            for (index, row) in rows.iter().enumerate().skip(usize::from(header.is_some())) {
                if row.iter().all(|c| strip(c).is_empty()) {
                    continue;
                }
                let mut text = format!("Slide: {number} | Table: {name} | Row: {index}");
                for (column, cell) in row.iter().enumerate() {
                    let label = header
                        .and_then(|h| h.get(column))
                        .map(|h| strip(h))
                        .filter(|h| !h.is_empty());
                    match label {
                        Some(label) => text.push_str(&format!("\n{label}: {cell}")),
                        None => text.push_str(&format!("\nColumn {}: {cell}", column + 1)),
                    }
                    if text.len() > MAX_TEXT {
                        return Err(refuse("a table row over the length limit"));
                    }
                }
                let mut at = locator(number, Some((*id, name)));
                at.insert("row".into(), json!(index));
                writer.emit(
                    &heading,
                    "table_row",
                    &at,
                    parts(text, "table_row", options)?,
                )?;
            }
        }
        for (id, name, path) in &slide.charts {
            let root = package.xml(path)?;
            let chart = chart(&root)?;
            let text = chart_text(number, name, &chart)?;
            let mut at = locator(number, Some((*id, name)));
            at.insert("chart_type".into(), chart.kind.into());
            writer.emit(
                &heading,
                "chart_data",
                &at,
                parts(text, "chart_data", options)?,
            )?;
        }
        if let Some(notes) = slide_rels
            .iter()
            .find(|r| r.kind == "notesSlide")
            .and_then(|r| r.target.clone())
        {
            let text = notes_text(&package.xml(&notes)?)?;
            if !strip(&text).is_empty() {
                let text = format!("Slide: {number} | Speaker notes\n{text}");
                writer.emit(
                    &heading,
                    "notes",
                    &locator(number, None),
                    parts(text, "notes", options)?,
                )?;
            }
        }
    }
    Ok(Parsed {
        recipe: Recipe {
            chunk_size: 0,
            overlap: 0,
            splitter: format!("pptx_unit_tokcap2:max_tokens={}", options.max_tokens),
            parser_name: PPTX_PARSER.0,
            parser_version: PPTX_PARSER.1,
        },
        units: writer.units,
        chunks: writer.chunks,
        structure: None,
    })
}
