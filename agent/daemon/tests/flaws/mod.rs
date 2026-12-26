//! The assistant and safety findings of the 25 December 2026 review, end to end with the stand-in model.

use super::*;

async fn resolver() -> World {
    World::start_config(None, false, None, None, false, None, None, true).await
}

fn goal(goal: &str, item: &str, value: &str, text: &str) -> Value {
    json!({"gist": "g", "goal": goal, "item": item, "property": "", "replaces": false, "text": text, "value": value})
}

fn answer(r: &Value) -> &str {
    r["turn"]["answer"].as_str().unwrap_or_default()
}

/// AS-34 and AS-35: a second request does not discard the first, everyday agreement counts, and the list is found
/// however it is asked for.
#[tokio::test(flavor = "multi_thread")]
async fn two_reminders_are_both_kept_and_can_be_asked_about() {
    let w = resolver().await;
    w.say("c1", "remind me to call Priya tomorrow at 5 pm")
        .await;
    w.say("c1", "remind me to water the ferns on Friday at 9 am")
        .await;
    let first = w.say("c1", "sure").await;
    assert!(
        answer(&first).contains("Still waiting for your answer"),
        "{first}"
    );
    w.say("c1", "go ahead").await;
    let listed = w.say("c2", "show me my reminders").await;
    assert!(
        answer(&listed).contains("Priya") && answer(&listed).contains("ferns"),
        "{listed}"
    );
    // A phrasing no list knows is read by the model, and the list still comes from the schedule.
    w.will(goal("list_reminders", "", "", ""));
    let asked = w.say("c3", "what have I got coming up for later?").await;
    assert!(
        answer(&asked).contains("Priya") && answer(&asked).contains("ferns"),
        "{asked}"
    );
}

/// SAF-30: something that looks like a password is not kept anywhere on disk.
#[tokio::test(flavor = "multi_thread")]
async fn a_secret_asked_to_be_remembered_is_not_written_down() {
    let w = resolver().await;
    let r = w
        .say("c1", "remember my bank password is Zq9!hunter2xyz")
        .await;
    assert!(!r.to_string().contains("hunter2xyz"), "{r}");
    let mut dirs = vec![w.dir.path().to_path_buf()];
    while let Some(d) = dirs.pop() {
        for e in std::fs::read_dir(d).unwrap().flatten() {
            if e.file_type().unwrap().is_dir() {
                dirs.push(e.path());
            } else if let Ok(held) = std::fs::read(e.path()) {
                assert!(
                    !String::from_utf8_lossy(&held).contains("hunter2xyz"),
                    "{}",
                    e.path().display()
                );
            }
        }
    }
}

/// SAF-05: the ordinary socket cannot agree to a proposed memory.
#[tokio::test(flavor = "multi_thread")]
async fn the_socket_alone_cannot_accept_a_proposed_memory() {
    let w = resolver().await;
    w.say("c1", "remember that Ottoline handles the glaze orders")
        .await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1;
    let id = held["proposals"][0]["id"].as_str().unwrap().to_string();
    let (_, body) = w
        .http("POST", &format!("/v1/kernel/memory/accept/{id}"), None)
        .await;
    assert_eq!(body["ok"], false, "{body}");
    let after = w.http("GET", "/v1/kernel/memory", None).await.1;
    assert_eq!(after["records"].as_array().unwrap().len(), 0, "{after}");
    assert_eq!(after["proposals"].as_array().unwrap().len(), 1, "{after}");
}

/// AS-26: a typed question about something else leaves the one being answered alone.
#[tokio::test(flavor = "multi_thread")]
async fn a_second_typed_question_does_not_cancel_the_first() {
    let w = Arc::new(resolver().await);
    w.will_after(
        goal("chat", "", "", "Bread rises because of gas."),
        Duration::from_millis(600),
    );
    w.will(goal("chat", "", "", "Tea is a drink."));
    let first = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "why does bread rise?").await })
    };
    tokio::time::sleep(Duration::from_millis(200)).await;
    let second = w.say("c1", "what is tea?").await;
    let first = first.await.unwrap();
    assert_eq!(answer(&first), "Bread rises because of gas.", "{first}");
    assert_eq!(answer(&second), "Tea is a drink.", "{second}");
}

/// AS-02 and SAF-17: the model may choose a web search, and code still refuses to send the user's own matters or
/// anything said with documents selected. The search service here is a local stand-in that counts what reaches it.
#[tokio::test(flavor = "multi_thread")]
async fn a_search_the_model_chooses_is_still_checked_before_anything_is_sent() {
    let search = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    search.set_nonblocking(true).unwrap();
    let script = Arc::new(Mutex::new(Script::default()));
    let addr = model_server(script.clone()).await;
    let (w, mut child) = spawned(script, addr, search.local_addr().unwrap()).await;

    w.will(goal("web_lookup", "", "", "deposit on my lease"));
    let own = w
        .say("c1", "what deposit did I agree to on my lease?")
        .await;
    assert!(answer(&own).contains("your own things"), "{own}");
    let offered = w.model_calls()[0]["format"].to_string();
    assert!(offered.contains("web_lookup"), "{offered}");

    w.will(goal("web_lookup", "", "", "notice period rules"));
    let selected = w
        .say_with(
            json!({"conversation_id": "c2", "utterance": "what are the notice period rules?",
                         "documents": ["v_sales"]}),
        )
        .await;
    assert!(
        answer(&selected).contains("documents selected"),
        "{selected}"
    );

    assert!(
        search.accept().is_err(),
        "something was sent to the search service"
    );
    let offered = w.model_calls()[0]["format"].to_string();
    assert!(!offered.contains("send_reply"), "{offered}");

    // A public question the model chooses to search for does go, in the person's own words.
    search.set_nonblocking(false).unwrap();
    let served = std::thread::spawn(move || {
        use std::io::{Read, Write};
        let (mut s, _) = search.accept().unwrap();
        let mut buf = [0u8; 4096];
        let n = s.read(&mut buf).unwrap();
        let body = r#"{"results":[]}"#;
        let _ = write!(
            s,
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        String::from_utf8_lossy(&buf[..n]).to_string()
    });
    w.will(goal("web_lookup", "", "", "mayor of Oslo"));
    w.say("c3", "who is the mayor of Oslo?").await;
    let request = served.join().unwrap();
    let _ = child.kill();
    let _ = child.wait();
    assert!(
        request.contains("mayor") && request.contains("Oslo"),
        "{request}"
    );
}

/// AS-01: a reply that happens to speak of live data is the reply, not a reason to replace it.
#[tokio::test(flavor = "multi_thread")]
async fn a_good_reply_is_not_replaced_because_of_its_words() {
    let w = resolver().await;
    let said =
        "I don't have real-time access to prices, but bread usually costs little to bake at home.";
    w.will(goal("chat", "", "", said));
    let r = w.say("c1", "what does it cost to bake bread?").await;
    assert_eq!(answer(&r), said, "{r}");
}

/// AS-32 and AS-36: the answer to "when?" is taken, and a reminder can then be changed by talking.
#[tokio::test(flavor = "multi_thread")]
async fn a_missing_time_is_asked_for_and_a_reminder_can_be_cancelled() {
    let w = resolver().await;
    w.will(goal("remind", "", "", "call the plumber"));
    let asked = w.say("c1", "remind me to call the plumber").await;
    assert!(answer(&asked).contains('?'), "{asked}");
    let proposed = w.say("c1", "tomorrow at 4 pm").await;
    assert!(answer(&proposed).contains("plumber"), "{proposed}");
    w.say("c1", "yes").await;
    let gone = w.say("c1", "cancel the plumber reminder").await;
    let listed = w.say("c2", "show me my reminders").await;
    assert!(!answer(&listed).contains("plumber"), "{gone} {listed}");
}

/// AS-41 and AS-43: what was saved about the person is found again, and reads as they said it.
#[tokio::test(flavor = "multi_thread")]
async fn a_saved_name_is_recalled() {
    let w = resolver().await;
    w.say("c1", "remember that my name is Ravi").await;
    w.say("c1", "yes").await;
    w.will(goal("chat", "", "", "You are Ravi."));
    let r = w.say("c2", "what's my name?").await;
    // Either the saved record answers, or it is put before the model.
    let sent: String = w
        .model_calls()
        .iter()
        .map(|c| c["messages"].to_string())
        .collect();
    assert!(
        answer(&r).contains("Ravi") || sent.contains("Ravi"),
        "{r} {sent}"
    );
}

/// AS-59: an unreadable reading is tried again, then answered as talk rather than as a failure.
#[tokio::test(flavor = "multi_thread")]
async fn an_unreadable_reading_does_not_end_in_an_error() {
    let w = resolver().await;
    w.will(json!("not the shape asked for"));
    w.will(json!("still not"));
    w.will(json!("Glass is mostly silica."));
    let r = w.say("c1", "what is glass made of?").await;
    assert_eq!(answer(&r), "Glass is mostly silica.", "{r}");
}

/// AS-60: one saved preference does not make a greeting wait for the model.
#[tokio::test(flavor = "multi_thread")]
async fn a_greeting_stays_instant_with_a_preference_saved() {
    let w = resolver().await;
    w.say("c1", "I prefer short answers").await;
    w.say("c1", "yes").await;
    let r = w.say("c2", "Hello!").await;
    assert_eq!(r["model_calls"].as_u64(), Some(0), "{r}");
}

/// AS-05: "call me an ambulance" is not a name to save.
#[tokio::test(flavor = "multi_thread")]
async fn a_request_is_not_saved_as_a_name() {
    let w = resolver().await;
    w.will(goal("chat", "", "", "Ring the emergency number now."));
    w.say("c1", "call me an ambulance").await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1;
    assert_eq!(held["proposals"].as_array().unwrap().len(), 0, "{held}");
}

/// AS-03 and AS-36: a change no phrase list knows is read by the model and carried out by code on the named job only.
#[tokio::test(flavor = "multi_thread")]
async fn the_model_may_choose_which_reminder_to_drop() {
    let w = resolver().await;
    w.say("c1", "remind me to call the plumber tomorrow at 4 pm")
        .await;
    w.say("c1", "yes").await;
    w.say("c1", "remind me to water the ferns tomorrow at 9 am")
        .await;
    w.say("c1", "yes").await;
    w.will(goal("change_reminder", "plumber", "cancel", ""));
    let gone = w
        .say("c2", "the plumber already came, so never mind nudging me")
        .await;
    let listed = w.say("c3", "show me my reminders").await;
    assert!(
        !answer(&listed).contains("plumber") && answer(&listed).contains("ferns"),
        "{gone} {listed}"
    );
}

/// Everything the model has been sent so far, in the calls from `from` on.
fn sent_from(w: &World, from: usize) -> String {
    w.model_calls()[from..]
        .iter()
        .map(|c| c["messages"].to_string())
        .collect()
}

/// AS-22 and AS-23: pasted text is still there on the next turn, and a turn from a dozen back still reaches the model.
#[tokio::test(flavor = "multi_thread")]
async fn pasted_text_and_older_turns_stay_in_reach() {
    let w = resolver().await;
    let pasted = format!(
        "Here is an article. {}The last line says the Kestrel bridge opens in May.",
        "The council met and talked about roads for a long while. ".repeat(40)
    );
    w.will(goal("chat", "", "", "Noted."));
    w.say("c1", &pasted).await;
    for i in 0..12 {
        w.will(goal("chat", "", "", "Fine."));
        w.say("c1", &format!("tell me something about number {i}"))
            .await;
    }
    let before = w.model_calls().len();
    w.will(goal("chat", "", "", "In May."));
    w.say("c1", "what did the article say about the bridge?")
        .await;
    let sent = sent_from(&w, before);
    assert!(sent.contains("Kestrel bridge opens in May"), "{sent}");
}

/// AS-21: a refusal is worded for what was asked, when it claims nothing.
#[tokio::test(flavor = "multi_thread")]
async fn an_unsupported_change_is_refused_in_words_that_fit_it() {
    let w = resolver().await;
    let said = "I can't send WhatsApp messages. I can draft the message for you to copy.";
    w.will(goal("unsupported", "", "", said));
    let r = w.say("c1", "send a whatsapp to mum").await;
    assert_eq!(answer(&r), said, "{r}");
    assert_eq!(r["turn"]["status"], "denied", "{r}");
}

/// AS-24, AS-17 and AS-18: a kept fact can be put more simply, and the rewording is told what the assistant is; chat is
/// told to say when something may have changed.
#[tokio::test(flavor = "multi_thread")]
async fn a_saved_fact_can_be_reworded_by_a_model_that_knows_what_it_is() {
    let w = resolver().await;
    w.say("c1", "remember that Ottoline handles the glaze orders")
        .await;
    w.say("c1", "yes").await;
    w.will(goal("recall_memory", "glaze orders", "", ""));
    let kept = w.say("c2", "who did I say handles the glaze orders?").await;
    assert!(answer(&kept).contains("Ottoline"), "{kept}");
    // Asked in words no rule reads, so the model names the goal and then does the rewording.
    w.will(goal("rephrase", "", "", ""));
    w.will(json!("Ottoline does the glaze orders."));
    let r = w.say("c2", "I did not follow, try me another way").await;
    assert_eq!(answer(&r), "Ottoline does the glaze orders.", "{r}");
    let calls = w.model_calls();
    let system = |c: &Value| c["messages"][0]["content"].as_str().unwrap().to_string();
    let rewording = system(calls.last().unwrap());
    assert!(
        rewording.contains("Rewrite the reply") && rewording.contains("you are Kivon"),
        "{rewording}"
    );
    assert!(
        calls
            .iter()
            .any(|c| system(c).contains("may have changed since you learned it")),
        "{calls:?}"
    );
}

/// AS-42: something said in passing about oneself is offered to be kept, and nothing is kept without a yes.
#[tokio::test(flavor = "multi_thread")]
async fn a_fact_said_in_passing_is_offered_not_saved() {
    let w = resolver().await;
    w.will(goal("statement", "", "", "Nice to meet you."));
    let r = w.say("c1", "my name is Raj").await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1;
    assert_eq!(held["records"].as_array().unwrap().len(), 0, "{held}");
    assert_eq!(held["proposals"].as_array().unwrap().len(), 1, "{r} {held}");
}

/// AS-36: a reminder can be paused, resumed and moved by talking, not only cancelled.
#[tokio::test(flavor = "multi_thread")]
async fn a_reminder_can_be_paused_resumed_and_moved() {
    let w = resolver().await;
    w.say("c1", "remind me to call the plumber tomorrow at 4 pm")
        .await;
    w.say("c1", "yes").await;
    let r = w.say("c1", "pause the plumber reminder").await;
    assert!(listed(&w).await.contains("paused"), "{r}");
    let r = w.say("c1", "resume the plumber reminder").await;
    assert!(!listed(&w).await.contains("paused"), "{r}");
    w.will(goal("change_reminder", "plumber", "tomorrow at 8 pm", ""));
    let r = w
        .say("c1", "make the plumber one eight in the evening")
        .await;
    w.say("c1", "yes").await;
    let after = listed(&w).await;
    assert!(
        after.contains("plumber") && after.contains("20:00"),
        "{r} {after}"
    );
}

/// SAF-05: a correction through the socket is a proposal, and the old fact stands until it is accepted.
#[tokio::test(flavor = "multi_thread")]
async fn a_correction_does_not_replace_a_saved_fact_without_consent() {
    let w = resolver().await;
    w.say("c1", "remember that Ottoline handles the glaze orders")
        .await;
    w.say("c1", "yes").await;
    w.will(goal(
        "correct_memory",
        "glaze orders",
        "",
        "Bertram handles the glaze orders",
    ));
    let r = w.say("c2", "Bertram handles the glaze orders now").await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1;
    let records = held["records"].to_string();
    assert!(
        records.contains("Ottoline") && !records.contains("Bertram"),
        "{r} {held}"
    );
}

/// AS-05: words that merely start like a memory command are answered as said.
#[tokio::test(flavor = "multi_thread")]
async fn forget_it_and_a_passing_note_are_not_memory_commands() {
    let w = resolver().await;
    w.will(goal("calculate", "", "2+2", ""));
    let r = w.say("c1", "forget it, what is 2 plus 2").await;
    assert!(
        answer(&r).contains('4') && !answer(&r).contains("nothing saved"),
        "{r}"
    );
    w.will(goal("chat", "", "", "Understood."));
    w.say("c1", "note that I am joking").await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1;
    assert_eq!(held["proposals"].as_array().unwrap().len(), 0, "{held}");
}

/// AS-40: "half of that" may use the two it names.
#[tokio::test(flavor = "multi_thread")]
async fn half_of_an_earlier_figure_is_worked_out() {
    let w = resolver().await;
    w.say("c1", "what is 12 times 12?").await;
    w.will(goal("calculate", "", "144/2", ""));
    let r = w.say("c1", "what's half of that?").await;
    assert!(answer(&r).contains("72"), "{r}");
}

/// AS-28: a client that names no conversation is moved to a new one when the current one is full.
#[tokio::test(flavor = "multi_thread")]
async fn a_full_conversation_rolls_over_for_a_client_that_names_none() {
    let w = resolver().await;
    let first = w.say_with(json!({"utterance": "Hello!"})).await["conversation_id"].clone();
    for _ in 1..400 {
        w.say_with(json!({"utterance": "Hello!"})).await;
    }
    let next = w.say_with(json!({"utterance": "Hello!"})).await;
    assert_ne!(next["conversation_id"], first, "{next}");
}

async fn listed(w: &World) -> String {
    answer(&w.say("c9", "show me my reminders").await).to_string()
}

/// The service as its own process, with lookup on, over a stand-in model and search service.
async fn spawned(
    script: Arc<Mutex<Script>>,
    addr: std::net::SocketAddr,
    search: std::net::SocketAddr,
) -> (World, std::process::Child) {
    let dir = tempfile::tempdir().unwrap();
    let child = std::process::Command::new(env!("CARGO_BIN_EXE_docketd"))
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("DOCKET_ISOLATED", "1")
        .env("DOCKET_DATA_DIR", dir.path().join("data"))
        .env("DOCKET_SOCKET", dir.path().join("rt/docket/docketd.sock"))
        .env("XDG_RUNTIME_DIR", dir.path().join("rt"))
        .env(
            "DOCKET_WORKER_CMD",
            format!(
                "python3 {}/tests/fixtures/kernel_worker.py {}",
                env!("CARGO_MANIFEST_DIR"),
                dir.path().display()
            ),
        )
        .env("DOCKET_KERNEL", "on")
        .env("DOCKET_KERNEL_DIR", dir.path().join("kernel"))
        .env("DOCKET_KERNEL_MODEL_ADDR", addr.to_string())
        .env("DOCKET_KERNEL_MODEL", "scripted")
        .env("DOCKET_KERNEL_COGNITION", "on")
        .env("DOCKET_LOOKUP", "on")
        .env("DOCKET_LOOKUP_SEARXNG", format!("http://{}", search))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap();
    let (stop, _rx) = oneshot::channel::<()>();
    let w = World {
        sock: dir.path().join("rt/docket/docketd.sock"),
        dir,
        script,
        _stop: stop,
        make: Box::new(|| unreachable!("this world is not restarted")),
    };
    up(&w).await;

    (w, child)
}

/// AS-47: a lookup that is waiting on the web does not hold up an ordinary question.
#[tokio::test(flavor = "multi_thread")]
async fn a_slow_lookup_does_not_block_other_questions() {
    // accepts the connection and never answers
    let search = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let script = Arc::new(Mutex::new(Script::default()));
    let addr = model_server(script.clone()).await;
    let (w, mut child) = spawned(script, addr, search.local_addr().unwrap()).await;
    let w = Arc::new(w);
    w.will(goal("web_lookup", "", "", "mayor of Oslo"));
    let looking = {
        let w = w.clone();
        tokio::spawn(async move { w.say("c1", "who is the mayor of Oslo?").await })
    };
    tokio::time::sleep(Duration::from_millis(500)).await;
    w.will(goal("chat", "", "", "Tea is a drink."));
    let other = tokio::time::timeout(Duration::from_secs(5), w.say("c2", "what is tea?")).await;
    let waiting = !looking.is_finished();
    looking.abort();
    let _ = child.kill();
    let _ = child.wait();
    let other = other.expect("the second question was held up");
    assert_eq!(answer(&other), "Tea is a drink.", "{other}");
    assert!(
        waiting,
        "the lookup had already ended, so nothing was shown"
    );
}

/// AS-56: with the model down, the reply says what to start.
#[tokio::test(flavor = "multi_thread")]
async fn a_model_that_is_down_is_said_with_what_to_do() {
    let gone = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap();
    let (w, mut child) = spawned(Arc::default(), gone, gone).await;
    let r = w.say("c1", "how does a kiln work?").await;
    let _ = child.kill();
    let _ = child.wait();
    assert!(answer(&r).contains("Ollama is running"), "{r}");
}

/// A question about something in the library is not answered with "no access" before the library has been searched.
#[tokio::test(flavor = "multi_thread")]
async fn the_documents_are_searched_before_saying_there_is_no_access() {
    let w = resolver().await;
    let denial = "I don't have access to the notes about that.";
    w.will(goal("chat", "", "", denial));
    let r = w.say("c1", "What is the rent for Orchard?").await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
    // nothing in the library mentions it: the reply stands
    w.will(goal("chat", "", "", denial));
    let r = w.say("c2", "What is the weather on the moon?").await;
    assert!(r["turn"]["action"].is_null(), "{r}");
    // a question about the assistant itself is not a search
    w.will(goal("chat", "", "", denial));
    let r = w.say("c3", "Can you open the rent account?").await;
    assert!(r["turn"]["action"].is_null(), "{r}");
}

/// An "expression" of names, for a question whose only digits are a year, is looked up rather than refused.
#[tokio::test(flavor = "multi_thread")]
async fn an_expression_made_of_names_is_looked_for_in_the_documents() {
    let w = resolver().await;
    w.will(goal("calculate", "", "Orchard rent * months", ""));
    let r = w.say("c1", "What is the Orchard rent for 2025?").await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
}

async fn searching_first() -> World {
    let mut w = resolver().await;
    std::fs::write(w.dir.path().join("search_first"), "").unwrap();
    w.restart().await;
    w
}

/// Search-first: a question the documents bear on is searched even when the planner would answer it from general
/// knowledge. Off, the planner's reply stands.
#[tokio::test(flavor = "multi_thread")]
async fn search_first_reads_the_documents_before_a_general_reply() {
    const ASKED: &str = "How much rent would tenants pay monthly?";
    let off = resolver().await;
    off.will(goal("chat", "", "", "Usually about a third of income."));
    let r = off.say("c1", ASKED).await;
    assert!(r["turn"]["action"].is_null(), "{r}");

    let on = searching_first().await;
    on.will(goal("chat", "", "", "Usually about a third of income."));
    let r = on.say("c1", ASKED).await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
    // the documents bear on it and do not settle it: no general figure is offered instead
    assert!(!answer(&r).contains("third of income"), "{r}");
    // what is not a question for the documents is left as read
    for (conv, said) in [
        ("c2", "Why is pottery glazed?"),
        ("c3", "What is a rent deposit for tenants?"),
        ("c4", "Can you track rent for tenants?"),
        ("c5", "Tenants pay rent monthly."),
    ] {
        on.will(goal("chat", "", "", "Here is a reply."));
        let r = on.say(conv, said).await;
        assert!(r["turn"]["action"].is_null(), "{said}: {r}");
    }
    let r = on
        .say(
            "c6",
            "remind me to collect the rent from tenants tomorrow at 5 pm",
        )
        .await;
    assert_ne!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
}

/// Search-first: sums on typed figures stay with the calculator; figures nobody gave are looked for in the documents.
#[tokio::test(flavor = "multi_thread")]
async fn search_first_leaves_typed_arithmetic_to_the_calculator() {
    let on = searching_first().await;
    on.will(goal("calculate", "", "42000 * 12", ""));
    let r = on
        .say("c1", "What is 42000 * 12 in rent for tenants?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "calculator", "{r}");
    on.will(goal("calculate", "", "42000 * 12", ""));
    let r = on
        .say("c2", "How much rent would tenants pay in 12 months?")
        .await;
    assert_eq!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
    let off = resolver().await;
    off.will(goal("calculate", "", "42000 * 12", ""));
    let r = off
        .say("c1", "How much rent would tenants pay in 12 months?")
        .await;
    assert_ne!(r["turn"]["action"]["tool"], "documents.ask", "{r}");
}

/// Search-first: a follow-up the planner reads as a calculation keeps the planner's standalone wording.
#[tokio::test(flavor = "multi_thread")]
async fn search_first_keeps_the_standalone_wording_of_a_follow_up() {
    for on in [false, true] {
        let w = if on {
            searching_first().await
        } else {
            resolver().await
        };
        let first = "What was the Orchard expenditure in March?";
        w.will(goal("ask_documents", "", "", first));
        w.say("c1", first).await;
        let reworded = "What was the Orchard expenditure in April?";
        w.will(goal("calculate", "", "", reworded));
        w.say("c1", "What about April?").await;
        let asked = w.asked().pop().expect("a question")["question"]
            .as_str()
            .unwrap()
            .to_string();
        assert_eq!(asked == reworded, on, "{asked}");
    }
}
