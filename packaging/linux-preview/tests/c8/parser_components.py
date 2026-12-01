"""Read default PDF options and OCR registry URLs offline, without fetching."""
import argparse
import json
from pathlib import Path
import socket
import sys


def main():
    p = argparse.ArgumentParser()
    p.add_argument('output', type=Path)
    a = p.parse_args()

    def deny(event, args):
        if event == 'socket.getaddrinfo' or (event == 'socket.connect' and args[0].family in (socket.AF_INET, socket.AF_INET6)):
            raise PermissionError('C8 network denied')

    sys.addaudithook(deny)
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.models.stages.ocr import rapid_ocr_model as r
    result = {'pdf_options': PdfPipelineOptions().model_dump(mode='json'), 'ocr_assets': {}}
    for language in ['ch', 'en']:
        resolved = r._resolve_rapidocr(language, 'torch')
        assets = r._rapidocr_artifacts(Path('RapidOcr'), r._backend_to_engine_type('torch'),
                                      resolved.ppocr_version, resolved.rapidocr_code)
        result['ocr_assets'][language] = {
            'version': resolved.ppocr_version.value, 'rec_code': resolved.rapidocr_code,
            'files': {str(path): url for asset in assets.values() for path, url in asset.files.items()},
        }
    a.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result['ocr_assets'], indent=2))


if __name__ == '__main__':
    main()
