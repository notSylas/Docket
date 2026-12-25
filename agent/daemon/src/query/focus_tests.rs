//! Which documents a question searches, and that every required one is in the evidence.

use super::context::{focus, Focus};
use super::fakes::{passage, Library, Script};
use super::respond::Reply;
use super::retrieve::{self, TOP_K};
use docket_core::query::*;

struct Named {
    library: Library,
    names: Vec<DocumentName>,
    unavailable: Vec<String>,
}

impl Knowledge for Named {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        self.library.boundary(scope)
    }
    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        self.library.search(question, vector, boundary, limit)
    }
    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        self.library.tables(boundary)
    }
    fn table<'a>(&'a self, id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
        self.library.table(id, boundary)
    }
    fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
        let found = self
            .names
            .iter()
            .filter(|n| boundary.version_ids.contains(&n.version_id))
            .cloned()
            .collect();
        Box::pin(async { Ok(found) })
    }
    fn unavailable_names(&self) -> Pending<'_, Vec<String>> {
        Box::pin(async { Ok(self.unavailable.clone()) })
    }
}

fn name(version: &str, file: &str) -> DocumentName {
    DocumentName {
        version_id: version.into(),
        source_id: version.into(),
        content_hash: version.into(),
        name: file.into(),
    }
}

/// `long-report.txt` outranks everything else with a full page of passages.
fn library() -> Named {
    let mut passages: Vec<Passage> = (0..TOP_K)
        .map(|i| passage(&format!("a{i}"), "va", "Long report text."))
        .collect();
    passages.push(passage("b1", "vb", "Access policy text."));
    passages.push(passage("c1", "vc", "Archive policy text."));
    Named {
        library: Library::with(passages),
        names: vec![
            name("va", "long-report.txt"),
            name("vb", "access-policy.txt"),
            name("vc", "archive-policy.txt"),
        ],
        unavailable: vec!["retired-policy.txt".into()],
    }
}

async fn focused(question: &str) -> Result<Focus, Box<Reply>> {
    let library = library();
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    focus(&library, &ScopeRequest::All, question, None, &boundary)
        .await
        .unwrap()
}

#[tokio::test]
async fn named_files_narrow_the_search_and_each_is_represented() {
    let question = "Compare access-policy.txt with archive-policy.txt and long-report.txt";
    let focus = focused(question).await.unwrap();
    assert_eq!(focus.groups.len(), 3);
    let found = retrieve::search(&library(), &Script::default(), question, None, &focus)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(found.len(), TOP_K);
    let first: Vec<&str> = found[..3].iter().map(|p| p.version_id.as_str()).collect();
    for version in ["va", "vb", "vc"] {
        assert!(first.contains(&version), "{first:?}");
    }

    let one = focused("What does access-policy.txt say?").await.unwrap();
    assert_eq!(one.boundary.version_ids, ["vb"]);
}

#[tokio::test]
async fn an_unavailable_file_is_never_left_out_silently() {
    for question in [
        "What does retired-policy.txt say?",
        "Compare access-policy.txt with retired-policy.txt",
    ] {
        let refused = focused(question).await.unwrap_err();
        assert!(refused.abstained, "{question}");
        assert_eq!(refused.abstention_reason, Some("SOURCE_UNAVAILABLE"));
    }
}

#[tokio::test]
async fn a_required_document_with_nothing_to_offer_stops_the_comparison() {
    let library = library();
    let focus = Focus {
        boundary: library.boundary(&ScopeRequest::All).await.unwrap(),
        groups: vec![vec!["va".into()], vec!["empty".into()]],
        documents: vec![],
    };
    let found = retrieve::search(&library, &Script::default(), "Compare them", None, &focus)
        .await
        .unwrap();
    assert!(found.is_none());
}

/// What `question` (and its rewrite) searches among `files`, of which only `allowed` are in the boundary.
async fn focus_over(
    files: Vec<DocumentName>,
    allowed: &[&str],
    question: &str,
    rewrite: Option<&str>,
) -> Result<Focus, Box<Reply>> {
    let library = Named {
        library: Library::with(
            files
                .iter()
                .map(|f| passage(&f.version_id, &f.version_id, "text"))
                .collect(),
        ),
        names: files,
        unavailable: vec![],
    };
    let boundary = Boundary {
        version_ids: allowed.iter().map(|v| v.to_string()).collect(),
    };
    focus(
        &library,
        // a folder source, so that names outside the boundary are still known
        &ScopeRequest::Source("s1".into()),
        question,
        rewrite,
        &boundary,
    )
    .await
    .unwrap()
}

#[tokio::test]
async fn two_files_of_one_name_in_one_source_are_not_searched_as_one() {
    let mut files = vec![
        name("v1", "annual-report.pdf"),
        name("v2", "annual-report.pdf"),
    ];
    for file in &mut files {
        file.source_id = "s1".into();
    }
    let refused = focus_over(
        files,
        &["v1", "v2"],
        "What does annual-report.pdf say?",
        None,
    )
    .await
    .unwrap_err();
    assert!(
        refused.answer.contains("Several different files"),
        "{}",
        refused.answer
    );
}

#[tokio::test]
async fn a_comparison_keeps_every_side_and_the_persons_own_names_win() {
    let files = || {
        vec![
            name("va", "access-policy.txt"),
            name("vb", "archive-policy.txt"),
        ]
    };
    let compare = "Compare access-policy.txt with archive-policy.txt";
    let refused = focus_over(files(), &["va"], compare, None)
        .await
        .unwrap_err();
    assert!(
        refused.answer.contains("Not every file"),
        "{}",
        refused.answer
    );
    // a rewrite that invents a file name does not veto the one the person named
    let asked = "What does access-policy.txt say?";
    let invented = Some("what \"access-rules-2024.txt\" says");
    let found = focus_over(files(), &["va", "vb"], asked, invented).await;
    assert_eq!(found.unwrap().boundary.version_ids, ["va"]);
    // a typo is named as one, with the file it is closest to
    let typo = "What does \"acces-policy.txt\" say?";
    let refused = focus_over(files(), &["va", "vb"], typo, None)
        .await
        .unwrap_err();
    assert!(
        refused.answer.contains("No file named acces-policy.txt")
            && refused.answer.contains("Did you mean access-policy.txt"),
        "{}",
        refused.answer
    );
}
