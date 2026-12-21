"""Three synthetic images, one question each, on Qwen4 with its projector (llama.cpp). No screen is captured: the chart and
the invoice are drawn here, the third is this project's own window rendered earlier from test data."""
import base64, http.client, io, json, pathlib, sys, time
from PIL import Image, ImageDraw, ImageFont
H = pathlib.Path(__file__).parent
F = lambda s: ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", s)

im = Image.new("RGB", (900, 560), "white"); d = ImageDraw.Draw(im)
d.text((30, 20), "Loaves sold per day (test data)", "black", F(28))
for i, (day, v) in enumerate([("Mon", 120), ("Tue", 95), ("Wed", 143), ("Thu", 88), ("Fri", 131)]):
    x = 90 + i * 150; d.rectangle([x, 500 - v * 2.8, x + 90, 500], fill="#2563eb"); d.text((x + 20, 510), day, "black", F(22))
    d.text((x + 22, 470 - v * 2.8), str(v), "black", F(22))
im.save(H / "chart.png")
im = Image.new("RGB", (900, 560), "white"); d = ImageDraw.Draw(im)
for i, line in enumerate(["INVOICE NW-4471 (made up)", "Billed to: Harbour Foods", "", "Item              Qty   Unit    Amount", "Flour 25 kg        6    1,150   6,900",
                          "Yeast 1 kg        10      240   2,400", "Delivery                          650", "", "Total due                       9,950", "Pay by 18 January 2027"]):
    d.text((50, 40 + i * 46), line, "black", ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 28))
im.save(H / "invoice.png")

QUESTIONS = [("chart", H / "chart.png", "Which day sold the most loaves and how many?", ["wed", "143"]),
             ("invoice", H / "invoice.png", "What is the total due and by which date?", ["9,950", "18 january"]),
             ("window", H.parent / "screenshots/3-preview.png", "What is waiting for approval, and which two buttons are offered?", ["atlas-check", "approve", "reject"])]


def post(path, body):
    c = http.client.HTTPConnection("127.0.0.1", 11599, timeout=600); c.request("POST", path, json.dumps(body)); r = c.getresponse()
    return r.status, json.loads(r.read())


rows = []
for name, path, question, expect in QUESTIONS:
    url = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    post("/__mode", {"real": True, "category": "contingency", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})
    t = time.time()
    status, v = post("/api/chat", {"model": "qwen4", "stream": False, "options": {"num_predict": 200, "temperature": 0, "seed": 7},
                                   "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": question}]}]})
    said = (v.get("message") or {}).get("content", "")
    rows.append({"name": name, "status": status, "seconds": round(time.time() - t, 2), "prompt_tokens": v.get("prompt_eval_count"),
                 "ok": all(x in said.lower() for x in expect), "question": question, "answer": said, "error": v.get("error")})
    print(json.dumps(rows[-1])[:400])
(H / "results.json").write_text(json.dumps(rows, indent=1))
