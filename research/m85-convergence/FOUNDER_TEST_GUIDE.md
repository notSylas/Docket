# M8.5: founder test guide

Everything is synthetic and simulated: no mail leaves the computer. Typed test first:

```
cd /home/pc/Desktop/Rajdeep_Dev/Local_Agent-convergence
app/inference/qwen4.sh up --data /home/pc/docket-m85-try --sample --actions --mail --web --site studio --workspace
```

Try, in order:

1. Put together a report on Atlas from my files.
2. How far have you got?
3. Call off task 1.
4. Call off task 9.
5. Tell Priya the fix goes out on Thursday.
6. What files are in my workspace?
7. The Harbour Foods one.

Check: statuses match the task list, only the named task is cancelled, nothing is sent until you approve it in the desktop.

Voice (your microphone and speaker, only when you choose to), against the same running daemon, in a second terminal:

```
cd /home/pc/Desktop/Rajdeep_Dev/Local_Agent-convergence/voice-rd/runtime
. ./env.sh
target/release/docket-voice-rd talk --answerer kernel --socket /home/pc/docket-m85-try/.kernel/d.sock --hands-free --wake on --wake-names kivon,kivan --assistant Kivon --stt parakeet --tts supertonic --voice F1
```

Note what it heard for: "Hey Kivon, stop speaking", a name it does not know, and saying "Stop" over a long reply. Interruption was only ever tested in simulation. There is no voice approval. Never interrupt on our account: stop whenever you like. `app/kivon-rc.sh` is the older release candidate and was not tested in M8.5.

Stop with `app/inference/qwen4.sh stop --data /home/pc/docket-m85-try`.
