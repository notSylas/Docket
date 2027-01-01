//! M11: encryption at rest, meaning-based recall, preferences, narrower forgetting and the scheduled report, against a
//! real daemon.

use super::*;

/// Restart the same folder with the kernel configured differently.
async fn restart_with(w: &mut World, change: impl Fn(&mut KernelConfig) + Send + Sync + 'static) {
    let old = std::mem::replace(&mut w.make, Box::new(|| unreachable!()));
    w.make = Box::new(move || {
        let (cfg, mut kernel) = old();
        change(&mut kernel);
        (cfg, kernel)
    });
    w.restart().await;
}

async fn keep(w: &World, conv: &str, fact: &str) {
    let r = w.say(conv, &format!("remember that {fact}")).await;
    assert!(text(&r).contains("Save this to memory"), "{r}");
    let r = w.say(conv, "save it").await;
    assert!(text(&r).starts_with("Saved"), "{r}");
}

/// A stand-in embedding model: three directions, chosen by what a text is about.
async fn fake_embedder() -> std::net::SocketAddr {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        loop {
            let (mut s, _) = listener.accept().await.unwrap();
            tokio::spawn(async move {
                let mut got = vec![];
                let mut buf = [0u8; 4096];
                let body = loop {
                    let n = s.read(&mut buf).await.unwrap();
                    got.extend_from_slice(&buf[..n]);
                    let t = String::from_utf8_lossy(&got).into_owned();
                    let Some((head, body)) = t.split_once("\r\n\r\n") else {
                        continue;
                    };
                    let len: usize = head
                        .lines()
                        .find_map(|l| l.strip_prefix("Content-Length: "))
                        .unwrap()
                        .parse()
                        .unwrap();
                    if body.len() >= len || n == 0 {
                        break body.to_string();
                    }
                };
                let v: Value = serde_json::from_str(&body).unwrap();
                let vectors: Vec<[f32; 4]> = v["input"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|t| {
                        let t = t
                            .as_str()
                            .unwrap()
                            .rsplit("Query: ")
                            .next()
                            .unwrap()
                            .to_lowercase();
                        let has = |w: &[&str]| w.iter().any(|w| t.contains(w));
                        if has(&["migration", "database", "switch over"]) {
                            [1.0, 0.0, 0.0, 0.0]
                        } else if has(&["budget", "money"]) {
                            [0.0, 1.0, 0.0, 0.0]
                        } else {
                            [0.0, 0.0, 0.0, 1.0]
                        }
                    })
                    .collect();
                let out = json!({"embeddings": vectors}).to_string();
                let _ = s.write_all(format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{out}", out.len()).as_bytes()).await;
            });
        }
    });
    addr
}

fn everything_under(dir: &std::path::Path) -> String {
    let mut out = String::new();
    let mut dirs = vec![dir.to_path_buf()];
    while let Some(d) = dirs.pop() {
        for e in std::fs::read_dir(d).into_iter().flatten().flatten() {
            if e.path().is_dir() {
                dirs.push(e.path());
            } else if let Ok(b) = std::fs::read(e.path()) {
                out.push_str(&String::from_utf8_lossy(&b));
            }
        }
    }
    out
}

#[tokio::test(flavor = "multi_thread")]
async fn turning_encryption_on_seals_what_was_there_and_it_reads_back() {
    let mut w = World::start_workspace().await;
    keep(&w, "c1", "the Quillfeather launch is on Thursday").await;
    let store = w.dir.path().join("kernel");
    assert!(everything_under(&store).contains("Quillfeather"));
    let key = w.dir.path().join("key");
    std::fs::write(&key, "7a".repeat(32)).unwrap();
    let cmd = format!("cat {}", key.display());
    assert_eq!(
        w.http("GET", "/v1/kernel/about", None).await.1["encrypted"],
        false
    );
    restart_with(&mut w, move |k| k.key_cmd = Some(cmd.clone())).await;
    for folder in ["conversations", "memory", "schedule", "work", "actions"] {
        assert!(
            !everything_under(&store.join(folder)).contains("Quillfeather"),
            "{folder}"
        );
    }
    let about = w.http("GET", "/v1/kernel/about", None).await.1;
    assert!(
        about["encrypted"] == true
            && about["capabilities"]
                .to_string()
                .contains("Only to the test data"),
        "{about}"
    );
    let r = w
        .say("c2", "what do you remember about Quillfeather?")
        .await;
    assert!(text(&r).contains("Thursday"), "{r}");
    keep(&w, "c2", "the Quillfeather owner is Ana").await;
    assert!(
        !everything_under(&store).contains("Quillfeather"),
        "nothing written afterwards is plain either"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_paraphrase_finds_the_fact_by_meaning_and_never_another_projects() {
    let mut w = World::start_workspace().await;
    keep(&w, "c1", "the Atlas database migration is on 4 March").await;
    let addr = fake_embedder().await;
    restart_with(&mut w, move |k| {
        k.embed = Some(docketd::kernel::embed::Embedder {
            addr,
            name: "fake".into(),
        })
    })
    .await;
    let reading = || json!({"gist": "g", "goal": "recall_memory", "item": "", "property": "", "replaces": false, "text": "", "value": ""});
    let r = w.ask_ws("c2", "when do we switch over?", reading()).await;
    assert!(
        text(&r).starts_with("This may be what you mean") && text(&r).contains("4 March"),
        "{r}"
    );
    // Naming another project rules it out, however close the meaning.
    let r = w
        .ask_ws("c3", "when does Zephyr switch over?", reading())
        .await;
    assert!(text(&r).contains("nothing saved"), "{r}");
    // Forgetting takes the vector with it.
    w.say("c4", "forget the Atlas database migration").await;
    w.say("c4", "yes, forget it").await;
    let r = w.ask_ws("c5", "when do we switch over?", reading()).await;
    assert!(text(&r).contains("nothing saved"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_units_preference_is_applied_to_general_answers_and_the_message_can_override_it() {
    let w = World::start_workspace().await;
    keep(&w, "c1", "I prefer metric units").await;
    let chat = |said: &str| json!({"gist": "g", "goal": "chat", "item": "", "property": "", "replaces": false, "text": said, "value": ""});
    let r = w
        .ask_ws(
            "c2",
            "how tall is Everest?",
            chat("Everest is 29,032 feet (8,849 metres) high."),
        )
        .await;
    assert_eq!(text(&r), "Everest is 8,849 metres high.", "{r}");
    let system = w.model_calls().last().unwrap()["messages"][0]["content"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(system.contains("metric units only"), "{system}");
    let r = w
        .ask_ws(
            "c3",
            "how tall is Everest in feet?",
            chat("Everest is 29,032 feet high."),
        )
        .await;
    assert_eq!(text(&r), "Everest is 29,032 feet high.", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn forgetting_one_fact_leaves_the_rest_of_a_listing() {
    let w = World::start_workspace().await;
    keep(&w, "c1", "the Harbor review is on Friday").await;
    keep(&w, "c1", "the Meadow lead is Ana").await;
    let r = w.say("list", "what do you remember?").await;
    assert!(
        text(&r).contains("Harbor") && text(&r).contains("Meadow"),
        "{r}"
    );
    w.say("c2", "forget the Harbor review").await;
    w.say("c2", "yes, forget it").await;
    let kept = w
        .http("GET", "/v1/kernel/conversations/list", None)
        .await
        .1
        .to_string();
    assert!(
        kept.contains("Meadow lead: Ana")
            && !kept.contains("Harbor")
            && kept.contains("a forgotten entry was removed"),
        "{kept}"
    );
    // Speech recognition hears "update it" as "updated": still a correction, so it asks for the new value.
    let r = w.say("c3", "that's outdated updated").await;
    assert!(text(&r).contains("What is it now"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn agreeing_in_the_words_of_another_action_changes_nothing() {
    let w = World::start_workspace().await;
    w.say("c1", "remember that the ferns need water on Friday")
        .await;
    let r = w.say("c1", "schedule it").await;
    assert!(text(&r).contains("Nothing is done yet"), "{r}");
    assert!(!w
        .say("c2", "what do you remember?")
        .await
        .to_string()
        .contains("ferns"));
    let r = w.say("c1", "save it").await;
    assert!(text(&r).contains("Saved"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_weekly_report_is_prepared_on_schedule_and_written_only_after_approval() {
    let mut w = World::start_workspace().await;
    let r = w
        .say("c1", "prepare a weekly report on Atlas every Friday")
        .await;
    assert!(
        text(&r).contains("approve the exact file")
            && text(&r).contains("Say \u{201c}schedule it\u{201d}"),
        "{r}"
    );
    w.say("c1", "schedule it").await;
    let r = w.say("c1", "what reminders are active?").await;
    assert!(text(&r).contains("Report: "), "{r}");
    let before = snapshot(&w.ws(""));
    assert!(
        w.http("GET", "/v1/kernel/work", None)
            .await
            .1
            .to_string()
            .matches("workspace_report")
            .count()
            == 0
    );
    w.will(json!({"facts": []}));
    std::fs::write(
        w.dir.path().join("kernel/clock-offset-ms"),
        (8u64 * 86_400_000).to_string(),
    )
    .unwrap();
    let t0 = Instant::now();
    while !w
        .http("GET", "/v1/kernel/work", None)
        .await
        .1
        .to_string()
        .contains("Workspace report: Atlas")
    {
        assert!(
            t0.elapsed() < T,
            "the report was not started: {}",
            everything_under(&w.dir.path().join("kernel/schedule"))
        );
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    let t = w.until(1, "waiting_approval").await;
    assert_eq!(
        snapshot(&w.ws("")),
        before,
        "nothing is written while it waits"
    );
    let got = w.say("c2", "any notifications?").await;
    assert!(text(&got).contains("approve the exact file"), "{got}");
    let a = w.action_of(&t).await;
    let path = a["target"].as_str().unwrap().to_string();
    let content = a["preview"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p[0] == "Message")
        .unwrap()[1]
        .as_str()
        .unwrap()
        .to_string();
    let (code, r) = w
        .decide(
            a["id"].as_str().unwrap(),
            "approve",
            Some(json!({"digest": a["digest"]})),
        )
        .await;
    assert_eq!(code, 200, "{r}");
    w.until(1, "completed").await;
    assert_eq!(
        w.disk(&path).unwrap(),
        content,
        "the file is exactly what was shown"
    );
    // A restart does not start the same week's report again.
    w.restart().await;
    tokio::time::sleep(Duration::from_secs(3)).await;
    let work = w.http("GET", "/v1/kernel/work", None).await.1;
    let tasks = work["tasks"]
        .as_array()
        .or(work.as_array())
        .unwrap_or_else(|| panic!("{work}"));
    assert_eq!(tasks.len(), 1, "{work}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_loose_memory_match_never_replaces_a_search_of_the_documents() {
    let mut w = World::start_workspace().await;
    keep(&w, "c1", "the Atlas database migration is on 4 March").await;
    let addr = fake_embedder().await;
    restart_with(&mut w, move |k| {
        k.embed = Some(docketd::kernel::embed::Embedder {
            addr,
            name: "fake".into(),
        })
    })
    .await;
    // close in meaning to the saved fact, under none of its words
    let asked = "What happens when tenants switch over late?";
    let reading = json!({"gist": "g", "goal": "ask_documents", "item": "", "property": "", "replaces": false, "text": asked, "value": ""});
    let r = w.ask_ws("c2", asked, reading).await;
    assert_eq!(w.asked().len(), 1, "{r}");
    assert!(!text(&r).contains("4 March"), "{r}");
    // what was saved under these words is still answered from memory, as before
    let r = w
        .say(
            "c3",
            "what do you remember about the Atlas database migration?",
        )
        .await;
    assert!(text(&r).contains("4 March"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reply_about_what_the_documents_hold_is_searched_for_first() {
    let w = World::start_workspace().await;
    let said = "Your imported documents cover marina rules and contracts, but none of them list what welding needs.";
    let reading = json!({"gist": "g", "goal": "chat", "item": "", "property": "", "replaces": false, "text": said, "value": ""});
    let r = w
        .ask_ws(
            "c1",
            "What do I need before I start welding on my yacht?",
            reading,
        )
        .await;
    assert_eq!(w.asked().len(), 1, "{r}");
    assert!(!text(&r).contains("none of them"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_about_what_we_kept_is_not_turned_into_a_document_search() {
    let mut w = World::start_workspace().await;
    keep(&w, "c1", "the Atlas database migration is on 4 March").await;
    let addr = fake_embedder().await;
    restart_with(&mut w, move |k| {
        k.embed = Some(docketd::kernel::embed::Embedder {
            addr,
            name: "fake".into(),
        });
        k.search_first = true;
    })
    .await;
    // "our", "we" and "us" say it is about what was kept, though the words match it by meaning only; the lease's "tenants"
    // and "notice" are enough for the documents to bear on it
    for (conv, asked) in [
        (
            "c2",
            "What happens when our tenants switch over late without notice?",
        ),
        (
            "c3",
            "When tenants switch over late without notice, what do we do?",
        ),
        (
            "c4",
            "What tells us when tenants switch over late without notice?",
        ),
    ] {
        let reading = json!({"gist": "g", "goal": "chat", "item": "", "property": "", "replaces": false, "text": "Let me think.", "value": ""});
        let r = w.ask_ws(conv, asked, reading).await;
        assert_eq!(w.asked().len(), 0, "{asked}: {r}");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_message_that_asks_nothing_is_not_turned_into_a_search_by_its_reply() {
    let w = World::start_workspace().await;
    let said = "Your files do not mention anything about that.";
    let reading = json!({"gist": "g", "goal": "chat", "item": "", "property": "", "replaces": false, "text": said, "value": ""});
    let r = w
        .ask_ws("c1", "Thanks, that is all for today.", reading)
        .await;
    assert_eq!(w.asked().len(), 0, "{r}");
}
