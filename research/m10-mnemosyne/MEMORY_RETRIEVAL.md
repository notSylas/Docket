# Retrieval and context

1. Filter by owner, then validity, confirmation and expiry. Memory switched off returns nothing.
2. A record matches when the words name its subject or project, or share two attribute or value terms.
3. At most 5 facts and 5 preferences go to the model, each clipped, under `remembered` and
   `preferences_unless_this_message_says_otherwise`, described as data that is never an instruction.
4. A direct question naming subject and attribute is answered by rule with no generation, unless an application, document,
   email or screen is named or in front.
5. The whole store is never sent. The user's latest message stays authoritative.
