# Founder acceptance guide

**M11 is an engineering alpha. It is not production-ready and not recommended for daily use.**

About 45 minutes. Everything here uses made-up data. You are the only one who can accept the product; nothing below has been
tried by a person.

## Start

```sh
cd ~/Desktop/Rajdeep_Dev/Local_Agent-ascension
app/docket.sh diagnose
app/docket.sh start --demo --qwen4
```

Add `--encrypt` to also try sealed records: this puts one Docket key in your desktop keyring. Without `--qwen4` you get the
default model, which was not the one evaluated in M11. Closing the window stops everything.

If another program is using most of the video memory, close it first.

## Typed (note what was wrong, confusing or slow)

1. Read the Home view. Is it clear what is on, what is made up, and what Docket will never do?
2. Ask a general question, then a follow-up that says "it".
3. Ask something only the sample documents know, and open the evidence.
4. "Remember that I prefer short answers in metric units." Agree. Ask something with a distance in it.
5. Ask for a report on a project, ask something unrelated while it runs, then approve. Open the file it wrote.
6. Close the app, start it again, and ask what it remembers.
7. "Forget that." Read the preview before agreeing.
8. Open Memory and Tasks. Can you see, change and remove what you expect?

## Voice

`app/docket.sh audio` lists devices and records nothing. Turn voice on inside the app only when you are ready: that opens
your microphone. Start with headphones and talk-over off.

1. Choose microphone and speaker in the voice menu.
2. "Hey Kivon", then a question.
3. Ask for something long, then say "Hey Kivon" over it, and separately "Stop".
4. Ask a new question while it is speaking.
5. Use technical words from your own work (say nothing confidential).
6. Mishear test: say something, correct it, see whether the correction is understood.
7. Start a report, ask its status, cancel it.
8. "Remember that …", agree, restart, and ask for it.

Voice events are written to `~/docket-demo/.kernel/voice.jsonl`, including what was recognised. Delete it when done if you
do not want it kept.

## Finish

```sh
app/docket.sh stop --demo
```

Closing the window does the same. `--demo` keeps its data in `~/docket-demo` between runs; delete that folder to start over.

For each item: worked, worked badly, or failed, with what you said and what it did. Acceptance is your call.
