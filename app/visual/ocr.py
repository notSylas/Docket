"""Text in one picture, with where it is: RapidOCR with the models already installed, on the CPU.
ocr.py PICTURE  ->  {"regions": [{"text", "box": [x, y, w, h], "score"}], "ms"}"""
import json
import sys
import time

started = time.monotonic()
from rapidocr import EngineType, RapidOCR  # noqa: E402

# The PyTorch weights that are already installed, on the CPU: onnxruntime is not, and nothing may be downloaded.
engine = RapidOCR(params={"Global.log_level": "critical", "Det.engine_type": EngineType.TORCH, "Cls.engine_type": EngineType.TORCH, "Rec.engine_type": EngineType.TORCH})
result = engine(sys.argv[1])
regions = []
for corners, text, score in zip(result.boxes if result.boxes is not None else [], result.txts or [], result.scores or []):
    xs, ys = [p[0] for p in corners], [p[1] for p in corners]
    regions.append({"text": str(text)[:200], "box": [int(min(xs)), int(min(ys)), int(max(xs) - min(xs)), int(max(ys) - min(ys))], "score": round(float(score), 3)})
print(json.dumps({"regions": regions[:80], "ms": round((time.monotonic() - started) * 1000)}))
