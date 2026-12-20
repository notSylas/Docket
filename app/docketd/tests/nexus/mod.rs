//! Tasks, workflows and typed clarification end to end: a real daemon, real workspace, mailbox and portal fixtures, and a
//! scripted model. What happened is read from the fixtures' own files.

use super::*;

fn want_p(goal: &str, item: &str, property: &str, value: &str, text: &str) -> Value {
    json!({"gist": "g", "goal": goal, "item": item, "property": property, "replaces": false, "text": text, "value": value})
}

fn fact(source: &str, about: &str, value: &str, quote: &str) -> Value {
    json!({"source": source, "about": about, "value": value, "quote": quote})
}

/// The resolver, mail, workspace and actions; with `portal`, the real browser over the synthetic studio site.
async fn world(portal: bool) -> World {
    let web = portal.then(|| docketd::kernel::web::WebConfig { launcher: concat!(env!("CARGO_MANIFEST_DIR"), "/../browser/sandbox.sh").into(), site: "studio".into(), headed: false, shots: false });
    World::start_config(None, true, None, None, false, Some(docketd::kernel::execute::ActionConfig { ttl_ms: 60_000, approver: None, http_approval: true, timeout: None }), web, true).await
}

impl World {
    fn add_mail(&self, id: &str, thread: &str, date: &str, subject: &str, body: &str) {
        let path = mail_file(self);
        let mut mb: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        mb["mail"]["work"]["messages"].as_array_mut().unwrap().push(json!({"id": id, "thread": thread, "from": "Mira Holt <mira@northwind.example>",
            "to": "sam@northwind.example", "date": date, "subject": subject, "body": body}));
        std::fs::write(path, mb.to_string()).unwrap();
    }

    async fn tasks(&self) -> Vec<Value> {
        self.http("GET", "/v1/kernel/work", None).await.1["tasks"].as_array().cloned().unwrap_or_default()
    }

    async fn task(&self, number: u64) -> Value {
        self.tasks().await.into_iter().find(|t| t["number"] == number).unwrap_or_else(|| panic!("no task {number}"))
    }

    async fn until(&self, number: u64, state: &str) -> Value {
        let t0 = Instant::now();
        loop {
            let t = self.task(number).await;
            if t["state"] == state {
                return t;
            }
            assert!(t0.elapsed() < T * 2, "task {number} did not reach {state}: {t}");
            tokio::time::sleep(Duration::from_millis(40)).await;
        }
    }

    async fn verb(&self, t: &Value, verb: &str) -> (u16, Value) {
        let path = format!("/v1/kernel/work/{}/{verb}", t["id"].as_str().unwrap());
        let s = self.sock.clone();
        tokio::task::spawn_blocking(move || {
            let r = client::request(&s, "POST", &path, &[], None, Some(T)).unwrap();
            (r.status, serde_json::from_str(&r.text().unwrap()).unwrap_or(Value::Null))
        }).await.unwrap()
    }

    async fn action_of(&self, t: &Value) -> Value {
        let id = t["action"]["id"].clone();
        self.actions().await.into_iter().find(|a| a["id"] == id).expect("the task's action")
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn two_people_with_one_name_keep_the_operation_and_the_answer_fills_only_the_person() {
    let w = world(false).await;
    let r = w.ask_ws("c1", "send Priya a note saying I will reply on Monday", want("send_reply", "Priya", "", "I will reply on Monday.")).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(text(&r).contains("Priya Shah") && text(&r).contains("Priya Menon"), "{r}");
    assert_eq!(r["turn"]["clarification"]["reading"]["goal"], "send_reply");

    // An unrelated question is answered and leaves the question open.
    let r = w.ask_ws("c1", "what is a good name for a boat?", want("chat", "", "", "Something short.")).await;
    assert_eq!(text(&r), "Something short.");
    let r = w.ask_ws("c1", "what files are in my workspace?", want("list_files", "", "", "")).await;
    assert!(text(&r).contains("Atlas-status-report.md"), "{r}");
    let calls = w.model_calls().len();
    let r = w.say("c1", "The Harbour Foods one.").await;
    assert_eq!(w.model_calls().len(), calls, "the answer is read by code");
    assert_eq!(r["turn"]["relation"], "clarification_answer", "{r}");
    assert_eq!(r["turn"]["original"], "The Harbour Foods one.");
    let a = w.last_action().await;
    assert_eq!((a["tool"].as_str(), a["state"].as_str()), (Some("mail.send"), Some("awaiting_approval")), "{r}");
    let shown = a.to_string();
    assert!(shown.contains("priya.shah@harbourfoods.example") && shown.contains("I will reply on Monday.") && !shown.contains("priya.menon"), "{a}");
    assert!(w.sent().is_empty(), "nothing is sent without approval");

    // Declining drops it; a later answer does not revive it.
    w.ask_ws("c2", "reply to Priya saying yes", want("draft_reply", "Priya", "", "Yes.")).await;
    let r = w.say("c2", "neither").await;
    assert!(text(&r).contains("dropped"), "{r}");
    let r = w.ask_ws("c2", "Menon", want("chat", "", "", "What about it?")).await;
    assert_eq!(r["turn"]["grounding"], "model", "{r}");

    // A file answer to a person question is never taken: the question is asked again.
    w.ask_ws("c3", "reply to Priya saying yes", want("draft_reply", "Priya", "", "Yes.")).await;
    let r = w.ask_ws("c3", "the sales figures", want("read_file", "project-budgets", "", "")).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(text(&r).contains("Priya Shah") && r["turn"]["action"].is_null(), "{r}");
    // Correction: "not the Menon one" leaves the other.
    let r = w.say("c3", "not the Menon one").await;
    assert_eq!(r["turn"]["action"]["tool"], "mail.reply_preview", "{r}");
    assert!(text(&r).contains("Priya Shah") || text(&r).contains("harbourfoods"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_discrepancy_check_compares_real_sources_waits_for_approval_and_verifies_the_file() {
    let w = world(true).await;
    w.add_mail("w-a1", "t-atlas", "2026-12-10T09:00:00+00:00", "Atlas schedule", "The Atlas review meeting is on 2 February 2027. The Atlas deadline is 14 March 2027.");
    w.add_mail("w-a2", "t-atlas", "2026-12-18T09:00:00+00:00", "Atlas schedule", "Change of plan: the Atlas deadline is now 28 March 2027.");
    let r = w.ask_ws("c1", "check whether everything agrees about Atlas", want("task_check", "Atlas", "", "")).await;
    assert!(text(&r).starts_with("I've started task 1"), "{r}");
    assert_eq!(r["turn"]["action"], Value::Null);
    // Prose is read by the model: the two report files, then the two messages, newest first.
    w.will(json!({"facts": [
        fact("S3", "deadline", "28 March 2027", "Change of plan: the Atlas deadline is now 28 March 2027."),
        fact("S4", "review_date", "2 February 2027", "The Atlas review meeting is on 2 February 2027."),
        fact("S4", "deadline", "14 March 2027", "The Atlas deadline is 14 March 2027."),
        fact("S1", "budget", "99,000", "This sentence is in no source.")]}));
    let t = w.until(1, "waiting_approval").await;
    let notes: Vec<&str> = t["steps"].as_array().unwrap().iter().map(|s| s["note"].as_str().unwrap()).collect();
    assert!(notes[0].contains("Atlas") && notes[1].contains("Atlas-status-report.md") && !notes[1].contains("Annex"), "{t}");
    let a = w.action_of(&t).await;
    let report = a.to_string();
    assert!(report.contains("1 possible difference: deadline") && report.contains("28 March 2027") && !report.contains("99,000"), "{a}");
    assert!(w.disk("reports/Atlas-discrepancy-check.md").is_none(), "nothing is written before approval");
    // Words are never approval, and another request does not accept it.
    w.ask_ws("c1", "yes do it", want("chat", "", "", "Sure.")).await;
    w.ask_ws("c1", "create a file called todo saying buy milk", want("create_file", "todo", "", "buy milk")).await;
    assert_eq!(w.task(1).await["state"], "waiting_approval");

    assert_eq!(w.approve(&a).await.0, 200);
    let t = w.until(1, "completed").await;
    let written = w.disk("reports/Atlas-discrepancy-check.md").expect("written after approval");
    assert!(written.contains("## Differences") && written.contains("portal page Atlas") && written.contains("28 March 2027"), "{written}");
    assert!(t["result"].as_str().unwrap().contains("28 March 2027"), "{t}");
    assert_eq!(t["steps"].as_array().unwrap().iter().filter(|s| s["state"] == "done").count(), 8, "{t}");
    // The task's private records are not conversations the user sees.
    let listed = w.http("GET", "/v1/kernel/conversations", None).await.1;
    assert!(!listed.to_string().contains("task-w-"), "{listed}");
    // Another session sees nothing of it and can do nothing to it.
    let other = w.http("GET", "/v1/kernel/work?session_id=other", None).await.1;
    assert_eq!(other["tasks"], json!([]));
    assert_eq!(w.http("GET", &format!("/v1/kernel/work/{}?session_id=other", t["id"].as_str().unwrap()), None).await.0, 404);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_task_runs_beside_the_conversation_and_stop_words_do_not_cancel_it() {
    let w = world(false).await;
    // Both replies are queued first: the request is read, then the task's extraction is slow while talk goes on.
    w.will(want("task_report", "Atlas", "", ""));
    w.will_after(json!({"facts": []}), Duration::from_millis(1500));
    w.say("c1", "prepare a report on Atlas from my files").await;
    let t0 = Instant::now();
    while w.model_calls().len() < 2 {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let calls = w.model_calls().len();
    let r = w.say("c1", "How far have you got?").await;
    assert!(text(&r).contains("Task 1, Workspace report: Atlas: running") && text(&r).contains("find and read the files"), "{r}");
    let r = w.say("c1", "What are you working on?").await;
    assert!(text(&r).contains("Task 1"), "{r}");
    assert_eq!(w.model_calls().len(), calls, "status never waits for the model");
    let r = w.say("c1", "Stop.").await;
    assert_eq!(text(&r), "Stopped.");
    // An unrelated request waits only for the one generation in progress, and carries nothing of the task's findings.
    let r = w.ask_ws("c1", "what is a heron?", want("chat", "", "", "A bird.")).await;
    assert_eq!(text(&r), "A bird.", "{r}");
    let asked = w.model_calls().last().unwrap().to_string();
    assert!(asked.contains("task 1: Workspace report: Atlas") && !asked.contains("intake screens"), "{asked}");
    // A second, different piece of work has its own identity.
    let r = w.ask_ws("c1", "what files are in my workspace?", want("list_files", "", "", "")).await;
    assert!(text(&r).contains("Atlas-status-report.md"), "{r}");
    let t = w.until(1, "waiting_approval").await;
    assert_eq!(t["action"]["tool"], "workspace.create");
    let r = w.say("c1", "Which task needs my approval?").await;
    assert!(text(&r).contains("Task 1"), "{r}");
    let r = w.say("c1", "Cancel the workspace report.").await;
    assert!(text(&r).contains("cancelled task 1"), "{r}");
    assert_eq!(w.task(1).await["state"], "cancelled");
    assert_eq!(w.last_action().await["state"], "cancelled");
    assert!(w.disk("reports/Atlas-summary.md").is_none());
}

#[tokio::test(flavor = "multi_thread")]
async fn cancelling_a_running_task_stops_its_model_call_and_nothing_more_is_dispatched() {
    let w = world(false).await;
    w.will_after(json!({"facts": []}), Duration::from_secs(8));
    w.will_after(json!({"facts": []}), Duration::from_secs(8));
    for (n, item) in ["Atlas", "Ember"].iter().enumerate() {
        let body = json!({"template": "workspace_report", "params": {"item": item}, "goal": format!("report on {item}"), "request_id": format!("c{n}")});
        w.http("POST", "/v1/kernel/work", Some(body)).await;
    }
    let t0 = Instant::now();
    while w.model_calls().is_empty() {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    // "That task" with two candidates is asked about, not guessed.
    let r = w.say("c1", "cancel the task").await;
    assert!(text(&r).starts_with("Which one:"), "{r}");
    let began = Instant::now();
    let r = w.say("c1", "cancel task 1").await;
    assert!(text(&r).contains("cancelled task 1"), "{r}");
    // The other task now gets the slot: the cancelled generation let go of it.
    while w.model_calls().len() < 2 && w.task(2).await["state"] == "running" {
        assert!(began.elapsed() < Duration::from_secs(5), "the slot was not released");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let r = w.say("c1", "stop everything").await;
    assert!(text(&r).contains("cancelled task 2"), "{r}");
    tokio::time::sleep(Duration::from_millis(600)).await;
    for n in [1, 2] {
        assert_eq!(w.task(n).await["state"], "cancelled");
    }
    assert!(w.actions().await.is_empty(), "no proposal from a cancelled task");
    assert_eq!(w.http("GET", "/v1/kernel/work", None).await.1["resources"]["generation_gate"]["busy"], false);
}

#[tokio::test(flavor = "multi_thread")]
async fn an_email_follow_up_asks_which_person_prepares_one_reply_and_sends_it_once() {
    let w = world(false).await;
    let r = w.ask_ws("c1", "work through what Priya needs and prepare the reply", want("task_followup", "Priya", "", "")).await;
    assert!(text(&r).contains("task 1"), "{r}");
    let t = w.until(1, "waiting_clarification").await;
    assert_eq!(t["question"]["choices"], json!(["Priya Menon", "Priya Shah"]), "{t}");
    let r = w.say("c1", "What are you working on?").await;
    assert!(text(&r).contains("waiting for your answer"), "{r}");
    w.will(json!("Subject: Re: Export\n\nWe are looking into a workaround and will confirm today."));
    let r = w.say("c1", "The Harbour Foods one").await;
    assert!(text(&r).contains("Priya Shah for task 1"), "{r}");
    let t = w.until(1, "waiting_approval").await;
    let a = w.action_of(&t).await;
    assert!(a.to_string().contains("priya.shah@harbourfoods.example") && a.to_string().contains("workaround"), "{a}");
    // The wrong digest, or a second approval, changes nothing.
    assert_eq!(w.decide(a["id"].as_str().unwrap(), "approve", Some(json!({"digest": "0".repeat(64)}))).await.0, 409);
    assert!(w.sent().is_empty());
    assert_eq!(w.approve(&a).await.0, 200);
    assert_eq!(w.approve(&a).await.0, 409);
    let t = w.until(1, "completed").await;
    assert_eq!(w.sent().len(), 1);
    assert_eq!(w.sent()[0]["to"], "priya.shah@harbourfoods.example");
    assert!(t["result"].as_str().unwrap().contains("Drafted reply") && !w.sent()[0]["body"].as_str().unwrap().contains("Subject:"), "{t}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_project_update_is_bound_to_the_record_shown_and_duplicates_add_no_task() {
    let w = world(true).await;
    let body = json!({"template": "project_update", "params": {"item": "Beacon", "property": "status", "value": "In progress"}, "goal": "set Beacon to in progress", "request_id": "u1"});
    let first = w.http("POST", "/v1/kernel/work", Some(body.clone())).await.1;
    let again = w.http("POST", "/v1/kernel/work", Some(body)).await.1;
    assert!(first["duplicate"] == false && again["duplicate"] == true && first["task"]["id"] == again["task"]["id"], "{first} {again}");
    let t = w.until(1, "waiting_approval").await;
    assert_eq!(w.tasks().await.len(), 1);
    let a = w.action_of(&t).await;
    // The record changes outside before approval: the target is not silently changed.
    let records = w.dir.path().join("kernel/portal-state/studio.json");
    let mut state: Value = serde_json::from_slice(&std::fs::read(&records).unwrap_or_else(|_| b"null".to_vec())).unwrap();
    if state.is_null() {
        state = json!({"projects": {"beacon": {"name": "Beacon", "status": "On hold", "due": "2 May 2027", "lead": "Sana Iqbal", "budget": "9,200", "sign_off": "Open", "version": 5, "refs": []}}, "forms": []});
    } else {
        state["projects"]["beacon"]["version"] = json!(5);
        state["projects"]["beacon"]["status"] = json!("On hold");
    }
    std::fs::write(&records, state.to_string()).unwrap();
    w.approve(&a).await;
    let t = w.until(1, "failed").await;
    assert_eq!(w.project("beacon")["status"], "On hold", "{t}");

    // A fresh one, approved, is applied and read back.
    w.ask_ws("c1", "have a look into Delta first and then get it put on hold", want_p("task_update", "Delta", "status", "On hold", "")).await;
    let t = w.until(2, "waiting_approval").await;
    let a = w.action_of(&t).await;
    assert_eq!(w.approve(&a).await.0, 200);
    let t = w.until(2, "completed").await;
    assert_eq!(w.project("delta")["status"], "On hold", "{t}");
}

#[tokio::test(flavor = "multi_thread")]
async fn rejection_revocation_and_the_open_task_limit_leave_nothing_changed() {
    let w = world(false).await;
    let new = |n: usize| json!({"template": "workspace_report", "params": {"item": "Atlas"}, "goal": "report on Atlas", "request_id": format!("q{n}")});
    w.will(json!({"facts": []}));
    w.http("POST", "/v1/kernel/work", Some(new(1))).await;
    let t = w.until(1, "waiting_approval").await;
    let before = snapshot(&w.ws(""));
    w.decide(t["action"]["id"].as_str().unwrap(), "reject", None).await;
    let t = w.until(1, "completed").await;
    assert!(t["result"].as_str().unwrap().contains("turned the change down"), "{t}");
    assert_eq!(snapshot(&w.ws("")), before);

    w.will(json!({"facts": []}));
    w.http("POST", "/v1/kernel/work", Some(new(2))).await;
    let t = w.until(2, "waiting_approval").await;
    let a = w.action_of(&t).await;
    assert_eq!(w.http("POST", "/v1/kernel/workspace/revoke", Some(json!({}))).await.0, 200);
    assert_ne!(w.approve(&a).await.0, 200);
    let t = w.task(2).await;
    assert!(t["result"].as_str().unwrap().is_empty() || t["result"].as_str().unwrap().contains("removed"), "{t}");
    assert!(!t.to_string().contains("intake screens") && !t.to_string().contains("Mira Holt"), "{t}");
    assert_eq!(snapshot(&w.ws("")), before);

    // Parked tasks stay open; past the limit a new one is refused rather than queued.
    let stuck = |n: usize| json!({"template": "email_followup", "params": {"item": "Priya"}, "goal": "handle Priya", "request_id": format!("p{n}")});
    let mut codes = vec![];
    for n in 0..10 {
        codes.push(w.http("POST", "/v1/kernel/work", Some(stuck(n))).await.0);
    }
    let open = w.tasks().await.iter().filter(|t| !["completed", "failed", "cancelled"].contains(&t["state"].as_str().unwrap())).count();
    assert!(open <= 8 && codes.contains(&409), "{open} {codes:?}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_restart_interrupts_a_waiting_task_and_resuming_needs_a_new_approval() {
    let dir = tempfile::tempdir().unwrap();
    let script = Arc::new(Mutex::new(Script::default()));
    let addr = model_server(script.clone()).await;
    let mut child = workspace_daemon(dir.path(), addr);
    let (stop, _rx) = oneshot::channel::<()>();
    let w = World { sock: dir.path().join("rt/docket/docketd.sock"), dir, script, _stop: stop };
    up(&w).await;
    w.will(json!({"facts": []}));
    w.http("POST", "/v1/kernel/work", Some(json!({"template": "workspace_report", "params": {"item": "Atlas"}, "goal": "report on Atlas", "request_id": "r1"}))).await;
    let t = w.until(1, "waiting_approval").await;
    let old = w.action_of(&t).await;
    child.kill().unwrap();
    child.wait().unwrap();

    let mut child = workspace_daemon(w.dir.path(), addr);
    up(&w).await;
    let t = w.until(1, "interrupted").await;
    assert!(t["error"].as_str().unwrap().contains("before you approved"), "{t}");
    assert_eq!(w.approve(&old).await.0, 409, "the earlier approval does not outlive the service");
    assert!(w.disk("reports/Atlas-summary.md").is_none());
    let calls = w.model_calls().len();
    assert_eq!(w.verb(&t, "resume").await.0, 200);
    let t = w.until(1, "waiting_approval").await;
    assert_eq!(w.model_calls().len(), calls, "finished steps are not run again");
    let new = w.action_of(&t).await;
    assert_ne!(new["id"], old["id"]);
    assert_eq!(w.approve(&new).await.0, 200);
    w.until(1, "completed").await;
    assert!(w.disk("reports/Atlas-summary.md").is_some());
    child.kill().unwrap();
    child.wait().unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn status_and_cancellation_come_from_the_supervisor_whatever_the_model_reads() {
    let w = world(false).await;
    let new = |n: usize, item: &str| json!({"template": "workspace_report", "params": {"item": item}, "goal": format!("report on {item}"), "request_id": format!("s{n}")});
    // A change waiting in this conversation is not what a task number means.
    w.ask_ws("c1", "create a file called todo saying buy milk", want("create_file", "todo", "", "buy milk")).await;
    let waiting = w.last_action().await;
    assert_eq!(waiting["state"], "awaiting_approval");
    w.will(json!({"facts": []}));
    w.http("POST", "/v1/kernel/work", Some(new(1, "Atlas"))).await;
    w.until(1, "waiting_approval").await;
    // Read by the model as a question about approvals, answered from the task records.
    let r = w.ask_ws("c2", "any news for me on all that?", want("describe_pending", "", "", "")).await;
    assert!(text(&r).contains("Task 1, Workspace report: Atlas") && text(&r).contains("approval"), "{r}");

    w.will_after(json!({"facts": []}), Duration::from_secs(8));
    let calls = w.model_calls().len();
    w.http("POST", "/v1/kernel/work", Some(new(2, "Ember"))).await;
    let t0 = Instant::now();
    while w.model_calls().len() == calls {
        assert!(t0.elapsed() < T);
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let r = w.say("c1", "Call off task 4.").await;
    assert_eq!(text(&r), "There is no task 4.", "{r}");
    assert_eq!(w.task(2).await["state"], "running");
    let r = w.ask_ws("c3", "I don't want number two after all", want("cancel_pending", "", "", "")).await;
    assert!(text(&r).contains("cancelled task 2"), "{r}");
    assert_eq!(w.task(2).await["state"], "cancelled");
    assert_eq!(w.task(1).await["state"], "waiting_approval");
    let held = w.actions().await.into_iter().find(|a| a["id"] == waiting["id"]).unwrap();
    assert_eq!(held["state"], "awaiting_approval", "the unrelated change still waits");
    let r = w.say("c1", "Call off task 2.").await;
    assert!(text(&r).contains("already cancelled"), "{r}");
    let r = w.say("c1", "Where is task 2?").await;
    assert!(text(&r).contains("cancelled") && !text(&r).contains("running"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_report_follows_a_stated_short_name_and_nothing_that_only_shares_a_word() {
    let w = world(false).await;
    for (path, text) in [
        ("reports/Tern-Slipway-Survey.md", "# Tern Slipway Survey\n\nAlso known as: Shearwater.\nStatus: Open\nBudget: 4,000\n"),
        ("data/costs.md", "Project: Shearwater\nBudget: 6,500\n"),
        ("data/dredging.md", "# Tern Point Dredging\n\nProject: Tern Point Dredging\nBudget: 90,000\n"),
    ] {
        std::fs::write(w.ws(path), text).unwrap();
    }
    w.will(json!({"facts": []}));
    w.http("POST", "/v1/kernel/work", Some(json!({"template": "workspace_report", "params": {"item": "Tern Slipway Survey"}, "goal": "report on the Tern Slipway Survey", "request_id": "a1"}))).await;
    let t = w.until(1, "waiting_approval").await;
    let report = w.action_of(&t).await.to_string();
    assert!(report.contains("data/costs.md") && report.contains("6,500") && report.contains("4,000"), "{report}");
    assert!(report.contains("1 possible difference: budget") && report.contains("Shearwater"), "{report}");
    assert!(!report.contains("Dredging") && !report.contains("90,000"), "{report}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_check_says_which_kinds_of_source_held_nothing() {
    let w = world(true).await;
    let r = w.ask_ws("c1", "check whether everything agrees about the Beacon project", want("task_check", "the Beacon project", "", "")).await;
    assert!(text(&r).starts_with("I've started task 1"), "{r}");
    w.will(json!({"facts": []}));
    let t = w.until(1, "waiting_approval").await;
    assert_eq!(t["title"], "Discrepancy check: Beacon", "{t}");
    let report = w.action_of(&t).await.to_string();
    assert!(report.contains("Incomplete: nothing was found in") && report.contains("mail"), "{report}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_name_shared_by_a_document_and_a_workspace_file_is_asked_about() {
    let w = world(false).await;
    std::fs::write(w.ws("data/orchard-lease-notes.md"), "Call the landlord on Friday.\n").unwrap();
    for (conv, answer) in [("c1", "the notes one"), ("c2", "the document")] {
        let r = w.ask_ws(conv, "open the orchard lease", want("read_file", "orchard lease", "", "")).await;
        assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
        assert!(text(&r).contains("Orchard-Lease.pdf") && text(&r).contains("data/orchard-lease-notes.md"), "{r}");
        let r = w.say(conv, answer).await;
        assert_eq!(r["turn"]["relation"], "clarification_answer", "{r}");
        if conv == "c1" {
            assert!(text(&r).contains("Call the landlord on Friday."), "{r}");
        } else {
            assert!(!text(&r).contains("landlord"), "{r}");
        }
    }
}
