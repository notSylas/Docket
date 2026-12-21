# Rebuild
1. git archive the base commit in CONFIG.txt into an empty directory.
2. Unpack sources.tar.gz over it and check MANIFEST.sha256.
3. cd app && cargo build --offline --release; cd voice-rd/runtime && . ./env.sh && cargo build --offline --release.
4. app/kernel.sh up --data ~/docket-kernel-scratch --sample --mail
Not included: model weights, virtual environments, recordings, credentials, and voice-rd/build (local speexdsp and WebRTC headers, whisper.cpp). The voice runtime does not build without that folder.
