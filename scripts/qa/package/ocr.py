"""Print "OCR [name, text]" for each image (local RapidOCR torch models; used by the package suite's content checks)."""
import sys, json, logging
from rapidocr import RapidOCR, EngineType
logging.disable(logging.CRITICAL)
o = RapidOCR(params={k + ".engine_type": EngineType.TORCH for k in ("Det", "Cls", "Rec")})
for p in sys.argv[1:]:
    r = o(p)
    print("OCR " + json.dumps([p.split("/")[-1], " ".join(r.txts or [])]))
