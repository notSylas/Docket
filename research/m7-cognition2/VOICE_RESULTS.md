# Voice: recorded audio only, no microphone or speaker, no person

## Spoken approval
Prepared changes, now including file create, rename, copy, edit and open, are summarised: what, where, not done yet,
check the screen. File contents are not read. Asking for the full preview reads it.

## Interruption (14 cases at 3 echo levels, stub kernel; 42 runs)
All as expected: no false interruption, no old reply resumed. Silence within 7 ms of detection (objective 200 ms).
Stops landed between 1.3 s before and 0.35 s after the interrupting words ended. Includes the new file-preview case.
One further run with Qwen4 generating and the embedding model loaded also passed.

## End to end with Qwen4 (one run per request, `voice-qwen4.json`), ms after the request ended
| Request | Wake/endpoint | Transcript | "One moment." | Result | Outcome |
|---|---|---|---|---|---|
| Which files talk about the data import | 689 | 1186 | 1687 | 3336 | **Wrong: heard "data in port" and searched "port"** |
| Rename the Delta progress file | 798 | 1382 | 1883 | 2916 | Correct proposal |
| Something light | 709 | 1180 | 1681 | 3098 | Correct |

Also seen: the whole search-result list was read aloud, including a hostile line from a file. Fixed afterwards by
formatting hits as a list; that fix was not re-run through audio. Paths are spoken awkwardly ("reports/the Atlas budget
report"), and "Delta Week 51" lost "51" in the spoken summary; both remain.

## Coexistence
Speech adds about 1.27 GB of GPU memory at peak and 1.57 GB of process memory. With Qwen4 (shared setup) and embedding:
16.56 of 17.1 GB.

Not tested: a real microphone, speaker, room, accent or person; cold speech start; playback latency at the device.
