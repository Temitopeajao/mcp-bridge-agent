"""Regression tests for #6: decommissioned model must not crash the agent."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from llm_client import (  # noqa: E402
    ModelNotFoundError,
    invoke_with_fallback,
    is_model_not_found,
    model_candidates,
)


class FakeNotFound(Exception):
    status_code = 404


class FakeModelNotFoundError(Exception):
    pass


class FakeClient:
    def __init__(self, behavior):
        self.behavior = behavior

    def invoke(self, prompt):
        if isinstance(self.behavior, BaseException):
            raise self.behavior
        return self.behavior


def builder_from(mapping):
    def build(model):
        return FakeClient(mapping[model])
    return build


def test_candidates_default_and_dedup(monkeypatch):
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "llama-3.1-8b-instant, llama-3.1-8b-instant")
    assert model_candidates() == ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]


def test_candidates_env_override(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-4o-mini")
    monkeypatch.delenv("LLM_FALLBACK_MODELS", raising=False)
    monkeypatch.delenv("LLM_FALLBACK_MODEL", raising=False)
    assert model_candidates() == ["openai/gpt-4o-mini"]


def test_is_model_not_found_shapes():
    assert is_model_not_found(FakeNotFound("The model `x` does not exist or you do not have access to it."))
    assert is_model_not_found(FakeModelNotFoundError("nope"))
    assert is_model_not_found(Exception("model_not_found: llama-3.3-70b-versatile"))
    assert not is_model_not_found(Exception("Rate limit reached"))
    assert not is_model_not_found(Exception("Connection reset"))


def test_fallback_retries_next_model_on_404():
    builder = builder_from({
        "llama-3.3-70b-versatile": FakeNotFound("The model `llama-3.3-70b-versatile` does not exist"),
        "llama-3.1-8b-instant": "ok-answer",
    })
    result = invoke_with_fallback(
        "triage this",
        models=["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        builder=builder,
    )
    assert result == "ok-answer"


def test_non_model_errors_propagate_immediately():
    builder = builder_from({"m1": RuntimeError("429 rate limited"), "m2": "never"})
    with pytest.raises(RuntimeError, match="rate limited"):
        invoke_with_fallback("x", models=["m1", "m2"], builder=builder)


def test_all_models_missing_raises_clear_error():
    builder = builder_from({
        "m1": FakeNotFound("model m1 does not exist"),
        "m2": FakeModelNotFoundError("gone"),
    })
    with pytest.raises(ModelNotFoundError):
        invoke_with_fallback("x", models=["m1", "m2"], builder=builder)
