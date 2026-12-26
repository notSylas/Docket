//! Mail from chat and speech as one assistant: a draft built on a document finding, a thread summed up, and nothing
//! sent, saved or removed without the owner. Synthetic mailbox and scripted model only.

use super::*;

#[tokio::test(flavor = "multi_thread")]
async fn a_draft_may_state_what_the_files_were_found_to_say_and_says_where_from() {
    let w = World::start_mail().await;
    w.will(tool("mail.search", json!({"about": "deployment"})));
    w.say("c1", "Find the latest deployment email").await;
    let before = std::fs::read(mail_file(&w)).unwrap();
    let body = "The rent is 42,000 rupees a month.";
    let asked = "Draft a reply to that email telling them the rent";

    // Nothing in the conversation says it yet: a model's figure is not put in a message.
    w.will(tool("mail.reply_preview", json!({"body": body})));
    let r = w.say("c1", asked).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");

    w.will(ask_doc("What is the rent for Orchard?"));
    let found = w.say("c1", "What is the rent for Orchard?").await;
    assert!(text(&found).contains("42,000"), "{found}");

    w.will(tool("mail.reply_preview", json!({"body": body})));
    let r = w.say("c1", asked).await;
    assert!(
        text(&r).starts_with("Draft preview only")
            && text(&r).contains(body)
            && text(&r).contains("come from your files: Orchard-Lease.pdf"),
        "{r}"
    );
    assert_eq!(
        r["turn"]["action"]["derived_from"][0], found["turn"]["action"]["id"],
        "{r}"
    );
    // A figure the files did not give is still refused.
    w.will(tool(
        "mail.reply_preview",
        json!({"body": "The rent is 43,500 rupees a month."}),
    ));
    let r = w.say("c1", asked).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert_eq!(std::fs::read(mail_file(&w)).unwrap(), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_thread_is_summed_up_from_its_own_messages_and_cannot_be_removed() {
    let w = World::start_mail().await;
    let before = std::fs::read(mail_file(&w)).unwrap();
    w.will(tool(
        "mail.read",
        json!({"about": "deployment", "show": "history"}),
    ));
    let r = w
        .say("c1", "Summarise the deployment email thread for me")
        .await;
    assert!(
        r["turn"]["status"] == "answered" && r["turn"]["grounding"] == "email",
        "{r}"
    );
    assert!(
        !r["turn"]["citations"].as_array().unwrap().is_empty(),
        "{r}"
    );

    // There is no tool that removes or changes a message, whatever is proposed.
    w.will(tool("mail.delete", json!({"about": "deployment"})));
    let r = w.say("c1", "Delete that email").await;
    assert_eq!(r["turn"]["status"], "denied", "{r}");
    assert!(r["turn"]["action"].is_null(), "{r}");
    assert_eq!(std::fs::read(mail_file(&w)).unwrap(), before);
}
