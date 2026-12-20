# Desktop review

Checked by view tests and screenshots on a private virtual display (`screens/`, both themes). Nobody has used it by hand.

## Added

- Home: getting started, what is on / test data / off (from the running service), what Docket never does, data location,
  whether records are sealed. Opens once on first run; Ctrl+0 later.
- Speaker choice beside the microphone, with a note that levels are set in system settings.

## Gaps against the brief

- No separate Workspace or Applications views; those are used through the conversation, Tasks and the approval panel.
- No single settings page for model, permissions, retention and scheduled jobs; these are spread over Home, Memory, Tasks
  and Settings.
- First run is the Home view, not a guided flow; it does not offer a sample workspace.

## Observed rough edges

- The status bar describes the Ollama answer model ("installed, not loaded") even when Qwen4 is answering.
- Library and Memory share an icon.
- A pending memory in the Memory view still says "Say save it or discard" above Accept and Discard buttons.
- The screenshots predate the report-job label change ("Summary:" is now "Report:").

The approval window was not re-run as a GUI check in M11.
