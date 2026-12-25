"""Swappable inference backend abstraction.

Callers (retrieval, query service, agent, ...) depend on the `InferenceGateway`
Protocol and docket's own exception types below -- never on the `ollama`
package directly. This keeps the rest of the codebase free of any dependency
on how/where generation and embedding actually happen, and lets tests swap in
`FakeInferenceGateway` instead of talking to a real model server.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from typing import Callable, Iterable, Iterator, Protocol, Sequence, runtime_checkable

import httpx
import ollama as _ollama

from docket.core.config import settings

logger = logging.getLogger(__name__)

# A leading reasoning block some models emit inline in `response` (Ollama
# normally moves it to the separate `thinking` field, so this is a backstop).
_LEADING_THINK_RE = re.compile(r"\A\s*<think>.*?</think>\s*", re.DOTALL)


def strip_think_block(text: str) -> str:
    """`text` without a leading `<think>...</think>` block (if any)."""
    return _LEADING_THINK_RE.sub("", text, count=1)


class ThinkStreamFilter:
    """Incremental `strip_think_block`: feed text pieces, get the visible text.

    Only a *leading* `<think>...</think>` block is removed (same rule as
    `strip_think_block`). Text is held back only while it could still turn out
    to be the start of such a block; once it cannot be, everything flows
    through unchanged. `flush()` releases whatever is still held at the end.
    """

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._state = "start"  # start -> (thinking ->) passthrough

    def feed(self, piece: str) -> str:
        if self._state == "passthrough":
            return piece
        if self._state == "trim":
            piece = piece.lstrip()
            if piece:
                self._state = "passthrough"
            return piece
        self._buf += piece
        if self._state == "start":
            stripped = self._buf.lstrip()
            if not stripped:
                return ""
            if stripped.startswith(self._OPEN):
                self._state = "thinking"
                self._buf = stripped[len(self._OPEN):]
            elif self._OPEN.startswith(stripped):
                return ""  # could still become "<think>"
            else:
                self._state = "passthrough"
                out, self._buf = self._buf, ""
                return out
        if self._state == "thinking":
            end = self._buf.find(self._CLOSE)
            if end < 0:
                return ""
            rest = self._buf[end + len(self._CLOSE):]
            self._buf = ""
            self._state = "trim"
            piece = rest
        if self._state == "trim":
            piece = piece.lstrip() if piece else ""
            if piece:
                self._state = "passthrough"
            return piece
        return ""

    def flush(self) -> str:
        """Held text at end of stream. An unterminated think block is dropped,
        a held partial like "<thi" that never completed is released."""
        out = self._buf if self._state == "start" else ""
        self._buf = ""
        self._state = "passthrough"
        return out


class InferenceError(Exception):
    """Base class for errors raised by an `InferenceGateway`.

    Raised instead of letting a raw exception from the underlying inference
    library (e.g. `ollama`) leak out of the gateway.
    """


class InferenceUnavailableError(InferenceError):
    """The inference backend could not be reached or failed unexpectedly.

    Covers connection failures (e.g. Ollama isn't running) as well as other
    backend-side failures that aren't a "model not found" case.
    """


class InferenceConfigError(InferenceError):
    """The model configuration is invalid (no model id, "null", blank). Raised before any request is sent; never retried."""


_NOT_A_MODEL = {"", "null", "none", "nil", "undefined", "nan"}


def require_model_id(model: object, what: str = "generation model") -> str:
    """The model id as a string, or `InferenceConfigError`. A null, empty or placeholder id would be sent to the provider and
    counted as a request that cannot succeed."""
    text = model.strip() if isinstance(model, str) else ""
    if text.lower() in _NOT_A_MODEL or any(c.isspace() for c in text):
        raise InferenceConfigError(f"The {what} is not configured (got {model!r}); no request was sent.")
    return text


class GenerationRefusedError(InferenceError):
    """A generation request was refused before it reached the model (the generation budget is spent).

    Not an infrastructure fault and not retryable: no fallback path may answer by asking again, because a refused call
    is not a call that was made. Callers that catch `InferenceError` to fall back must let this one through."""


class ModelNotFoundError(InferenceError):
    """The requested model is not available on the inference backend.

    For Ollama this typically means the model hasn't been pulled yet
    (`ollama pull <model>`).
    """


@runtime_checkable
class InferenceGateway(Protocol):
    """Interface for a backend capable of text generation and embedding."""

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        """Returns the generated text response."""
        ...

    def embed(self, text: str) -> list[float]:
        """Returns the embedding vector for a single piece of text."""
        ...

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Returns one embedding vector per text, in the same order. Must
        return exactly `len(texts)` vectors."""
        ...

    def describe_image(self, image_bytes: bytes, *, prompt: str, model: str, **opts) -> str:
        """Returns a short text description of an image, produced by a
        vision-language model.

        Used only as a retrieval-ranking signal (`docket.knowledge.index.visual_index`)
        -- the returned description is never citable evidence and must never
        be shown to a user or flow into `validate_citations`/
        `EvidenceResolver`."""
        ...


@runtime_checkable
class StreamingInferenceGateway(Protocol):
    """Optional capability: incremental generation. Callers must check with
    `isinstance(gateway, StreamingInferenceGateway)` and fall back to
    `generate` when absent. Not part of `InferenceGateway` so existing
    implementations stay valid."""

    def generate_stream(self, *, system: str, prompt: str, **opts) -> Iterator[str]:
        """Yields visible text pieces as they are generated (reasoning blocks
        removed). Raises an `InferenceError` -- possibly after some pieces
        were already yielded -- if generation fails."""
        ...


QUERY_INSTRUCTION = "Given a question, retrieve the passages that answer it"


def format_query_for_embedding(query: str) -> str:
    """Query text to embed. With `settings.embed_query_instruct` on, wraps it in
    Qwen3-Embedding's instruct format; documents are never wrapped."""
    if settings.embed_query_instruct:
        return f"Instruct: {QUERY_INSTRUCTION}\nQuery: {query}"
    return query


def embed_texts(
    gateway: InferenceGateway,
    texts: Sequence[str],
    *,
    batch_size: int | None = None,
    max_attempts: int = 3,
    backoff_seconds: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
    between_batches: Callable[[], None] | None = None,
) -> list[list[float]]:
    """Embed `texts` in batches of `batch_size`, preserving order.

    `between_batches`, when given, is called before every batch (the tiered
    indexer uses it to yield to a question being answered).

    Each batch is retried (up to `max_attempts` calls, with a doubling
    backoff) only on `InferenceUnavailableError`; `ModelNotFoundError` and
    anything else propagates immediately. A batch that returns a different
    number of vectors than texts raises rather than letting records and
    vectors drift out of alignment.
    """
    size = batch_size if batch_size is not None else settings.embed_batch_size
    if size < 1:
        raise ValueError(f"batch_size must be >= 1 (got {size})")
    texts = list(texts)
    vectors: list[list[float]] = []
    for start in range(0, len(texts), size):
        if between_batches is not None:
            between_batches()
        batch = texts[start : start + size]
        for attempt in range(1, max_attempts + 1):
            try:
                result = gateway.embed_batch(batch)
                break
            except InferenceUnavailableError:
                if attempt == max_attempts:
                    raise
                sleep(backoff_seconds * 2 ** (attempt - 1))
        if len(result) != len(batch):
            raise InferenceError(
                f"embed_batch returned {len(result)} vectors for {len(batch)} texts"
            )
        if vectors and result and len(result[0]) != len(vectors[0]):
            raise InferenceError("the embedding model changed its vector size between batches")
        vectors.extend(result)
    return vectors


_REFUSAL_MARKERS = ("generation cap reached",)


def _generation_refused(exc: BaseException) -> bool:
    """True when the exception, or what it wraps, is the generation guard's refusal."""
    seen = 0
    while exc is not None and seen < 6:
        if any(marker in str(exc) for marker in _REFUSAL_MARKERS):
            return True
        exc, seen = (exc.__cause__ or exc.__context__), seen + 1
    return False


def is_transient(exc: BaseException) -> bool:
    """A failure of the connection or the service itself, before any reply: worth asking again. Never the generation guard's
    refusal, never a 4xx (the request was understood and refused), never anything that is not a transport or 5xx/408/429 error."""
    import httpx

    if _generation_refused(exc):
        return False
    if isinstance(exc, (ConnectionError, TimeoutError, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError,
                        httpx.WriteError, httpx.TimeoutException)):
        return True
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = getattr(getattr(exc, "response", None), "status_code", None)
    return isinstance(status, int) and (status in (408, 429) or 500 <= status < 600)


def call_with_retry(call: Callable, *, retries: int, backoff: float, sleep: Callable[[float], None] = time.sleep):
    """`call()`, repeated after a transient failure up to `retries` times with a doubling pause. Whatever is not transient, and the
    failure that outlasts the repeats, propagate unchanged for the caller to translate."""
    attempt = 0
    while True:
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 -- classified below; anything not transient is re-raised as it was
            if attempt >= max(0, int(retries)) or not is_transient(exc):
                raise
            logger.warning("transient inference failure (%s); repeating (%d of %d)", type(exc).__name__, attempt + 1, retries)
            sleep(max(0.0, float(backoff)) * 2 ** attempt)
            attempt += 1


def _translate_error(exc: Exception, model: str) -> InferenceError:
    """Map an exception raised by the `ollama` package to an `InferenceError`."""
    # ollama-python raises the builtin ConnectionError when the underlying
    # httpx request can't connect at all (e.g. Ollama isn't running).
    if _generation_refused(exc):
        return GenerationRefusedError(f"The generation budget is spent; the request was not sent (model={model!r}).")
    if isinstance(exc, ConnectionError):
        return InferenceUnavailableError(
            f"Could not reach Ollama (model={model!r}): {exc}"
        )

    if isinstance(exc, _ollama.ResponseError):
        message = str(getattr(exc, "error", exc))
        status_code = getattr(exc, "status_code", None)
        # Ollama returns HTTP 404 with an "... not found ..." message when a
        # model hasn't been pulled. Key off the status code primarily, with a
        # text fallback in case that ever changes.
        if status_code == 404 or "not found" in message.lower():
            return ModelNotFoundError(
                f"Model {model!r} is not available on Ollama "
                f"(try `ollama pull {model}`): {message}"
            )
        return InferenceUnavailableError(
            f"Ollama request failed (status={status_code}): {message}"
        )

    return InferenceUnavailableError(
        f"Unexpected error communicating with Ollama (model={model!r}): {exc}"
    )


def _chain(*iterables: Iterable) -> Iterator:
    for it in iterables:
        yield from it


# A server that accepts a connection and then stops answering must not hang a question or an import for ever. The read
# limit is per wait for data, generous enough for a cold model load and a long non-streamed answer.
OLLAMA_TIMEOUT = httpx.Timeout(600.0, connect=10.0, write=60.0)


def checked_vectors(vectors, count: int) -> list[list[float]]:
    """`count` unit-length vectors of one dimension, or `InferenceError`: nothing empty, zero or non-finite reaches an
    index, and every provider is normalised the way the Rust service normalises (`kernel/embed.rs`)."""
    try:
        rows = [[float(x) for x in vector] for vector in vectors]
    except (TypeError, ValueError):
        raise InferenceError("the embedding model returned something that is not a vector") from None
    if len(rows) != count:
        raise InferenceError(f"embeddings returned {len(rows)} vectors for {count} texts")
    out = []
    for row in rows:
        norm = math.sqrt(sum(x * x for x in row))
        if not row or len(row) != len(rows[0]) or not math.isfinite(norm) or norm == 0.0:
            raise InferenceError("the embedding model returned an empty, zero, non-finite or inconsistent vector")
        out.append(row if abs(norm - 1.0) < 1e-6 else [x / norm for x in row])
    return out


class OllamaGateway:
    """`InferenceGateway` backed by a local Ollama server."""

    def __init__(self, gen_model: str | None = None, embed_model: str | None = None, *, config=None):
        self._settings = config if config is not None else settings
        self.gen_model = gen_model or self._settings.gen_model
        self.embed_model = embed_model or self._settings.embed_model
        self._think_unsupported: set[str] = set()
        self._shown: dict[str, object] = {}  # `/api/show` replies; a failed lookup is asked again
        self._clients: dict[tuple[str, str], object] = {}

    def _backend(self):
        """What makes the Ollama calls. With the default provider settings that is the `ollama` package itself (which reads
        OLLAMA_HOST); with a configured host or token it is a client for that host carrying the Authorization header. A host
        that is not this machine raises `InferenceConfigError` unless remote inference is allowed; nothing is sent then."""
        from docket.inference.providers import provider

        config = provider.resolve(self._settings)
        if config.kind != "ollama":
            raise InferenceConfigError(f"OllamaGateway cannot serve inference_provider={config.kind!r}; use make_gateway().")
        if config.is_default:
            default = getattr(getattr(_ollama, "_client", None), "_client", None)  # the package's own client has no limit
            if default is not None:
                default.timeout = OLLAMA_TIMEOUT
            return _ollama
        headers = config.headers()
        key = (config.host, headers.get("Authorization", ""))
        if key not in self._clients:
            self._clients[key] = _ollama.Client(host=config.host, headers=headers or None, timeout=OLLAMA_TIMEOUT)
        return self._clients[key]

    def _reasoned(self, model: str, opts: dict) -> dict:
        """The options as sent: defaults applied, and `think` set from what the model can do and the `reasoning` setting. A caller
        that passes `think=False` wants none (the lowest level from a model that cannot be switched off); otherwise the setting
        decides. Reasoning's room is added to the reply limit and the window."""
        from docket.inference.providers import capabilities

        opts = dict(opts)
        options = dict(opts.get("options") or {})
        # self._settings.num_ctx/num_predict are defaults, not overrides: a caller
        # that already put num_ctx/num_predict in its own `options` dict
        # (e.g. eval/judge.py's JUDGE_OPTS) wins.
        options.setdefault("num_ctx", self._settings.num_ctx)
        options.setdefault("num_predict", self._settings.num_predict)
        opts["options"] = options
        if model in self._think_unsupported:
            opts.pop("think", None)
            return opts
        if model not in self._shown:
            try:
                self._shown[model] = self._backend().show(model)
            except Exception as exc:  # not a generation; without a reply the name decides, and the real call reports faults
                logger.debug("no model description for %r (%s)", model, type(exc).__name__)
        level = "off" if opts.get("think") is False else getattr(self._settings, "reasoning", "auto")
        think, room = capabilities.think_value(capabilities.reasoning_style(model, self._shown.get(model)), level)
        opts["think"] = think
        if room:
            for key in ("num_ctx", "num_predict"):
                if options[key] and options[key] > 0:  # -1 means unlimited
                    options[key] += room
        return opts

    def _generate_response(self, *, system: str, prompt: str, **opts):
        """Raw `ollama.generate` response (dict-like) with default options
        applied (`_reasoned`). `think` is dropped for good on this gateway for
        a model the server rejects it for (HTTP 400 "does not support
        thinking"), and the call is retried once without it."""
        opts = dict(opts)
        # Per-call model override (e.g. a smaller rewrite model); None or
        # absent means this gateway's own generation model.
        model = require_model_id(opts.pop("model", None) or self.gen_model)
        backend = self._backend()
        opts = self._reasoned(model, opts)
        retry = self._retry()
        try:
            try:
                return call_with_retry(lambda: backend.generate(model=model, system=system, prompt=prompt, **opts), **retry)
            except _ollama.ResponseError as exc:
                if opts.get("think") is None or "think" not in str(getattr(exc, "error", exc)).lower():
                    raise
                logger.warning(
                    "model %r rejected think=%r (%s); retrying without it",
                    model, opts["think"], exc,
                )
                self._think_unsupported.add(model)
                opts.pop("think")
                return call_with_retry(lambda: backend.generate(model=model, system=system, prompt=prompt, **opts), **retry)
        except Exception as exc:
            raise _translate_error(exc, model) from exc

    def _retry(self) -> dict:
        return {"retries": int(getattr(self._settings, "inference_retries", 0) or 0),
                "backoff": float(getattr(self._settings, "inference_retry_backoff_seconds", 0.5))}

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        response = self._generate_response(system=system, prompt=prompt, **opts)
        text = strip_think_block(response["response"])
        if not text.strip():
            model = opts.get("model") or self.gen_model
            sent = self._reasoned(model, {k: v for k, v in opts.items() if k != "model"})
            if self._thought_away_the_budget(response, sent):
                text = strip_think_block(self._generate_response(system=system, prompt=prompt, **{**opts, "think": False})["response"])
        return text

    @staticmethod
    def _thought_away_the_budget(response, opts: dict) -> bool:
        """An empty reply is recorded with the provider's own account of it (termination reason, token counts). True only when
        thinking was on and the token limit was reached before any answer text: the one case worth asking once more without
        thinking. The second reply is judged like any other; it is never asked a third time."""
        def field(name: str):
            try:
                return response[name]
            except (KeyError, TypeError, AttributeError):
                return None

        thinking = field("thinking")
        logger.warning("empty reply: done_reason=%s prompt_eval_count=%s eval_count=%s thinking_chars=%s think=%s",
                       field("done_reason"), field("prompt_eval_count"), field("eval_count"),
                       len(thinking) if isinstance(thinking, str) else 0, opts.get("think"))
        # "low" is the least a level-taking model does: asking again would send the same request.
        return opts.get("think") not in (None, False, "low") and field("done_reason") == "length"

    def generate_stream(self, *, system: str, prompt: str, **opts) -> Iterator[str]:
        """Streaming twin of `generate`: same options and `think` handling,
        yields text pieces. Errors (also mid-stream) become `InferenceError`."""
        opts = dict(opts)
        model = require_model_id(opts.pop("model", None) or self.gen_model)
        think_filter = ThinkStreamFilter()
        backend = self._backend()
        asked = opts  # the caller's own options, for a repeat
        opts = self._reasoned(model, opts)

        def open_stream(call_opts: dict):
            it = iter(backend.generate(model=model, system=system, prompt=prompt, stream=True, **call_opts))
            # The request is sent lazily; pull the first chunk here so a
            # rejected option surfaces before anything is yielded.
            first = next(it, None)
            return first, it

        retry = self._retry()  # only the opening of the stream is repeated: a stream that has produced text is never restarted
        try:
            try:
                first, it = call_with_retry(lambda: open_stream(opts), **retry)
            except _ollama.ResponseError as exc:
                if opts.get("think") is None or "think" not in str(getattr(exc, "error", exc)).lower():
                    raise
                logger.warning("model %r rejected think=%r (%s); retrying without it", model, opts["think"], exc)
                self._think_unsupported.add(model)
                opts.pop("think")
                first, it = call_with_retry(lambda: open_stream(opts), **retry)
            chunks: Iterable = ([] if first is None else [first])
            last, answered = None, False
            for chunk in _chain(chunks, it):
                last = chunk
                piece = think_filter.feed(chunk["response"] or "")
                if piece:
                    answered = answered or bool(piece.strip())
                    yield piece
            tail = think_filter.flush()
            if tail:
                answered = answered or bool(tail.strip())
                yield tail
            if not answered and last is not None and self._thought_away_the_budget(last, opts):
                again = strip_think_block(self._generate_response(system=system, prompt=prompt, **{**asked, "model": model, "think": False})["response"])
                if again:
                    yield again
        except Exception as exc:
            raise _translate_error(exc, model) from exc

    def embed_digest(self) -> str | None:
        """The configured server's digest of the embedding model, `None` where it cannot be had."""
        try:
            held = {m.model: m.digest for m in self._backend().list().models}
        except Exception:  # only a fingerprint: embedding itself reports a server that is missing or refused
            return None
        name = str(self.embed_model)
        return held.get(name) or held.get(f"{name}:latest") or None

    def embed(self, text: str) -> list[float]:
        require_model_id(self.embed_model, "embedding model")
        backend = self._backend()
        try:
            response = backend.embed(model=self.embed_model, input=text)
        except Exception as exc:
            raise _translate_error(exc, self.embed_model) from exc
        return checked_vectors(response["embeddings"][:1], 1)[0]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        require_model_id(self.embed_model, "embedding model")
        backend = self._backend()
        try:
            response = backend.embed(model=self.embed_model, input=list(texts))
        except Exception as exc:
            raise _translate_error(exc, self.embed_model) from exc
        return checked_vectors(response["embeddings"], len(texts))

    def describe_image(self, image_bytes: bytes, *, prompt: str, model: str, **opts) -> str:
        require_model_id(model, "vision model")
        # Use the same capability lookup, budgets and unsupported-thinking recovery as text generation.
        return self.generate(system="", prompt=prompt, model=model, images=[image_bytes], **opts)


class FakeInferenceGateway:
    """In-memory `InferenceGateway` test double -- no network, no model server.

    - `generate()` returns a configurable canned string (echoing the prompt by
      default).
    - `embed()` returns a deterministic, hash-derived vector: the same input
      text always produces the same vector, which is enough for tests that
      need embeddings to behave consistently (e.g. similarity/ranking checks)
      without a real embedding model.

    Calls are recorded on `generate_calls` / `embed_calls` / `describe_image_calls`
    so tests can assert on what was asked of the gateway.
    """

    def __init__(
        self,
        canned_response: str | None = None,
        embed_dim: int = 32,
        canned_description: str | None = None,
        stream_pieces: Sequence[str] | None = None,
        stream_error: Exception | None = None,
    ):
        self.canned_response = canned_response
        self.embed_dim = embed_dim
        self.canned_description = canned_description
        # Streaming double: `stream_pieces` (default: the canned response in
        # 4-char pieces) are yielded in order; `stream_error`, if set, is
        # raised after them (mid-stream failure).
        self.stream_pieces = list(stream_pieces) if stream_pieces is not None else None
        self.stream_error = stream_error
        self.generate_calls: list[dict] = []
        self.embed_calls: list[str] = []
        self.embed_batch_calls: list[list[str]] = []
        self.describe_image_calls: list[dict] = []

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        self.generate_calls.append({"system": system, "prompt": prompt, **opts})
        if self.canned_response is not None:
            return self.canned_response
        return f"[fake response to: {prompt}]"

    def generate_stream(self, *, system: str, prompt: str, **opts) -> Iterator[str]:
        self.generate_calls.append({"system": system, "prompt": prompt, "stream": True, **opts})
        pieces = self.stream_pieces
        if pieces is None:
            text = self.canned_response if self.canned_response is not None else f"[fake response to: {prompt}]"
            pieces = [text[i : i + 4] for i in range(0, len(text), 4)]
        yield from pieces
        if self.stream_error is not None:
            raise self.stream_error

    def embed(self, text: str) -> list[float]:
        self.embed_calls.append(text)
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        repeated = (digest * ((self.embed_dim // len(digest)) + 1))[: self.embed_dim]
        return [byte / 255.0 for byte in repeated]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        # Records each text on `embed_calls` (as `embed` does) and each call
        # on `embed_batch_calls`, so tests can assert on either.
        self.embed_batch_calls.append(list(texts))
        return [self.embed(text) for text in texts]

    def describe_image(self, image_bytes: bytes, *, prompt: str, model: str, **opts) -> str:
        self.describe_image_calls.append(
            {"image_bytes": image_bytes, "prompt": prompt, "model": model, **opts}
        )
        if self.canned_description is not None:
            return self.canned_description
        return f"[fake description of a {len(image_bytes)}-byte image]"


def make_gateway(config=None, **kwargs) -> InferenceGateway:
    """The gateway for the configured provider kind (`inference_provider`). Refuses a remote host that is not allowed before
    building anything."""
    from docket.inference.providers import provider

    active = config if config is not None else settings
    kind = provider.resolve(active).kind
    if kind == "openai_compatible":
        from docket.inference.providers.openai_compat import OpenAICompatibleGateway

        return OpenAICompatibleGateway(config=active, **kwargs)
    return OllamaGateway(config=active, **kwargs)
