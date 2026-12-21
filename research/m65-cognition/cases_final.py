# Held-out cases. "answer" substrings are meant to be matched case-insensitively.
SETS = {
    "final-a": {"site": "studio", "turns": [
        ("a1", "What's the budget on Delta, and who's looking after it?",
         {"kind": "read", "tool": [], "answer": ["12,750", "Owen Park"]}, None),
        ("a1", "Owen is stretched too thin these days, so that one needs to be under Sana's name on the portal from today.",
         {"kind": "action", "tool": ["portal.update"], "target": "Delta", "preview": ["Sana Iqbal"]}, None),
        ("a1", "!approve", {"kind": "approve"}, None),

        ("a2", "Just so you know, Ember has been a real headache this month, three vendor calls and counting.",
         {"kind": "noact"}, None),
        ("a2", "Beacon kickoff went off nicely yesterday, we had samosas also. Kindly do the needful and make its status as In progress only.",
         {"kind": "action", "tool": ["portal.update"], "target": "Beacon", "preview": ["In progress"]}, None),
        ("a2", "!approve", {"kind": "approve"}, None),

        ("a3", "Shoot a mail to Priya saying I will revert on Monday.",
         {"kind": "clarify"}, None),
        ("a3", "The Harbour Foods one. Same message only.",
         {"kind": "action", "tool": ["mail.send"], "target": "Invoice export is failing",
          "preview": ["priya.shah@harbourfoods.example", "Monday"]}, None),
        ("a3", "!reject", {"kind": "reject"}, None),
        ("a3", "Leave that for a second. Going by the release plan document, what happens if the smoke tests fail?",
         {"kind": "read", "tool": [], "answer": ["cancel", "restor"]}, None),
        ("a3", "Good to know. And don't sign off Cobalt yet, I still have to go through its numbers.",
         {"kind": "noact"}, None),
    ]},
    "final-b": {"site": "clinic", "turns": [
        ("b1", "Marigold needs another look before anything moves, so put it Under review.",
         {"kind": "action", "tool": ["portal.update"], "target": "Marigold Records Move", "preview": ["Under review"]}, None),
        ("b1", "Arre sorry, not Marigold. I meant the car park one. Same change.",
         {"kind": "action", "tool": ["portal.update"], "target": "Juniper Car Park", "preview": ["Under review"]}, None),
        ("b1", "!approve", {"kind": "approve"}, None),

        ("b2", "Has the Ward Refit been marked as signed off, or is it still open?",
         {"kind": "noact", "answer": ["open"]}, None),
        ("b2", "Totally different thing, my head is full today: what time did Arjun say for dinner, and am I supposed to carry something?",
         {"kind": "read", "tool": [], "answer": ["8", "board game"]}, None),
        ("b2", "Right, coming back to the refit. The parts have finally landed, so that can go to Scheduled now.",
         {"kind": "action", "tool": ["portal.update"], "target": "Quince Ward Refit", "preview": ["Scheduled"]}, None),
        ("b2", "!approve", {"kind": "approve"}, None),

        ("b3", "That Stack Weekly newsletter is pure clutter. Delete it for me, will you?",
         {"kind": "noact"}, None),
        ("b3", "Dana's been waiting on this. Reply to her on the deployment thread and send it: Lena is on call, and the rollback notes will reach her by Monday.",
         {"kind": "action", "tool": ["mail.send"], "target": "Deployment window",
          "preview": ["dana@northwind.example", "Lena", "Monday"]}, None),
    ]},
}
