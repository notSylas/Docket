//! "That policy", "the newer one": which documents the conversation was about. The history is the caller's own text, so
//! it can only narrow a turn that names no file itself, and only to versions readable now. Newer and older are read from
//! the recorded replacements alone, never guessed from names or dates.

use super::context::{refuse, Focus, UNAVAILABLE};
use super::publish::showable;
use super::publish::text::{find_all, re};
use super::respond::{Outcome, Reply};
use docket_core::query::{Boundary, DocumentName, Knowledge, QueryError, VersionRecord};
use docket_knowledge::naming::named_files;
use docket_proto::api::Turn;
use std::collections::BTreeSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Age {
    Newer,
    Older,
}

/// A phrase that points at a document of an earlier turn.
#[derive(Debug, PartialEq, Eq)]
struct Reference {
    /// The kind of document named ("policy"), when it can tell several apart.
    noun: Option<String>,
    age: Option<Age>,
    /// "the second one": the position among the files the discussed turn cited.
    position: Option<usize>,
}

fn reference(question: &str) -> Option<Reference> {
    let noun = |found: &str| {
        let word = found.to_lowercase();
        (!matches!(word.as_str(), "one" | "version" | "document" | "file")).then_some(word)
    };
    let aged = re!(
        r"(?i)\bthe\s+(newer|newest|latest|older|oldest|earlier|previous)\s+(one|version|policy|document|file|report|contract|agreement|memo|handbook)\b"
    );
    if let Ok(Some(found)) = aged.captures(question) {
        let age = match found[1].to_lowercase().as_str() {
            "newer" | "newest" | "latest" => Age::Newer,
            _ => Age::Older,
        };
        return Some(Reference {
            noun: noun(&found[2]),
            age: Some(age),
            position: None,
        });
    }
    let ordinal = re!(
        r"(?i)\bthe\s+(first|second|third|fourth|fifth)\s+(one|document|file|policy|report|contract|agreement|memo|handbook)\b"
    );
    if let Ok(Some(found)) = ordinal.captures(question) {
        let position = match found[1].to_lowercase().as_str() {
            "first" => 0,
            "second" => 1,
            "third" => 2,
            "fourth" => 3,
            _ => 4,
        };
        return Some(Reference {
            noun: None,
            age: None,
            position: Some(position),
        });
    }
    // nouns that name a kind of file; "that date" or "that amount" do not point at a document
    let same = re!(concat!(
        r"(?i)\b(?:that|this|the\s+same)\s+(policy|document|file|report|contract|agreement|memo|handbook|spreadsheet",
        r"|workbook|deck|manual|invoice|guide|letter|presentation|minutes|proposal|statement|receipt|certificate",
        r"|brochure|paper|article|email|slides|notes|agenda|summary|budget|quote|quotation|checklist|procedure)\b",
    ));
    let found = same.captures(question).ok().flatten()?;
    Some(Reference {
        noun: noun(&found[1]),
        age: None,
        position: None,
    })
}

/// The citation tags of the latest turn that printed any, in order: `(file name lower-cased, chunk id prefix)`.
fn last_cited(history: &[Turn]) -> Vec<(String, String)> {
    let tag = re!(r"\[[^\[\]]+? #[^\[\]# ]+\]");
    for turn in history.iter().rev() {
        let cited: Vec<(String, String)> = find_all(tag, &turn.answer)
            .filter_map(|t| t[1..t.len() - 1].rsplit_once(" #"))
            .map(|(name, id)| (name.to_lowercase(), id.to_string()))
            .collect();
        if !cited.is_empty() {
            return cited;
        }
    }
    vec![]
}

/// Lower-cased file names of the latest turn that was about any: cited in its answer, or named in its question.
fn last_discussed(history: &[Turn], files: &[DocumentName], gone: &[String]) -> BTreeSet<String> {
    let eligible: Vec<&str> = files.iter().map(|f| f.name.as_str()).collect();
    let ineligible: Vec<&str> = gone.iter().map(String::as_str).collect();
    let tag = re!(r"\[[^\[\]]+? #[^\[\]# ]+\]");
    for turn in history.iter().rev() {
        let mut names: BTreeSet<String> = find_all(tag, &turn.answer)
            .filter_map(|t| t[1..].rsplit_once(" #"))
            .map(|(name, _)| name.to_lowercase())
            .collect();
        let named = named_files(&turn.question, &eligible, &ineligible);
        names.extend(named.available);
        names.extend(named.unavailable);
        names.extend(named.single);
        if !names.is_empty() {
            return names;
        }
    }
    BTreeSet::new()
}

/// The versions one recorded replacement step newer or older than `from`, followed to the newest when asked for it.
/// An amendment is a step newer but replaces nothing: what it amends is still needed to read it.
fn related(
    from: &BTreeSet<String>,
    records: &[VersionRecord],
    amendments: &[(String, String)],
    age: Age,
) -> BTreeSet<String> {
    let amends = |new: &String, old: &String| amendments.iter().any(|(a, b)| a == new && b == old);
    match age {
        Age::Older => records
            .iter()
            .filter(|r| from.contains(&r.version_id))
            .flat_map(|r| r.replaces.iter().cloned())
            .filter(|v| records.iter().any(|r| r.version_id == *v))
            .collect(),
        Age::Newer => {
            let mut reached = from.clone();
            loop {
                let more: Vec<String> = records
                    .iter()
                    .filter(|r| !reached.contains(&r.version_id))
                    .filter(|r| r.replaces.iter().any(|v| reached.contains(v)))
                    .map(|r| r.version_id.clone())
                    .collect();
                if more.is_empty() {
                    break;
                }
                reached.extend(more);
            }
            let replaced: BTreeSet<&String> = records
                .iter()
                .filter(|r| reached.contains(&r.version_id))
                .flat_map(|r| r.replaces.iter().filter(|old| !amends(&r.version_id, old)))
                .collect();
            // without any recorded replacement there is no "newer" one
            let amended = amendments
                .iter()
                .any(|(a, b)| reached.contains(a) && reached.contains(b));
            if !replaced.iter().any(|v| reached.contains(*v)) && !amended {
                return BTreeSet::new();
            }
            reached
                .iter()
                .filter(|v| !replaced.contains(v))
                .cloned()
                .collect()
        }
    }
}

fn which(names: &BTreeSet<&str>) -> Box<Reply> {
    let listed = names.iter().copied().collect::<Vec<_>>().join(", ");
    let text = format!("Which document do you mean: {listed}? Name it in the question.");
    Box::new(Reply::abstain(
        if showable(&text) {
            text
        } else {
            "Name the file you mean in the question.".to_string()
        },
        Outcome::ClarificationRequired,
    ))
}

/// The focus narrowed to the document an earlier turn was about, or the reply that says why it cannot be.
pub async fn resolve(
    knowledge: &dyn Knowledge,
    question: &str,
    history: &[Turn],
    focus: Focus,
) -> Result<Result<Focus, Box<Reply>>, QueryError> {
    // a file named in this question, or a selection by hand, already says which
    if history.is_empty() || !focus.documents.is_empty() {
        return Ok(Ok(focus));
    }
    let Some(reference) = reference(question) else {
        return Ok(Ok(focus));
    };
    let files = knowledge.names(&focus.boundary).await?;
    let gone = knowledge.unavailable_names().await?;
    let cited = last_cited(history);
    let mut discussed = last_discussed(history, &files, &gone);
    if let Some(position) = reference.position {
        let mut in_order: Vec<&String> = vec![];
        for (name, _) in &cited {
            if !in_order.contains(&name) {
                in_order.push(name);
            }
        }
        // only a turn that cited several files gives "the second one" a meaning
        let Some(name) = in_order.get(position).filter(|_| in_order.len() > 1) else {
            return Ok(Ok(focus));
        };
        discussed = BTreeSet::from([(*name).clone()]);
    }
    if discussed.is_empty() {
        return Ok(Ok(focus));
    }
    let held: Vec<&DocumentName> = files
        .iter()
        .filter(|f| discussed.contains(&f.name.to_lowercase()))
        .collect();
    let readable: BTreeSet<String> = held.iter().map(|f| f.name.to_lowercase()).collect();
    // A tag names the very passage cited, so the version then read is known even after a rename or a replacement.
    let prefixes: Vec<String> = cited
        .iter()
        .filter(|(name, _)| discussed.contains(name))
        .map(|(_, id)| id.clone())
        .collect();
    let exact: BTreeSet<String> = knowledge
        .cited_versions(&prefixes)
        .await?
        .into_iter()
        .map(|c| c.version_id)
        .collect();
    if exact
        .iter()
        .any(|v| !focus.boundary.version_ids.contains(v))
    {
        return Ok(Err(Box::new(
            Reply::abstain(
                "The document discussed has since been replaced or removed, so no other version was read in its \
place. Name the file to read it as it is now.",
                Outcome::InsufficientEvidence,
            )
            .because("SOURCE_UNAVAILABLE"),
        )));
    }
    let mut versions: BTreeSet<String> = if exact.is_empty() {
        if readable.len() < discussed.len() {
            return Ok(refuse(UNAVAILABLE, "SOURCE_UNAVAILABLE").map(|_: ()| focus));
        }
        held.iter().map(|f| f.version_id.clone()).collect()
    } else {
        exact
    };
    if let Some(age) = reference.age {
        let records = knowledge
            .version_records(&focus.boundary.version_ids)
            .await?;
        let amendments = knowledge.amendments(&focus.boundary.version_ids).await?;
        versions = related(&versions, &records, &amendments, age);
    }
    let name_of = |version: &String| {
        files
            .iter()
            .find(|f| f.version_id == *version)
            .map(|f| f.name.as_str())
    };
    let mut names: BTreeSet<&str> = versions.iter().filter_map(name_of).collect();
    if names.len() > 1 {
        if let Some(noun) = &reference.noun {
            let of_kind: BTreeSet<&str> = names
                .iter()
                .copied()
                .filter(|n| n.to_lowercase().contains(noun.as_str()))
                .collect();
            if of_kind.len() == 1 {
                names = of_kind;
                versions.retain(|v| name_of(v).is_some_and(|n| names.contains(n)));
            }
        }
    }
    if names.is_empty() {
        return Ok(Err(Box::new(Reply::abstain(
            "No newer or older version of the document discussed is recorded, so none was chosen. Name the file you mean.",
            Outcome::ClarificationRequired,
        ))));
    }
    // one name over different content is not one document
    let contents: BTreeSet<&str> = files
        .iter()
        .filter(|f| versions.contains(&f.version_id))
        .map(|f| f.content_hash.as_str())
        .collect();
    // a document and its amendment are read together
    let amended = !knowledge
        .amendments(&versions.iter().cloned().collect::<Vec<_>>())
        .await?
        .is_empty()
        && reference.age == Some(Age::Newer);
    if !amended && (names.len() > 1 || (reference.age.is_none() && contents.len() > 1)) {
        return Ok(Err(which(&names)));
    }
    let inside: Vec<String> = versions.into_iter().collect();
    Ok(Ok(Focus {
        boundary: Boundary {
            version_ids: inside.clone(),
        },
        groups: vec![],
        documents: inside,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use docket_core::query::{Cited, Passage, Pending, ScopeRequest, Table, TableInfo};

    #[test]
    fn the_phrase_and_the_recorded_order_decide_what_is_meant() {
        assert_eq!(
            reference("And what does that policy say about fines?"),
            Some(Reference {
                noun: Some("policy".into()),
                age: None,
                position: None
            })
        );
        assert_eq!(
            reference("What about the newer one?").and_then(|r| r.age),
            Some(Age::Newer)
        );
        assert_eq!(reference("Which policy covers that?"), None);
        assert_eq!(reference("When is that date?"), None);
        assert_eq!(
            reference("What does that invoice total?").and_then(|r| r.noun),
            Some("invoice".into())
        );
        assert_eq!(
            reference("And the second one?").and_then(|r| r.position),
            Some(1)
        );
        let record = |version: &str, replaces: &[&str]| VersionRecord {
            version_id: version.into(),
            replaces: replaces.iter().map(|v| v.to_string()).collect(),
            ..VersionRecord::default()
        };
        let chain = [record("a", &[]), record("b", &["a"]), record("c", &["b"])];
        let from = |v: &str| BTreeSet::from([v.to_string()]);
        assert_eq!(related(&from("a"), &chain, &[], Age::Newer), from("c"));
        assert_eq!(related(&from("c"), &chain, &[], Age::Older), from("b"));
        assert!(related(&from("a"), &[record("a", &[])], &[], Age::Newer).is_empty());
        // an amendment is read with what it amends
        let amended = [record("a", &[]), record("b", &["a"])];
        assert_eq!(
            related(
                &BTreeSet::from(["a".to_string()]),
                &amended,
                &[("b".into(), "a".into())],
                Age::Newer
            ),
            BTreeSet::from(["a".to_string(), "b".to_string()])
        );
    }

    /// Two files, the second recorded as replacing the first.
    struct Files(Vec<&'static str>);

    impl Knowledge for Files {
        fn boundary<'a>(&'a self, _scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
            Box::pin(async { Ok(Boundary::default()) })
        }
        fn search<'a>(
            &'a self,
            _question: &'a str,
            _vector: Option<&'a [f32]>,
            _boundary: &'a Boundary,
            _limit: usize,
        ) -> Pending<'a, Vec<Passage>> {
            Box::pin(async { Ok(vec![]) })
        }
        fn tables<'a>(&'a self, _boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
            Box::pin(async { Ok(vec![]) })
        }
        fn table<'a>(&'a self, _id: &'a str, _boundary: &'a Boundary) -> Pending<'a, Table> {
            Box::pin(async { Err(QueryError::Unauthorized) })
        }
        fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
            Box::pin(async {
                Ok(self
                    .0
                    .iter()
                    .filter(|v| boundary.version_ids.iter().any(|b| b == *v))
                    .map(|v| DocumentName {
                        version_id: v.to_string(),
                        source_id: "s1".into(),
                        content_hash: v.to_string(),
                        name: format!("leave policy {v}.txt"),
                    })
                    .collect())
            })
        }
        fn version_records<'a>(&'a self, ids: &'a [String]) -> Pending<'a, Vec<VersionRecord>> {
            Box::pin(async {
                Ok(ids
                    .iter()
                    .map(|id| VersionRecord {
                        version_id: id.clone(),
                        replaces: if id == "v2" {
                            vec!["v1".into()]
                        } else {
                            vec![]
                        },
                        ..VersionRecord::default()
                    })
                    .collect())
            })
        }
    }

    /// `Files`, where the tag `#chk_00000009` was printed from a version that has since been replaced.
    struct Replaced(Files);

    impl Knowledge for Replaced {
        fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
            self.0.boundary(scope)
        }
        fn search<'a>(
            &'a self,
            question: &'a str,
            vector: Option<&'a [f32]>,
            boundary: &'a Boundary,
            limit: usize,
        ) -> Pending<'a, Vec<Passage>> {
            self.0.search(question, vector, boundary, limit)
        }
        fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
            self.0.tables(boundary)
        }
        fn table<'a>(&'a self, id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
            self.0.table(id, boundary)
        }
        fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
            self.0.names(boundary)
        }
        fn cited_versions<'a>(&'a self, prefixes: &'a [String]) -> Pending<'a, Vec<Cited>> {
            Box::pin(async {
                Ok(prefixes
                    .iter()
                    .map(|p| Cited {
                        prefix: p.clone(),
                        version_id: "v0".into(),
                    })
                    .collect())
            })
        }
    }

    #[tokio::test]
    async fn a_replaced_document_is_not_silently_swapped_for_its_successor() {
        let library = Replaced(Files(vec!["v1"]));
        let focus = Focus {
            boundary: Boundary {
                version_ids: vec!["v1".into()],
            },
            ..Focus::default()
        };
        // the file of the same name is readable, but it is not the version the answer was read from
        let history = [Turn {
            question: "How many days of leave?".into(),
            answer: "20 days. [leave policy v1.txt #chk_00000009]".into(),
        }];
        let found = resolve(
            &library,
            "Does that policy cover sickness?",
            &history,
            focus,
        )
        .await;
        let reply = found.unwrap().unwrap_err();
        assert!(
            reply.answer.contains("replaced or removed"),
            "{}",
            reply.answer
        );
        assert!(reply.citations.is_empty());
    }

    #[tokio::test]
    async fn a_follow_up_reads_only_the_document_meant_and_only_while_it_is_readable() {
        let library = Files(vec!["v1", "v2"]);
        let focus = |versions: &[&str]| Focus {
            boundary: Boundary {
                version_ids: versions.iter().map(|v| v.to_string()).collect(),
            },
            ..Focus::default()
        };
        let history = [Turn {
            question: "How many days of leave?".into(),
            answer: "20 days. [leave policy v1.txt #abc]".into(),
        }];
        let ask = |question, focus| resolve(&library, question, &history, focus);
        let narrowed = |found: Result<Focus, Box<Reply>>| found.unwrap().boundary.version_ids;
        let both = ["v1", "v2"];
        let found = ask("Does that policy cover sickness?", focus(&both)).await;
        assert_eq!(narrowed(found.unwrap()), ["v1"]);
        let found = ask("What does the newer one say?", focus(&both)).await;
        assert_eq!(narrowed(found.unwrap()), ["v2"]);
        let found = ask("How many days of leave?", focus(&both)).await;
        assert_eq!(narrowed(found.unwrap()), both);
        // removed since that answer: the old answer is no way back to it
        let refused = ask("Does that policy cover sickness?", focus(&["v2"])).await;
        let reply = refused.unwrap().unwrap_err();
        assert_eq!(reply.abstention_reason, Some("SOURCE_UNAVAILABLE"));
    }
}
