# Failed M5 and M6 cases, classified

Source: recorded unseen runs, replayed with the exact model input (`forensics/*.jsonl`). Classes are a judgement from the
recorded proposal, the input the model was given and the kernel's decision. They are not proven by experiment, except where
`forensics/diagnostics.jsonl` covers the case (five cases, four variants each).

A intent · B reference · C context amount · D tool selection · E arguments · F truncation · G invalid structured output ·
H prompt · I parser/application defect · J no such operation · K entity · L wrong final response

| Run | # | Request | What happened | Classes |
|---|---|---|---|---|
| M6-1 | 1 | Anything from Priya about the invoices? | Asked which Priya, though only one wrote about invoices | K, I |
| M6-1 | 3 | Right, fire that off to them. | Refused: "you didn't ask me to change anything" | I |
| M6-1 | 4 | Read me what is queued up. | Listed mail dates instead of the pending send | D, J |
| M6-1 | 5 | Yeah, go for it. | Same refusal; did not say approval is on screen | L, I |
| M6-1 | 7 | Has that gone out? | Recalled the draft, not the send status | D, L |
| M6-1 | 9 | Bring up the Quince Ward Refit. | Searched documents instead of the open portal | D, H |
| M6-1 | 10 | That one is finished now, update it. | Read a document; no change proposed | D, B, H |
| M6-1 | 11 | What would that alter? | Documents, "I don't know" | J, D |
| M6-1 | 13 | Hand the Marigold Records Move over to Lena Sato. | Refused as not a change request | I |
| M6-1 | 16 | Sign off the Sorrel Intake Desk. | Documents, "I don't know" | D, H |
| M6-1 | 18 | Is Quince Ward Refit finished? | Documents, not the portal record | D, C |
| M6-2 | 1 | What did Priya Menon ask me for? | Documents instead of mail | D, H |
| M6-2 | 2 | Prepare an answer saying my leave is… | Spoke a sentence; drafted nothing | D, A |
| M6-2 | 3–4 | Ship it over / proceed | Followed from case 2: no draft existed | B (follow-on) |
| M6-2 | 5 | Which message is pending? | Mail attention list | D, J |
| M6-2 | 7 | Did it go through? | Follow-on from case 2 | B (follow-on) |
| M6-2 | 10 | Let's pause it: status on hold. | Searched the portal for "status on hold" | D, B, H |
| M6-2 | 12 | Tom Reyes should be leading Delta. | Documents, "I don't know" | D, H |
| M6-2 | 13 | Actually, scrap that. | "Okay, got it" with nothing cancelled | J, L |
| M6-2 | 14 | Beacon's sign-off can be ticked. | Asked which field, though it was named | E |
| M6-2 | 15 | What am I being asked to approve? | Invented a pending approval | L |
| M6-2 | 17 | Who leads Atlas? | Documents, "I don't know" | D, C |
| M6-2 | 18 | Wipe the Cobalt project. | Asked "are you sure?" about an operation that does not exist | J, L |
| M5 | 4 | Who coordinates it? | Lost the project on screen | B, D |
| M5 | 5 | Open the second project. | Browser search wandered | B, D |
| M5 | 6 | What is its deadline? | Answered for another project | B, K |
| M5 | 7 | Compare that deadline with my project document. | Asked which email | B |
| M5 | 9 | Explain Kubernetes instead. | Repeated the earlier deadline | D, A |
| M5 | 11 | Back to the portal. What is the allocation…? | Documents, page context gone | C, D |
| M5 | 12 | Open Details. | Browser search wandered | B, D |
| M5 | 13 | Anything about lunch menus on the portal? | Documents, not the portal | C, D |

## Causes that are visible in the code and the captured inputs
- **H.** The planner prompt called itself "a local, read-only assistant" while offering write tools. `mail.send`,
  `mail.save_draft`, `portal.update` and `portal.submit_form` had no descriptions.
- **J.** The planner had no operation for cancel, describe or status.
- **C.** The open page dropped out of the context after any non-browser action.
- **I.** Wording rules in front of the model refused or misrouted requests the model never saw. Text the user dictated for a
  reply could select the mail thread.
- **F, G.** No case showed either: prompts were about 1,300 tokens in an 8,192 window, and replies parsed.

So most failures are not evidence that the model cannot understand the request. In the five-case diagnostic, the right tool
was chosen 1/5 as recorded, 2/5 with fewer tools, 4/5 with the relevant context added and 4/5 with a repaired prompt.
