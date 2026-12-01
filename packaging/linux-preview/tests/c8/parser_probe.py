#!/usr/bin/env python3
"""Scratch parser validation, never ingestion. Run with OS network isolation.

An audit hook additionally records/refuses Internet connections, including those
made by parser downloaders that ignore Hugging Face's offline environment flags.
"""
import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import socket
import sys
import traceback


def main():
    p = argparse.ArgumentParser()
    p.add_argument('fixture', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--fast', action='store_true', help='Test the existing Tier 1 PDF/DOCX text parser only')
    args = p.parse_args()
    attempts = []

    def audit(event, values):
        if event == 'socket.getaddrinfo':
            attempts.append('DNS ' + repr(values[:2]))
            raise PermissionError('C8 parser probe denies Internet name resolution')
        if event == 'socket.connect' and values[0].family in (socket.AF_INET, socket.AF_INET6):
            attempts.append(repr(values[1]))
            raise PermissionError('C8 parser probe denies Internet connections')

    sys.addaudithook(audit)
    result = {'fixture': args.fixture.name, 'fixture_sha256': hashlib.sha256(args.fixture.read_bytes()).hexdigest(),
              'docling_version': metadata.version('docling'), 'network_attempts': attempts,
              'stage': 'tier1-fast-text' if args.fast else 'docling'}
    try:
        from docket.infra.parsing.docling_wrapper import DoclingParser
        if args.fast:
            from docket.infra.parsing.fast_text import parse_fast
            parsed = parse_fast(args.fixture)
        else:
            parsed = DoclingParser().parse('c8-synthetic', args.fixture)
        result.update(status='parsed', text=parsed.text, pages_with_images=len(parsed.page_images))
    except Exception as e:
        result.update(status='blocked', error_type=type(e).__name__, error=str(e))
        traceback.print_exc()
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
