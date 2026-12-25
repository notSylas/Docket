//! The readable text, title and date of a page, in place of the Python helper's `trafilatura`. A small tolerant reader:
//! scripts, navigation and hidden elements are left out, block elements become lines, and `<article>` or `<main>` is
//! preferred when it holds the text. What comes out is untrusted data, like the page.

#[derive(Debug, Default, PartialEq)]
pub struct Article {
    pub text: String,
    pub title: Option<String>,
    pub date: Option<String>,
}

const MAX_DEPTH: usize = 256;
const RAW: [&str; 4] = ["script", "style", "textarea", "title"];
const VOID: [&str; 14] = [
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track",
    "wbr", "param",
];
const DROPPED: [&str; 14] = [
    "noscript", "template", "svg", "math", "iframe", "object", "nav", "header", "footer", "aside",
    "button", "select", "dialog", "menu",
];
const BOILERPLATE: [&str; 17] = [
    "comment",
    "comments",
    "sidebar",
    "cookie",
    "cookies",
    "breadcrumb",
    "breadcrumbs",
    "menu",
    "nav",
    "navbar",
    "footer",
    "advert",
    "ads",
    "share",
    "newsletter",
    "popup",
    "modal",
];
const BLOCK: [&str; 27] = [
    "p",
    "div",
    "section",
    "article",
    "main",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "ul",
    "ol",
    "tr",
    "table",
    "br",
    "blockquote",
    "pre",
    "dl",
    "dt",
    "dd",
    "figure",
    "figcaption",
    "caption",
    "form",
    "body",
];

struct Open {
    name: String,
    dropped: bool,
    main: bool,
    link: bool,
}

#[derive(Default)]
struct Out {
    all: String,
    main: String,
    line: String,
    linked: usize,
    in_main: bool,
}

impl Out {
    fn push(&mut self, text: &str, link: bool) {
        for (i, word) in text.split(char::is_whitespace).enumerate() {
            if (i > 0 || word.is_empty()) && !self.line.is_empty() && !self.line.ends_with(' ') {
                self.line.push(' ');
            }
            self.line.push_str(word);
            if link {
                self.linked += word.len();
            }
        }
    }

    fn end_line(&mut self) {
        let line = self.line.trim().trim_end_matches(" |");
        // A short line that is nearly all links is a menu, not prose.
        let menu = line.len() < 200 && self.linked * 10 > line.len() * 7;
        if !line.is_empty() && !menu {
            self.all.push_str(line);
            self.all.push('\n');
            if self.in_main {
                self.main.push_str(line);
                self.main.push('\n');
            }
        }
        self.line.clear();
        self.linked = 0;
    }
}

pub fn entities(s: &str) -> String {
    if !s.contains('&') {
        return s.to_string();
    }
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at..];
        let end = rest.bytes().take(12).position(|b| b == b';');
        let found = end.and_then(|end| {
            let name = &rest[1..end];
            let c = match name {
                "amp" => '&',
                "lt" => '<',
                "gt" => '>',
                "quot" => '"',
                "apos" => '\'',
                "nbsp" => '\u{a0}',
                "ndash" => '\u{2013}',
                "mdash" => '\u{2014}',
                "lsquo" => '\u{2018}',
                "rsquo" => '\u{2019}',
                "ldquo" => '\u{201c}',
                "rdquo" => '\u{201d}',
                "hellip" => '\u{2026}',
                "copy" => '\u{a9}',
                "reg" => '\u{ae}',
                "deg" => '\u{b0}',
                "euro" => '\u{20ac}',
                "pound" => '\u{a3}',
                "yen" => '\u{a5}',
                "cent" => '\u{a2}',
                "times" => '\u{d7}',
                "plusmn" => '\u{b1}',
                "middot" => '\u{b7}',
                "bull" => '\u{2022}',
                _ => {
                    let n = name.strip_prefix('#')?;
                    let code = match n.strip_prefix(['x', 'X']) {
                        Some(h) => u32::from_str_radix(h, 16).ok()?,
                        None => n.parse().ok()?,
                    };
                    char::from_u32(code)?
                }
            };
            Some((c, end + 1))
        });
        match found {
            Some((c, used)) => {
                out.push(c);
                rest = &rest[used..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// `name="value"` pairs of a tag, names lowercased, and the offset just past its `>`.
fn attributes(s: &str, mut i: usize) -> (Vec<(String, String)>, usize) {
    let b = s.as_bytes();
    let mut out = Vec::new();
    while i < b.len() {
        match b[i] {
            b'>' => return (out, i + 1),
            c if c.is_ascii_whitespace() || c == b'/' => i += 1,
            _ => {
                let start = i;
                i += 1;
                while i < b.len()
                    && !b[i].is_ascii_whitespace()
                    && !matches!(b[i], b'=' | b'>' | b'/')
                {
                    i += 1;
                }
                let name = s[start..i].to_ascii_lowercase();
                while i < b.len() && b[i].is_ascii_whitespace() {
                    i += 1;
                }
                let mut value = String::new();
                if i < b.len() && b[i] == b'=' {
                    i += 1;
                    while i < b.len() && b[i].is_ascii_whitespace() {
                        i += 1;
                    }
                    let quote = b.get(i).copied().filter(|q| matches!(q, b'"' | b'\''));
                    let from = i + usize::from(quote.is_some());
                    i = from;
                    while i < b.len()
                        && match quote {
                            Some(q) => b[i] != q,
                            None => !b[i].is_ascii_whitespace() && b[i] != b'>',
                        }
                    {
                        i += 1;
                    }
                    value = entities(&s[from..i]);
                    i += usize::from(quote.is_some() && i < b.len());
                }
                if out.len() < 64 {
                    out.push((name, value));
                }
            }
        }
    }
    (out, b.len())
}

/// Where `</name` next appears at or after `from`, any case.
fn closing(s: &str, from: usize, name: &str) -> usize {
    let b = s.as_bytes();
    let mut i = from;
    while let Some(at) = s[i..].find("</") {
        let start = i + at + 2;
        if b.len() >= start + name.len()
            && b[start..start + name.len()].eq_ignore_ascii_case(name.as_bytes())
        {
            return i + at;
        }
        i = start;
    }
    s.len()
}

/// Class and id selectors the page's own style sheets hide: `.x { display: none }`. Outside sheets are not fetched.
fn hidden_by_style(html: &str) -> Vec<String> {
    let low = html.to_ascii_lowercase();
    let mut out = vec![];
    for sheet in low.split("<style").skip(1) {
        let Some(sheet) = sheet.split_once('>').map(|s| s.1) else {
            continue;
        };
        let sheet = sheet.split("</style").next().unwrap_or("");
        for rule in sheet.split('}') {
            let Some((selectors, body)) = rule.rsplit_once('{') else {
                continue;
            };
            let body: String = body.chars().filter(|c| !c.is_whitespace()).collect();
            if !body.contains("display:none") && !body.contains("visibility:hidden") {
                continue;
            }
            let selectors = selectors.rsplit('{').next().unwrap_or("");
            out.extend(
                selectors
                    .split(',')
                    .map(str::trim)
                    .filter(|s| {
                        s.len() > 1
                            && s.starts_with(['.', '#'])
                            && s[1..]
                                .chars()
                                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'))
                    })
                    .map(String::from),
            );
        }
    }
    out
}

fn hidden(attrs: &[(String, String)], by_style: &[String]) -> bool {
    const UNSEEN: [&str; 4] = ["hidden", "sr-only", "visually-hidden", "d-none"];
    attrs.iter().any(|(k, v)| match k.as_str() {
        "class" => v.to_ascii_lowercase().split_whitespace().any(|c| {
            UNSEEN.contains(&c) || by_style.iter().any(|s| s.strip_prefix('.') == Some(c))
        }),
        "id" => by_style
            .iter()
            .any(|s| s.strip_prefix('#') == Some(v.to_ascii_lowercase().as_str())),
        "hidden" => true,
        "aria-hidden" => v.eq_ignore_ascii_case("true"),
        "style" => {
            let v: String = v
                .chars()
                .filter(|c| !c.is_whitespace())
                .collect::<String>()
                .to_ascii_lowercase();
            v.contains("display:none") || v.contains("visibility:hidden")
        }
        _ => false,
    })
}

fn day(value: &str) -> Option<String> {
    let v = value.trim().get(..10)?;
    chrono::NaiveDate::parse_from_str(v, "%Y-%m-%d")
        .ok()
        .map(|_| v.to_string())
}

pub fn extract(html: &str) -> Article {
    let b = html.as_bytes();
    let by_style = hidden_by_style(html);
    let mut out = Out::default();
    let mut stack: Vec<Open> = Vec::new();
    let (mut title, mut og_title, mut date, mut time) = (None, None, None, None);
    let mut i = 0;
    while i < b.len() {
        if b[i] != b'<' {
            let end = html[i..].find('<').map_or(b.len(), |p| i + p);
            if !stack.last().is_some_and(|o| o.dropped) {
                out.push(
                    &entities(&html[i..end]),
                    stack.last().is_some_and(|o| o.link),
                );
            }
            i = end;
            continue;
        }
        if html[i..].starts_with("<!--") {
            i = html[i + 4..].find("-->").map_or(b.len(), |p| i + 4 + p + 3);
            continue;
        }
        let close = b.get(i + 1) == Some(&b'/');
        let from = i + 1 + usize::from(close);
        if !b.get(from).is_some_and(u8::is_ascii_alphabetic) {
            if matches!(b.get(i + 1), Some(b'!' | b'?' | b'/')) {
                i = html[i..].find('>').map_or(b.len(), |p| i + p + 1);
            } else {
                out.push("<", false);
                i += 1;
            }
            continue;
        }
        let mut to = from;
        while to < b.len() && (b[to].is_ascii_alphanumeric() || matches!(b[to], b'-' | b':')) {
            to += 1;
        }
        let name = html[from..to].to_ascii_lowercase();
        let (attrs, after) = attributes(html, to);
        i = after;
        let block = BLOCK.contains(&name.as_str());
        if close {
            if let Some(at) = stack.iter().rposition(|o| o.name == name) {
                if block {
                    out.end_line();
                }
                stack.truncate(at);
                out.in_main = stack.last().is_some_and(|o| o.main);
            } else if name == "br" || name == "p" {
                out.end_line();
            }
            continue;
        }
        let attr = |k: &str| attrs.iter().find(|(a, _)| a == k).map(|(_, v)| v.as_str());
        if name == "meta" {
            let key = attr("property")
                .or_else(|| attr("name"))
                .or_else(|| attr("itemprop"))
                .unwrap_or("")
                .to_ascii_lowercase();
            let content = attr("content").unwrap_or("");
            match key.as_str() {
                "og:title" if !content.trim().is_empty() => {
                    og_title = Some(content.trim().to_string());
                }
                "article:published_time"
                | "datepublished"
                | "date"
                | "pubdate"
                | "publishdate"
                | "dc.date"
                | "dc.date.issued" => {
                    date = date.or_else(|| day(content));
                }
                _ => {}
            }
        }
        if name == "time" {
            time = time.or_else(|| attr("datetime").and_then(day));
        }
        if RAW.contains(&name.as_str()) {
            let end = closing(html, i, &name);
            let inner = &html[i..end];
            if name == "title" {
                title = title.or_else(|| {
                    let t = entities(inner)
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        .join(" ");
                    (!t.is_empty()).then_some(t)
                });
            } else if name == "script" && attr("type") == Some("application/ld+json") {
                date = date.or_else(|| {
                    let rest = &inner[inner.find("\"datePublished\"")? + 15..];
                    day(rest.trim_start_matches([' ', ':', '\n', '\r', '\t', '"']))
                });
            }
            i = html[end..].find('>').map_or(b.len(), |p| end + p + 1);
            continue;
        }
        // Elements that end by themselves when the next of their kind begins.
        if matches!(name.as_str(), "p" | "li" | "tr" | "td" | "th") {
            let fence: &[&str] = match name.as_str() {
                "li" => &["ul", "ol"],
                "tr" | "td" | "th" => &["table", "tr"],
                _ => &["div", "td", "li", "article", "section", "body"],
            };
            for k in (0..stack.len()).rev() {
                let open = stack[k].name.as_str();
                if open == name
                    || (matches!(name.as_str(), "td" | "th") && matches!(open, "td" | "th"))
                {
                    stack.truncate(k);
                    break;
                }
                if fence.contains(&open) {
                    break;
                }
            }
        }
        if block {
            out.end_line();
        } else if matches!(name.as_str(), "td" | "th") && !out.line.is_empty() {
            out.push(" | ", false);
        }
        if VOID.contains(&name.as_str()) || stack.len() >= MAX_DEPTH {
            continue;
        }
        let under = stack.last();
        let boiler = !matches!(name.as_str(), "html" | "body" | "article" | "main")
            && ["class", "id"].iter().any(|k| {
                attr(k).is_some_and(|v| {
                    v.split_whitespace()
                        .any(|t| BOILERPLATE.contains(&t.to_ascii_lowercase().as_str()))
                })
            });
        let open = Open {
            dropped: under.is_some_and(|o| o.dropped)
                || DROPPED.contains(&name.as_str())
                || boiler
                || hidden(&attrs, &by_style),
            main: under.is_some_and(|o| o.main) || matches!(name.as_str(), "article" | "main"),
            link: under.is_some_and(|o| o.link) || name == "a",
            name,
        };
        out.in_main = open.main;
        stack.push(open);
    }
    out.end_line();
    Article {
        text: if out.main.chars().count() >= 200 {
            out.main
        } else {
            out.all
        },
        title: og_title.or(title),
        date: date.or(time),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scripts_menus_comments_and_hidden_text_are_left_out() {
        let a = extract(
            "<html><head><title>Old &amp; new</title><meta property='article:published_time' content='2026-03-04T10:00:00Z'></head><body>\
             <nav><a href=/a>Home</a></nav><ul><li><a href=/b>Products</a></li></ul><!-- SECRET-COMMENT --><script>var x='<p>SCRIPT</p>';</script>\
             <p style='display: none'>HIDDEN-A</p><p hidden>HIDDEN-B</p><div aria-hidden=\"true\"><p>HIDDEN-C</p></div><div class=\"sidebar\">SIDE</div>\
             <p>The reserve bank kept the rate at 5.50% &mdash; unchanged.<p>A second <b>para</b>graph with a <a href=#>link</a> inside it.</p>\
             <table><tr><th>Item<th>Cost</tr><tr><td>Kiln</td><td>900</td></tr></table></body></html>",
        );
        assert_eq!(
            a.text,
            "The reserve bank kept the rate at 5.50% \u{2014} unchanged.\nA second paragraph with a link inside it.\nItem | Cost\nKiln | 900\n"
        );
        assert_eq!(a.title.as_deref(), Some("Old & new"));
        assert_eq!(a.date.as_deref(), Some("2026-03-04"));
    }

    #[test]
    fn text_a_style_sheet_hides_is_left_out() {
        let a = extract(
            "<html><head><style>.gone { display: none } #x{visibility:hidden}</style></head><body>\
             <p class=\"gone\">HIDDEN-ONE</p><p id=\"x\">HIDDEN-TWO</p><p class=\"sr-only\">HIDDEN-THREE</p>\
             <p>Shown to the reader.</p></body></html>",
        );
        assert_eq!(a.text, "Shown to the reader.\n");
    }

    #[test]
    fn broken_markup_does_not_panic() {
        for s in [
            "<",
            "</",
            "<a",
            "<p class='x",
            "a < b é <! <? <!-- open",
            "<script>never closed é",
            "<title>é</tit",
            "&#xffffffff; &é; &",
            "<meta name=date content='2026-é'>",
        ] {
            extract(s);
        }
        extract(&"<div>".repeat(100_000));
        extract(&"</div>".repeat(100_000));
    }
}
