//! Typed and spoken turns are one conversation.
use super::tests::app;
use super::*;

#[test]
fn typed_questions_carry_the_conversation_and_voice_turns_join_it() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.messages.clear();
    let said = |q: &str, ans: &str| {
        vec![
            Message::User(q.into()),
            Message::Answer {
                result: AskResult {
                    answer: ans.into(),
                    ..Default::default()
                },
                wall_s: 1.0,
            },
        ]
    };
    a.messages
        .extend(said("What was the revenue in March?", "10450 USD"));
    a.messages.push(Message::Cancelled);
    a.messages.extend(said("And April?", "11200 USD"));
    a.messages
        .push(Message::User("What is the difference between them?".into())); // the question being sent
    let h = a.conversation_history();
    assert_eq!(
        h.iter().map(|t| t.question.as_str()).collect::<Vec<_>>(),
        ["What was the revenue in March?", "And April?"]
    );
    assert_eq!(h[1].answer, "11200 USD");
}
