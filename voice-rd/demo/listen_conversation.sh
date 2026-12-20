#!/usr/bin/env bash
# Blind rating of the eight conversational replies in four voices. Do not open samples/conversation_blind/KEY.json until you have finished.
exec python3 -I "$(dirname "$0")/listen_conversation.py"
