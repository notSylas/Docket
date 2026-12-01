#!/usr/bin/env python3
"""Probe the selected Linux fallback OCR stage with downloads refused.

No ingestion, registry monkeypatch, substitute OCR engine or document indexing.
Run in isolate.py; records the first missing-resource/ABI/network boundary.
"""
import json
from pathlib import Path
import socket
import sys
import traceback


def main():
    attempts = []

    def deny(event, args):
        if event == 'socket.getaddrinfo':
            attempts.append('DNS ' + repr(args[:2]))
            raise PermissionError('C8 refuses parser asset downloads')
        if event == 'socket.connect' and args[0].family in (socket.AF_INET, socket.AF_INET6):
            attempts.append(repr(args[1]))
            raise PermissionError('C8 refuses parser asset downloads')

    sys.addaudithook(deny)
    result = {'stage': 'default Linux OCR fallback: RapidOCR torch', 'network_attempts': attempts}
    try:
        from docling.datamodel.accelerator_options import AcceleratorOptions
        from docling.datamodel.pipeline_options import RapidOcrOptions
        from docling.models.stages.ocr.rapid_ocr_model import RapidOcrModel
        model = RapidOcrModel(enabled=True, artifacts_path=None, options=RapidOcrOptions(backend='torch'),
                              accelerator_options=AcceleratorOptions(device='cpu'))
        # RapidOCR initializes lazily: constructing the reader is insufficient.
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new('RGB', (700, 120), 'white')
        ImageDraw.Draw(image).text((20, 30), 'C8 lighthouse AMBER 42', fill='black', font=ImageFont.load_default(size=32))
        output = model.reader(np.array(image))
        result.update(status='inferred', text=repr(output))
    except Exception as exc:
        result.update(status='blocked', error_type=type(exc).__name__, error=str(exc))
        traceback.print_exc()
    Path(sys.argv[1]).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
