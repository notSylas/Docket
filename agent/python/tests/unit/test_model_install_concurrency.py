"""Scratch-only installation races with scripted download bytes; no HTTP/model calls."""
from concurrent.futures import ThreadPoolExecutor
import os
import hashlib
import io
import multiprocessing
from pathlib import Path
import threading
import time
from unittest import mock

import pytest

from docket.inference.models import manager

DATA = b'SYNTHETIC weights only' * 4096
SHA = hashlib.sha256(DATA).hexdigest()


class Reply(io.BytesIO):
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): self.close()


def test_two_copies_serialize_and_recheck_the_verified_destination(tmp_path, monkeypatch):
    source = tmp_path / 'source'; source.write_bytes(DATA)
    destination = tmp_path / 'component'
    start = threading.Barrier(2)
    finish = manager._finish_part
    promoted = []
    def slow(*args):
        promoted.append('enter')
        time.sleep(.02)
        finish(*args)
        promoted.append('exit')
    monkeypatch.setattr(manager, '_finish_part', slow)
    def install():
        start.wait(timeout=5)
        manager.copy_verified(source, destination, SHA)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(install) for _ in range(2)]
        for job in jobs: job.result(timeout=5)
    assert promoted == ['enter', 'exit']
    assert destination.read_bytes() == DATA and not Path(str(destination) + '.part').exists()


def test_download_and_copy_share_the_same_lock(tmp_path, monkeypatch):
    source = tmp_path / 'source'; source.write_bytes(DATA)
    destination = tmp_path / 'component'
    start = threading.Barrier(2)
    monkeypatch.setattr(manager.urllib.request, 'urlopen', lambda *a, **k: Reply(DATA))
    def install(copy):
        start.wait(timeout=5)
        if copy: manager.copy_verified(source, destination, SHA)
        else: manager.download_verified('https://fixture.invalid/component', destination, len(DATA), SHA)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(install, copy) for copy in (True, False)]
        for job in jobs: job.result(timeout=5)
    assert destination.read_bytes() == DATA and not Path(str(destination) + '.part').exists()


def test_interrupted_and_corrupt_parts_recover_without_weakening_hash_checks(tmp_path, monkeypatch):
    destination = tmp_path / 'component'
    part = Path(str(destination) + '.part')
    part.write_bytes(b'corrupt'.ljust(len(DATA), b'!'))
    with pytest.raises(manager.ModelError, match='checksum mismatch'):
        manager.download_verified('https://fixture.invalid/component', destination, len(DATA), SHA)
    assert not part.exists() and not destination.exists()
    part.write_bytes(DATA[:100])
    seen = []
    def reply(request, **kwargs):
        seen.append(request.get_header('Range'))
        response = Reply(DATA[100:])
        response.status = 206
        return response
    monkeypatch.setattr(manager.urllib.request, 'urlopen', reply)
    manager.download_verified('https://fixture.invalid/component', destination, len(DATA), SHA)
    assert seen == ['bytes=100-'] and destination.read_bytes() == DATA


def _copy_process(source, destination, barrier, queue):
    try:
        barrier.wait(timeout=5)
        manager.copy_verified(Path(source), Path(destination), SHA)
        queue.put('ok')
    except Exception as e:
        queue.put(type(e).__name__)


def test_lock_serializes_two_process_installers(tmp_path):
    ctx = multiprocessing.get_context('fork' if hasattr(os, 'fork') else 'spawn')
    source = tmp_path / 'source'; source.write_bytes(DATA)
    destination = tmp_path / 'component'
    barrier, queue = ctx.Barrier(2), ctx.Queue()
    processes = [ctx.Process(target=_copy_process, args=(str(source), str(destination), barrier, queue)) for _ in range(2)]
    try:
        for process in processes: process.start()
        for process in processes:
            process.join(timeout=10)
            assert process.exitcode == 0
        assert [queue.get(timeout=2) for _ in processes] == ['ok', 'ok']
        assert destination.read_bytes() == DATA
    finally:
        for process in processes:
            if process.is_alive(): process.terminate(); process.join()
        queue.close()
