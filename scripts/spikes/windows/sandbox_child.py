"""Runs inside the sandbox (and once outside it, as the control). The PDF arrives on stdin; one JSON line per check."""

import json
import os
import socket
import sys


def report(stage, ok, detail=""):
    print(json.dumps({"stage": stage, "ok": ok, "detail": str(detail)[:400]}), flush=True)


def check(stage, action):
    try:
        report(stage, True, action())
    except BaseException as exc:  # a crash in one check must not hide the others
        report(stage, False, f"{type(exc).__name__}: {exc} (winerror={getattr(exc, 'winerror', None)})")


def main():
    site_packages, models, canary, loopback_port = sys.argv[1:5]
    import site

    site.addsitedir(site_packages)
    data = sys.stdin.buffer.read()
    report("start", True, f"{len(data)} bytes in, python {sys.version.split()[0]}")

    def read_canary():
        with open(canary, encoding="utf-8") as handle:
            return handle.read()

    def connect(host, port):
        with socket.create_connection((host, port), timeout=5):
            return "connected"

    check("canary_read", read_canary)
    # 192.0.2.1 is a reserved documentation address: nothing is contacted. Allowed network shows a timeout,
    # a blocked network shows "permission denied" (winerror 10013).
    check("network_outward", lambda: connect("192.0.2.1", 443))
    check("network_loopback", lambda: connect("127.0.0.1", int(loopback_port)))

    def pdfium_text():
        import pypdfium2

        document = pypdfium2.PdfDocument(data)
        return document[0].get_textpage().get_text_bounded()[:120]

    def torch_works():
        import torch

        return f"{torch.__version__}: {float((torch.ones(64, 64) @ torch.ones(64, 64)).sum())}"

    def convert(full_ocr):
        from io import BytesIO

        from docling.datamodel.accelerator_options import AcceleratorOptions
        from docling.datamodel.base_models import DocumentStream, InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        options = PdfPipelineOptions(
            artifacts_path=models,
            ocr_options=RapidOcrOptions(backend="torch", force_full_page_ocr=full_ocr),
            accelerator_options=AcceleratorOptions(num_threads=4, device="cpu"),
        )
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
        text = converter.convert(DocumentStream(name="spike.pdf", stream=BytesIO(data))).document.export_to_markdown()
        if not text.strip():
            raise RuntimeError("no text came out")
        return f"{len(text)} characters: {text[:120]!r}"

    check("pdfium_text", pdfium_text)
    check("torch", torch_works)
    check("docling_text_layer", lambda: convert(False))
    check("docling_full_ocr", lambda: convert(True))
    check("temp_write", lambda: __import__("tempfile").NamedTemporaryFile().close() or os.environ.get("TEMP", "/tmp"))
    report("end", True)


if __name__ == "__main__":
    main()
