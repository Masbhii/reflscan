from types import SimpleNamespace

import pytest

from reflscan import venice


def test_chat_completion_uses_venice_settings(monkeypatch):
    monkeypatch.setenv("VENICE_API_KEY", "test-key")
    calls = {}

    def fake_post(url, *, headers, json, timeout):
        calls.update(url=url, headers=headers, json=json, timeout=timeout)
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {"content": "Hello!"}}]},
        )

    monkeypatch.setattr(venice.requests, "post", fake_post)

    assert venice.chat_completion("Say hello") == "Hello!"
    assert calls["url"] == "https://api.venice.ai/api/v1/chat/completions"
    assert calls["headers"] == {"Authorization": "Bearer test-key"}
    assert calls["json"]["model"] == "zai-org-glm-5-2"
    assert calls["json"]["messages"] == [{"role": "user", "content": "Say hello"}]


def test_chat_completion_requires_api_key(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("VENICE_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="VENICE_API_KEY is missing"):
        venice.chat_completion("Say hello")
