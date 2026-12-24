"""`InferenceGateway` for an OpenAI-compatible server (`/v1/chat/completions`, `/v1/embeddings`).

Same contract as `OllamaGateway`: the model id is refused when null or blank before any request, a remote host is refused unless
allowed (`provider.resolve`), errors are `InferenceError` subclasses, and every generation request goes over httpx where the
project's generation ledger counts it (`scripts/alpha/ledger.py` guards `httpx.Client.send` for the provider's port, including
the default 80 and 443). Embeddings are not generations and are not counted.

Ollama-only options are translated or dropped: `options.num_predict` -> `max_tokens`; `temperature`, `top_p`, `seed`, `stop`
are passed; `num_ctx` and `think` have no OpenAI equivalent and are dropped; `format` "json" or a schema becomes `response_format`.
"""

from __future__ import annotations

import base64
import json
from typing import Any, Iterator

import httpx

from docket.core.config import settings
from docket.inference.providers.gateway import (
    call_with_retry, GenerationRefusedError, InferenceConfigError, InferenceError, InferenceUnavailableError, ModelNotFoundError,
    ThinkStreamFilter, _generation_refused, require_model_id, strip_think_block,
)

_PASS = ("temperature", "top_p", "seed", "stop")


def _translate(exc: Exception, model: str) -> InferenceError:
    if isinstance(exc, InferenceError):
        return exc
    if _generation_refused(exc):
        return GenerationRefusedError(f"The generation budget is spent; the request was not sent (model={model!r}).")
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            detail = exc.response.json().get("error", {})
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError):
            message = ""
        message = (message or "")[:200]
        if code == 404 or "model_not_found" in str(message).lower() or "does not exist" in str(message).lower():
            return ModelNotFoundError(f"Model {model!r} is not available on the provider: {message or 'HTTP 404'}")
        if code in (401, 403):
            return InferenceUnavailableError(f"The provider rejected the credentials (HTTP {code}).")
        return InferenceUnavailableError(f"The provider request failed (status={code}): {message}")
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, ConnectionError)):
        return InferenceUnavailableError(f"Could not reach the provider (model={model!r}): {type(exc).__name__}")
    return InferenceUnavailableError(f"Unexpected error communicating with the provider (model={model!r}): {type(exc).__name__}")


def _sniff_mime(data: bytes) -> str:
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


class OpenAICompatibleGateway:
    def __init__(self, gen_model: str | None = None, embed_model: str | None = None, *, config=None,
                 client: httpx.Client | None = None, timeout: float = 600.0):
        self._settings = config if config is not None else settings
        self.gen_model = gen_model or self._settings.gen_model
        self.embed_model = embed_model or self._settings.embed_model
        self._client = client
        self._timeout = timeout

    def _provider(self):
        from docket.inference.providers import provider

        config = provider.resolve(self._settings)
        if config.kind != "openai_compatible":
            raise InferenceConfigError(f"OpenAICompatibleGateway cannot serve inference_provider={config.kind!r}.")
        return config

    def _http(self) -> httpx.Client:
        if self._client is None:   # no proxies from the environment, no redirects: the token goes to the configured host only
            self._client = httpx.Client(timeout=httpx.Timeout(self._timeout, connect=10.0), trust_env=False, follow_redirects=False)
        return self._client

    def _payload(self, model: str, messages: list[dict], opts: dict) -> dict[str, Any]:
        options = dict(opts.get("options") or {})
        body: dict[str, Any] = {"model": model, "messages": messages}
        predict = options.get("num_predict", self._settings.num_predict)
        if isinstance(predict, int) and predict > 0:
            body["max_tokens"] = predict
        for key in _PASS:
            if options.get(key) is not None:
                body[key] = options[key]
        fmt = opts.get("format")
        if fmt == "json":
            body["response_format"] = {"type": "json_object"}
        elif isinstance(fmt, dict):
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "docket", "schema": fmt}}
        return body

    def _post(self, config, path: str, body: dict, model: str, *, stream: bool = False, retry: bool = False):
        """One request. With `retry` (generation requests) a failure of the connection or the service before any reply is repeated
        a bounded number of times; each repeat is built and sent afresh, so the generation guard on `httpx.Client.send` counts it."""
        headers = {"Content-Type": "application/json", **config.headers()}

        def once():
            request = self._http().build_request("POST", config.host + path, json=body, headers=headers)
            response = self._http().send(request, stream=stream)
            if response.status_code >= 400:
                if stream:
                    response.read()
                response.raise_for_status()
            return response

        try:
            if not retry:
                return once()
            return call_with_retry(once, retries=int(getattr(self._settings, "inference_retries", 0) or 0),
                                   backoff=float(getattr(self._settings, "inference_retry_backoff_seconds", 0.5)))
        except Exception as exc:  # noqa: BLE001 -- everything leaves as an InferenceError
            raise _translate(exc, model) from exc

    def _messages(self, system: str, prompt: str) -> list[dict]:
        out: list[dict] = []
        if system:
            out.append({"role": "system", "content": system})
        out.append({"role": "user", "content": prompt})
        return out

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        opts = dict(opts)
        model = require_model_id(opts.pop("model", None) or self.gen_model)
        config = self._provider()
        response = self._post(config, "/v1/chat/completions", self._payload(model, self._messages(system, prompt), opts), model, retry=True)
        try:
            return strip_think_block(response.json()["choices"][0]["message"]["content"] or "")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise InferenceUnavailableError("The provider answered without a message.") from exc

    def generate_stream(self, *, system: str, prompt: str, **opts) -> Iterator[str]:
        opts = dict(opts)
        model = require_model_id(opts.pop("model", None) or self.gen_model)
        config = self._provider()
        body = self._payload(model, self._messages(system, prompt), opts)
        body["stream"] = True
        response = self._post(config, "/v1/chat/completions", body, model, stream=True, retry=True)
        think = ThinkStreamFilter()
        try:
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
                except (ValueError, KeyError, IndexError, TypeError):
                    continue
                piece = think.feed(delta)
                if piece:
                    yield piece
            tail = think.flush()
            if tail:
                yield tail
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc, model) from exc
        finally:
            response.close()

    def embed(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = require_model_id(self.embed_model, "embedding model")
        config = self._provider()
        response = self._post(config, "/v1/embeddings", {"model": model, "input": list(texts)}, model)
        try:
            rows = sorted(response.json()["data"], key=lambda r: r.get("index", 0))
            vectors = [[float(x) for x in row["embedding"]] for row in rows]
        except (ValueError, KeyError, TypeError) as exc:
            raise InferenceUnavailableError("The provider answered the embedding request without vectors.") from exc
        if len(vectors) != len(texts):
            raise InferenceError(f"embeddings returned {len(vectors)} vectors for {len(texts)} texts")
        return vectors

    def describe_image(self, image_bytes: bytes, *, prompt: str, model: str, **opts) -> str:
        model = require_model_id(model, "vision model")
        config = self._provider()
        url = f"data:{_sniff_mime(image_bytes)};base64,{base64.b64encode(image_bytes).decode()}"
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]}]
        response = self._post(config, "/v1/chat/completions", self._payload(model, messages, dict(opts)), model, retry=True)
        try:
            return response.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise InferenceUnavailableError("The provider answered without a message.") from exc
