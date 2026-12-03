"""Optional AI rewording of the briefing's template findings, kept only where every number is grounded.

One request sends the findings' facts as JSON and asks for strict JSON back. A finding's new title and text are
kept only when ``ground`` finds every number in them among that finding's ``metrics``/``evidence``; the
headline only when it grounds against the top finding's facts. Anything else keeps its template wording.
"""

from __future__ import annotations

import json
import logging

from adsci.agent.verifier import ground
from adsci.briefing.models import Finding

log = logging.getLogger(__name__)

MAX_TITLE_CHARS = 160
MAX_TEXT_CHARS = 800
MAX_EVIDENCE_CHARS = 2_000  # per finding, in the prompt only; grounding always uses the full evidence

SYSTEM = (
    "You rewrite the cards of an automatic data briefing in plain, friendly language for a business reader. "
    "Each card has a template title and text plus the facts (metrics and evidence) behind it. Keep every claim "
    "true to the facts: use only numbers that appear in the facts, written the same way the template writes "
    "them (percentages as percentages, the same rounding), and never add a number, a cause or a "
    "recommendation that the facts do not state. Titles are one short sentence; texts at most three. The "
    "headline is one short sentence about the first card. Return JSON with a headline and, for each card id, "
    "a title and a text."
)


def _facts(f: Finding) -> dict:
    evidence = f.evidence
    if len(json.dumps(evidence, default=str)) > MAX_EVIDENCE_CHARS:
        evidence = {}
    return {"id": f.id, "kind": f.kind, "label": f.label, "value": f.value, "title": f.title, "text": f.text,
            "metrics": f.metrics, "evidence": evidence}


def _schema(findings: list[Finding]) -> dict:
    card = {"type": "object", "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
            "required": ["title", "text"], "additionalProperties": False}
    ids = [f.id for f in findings]
    return {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "findings": {"type": "object", "properties": {i: card for i in ids}, "required": ids,
                         "additionalProperties": False},
        },
        "required": ["headline", "findings"],
        "additionalProperties": False,
    }


def _grounded(text: object, f: Finding, limit: int) -> bool:
    return (isinstance(text, str) and bool(text.strip()) and len(text) <= limit
            and not ground(text, [f.metrics, f.evidence], ""))


async def reword(findings: list[Finding], headline: str, adapter, model) -> tuple[str, dict[str, tuple[str, str]], bool]:
    """``(headline, {finding id: (title, text)}, used_model)``. Never raises: on any failure every finding keeps
    its template and ``used_model`` is False. ``used_model`` is True when any kept model wording differs from
    the template."""
    templates = {f.id: (f.title, f.text) for f in findings}
    if not findings:
        return headline, templates, False
    prompt = "Rewrite these briefing cards. Facts:\n" + json.dumps(
        {"headline": headline, "findings": [_facts(f) for f in findings]}, default=str)
    try:
        reply = await adapter.complete_json(model=model.id, system=SYSTEM, prompt=prompt, schema=_schema(findings))
    except Exception as e:  # noqa: BLE001 - a missing or failing model means template wording, never an error
        log.info("briefing: model rewording skipped: %s", e)
        return headline, templates, False
    if not isinstance(reply, dict):
        return headline, templates, False
    used = False
    worded = dict(templates)
    cards = reply.get("findings")
    if isinstance(cards, dict):
        for f in findings:
            card = cards.get(f.id)
            if not isinstance(card, dict):
                continue
            title, text = card.get("title"), card.get("text")
            if _grounded(title, f, MAX_TITLE_CHARS) and _grounded(text, f, MAX_TEXT_CHARS):
                worded[f.id] = (title.strip(), text.strip())
                used = used or worded[f.id] != templates[f.id]
    new_headline = reply.get("headline")
    if _grounded(new_headline, findings[0], MAX_TITLE_CHARS):
        used = used or new_headline.strip() != headline
        headline = new_headline.strip()
    return headline, worded, used
