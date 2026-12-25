# Listening state and modes (desktop interface, version 1)

The voice program (`docket-voice`, `docket-voice-rd talk --hands-free`) publishes what it is doing in a small JSON file and
takes commands from a line-based control file. No socket, no audio and no transcript text goes through either file.

## Paths

| | Flag | Environment (read by the launcher) | Launcher default |
|---|---|---|---|
| state file (read by the UI) | `--state-file PATH` | `DOCKET_VOICE_STATE` | `$XDG_RUNTIME_DIR/docket/voice-state.json` |
| control file (written by the UI) | `--control PATH` | `DOCKET_VOICE_CONTROL` | `$XDG_RUNTIME_DIR/docket/voice-control` |
| starting mode | `--listen wake\|ptt\|continuous` | `DOCKET_VOICE_MODE` | `ptt` |
| stop/name heard over a reply | `--voice-stop on\|off` | `DOCKET_VOICE_STOP` | `off` |

Without `XDG_RUNTIME_DIR` the launcher uses `$XDG_DATA_HOME/docket/run` (or `~/.local/share/docket/run`).

## State file

Replaced atomically (write to a temporary name, then rename) on every change and at least every 2 s.

```json
{"version":1,"state":"standby","mode":"wake","continuous_remaining_s":null,"pid":1234,"updated_ms":1766570000000}
```

- `state`: one of
  - `disabled` - muted or mode off: the microphone is not used.
  - `standby` - only the wake phrase ("Hey Kivon, ...") starts a request (in `ptt` mode: nothing is listened to).
  - `activated` - the next thing said is taken as a request (wake phrase heard, a question was asked back, push-to-talk held,
    or continuous conversation is on). A UI should show a visible "listening" indicator.
  - `processing` - a request is being worked on.
  - `speaking` - a reply is playing.
  - `interrupting` - the reply is being cut off.
  - `cancelled` - a turn was just cancelled (shown for about 1 s, then the next state).
- `mode`: `wake`, `ptt` (default), `continuous`, `off`.
- `continuous_remaining_s`: seconds left of a continuous session, else `null`. Whenever `mode` is `continuous`, show an
  indicator and a one-click way to send `mode wake`.
- Stale file: treat voice as not running if `updated_ms` is more than 6 s old or `pid` is gone. On a normal exit the file
  says `"state":"disabled","mode":"off"`.

## Control commands (append one line each to the control file)

| Line | Effect |
|---|---|
| `mode wake` | wake-phrase listening (opt-in). Also ends a continuous session at once. |
| `mode ptt` | push-to-talk only. |
| `ptt start` / `ptt end` | hold / release to talk (works in any mode except disabled). Release sends what was said. |
| `ptt hold` | as `ptt start` while a key is held: a pause does not send; `ptt end` (or the 30 s limit) does. |
| `mode continuous [SECONDS]` | opt-in continuous conversation, bounded: default 120 s, at most 600 s, then back to the previous mode. |
| `mode off` | disabled: microphone audio is discarded. `mode wake` turns it on again. |
| `m` | mute / unmute toggle (unchanged). |
| `x` | cancel: stop speaking and cancel the running turn (the keyboard / button fallback for "stop"). |
| `q` | (terminal only) quit. |

The state file also carries `"ptt": true` while a request opened by talking is in progress (`activated` alone also follows the wake phrase).

The same lines typed in the terminal that runs `docket-voice` do the same. Only lines appended after start-up are read.
A UI should only append to the file, never truncate it while the voice program runs.

## Rules that hold in every mode

- After a reply, listening returns to `standby` unless continuous conversation is on.
- When the assistant has just asked a question ("first or second?"), a short matching answer is accepted for 10 seconds
  without the wake phrase; other speech is ignored.
- With `DOCKET_VOICE_STOP=on`, "stop" and the wake name can cut off a reply that is playing (off by default). `x` and
  `ptt start` always cancel. In hands-free modes a spoken "stop" also cancels a request that is still being processed.
- Recognition runs off the control loop: `x`, `m`, `mode ...` and `ptt start` act at once even if a recogniser is slow or
  hung. An utterance that cannot be recognised within 8 s is dropped, not sent.
- Voice never approves a tool action. Approval is only the desktop's approval control.
- There is no speaker recognition: anyone (or a television) who says the wake phrase is heard. The wake phrase is not a
  security boundary.

## Why hands-free and spoken interruption are off by default

Both were measured only with synthetic speech on virtual audio devices and a software model of a room. Nothing here shows how
they behave with a real microphone and loudspeaker.

- Ending a turn: on the held-out set (run before recognition moved off the control loop) 4 of 30 unfinished sentences with a 1-2 s pause were still sent early (criterion: none),
  and the 95th percentile of end-of-speech to commit was above its 1.6 s target.
- "Stop" over a reply: about 1 in 7 was missed across simulated echo paths (criterion: none).
