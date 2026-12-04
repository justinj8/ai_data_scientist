"""A visitor's own model key: read from request headers, never stored, scrubbed from logs and errors."""

from __future__ import annotations

import logging
import re

from fastapi import Request

from adsci.llm.base import ProviderError
from adsci.llm.registry import (
    CHOICE_KEYS,
    CHOICE_LABELS,
    CHOICE_PROVIDER,
    ModelChoice,
    fallback_info,
    latest,
    provider_for_model,
)
from adsci.llm.types import ModelInfo

PROVIDERS = ("anthropic", "openai", "xai")
NO_KEY = "Add your own API key to ask questions."
MIN_PREFIX = 8


def key_from_headers(request: Request) -> tuple[str, str]:
    """(provider, key) from X-Model-Provider / X-Model-Key; raises when either is missing or unknown."""
    provider = request.headers.get("x-model-provider", "").strip().lower()
    key = request.headers.get("x-model-key", "").strip()
    if provider not in PROVIDERS or not key:
        raise ProviderError(NO_KEY, provider if provider in PROVIDERS else "anthropic", user_action="update_credentials")
    return provider, key


def scrub(text: str, key: str) -> str:
    """Replace the key, and any prefix of it that is at least 8 characters long, with "[key]"."""
    if not key:
        return text
    for n in range(len(key), MIN_PREFIX - 1, -1):
        text = text.replace(key[:n], "[key]")
    return text


_SECRET_SHAPES = re.compile(r"(?i)(x-model-key['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+|\b(?:sk|xai)-[A-Za-z0-9_\-]{3,}")


def _scrub_shapes(text: str) -> str:
    return _SECRET_SHAPES.sub(lambda m: f"{m.group(1)}[key]" if m.group(1) else "[key]", text)


def _scrub_arg(arg: object) -> object:
    """A log argument without key-shaped text. Other objects (an exception, say) are logged by their text, so
    they become that text scrubbed, but only when it held a key: numbers stay numbers for %d."""
    if isinstance(arg, str):
        return _scrub_shapes(arg)
    if arg is None or isinstance(arg, (int, float, bool)):
        return arg
    try:
        text = str(arg)
    except Exception:  # noqa: BLE001 - a broken __str__ fails the same way when the record is formatted
        return arg
    clean = _scrub_shapes(text)
    return clean if clean != text else arg


class KeyRedactingFilter(logging.Filter):
    """Removes key-shaped text from a log record's message and traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            # Keep args' shape: handlers like uvicorn's access formatter unpack them.
            if isinstance(record.msg, str):
                record.msg = _scrub_shapes(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(_scrub_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: _scrub_arg(v) for k, v in record.args.items()}
            if record.exc_info:
                record.exc_text = _scrub_shapes(logging.Formatter().formatException(record.exc_info))
            elif record.exc_text:
                record.exc_text = _scrub_shapes(record.exc_text)
        except Exception:  # noqa: BLE001 - never let logging break a request
            pass
        return True


def install_log_redaction() -> None:
    """Scrub every record at creation, so handlers added later (and other loggers' records) are covered too."""
    redactor = KeyRedactingFilter()
    make = logging.getLogRecordFactory()
    if getattr(make, "_adsci_redacting", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = make(*args, **kwargs)
        redactor.filter(record)
        return record

    factory._adsci_redacting = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


def provider_choices(provider: str, listed: list[ModelInfo] | None) -> list[ModelChoice]:
    """One choice per model family of this provider, built from its model list (or the fallback ids)."""
    out = []
    for key in CHOICE_KEYS:
        if CHOICE_PROVIDER[key] != provider:
            continue
        model = (latest(key, listed) if listed else None) or fallback_info(key)
        out.append(ModelChoice(key=key, label=CHOICE_LABELS[key], model=model, available=True, billed_to="api_key"))
    return out


async def resolve_model(adapter, provider: str, requested: str | None) -> ModelInfo:
    """The model for a public Ask: a choice key of the key's provider, or a raw model id of that provider."""
    choices = provider_choices(provider, None)
    key = requested or choices[0].key
    if key in CHOICE_KEYS:
        if CHOICE_PROVIDER[key] != provider:
            raise ProviderError("That model isn't from the provider of your key.", provider, user_action="switch_model")
        try:
            listed = await adapter.list_models()
        except Exception:  # noqa: BLE001 - the fallback id still works without a model list
            listed = None
        return next(c.model for c in provider_choices(provider, listed) if c.key == key)
    if provider_for_model(key) != provider:
        raise ProviderError("That model isn't from the provider of your key.", provider, user_action="switch_model")
    return ModelInfo(id=key, provider=provider, family="other", display_name=key)
