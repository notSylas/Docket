//! The OOXML container read as untrusted input: a small zip reader (stored and deflate only) and a bounded XML tree.
//! Nothing outside the given bytes is ever opened; a document type declaration (the only way to define an entity) is
//! refused.

use std::collections::HashMap;
use std::io::Read;

use quick_xml::events::{BytesStart, Event};
use quick_xml::Reader;

use super::{refuse, Refusal};

pub(super) const MAX_FILE: usize = 64 << 20;
const MAX_ENTRIES: usize = 10_000;
const MAX_PART: usize = 32 << 20;
const MAX_INFLATED: usize = 96 << 20;
const MAX_DEPTH: usize = 64;
const MAX_NODES: usize = 1_200_000;

struct Entry {
    method: u16,
    crc: u32,
    packed: usize,
    size: usize,
    local: usize,
}

pub(super) struct Package<'a> {
    data: &'a [u8],
    entries: HashMap<String, Entry>,
    inflated: usize,
    nodes: usize,
}

fn u16_at(data: &[u8], at: usize) -> Result<u16, Refusal> {
    data.get(at..at + 2)
        .map(|b| u16::from_le_bytes([b[0], b[1]]))
        .ok_or_else(|| refuse("zip: truncated"))
}

fn u32_at(data: &[u8], at: usize) -> Result<u32, Refusal> {
    data.get(at..at + 4)
        .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
        .ok_or_else(|| refuse("zip: truncated"))
}

impl<'a> Package<'a> {
    pub fn open(data: &'a [u8]) -> Result<Self, Refusal> {
        if data.len() > MAX_FILE {
            return Err(refuse("file over the size limit"));
        }
        if !data.starts_with(b"PK\x03\x04") {
            return Err(refuse("not a zip package"));
        }
        let lowest = data.len().saturating_sub(22 + 0xFFFF);
        let end = (lowest..=data.len().saturating_sub(22))
            .rev()
            .find(|&at| data[at..].starts_with(b"PK\x05\x06"))
            .ok_or_else(|| refuse("zip: no central directory"))?;
        let count = u16_at(data, end + 10)? as usize;
        let mut at = u32_at(data, end + 16)? as usize;
        if count > MAX_ENTRIES || u16_at(data, end + 4)? != 0 || at == 0xFFFF_FFFF {
            return Err(refuse("zip: too many entries, zip64 or split archive"));
        }
        let mut entries = HashMap::new();
        for _ in 0..count {
            if u32_at(data, at)? != 0x0201_4b50 {
                return Err(refuse("zip: bad central directory"));
            }
            let flags = u16_at(data, at + 8)?;
            let entry = Entry {
                method: u16_at(data, at + 10)?,
                crc: u32_at(data, at + 16)?,
                packed: u32_at(data, at + 20)? as usize,
                size: u32_at(data, at + 24)? as usize,
                local: u32_at(data, at + 42)? as usize,
            };
            let name_len = u16_at(data, at + 28)? as usize;
            let skip = u16_at(data, at + 30)? as usize + u16_at(data, at + 32)? as usize;
            let name = data
                .get(at + 46..at + 46 + name_len)
                .and_then(|n| std::str::from_utf8(n).ok())
                .ok_or_else(|| refuse("zip: unreadable entry name"))?;
            if flags & 1 != 0 {
                return Err(refuse("zip: encrypted entry"));
            }
            if entries.insert(name.to_string(), entry).is_some() {
                return Err(refuse("zip: two entries with one name"));
            }
            at += 46 + name_len + skip;
        }
        Ok(Self {
            data,
            entries,
            inflated: 0,
            nodes: 0,
        })
    }

    pub fn has(&self, name: &str) -> bool {
        self.entries.contains_key(name)
    }

    fn bytes(&mut self, name: &str) -> Result<Vec<u8>, Refusal> {
        let entry = self
            .entries
            .get(name)
            .ok_or_else(|| refuse(format!("missing part {name}")))?;
        let budget = MAX_PART.min(MAX_INFLATED - self.inflated);
        if entry.size > budget {
            return Err(refuse("zip: unpacked size over the limit"));
        }
        let at = entry.local;
        if u32_at(self.data, at)? != 0x0403_4b50 {
            return Err(refuse("zip: bad local header"));
        }
        let start =
            at + 30 + u16_at(self.data, at + 26)? as usize + u16_at(self.data, at + 28)? as usize;
        let packed = self
            .data
            .get(start..start.saturating_add(entry.packed))
            .ok_or_else(|| refuse("zip: truncated entry"))?;
        let mut out = Vec::new();
        match entry.method {
            0 => out.extend_from_slice(packed),
            8 => {
                flate2::read::DeflateDecoder::new(packed)
                    .take(entry.size as u64 + 1)
                    .read_to_end(&mut out)
                    .map_err(|_| refuse("zip: damaged entry"))?;
            }
            _ => return Err(refuse("zip: unsupported compression")),
        }
        let mut crc = flate2::Crc::new();
        crc.update(&out);
        if out.len() != entry.size || crc.sum() != entry.crc {
            return Err(refuse(
                "zip: entry does not match its declared size or checksum",
            ));
        }
        self.inflated += out.len();
        Ok(out)
    }

    /// The part's root element.
    pub fn xml(&mut self, name: &str) -> Result<Node, Refusal> {
        let raw = self.bytes(name)?;
        let text = std::str::from_utf8(&raw).map_err(|_| refuse("XML that is not UTF-8"))?;
        let text = text.trim_start_matches('\u{feff}');
        // XML end-of-line handling: every CR LF or lone CR is one LF.
        let text = text.replace("\r\n", "\n").replace('\r', "\n");
        parse(&text, &mut self.nodes)
    }

    /// Relationships of `part` by id: (type, target part path), external targets left out.
    pub fn rels(&mut self, part: &str) -> Result<Vec<Rel>, Refusal> {
        let (dir, file) = part.rsplit_once('/').unwrap_or(("", part));
        let path = if dir.is_empty() {
            format!("_rels/{file}.rels")
        } else {
            format!("{dir}/_rels/{file}.rels")
        };
        if !self.has(&path) {
            return Ok(Vec::new());
        }
        let root = self.xml(&path)?;
        let mut out: Vec<Rel> = Vec::new();
        for node in root.children(Ns::Package, "Relationship") {
            let external = node.attr("TargetMode") == Some("External");
            let (Some(id), Some(kind), Some(target)) =
                (node.attr("Id"), node.attr("Type"), node.attr("Target"))
            else {
                return Err(refuse("incomplete relationship"));
            };
            out.push(Rel {
                id: id.to_string(),
                kind: kind.rsplit('/').next().unwrap_or("").to_string(),
                target: if external {
                    None
                } else {
                    Some(resolve(dir, target)?)
                },
            });
        }
        Ok(out)
    }
}

pub(super) struct Rel {
    pub id: String,
    /// The last segment of the relationship type, e.g. `worksheet`.
    pub kind: String,
    pub target: Option<String>,
}

fn resolve(dir: &str, target: &str) -> Result<String, Refusal> {
    let mut parts: Vec<&str> = if target.starts_with('/') {
        Vec::new()
    } else {
        dir.split('/').filter(|p| !p.is_empty()).collect()
    };
    for piece in target.split('/') {
        match piece {
            "" | "." => {}
            ".." => {
                parts
                    .pop()
                    .ok_or_else(|| refuse("relationship leaves the package"))?;
            }
            other => parts.push(other),
        }
    }
    Ok(parts.join("/"))
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Ns {
    None,
    Sheet,
    Relationships,
    Drawing,
    Presentation,
    Chart,
    Package,
    Compat,
    Other,
}

fn namespace(uri: &str) -> Ns {
    match uri {
        "http://schemas.openxmlformats.org/spreadsheetml/2006/main" => Ns::Sheet,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships" => Ns::Relationships,
        "http://schemas.openxmlformats.org/drawingml/2006/main" => Ns::Drawing,
        "http://schemas.openxmlformats.org/presentationml/2006/main" => Ns::Presentation,
        "http://schemas.openxmlformats.org/drawingml/2006/chart" => Ns::Chart,
        "http://schemas.openxmlformats.org/package/2006/relationships"
        | "http://schemas.openxmlformats.org/package/2006/content-types" => Ns::Package,
        "http://schemas.openxmlformats.org/markup-compatibility/2006" => Ns::Compat,
        _ => Ns::Other,
    }
}

pub(super) struct Node {
    pub ns: Ns,
    pub name: String,
    attrs: Vec<(Ns, String, String)>,
    pub kids: Vec<Node>,
    /// The element's own character data.
    pub text: String,
}

impl Node {
    pub fn is(&self, ns: Ns, name: &str) -> bool {
        self.ns == ns && self.name == name
    }
    /// An unqualified attribute.
    pub fn attr(&self, name: &str) -> Option<&str> {
        self.attr_ns(Ns::None, name)
    }
    pub fn attr_ns(&self, ns: Ns, name: &str) -> Option<&str> {
        self.attrs
            .iter()
            .find(|a| a.0 == ns && a.1 == name)
            .map(|a| a.2.as_str())
    }
    pub fn child(&self, ns: Ns, name: &str) -> Option<&Node> {
        self.kids.iter().find(|k| k.is(ns, name))
    }
    pub fn children<'s>(&'s self, ns: Ns, name: &'s str) -> impl Iterator<Item = &'s Node> + 's {
        self.kids.iter().filter(move |k| k.is(ns, name))
    }
    pub fn path(&self, steps: &[(Ns, &str)]) -> Option<&Node> {
        steps
            .iter()
            .try_fold(self, |node, (ns, name)| node.child(*ns, name))
    }
    /// Every descendant of that name, in document order.
    pub fn descendants<'s>(&'s self, ns: Ns, name: &str, out: &mut Vec<&'s Node>) {
        for kid in &self.kids {
            if kid.is(ns, name) {
                out.push(kid);
            }
            kid.descendants(ns, name, out);
        }
    }
    pub fn contains(&self, ns: Ns, name: &str) -> bool {
        self.kids
            .iter()
            .any(|k| k.is(ns, name) || k.contains(ns, name))
    }
}

fn legal(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\r' | ' '..='\u{d7ff}' | '\u{e000}'..='\u{fffd}' | '\u{10000}'..)
}

fn reference(name: &str) -> Result<char, Refusal> {
    let c = match name {
        "amp" => Some('&'),
        "lt" => Some('<'),
        "gt" => Some('>'),
        "quot" => Some('"'),
        "apos" => Some('\''),
        _ => match name.strip_prefix("#x") {
            Some(hex) => u32::from_str_radix(hex, 16).ok().and_then(char::from_u32),
            None => name
                .strip_prefix('#')
                .and_then(|d| d.parse().ok())
                .and_then(char::from_u32),
        },
    };
    c.filter(|c| legal(*c))
        .ok_or_else(|| refuse("XML entity that is not predefined"))
}

fn attribute(raw: &str) -> Result<String, Refusal> {
    // Literal white space in an attribute becomes a space; referenced white space stays.
    let raw = raw.replace(['\t', '\n'], " ");
    let mut out = String::with_capacity(raw.len());
    let mut rest = raw.as_str();
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        let end = rest[at..].find(';').ok_or_else(|| refuse("damaged XML"))?;
        out.push(reference(&rest[at + 1..at + end])?);
        rest = &rest[at + end + 1..];
    }
    out.push_str(rest);
    Ok(out)
}

fn element(start: &BytesStart, scopes: &mut Vec<(String, Ns)>) -> Result<Node, Refusal> {
    let damaged = || refuse("damaged XML");
    let mut plain = Vec::new();
    for attr in start.attributes() {
        let attr = attr.map_err(|_| damaged())?;
        let key = std::str::from_utf8(attr.key.as_ref()).map_err(|_| damaged())?;
        let value = attribute(std::str::from_utf8(&attr.value).map_err(|_| damaged())?)?;
        if key == "xmlns" {
            scopes.push((String::new(), namespace(&value)));
        } else if let Some(prefix) = key.strip_prefix("xmlns:") {
            scopes.push((prefix.to_string(), namespace(&value)));
        } else {
            plain.push((key.to_string(), value));
        }
        if scopes.len() > 256 || plain.len() > 256 {
            return Err(refuse("XML with too many attributes"));
        }
    }
    let lookup = |prefix: &str| scopes.iter().rev().find(|s| s.0 == prefix).map(|s| s.1);
    let name = std::str::from_utf8(start.name().into_inner()).map_err(|_| damaged())?;
    let (prefix, local) = name.split_once(':').unwrap_or(("", name));
    let ns = lookup(prefix).unwrap_or(if prefix.is_empty() {
        Ns::None
    } else {
        Ns::Other
    });
    let attrs = plain
        .into_iter()
        .map(|(key, value)| match key.split_once(':') {
            Some((p, l)) => (lookup(p).unwrap_or(Ns::Other), l.to_string(), value),
            None => (Ns::None, key, value),
        })
        .collect();
    Ok(Node {
        ns,
        name: local.to_string(),
        attrs,
        kids: Vec::new(),
        text: String::new(),
    })
}

fn parse(text: &str, nodes: &mut usize) -> Result<Node, Refusal> {
    let damaged = || refuse("damaged XML");
    let mut reader = Reader::from_str(text);
    let mut stack: Vec<(Node, usize)> = Vec::new();
    let mut scopes: Vec<(String, Ns)> = Vec::new();
    let mut root: Option<Node> = None;
    loop {
        let event = reader.read_event().map_err(|_| damaged())?;
        let empty = matches!(event, Event::Empty(_));
        match event {
            Event::Start(start) | Event::Empty(start) => {
                *nodes += 1;
                if *nodes > MAX_NODES || stack.len() >= MAX_DEPTH || root.is_some() {
                    return Err(refuse("XML over the depth or element limit"));
                }
                let mark = scopes.len();
                let node = element(&start, &mut scopes)?;
                stack.push((node, mark));
                if empty {
                    close(&mut stack, &mut scopes, &mut root)?;
                }
            }
            Event::End(_) => close(&mut stack, &mut scopes, &mut root)?,
            Event::Text(t) => {
                let t = std::str::from_utf8(&t).map_err(|_| damaged())?;
                if !t.chars().all(legal) {
                    return Err(damaged());
                }
                if let Some(top) = stack.last_mut() {
                    top.0.text.push_str(t);
                }
            }
            Event::CData(t) => {
                let t = std::str::from_utf8(&t).map_err(|_| damaged())?;
                stack.last_mut().ok_or_else(damaged)?.0.text.push_str(t);
            }
            Event::GeneralRef(r) => {
                let name = std::str::from_utf8(&r).map_err(|_| damaged())?;
                let c = reference(name)?;
                stack.last_mut().ok_or_else(damaged)?.0.text.push(c);
            }
            Event::DocType(_) => return Err(refuse("XML with a document type declaration")),
            Event::Decl(decl) => {
                if let Some(encoding) = decl.encoding() {
                    let encoding = encoding.map_err(|_| damaged())?;
                    if !encoding.eq_ignore_ascii_case(b"utf-8") {
                        return Err(refuse("XML that is not UTF-8"));
                    }
                }
            }
            Event::Comment(_) | Event::PI(_) => {}
            Event::Eof => break,
        }
    }
    match root {
        Some(root) if stack.is_empty() => Ok(root),
        _ => Err(damaged()),
    }
}

fn close(
    stack: &mut Vec<(Node, usize)>,
    scopes: &mut Vec<(String, Ns)>,
    root: &mut Option<Node>,
) -> Result<(), Refusal> {
    let (node, mark) = stack.pop().ok_or_else(|| refuse("damaged XML"))?;
    scopes.truncate(mark);
    match stack.last_mut() {
        Some(parent) => parent.0.kids.push(node),
        None => *root = Some(node),
    }
    Ok(())
}
