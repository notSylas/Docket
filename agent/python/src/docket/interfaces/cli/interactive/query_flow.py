"""Query/citation-review flow: asking questions, `/mode`, `/clear`, `/show`,
and `/retry`.

Plain functions taking `session` first, matching `source_commands`/
`ingestion_ui`. Kept together per the real coupling to
`session.history`/`session.last_citations`/`session.last_question` -- these
all read and write that shared, ordered state on the session itself.
"""

from __future__ import annotations

import time
from typing import Any

from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.conversation import ConversationTurn
from docket.knowledge.retrieval.resolver import ChunkNotFoundError

from .render import number_citations, render


def get_service(session: Any) -> Any | None:
    session.sync_state()
    if not session.state.indexed:
        return None
    if session._service is not None:
        return session._service
    table = session.context.vector_writer.table
    if table is None:
        return None
    session._service = session.factory(session.context, table)
    return session._service


_SHELL_WORDS = frozenset(
    {
        "pwd", "ls", "cd", "cat", "clear", "whoami", "exit", "quit", "history",
        "top", "htop", "vim", "nano", "pip", "git", "python", "python3",
    }
)
_PATH_COMMANDS = frozenset({"cd", "ls", "cat"})
_SHELL_HINT = (
    "That looks like a shell command. Docket answers questions about your "
    "documents; use /help for commands, /exit to leave."
)
_EXIT_HINT = (
    "That looks like a shell command. To leave Docket, type /exit "
    "(use /help for commands)."
)


def shell_command_hint(text: str) -> str | None:
    """A hint when `text` is a bare common shell command (or `cd`/`ls`/`cat`
    plus a path-like argument); None for anything that could be a question."""
    parts = text.strip().split()
    if not parts:
        return None
    head = parts[0].lower()
    if head not in _SHELL_WORDS:
        return None
    if len(parts) == 1:
        return _EXIT_HINT if head in ("exit", "quit") else _SHELL_HINT
    if head in _PATH_COMMANDS and len(parts) == 2:
        arg = parts[1]
        if arg.startswith(("-", "/", "~", ".")) or "/" in arg or "\\" in arg:
            return _SHELL_HINT
    return None


def ask(session: Any, question: str, *, retry: bool = False) -> None:
    hint = None if retry else shell_command_hint(question)
    if hint is not None:
        session.say(hint)
        return
    session.last_attempted_question = question
    if not retry:
        session.retry_turn_index = None
    service = get_service(session)
    if service is None:
        if session.state.readiness_error:
            session.error(f"Could not check search readiness: {session.state.readiness_error}")
            session.say("Use /status to inspect readiness, then /retry after repairing it.")
        else:
            session.say("Nothing indexed yet -- /add a folder and /ingest it first.")
        return
    start = time.perf_counter()
    history = list(session.history)
    replace_at = session.retry_turn_index if retry else None
    if replace_at is not None:
        history = history[:replace_at]
    with session.console.status("Thinking..."):
        scope = getattr(session, "scope", None)
        if scope is None:
            result = service.ask(question, mode=session.mode, history=history)
        else:
            result = service.ask(question, mode=session.mode, history=history, scope=scope)
    elapsed = time.perf_counter() - start
    text, numbered = number_citations(result.answer, list(result.citations))
    render(session.console, result, elapsed, text, numbered)
    # History keeps the ORIGINAL tagged answer so follow-ups stay consistent.
    turn = ConversationTurn(question=question, answer=result.answer)
    if replace_at is not None:
        session.history[replace_at] = turn
    else:
        session.retry_turn_index = len(session.history)
        session.history.append(turn)
    _set_citations(session, numbered, question)
    session.sync_state()


def cmd_mode(session: Any, arg: str) -> None:
    arg = arg.lower()
    if not arg:
        session.say(f"Mode: {session.mode.value if session.mode else 'auto'}")
        return
    if arg == "auto":
        session.mode = None
    elif arg in ("fast", "agent"):
        session.mode = QueryMode(arg)
    else:
        session.say("Usage: /mode [auto|fast|agent]")
        return
    session.state.mode = arg
    session.say(f"Mode set to {arg}.")


def cmd_clear(session: Any, arg: str) -> None:
    session.history.clear()
    session.last_attempted_question = None
    session.retry_turn_index = None
    _set_citations(session, [], None)
    session.sync_state()
    session.say("Conversation history cleared.")


def _set_citations(session: Any, citations: list[Any], question: str | None) -> None:
    session.last_citations = citations
    session.last_question = question
    session.state.citations = tuple(
        (n, c.source_display_name) for n, c in enumerate(citations, 1)
    )


def cmd_show(session: Any, arg: str) -> None:
    if not session.last_citations:
        session.say("No answer yet — ask a question first.")
        return
    try:
        n = int(arg)
    except ValueError:
        session.say("Usage: /show <n>")
        return
    total = len(session.last_citations)
    if not 1 <= n <= total:
        session.say(f"No citation {n} in the last answer (it has {total}).")
        return
    citation = session.last_citations[n - 1]
    try:
        evidence = session.context.resolver.resolve(citation.chunk_id)
    except ChunkNotFoundError:
        session.say("That evidence is no longer available (source changed or removed).")
        return
    header = f"[{n}] {evidence.source_display_name}"
    if evidence.heading:
        header += f" — {evidence.heading}"
    session.console.print(header, style="bold", markup=False, highlight=False)
    session.say(evidence.location or "Location unavailable.", style="dim")
    session.say()
    session.say(evidence.text)
    session.say()
    session.say(f"chunk {evidence.chunk_id}", style="dim")


def cmd_retry(session: Any, arg: str) -> None:
    question = session.last_attempted_question
    if not question:
        session.say("Nothing to retry yet.")
        return
    ask(session, question, retry=True)
