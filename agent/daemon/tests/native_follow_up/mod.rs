//! A06: kernel turns over the daemon's own document engine, with a stand-in model on both sides and a table in memory.

use super::*;
use docket_core::query::{Row, Table, TableInfo};
use docketd::query::{NativeQuery, QueryExecution};

#[path = "../../src/query/fakes.rs"]
#[allow(dead_code)]
pub(super) mod fakes;

const MONTHS: [&str; 7] = [
    "January", "February", "March", "April", "May", "June", "July",
];

fn sales() -> Table {
    let north = [10, 20, 31, 40, 50, 60, 900];
    let south = [1, 2, 7, 4, 5, 6, 800];
    let rows = MONTHS
        .iter()
        .enumerate()
        .map(|(i, month)| Row {
            row_id: format!("r{i}"),
            chunk_id: Some(format!("r{i}")),
            cells: vec![
                month.to_string(),
                north[i].to_string(),
                south[i].to_string(),
            ],
            cell_chunk_ids: vec![],
        })
        .collect::<Vec<_>>();
    Table {
        info: TableInfo {
            table_id: "t1".into(),
            version_id: "v1".into(),
            source_id: "s1".into(),
            source_name: "sales.csv".into(),
            name: "sales".into(),
            columns: ["Month", "North", "South"].map(String::from).to_vec(),
            row_count: MONTHS.len(),
            terms: Default::default(),
        },
        rows,
        plain_spreadsheet: true,
        file: None,
    }
}

/// The kernel planner is the World's stand-in server; the engine's model is `replies`.
async fn start(replies: &[&str]) -> (World, Arc<fakes::Script>) {
    let w = World::start().await;
    let mut library = fakes::Library {
        versions: std::sync::Mutex::new(vec!["v1".into()]),
        ..Default::default()
    };
    library.tables.push(sales());
    let model = Arc::new(fakes::Script::saying(replies));
    let execution = QueryExecution::Native(Box::new(NativeQuery {
        knowledge: Some(Arc::new(library)),
        model: model.clone(),
        search_first: false,
        document_first: false,
        unverified_calc: false,
    }));
    let World {
        dir,
        script,
        make,
        _stop,
        ..
    } = w;
    drop(_stop);
    let (cfg, kernel) = make();
    tokio::time::sleep(Duration::from_millis(100)).await;
    let _ = std::fs::remove_file(&cfg.socket);
    let w = World::boot(dir, script, make, cfg, kernel, Some(execution)).await;
    (w, model)
}

fn text(r: &Value) -> String {
    r["turn"]["answer"].as_str().unwrap_or_default().to_string()
}

async fn ask(w: &World, question: &str) -> String {
    w.will(ask_doc(question));
    let r = w.say("f1", question).await;
    text(&r)
}

#[tokio::test(flavor = "multi_thread")]
async fn a_first_half_follow_up_is_computed_for_the_earlier_row_and_never_alone() {
    let (w, model) = start(&["What was the total for North for the first half?"]).await;
    let first = ask(&w, "What was North in March?").await;
    assert!(first.contains("31"), "{first}");
    let second = ask(&w, "And the total for the first half?").await;
    assert!(second.contains("211"), "{second}");
    assert!(
        !second.contains("follows") && second.contains("Read as"),
        "{second}"
    );
    let rewrite = model.prompts.lock().unwrap()[0].clone();
    assert!(
        rewrite.contains("What was North in March?")
            && rewrite.contains("Latest question: And the total for the first half?"),
        "{rewrite}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_the_model_cannot_reword_is_asked_back_not_computed() {
    // no rewrite: the stand-in has nothing to say
    let (w, _) = start(&[]).await;
    ask(&w, "What was North in March?").await;
    let second = ask(&w, "And the total for the first half?").await;
    // neither North's first half nor any total over the whole table
    assert!(
        !second.contains("211") && !second.contains("1111"),
        "{second}"
    );
    assert!(!second.contains("825"), "{second}");
    assert!(second.contains("ask it in full"), "{second}");
}

#[tokio::test(flavor = "multi_thread")]
async fn and_for_the_south_is_read_with_the_earlier_question() {
    let (w, model) = start(&["What was South in March?"]).await;
    ask(&w, "What was North in March?").await;
    let second = ask(&w, "and for the South?").await;
    assert!(second.contains('7') && !second.contains("31"), "{second}");
    assert_eq!(
        model.prompts.lock().unwrap().len(),
        1,
        "history reached the engine's rewrite"
    );
}
