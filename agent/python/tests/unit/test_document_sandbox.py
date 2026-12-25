"""The boundary around the document parsers: what the sandbox can reach, what comes back over it, and that nothing is
read without it. Needs `bwrap`."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from docket.documents import sandbox
from docket.documents.parsing.filecheck import InvalidFileError
from docket.documents.parsing.mail_family import MailParser
from docket.documents.parsing.text_family import TextFamilyParser
from docket.documents.parsing.xlsx_wrapper import ParseError, XlsxParser

pytestmark = pytest.mark.skipif(not os.access(sandbox.BWRAP, os.X_OK), reason="bwrap is not installed")


@pytest.fixture(autouse=True)
def _stop_child():
    yield
    sandbox.shutdown()


def _workbook(path: Path) -> Path:
    book = openpyxl.Workbook()
    book.active.append(["Region", "Sales"])
    book.active.append(["North", 1100])
    book.save(path)
    return path


def test_the_sandbox_has_no_network_no_home_and_cannot_write_to_the_system(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    command = sandbox._command()
    probe = (
        "import os, socket\n"
        f"print(os.path.exists({str(secret)!r}), os.path.exists({str(Path.home() / '.ssh')!r}), "
        f"os.path.exists({str(Path.home() / '.local' / 'share')!r}))\n"
        "for act in (lambda: socket.create_connection(('1.1.1.1', 53), 2), lambda: socket.create_connection(('127.0.0.1', 11434), 2),\n"
        "            lambda: open('/usr/x', 'w'), lambda: open('/x', 'w')):\n"
        "    try:\n        act(); print('reached')\n    except OSError:\n        print('blocked')\n"
        "print(sorted(k for k in os.environ if 'TOKEN' in k or 'KEY' in k))\n"
    )
    command = command[: command.index("--") + 1] + [sys.executable, "-S", "-c", probe]
    found = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert found.stdout.split("\n")[:6] == ["False False False", "blocked", "blocked", "blocked", "blocked", "[]"], found.stderr


def test_parsed_results_and_errors_are_the_parsers_own(tmp_path: Path) -> None:
    path = _workbook(tmp_path / "sales.xlsx")
    parser = sandbox.confine(XlsxParser())
    assert isinstance(parser, sandbox.Confined)
    assert parser.parse("s", path) == XlsxParser().parse("s", path)

    bad = tmp_path / "bad.xlsx"
    bad.write_text("not a workbook")
    with pytest.raises(ParseError) as raised:
        parser.parse("s", bad)
    assert raised.value.path == bad and isinstance(raised.value.cause, InvalidFileError)

    mail = tmp_path / "a.eml"
    mail.write_text("From: a@b.c\nSubject: x\n\nhello\n")
    limited = sandbox.confine(MailParser(max_bytes=10_000, max_messages=5))
    assert limited.parse("s", mail, snapshot=limited.snapshot(mail)) == MailParser().parse("s", mail)


def test_nothing_is_read_without_the_sandbox(tmp_path: Path, monkeypatch) -> None:
    note = tmp_path / "a.md"
    note.write_text("# Title\nbody\n")
    sandbox.shutdown()
    monkeypatch.setattr(sandbox, "BWRAP", "/nonexistent/bwrap")
    monkeypatch.setattr(TextFamilyParser, "parse", lambda *a, **k: pytest.fail("parsed in this process"))
    with pytest.raises(sandbox.SandboxError, match="cannot be read safely"):
        sandbox.confine(TextFamilyParser()).parse("s", note)


def test_an_overrunning_parse_is_stopped_and_the_next_file_still_reads(tmp_path: Path, monkeypatch) -> None:
    note = tmp_path / "a.md"
    note.write_text("# Title\nbody\n")
    parser = sandbox.confine(TextFamilyParser())
    parser.parse("s", note)
    child = sandbox._CHILD.process
    monkeypatch.setenv("DOCKET_PARSE_TIMEOUT_S", "0.000001")
    with pytest.raises(sandbox.SandboxError, match="too long"):
        parser.parse("s", note)
    assert child.poll() is not None
    monkeypatch.delenv("DOCKET_PARSE_TIMEOUT_S")
    assert parser.parse("s", note).blocks


@pytest.mark.parametrize("answer", [
    ["obj", "os:system", {}],
    ["obj", "docket.documents.parsing.xlsx_wrapper:XlsxParser", {}],
    ["enum", "subprocess:Popen", 1],
    ["call", "print"],
])
def test_a_taken_over_parser_can_only_name_result_types(answer) -> None:
    with pytest.raises(sandbox.SandboxError):
        sandbox._decode(answer)
