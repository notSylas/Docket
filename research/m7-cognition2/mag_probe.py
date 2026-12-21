"""One resolver decision per named case on Magnitude: python3 mag_probe.py CATEGORY ids -> eval/magnitude.jsonl"""
import subprocess, sys
sys.path.insert(0, "eval")
import compare
compare.run("magnitude", "magnitude", "local:qwen4-35b-a3b-gsq-rco-iq3_xxs:557dd8376c7c", "off", *sys.argv[1:])
