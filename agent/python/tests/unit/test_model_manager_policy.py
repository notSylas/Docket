"""Provisioning URL policy, entirely scripted urllib; no network or model calls."""
import io
import json
import urllib.error
import urllib.request

import pytest

from docket.inference.models import manager
from docket.inference.providers.provider import _NoRedirect


@pytest.mark.parametrize('host', ['http://127.untrusted.invalid:11434', 'http://192.0.2.1:11434',
    'file:///tmp/server', 'ftp://127.0.0.1', 'http://user:secret@127.0.0.1', 'http://@127.0.0.1',
    'http://127.0.0.1:garbage', 'http://[::1', 'http://127.0.0.1/x?token=secret', 'http://127.0.0.1\n.evil'])
def test_invalid_or_remote_provisioning_sends_nothing(host, monkeypatch):
    def never(*args, **kwargs):
        pytest.fail('refused host reached an opener')
    monkeypatch.setattr(urllib.request, 'build_opener', never)
    env = {'OLLAMA_HOST': host}
    _, blocked = manager.ollama_host(env)
    assert blocked
    assert manager.ollama_models(env)[0] is None
    with pytest.raises(manager.ModelError):
        manager.pull_model({'name': 'scripted'}, env)


@pytest.mark.parametrize('host', ['http://127.0.0.1:11434', 'http://127.2.3.4:11434', 'http://[::1]:11434', 'localhost:11434'])
def test_numeric_loopback_and_localhost_remain_usable(host):
    normalized, blocked = manager.ollama_host({'OLLAMA_HOST': host})
    assert normalized.startswith('http://') and blocked is None


def test_explicit_remote_consent_still_works():
    _, blocked = manager.ollama_host({'OLLAMA_HOST': 'https://model.invalid', 'DOCKET_ALLOW_REMOTE_INFERENCE': '1'})
    assert blocked is None


@pytest.mark.parametrize('code', [301, 302, 303, 307, 308])
def test_redirect_is_refused_before_any_follow_up_request(code):
    request = urllib.request.Request('http://127.0.0.1:11434/api/tags')
    with pytest.raises(urllib.error.URLError, match='redirect'):
        _NoRedirect().redirect_request(request, None, code, 'redirect', {}, 'https://remote.invalid/api/tags')


def test_model_list_and_pull_both_install_the_shared_no_redirect_handler(monkeypatch):
    calls = []
    class Reply(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *args): self.close()
    class Opener:
        def open(self, request, **kwargs):
            calls.append(request)
            return Reply(json.dumps({'models': [{'name': 'scripted', 'digest': 'd'}], 'status': 'success'}).encode() + b'\n')
    def build(*handlers):
        assert any(isinstance(h, _NoRedirect) for h in handlers)
        return Opener()
    monkeypatch.setattr(urllib.request, 'build_opener', build)
    assert manager.ollama_models({})[0] == {'scripted': 'd'}
    manager.pull_model({'name': 'scripted'}, {})
    assert len(calls) == 2
