"""Credential base_url → provider env var injection in ModelManager.get_model.

Some esperanto providers (google) ignore the config dict's base_url and only
read their `*_API_BASE_URL` env var, so a linked credential's base_url must be
mirrored into the environment for the UI setting to take effect. These tests
pin that injection (ADR-012 mechanism) and its guard rails.
"""

from typing import Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import open_notebook.ai.models as models_module
from open_notebook.ai.models import ModelManager


def _fake_model(
    provider: str,
    credential_id: Optional[str] = "credential:x",
    credential: Optional[MagicMock] = None,
) -> MagicMock:
    model = MagicMock(spec=models_module.Model)
    model.id = "model:test"
    model.name = "test-model"
    model.provider = provider
    model.type = "language"
    model.credential = credential_id
    if credential is not None:
        # Instance-level assignment shadows the spec-derived mock so the
        # class-level patch below cannot be shadowed by it.
        model.get_credential_obj = AsyncMock(return_value=credential)
    return model


def _fake_credential(base_url: Optional[str]) -> MagicMock:
    credential = MagicMock()
    credential.name = "Test credential"
    credential.base_url = base_url
    credential.to_esperanto_config.return_value = (
        {"base_url": base_url} if base_url else {}
    )
    return credential


@pytest.mark.asyncio
async def test_google_credential_base_url_is_injected_into_env(monkeypatch):
    monkeypatch.delenv("GEMINI_API_BASE_URL", raising=False)
    credential = _fake_credential("http://127.0.0.1:8045")
    model = _fake_model("google", credential=credential)

    with (
        patch.object(models_module.Model, "get", AsyncMock(return_value=model)),
        patch.object(models_module, "_revalidate_config_urls", AsyncMock()),
        patch.object(
            models_module.AIFactory, "create_language", MagicMock(return_value="lm")
        ) as create_language,
    ):
        result = await ModelManager().get_model("model:test")

    assert result == "lm"
    assert (
        models_module.os.environ.get("GEMINI_API_BASE_URL") == "http://127.0.0.1:8045"
    )
    # The config dict still carries base_url for providers that read it.
    assert create_language.call_args.kwargs["config"]["base_url"] == (
        "http://127.0.0.1:8045"
    )
    monkeypatch.delenv("GEMINI_API_BASE_URL", raising=False)


@pytest.mark.asyncio
async def test_provider_without_base_url_env_does_not_pollute(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    credential = _fake_credential("https://open.bigmodel.cn/api/coding/paas/v4")
    model = _fake_model("openai", credential=credential)

    with (
        patch.object(models_module.Model, "get", AsyncMock(return_value=model)),
        patch.object(models_module, "_revalidate_config_urls", AsyncMock()),
        patch.object(
            models_module.AIFactory, "create_language", MagicMock(return_value="lm")
        ),
    ):
        await ModelManager().get_model("model:test")

    assert "OPENAI_BASE_URL" not in models_module.os.environ


@pytest.mark.asyncio
async def test_credential_without_base_url_does_not_inject(monkeypatch):
    monkeypatch.delenv("GEMINI_API_BASE_URL", raising=False)
    credential = _fake_credential(None)
    model = _fake_model("google", credential=credential)

    with (
        patch.object(models_module.Model, "get", AsyncMock(return_value=model)),
        patch.object(models_module, "_revalidate_config_urls", AsyncMock()),
        patch.object(
            models_module.AIFactory, "create_language", MagicMock(return_value="lm")
        ),
    ):
        await ModelManager().get_model("model:test")

    assert "GEMINI_API_BASE_URL" not in models_module.os.environ
