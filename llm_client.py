"""Configurable LLM client with model fallback (#6).

Root cause of Sentry PR-TRIAGE-AGENT-6 (OpenAIModelNotFoundError 404):
the triage agent hardcoded `llama-3.3-70b-versatile`, which the provider
(Groq) decommissioned — every call 404'd and crashed.

Fix: model (and provider base URL / API key) come from env, with an
ordered fallback chain. A 404/model-not-found on one candidate retries
the next instead of crashing the agent loop.

Env:
  LLM_API_KEY        provider key (falls back to GROQ_API_KEY / OPENAI_API_KEY)
  LLM_BASE_URL       OpenAI-compatible base (default https://api.groq.com/openai/v1)
  LLM_MODEL          primary model (default llama-3.3-70b-versatile — kept for
                     compat, overridable without a code change)
  LLM_FALLBACK_MODELS comma-separated extra candidates
"""
import os


class ModelNotFoundError(RuntimeError):
    """Provider says the model does not exist / is not accessible (404)."""


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def model_candidates() -> list[str]:
    """Ordered, de-duplicated model list: primary + fallbacks."""
    primary = _env("LLM_MODEL", "GROQ_MODEL", default="llama-3.3-70b-versatile")
    fallbacks = _env("LLM_FALLBACK_MODEL", "LLM_FALLBACK_MODELS")
    extra = [m.strip() for m in fallbacks.split(",") if m.strip()]
    seen = []
    for model in [primary, *extra]:
        if model and model not in seen:
            seen.append(model)
    return seen


def is_model_not_found(exc: BaseException) -> bool:
    """True for provider model-not-found errors (OpenAI/Groq 404 shapes)."""
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if "modelnotfound" in name or "notfounderror" in name:
        return True
    if status == 404 and ("model" in message or "does not exist" in message):
        return True
    return "model_not_found" in message or (
        "does not exist" in message and "model" in message
    )


def build_chat_model(model: str | None = None):
    """Build a LangChain ChatOpenAI-compatible client for `model`.

    Kept lazy/duck-typed so importing this module never requires the
    langchain/openai packages installed (tests inject fakes instead).
    """
    from langchain_openai import ChatOpenAI  # noqa: PLC0415

    api_key = _env("LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY")
    base_url = _env("LLM_BASE_URL", default="https://api.groq.com/openai/v1")
    kwargs: dict = {"max_retries": 0}  # fallback handled by invoke_with_fallback
    if api_key:
        kwargs["api_key"] = api_key
    if base_url:
        kwargs["base_url"] = base_url
    return ChatOpenAI(model=model or model_candidates()[0], **kwargs)


def invoke_with_fallback(prompt, *, models: list[str] | None = None, builder=build_chat_model):
    """Invoke `prompt` on the first working model; retry next on model-not-found.

    Non-model errors (auth, rate limit, network) propagate immediately —
    falling back would only multiply cost/latency for those.
    """
    candidates = models or model_candidates()
    last_error: BaseException | None = None
    for model in candidates:
        try:
            client = builder(model)
            return client.invoke(prompt)
        except Exception as exc:  # noqa: BLE001 - re-raised below if not model-not-found
            if not is_model_not_found(exc):
                raise
            last_error = exc
    raise ModelNotFoundError(
        f"None of the configured models exist/are accessible: {candidates} (last error: {last_error})"
    ) from last_error
