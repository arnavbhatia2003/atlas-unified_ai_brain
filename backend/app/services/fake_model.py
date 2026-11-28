"""Test-only `fake:` chat provider (D-16): deterministic structured output, no network.

It fills the requested JSON schema from fixed fixtures: the first allowed enum value (so evidence IDs are
real offered span IDs), True for booleans and one item per list. It proves plumbing, never answer quality.
"""
from __future__ import annotations

import asyncio
import json
import os

from langchain_core.messages import AIMessage, AIMessageChunk

# No number, identifier or negation, so the deterministic claim gate (WP-12) passes it against any passage.
FIXTURE_TEXT = 'Test model output, a placeholder answer.'
# Schema names whose first enum value is not the useful test path.
FIXTURES = {'Intent': {'scope': 'in_scope', 'intent': 'ask', 'clarify': '', 'overview': False}}


def _fill(schema, defs):
    if '$ref' in schema:
        return _fill(defs[schema['$ref'].rsplit('/', 1)[-1]], defs)
    if 'anyOf' in schema:
        return _fill(schema['anyOf'][0], defs)
    if 'enum' in schema:
        return schema['enum'][0]
    kind = schema.get('type')
    if kind == 'object':
        return {name: _fill(child, defs) for name, child in schema.get('properties', {}).items()}
    if kind == 'array':
        return [_fill(schema.get('items', {}), defs) for _ in range(max(1, schema.get('minItems', 1)))]
    if kind == 'boolean':
        return True
    if kind in ('integer', 'number'):
        return schema.get('minimum', 0)
    return FIXTURE_TEXT


def fake_output(kwargs) -> str:
    request = (kwargs.get('response_format') or {}).get('json_schema') or {}
    schema = request.get('schema')
    if request.get('name') in FIXTURES:
        return json.dumps(FIXTURES[request['name']])
    return json.dumps(_fill(schema, schema.get('$defs', {}))) if schema else FIXTURE_TEXT


async def _delay():
    # Browser checks need a turn slow enough to refresh, navigate away or stop mid-answer.
    await asyncio.sleep(float(os.environ.get('ATLAS_FAKE_MODEL_DELAY_SECONDS') or 0))


class FakeChatModel:
    """ModelChain client interface only: ainvoke and astream."""

    def __init__(self, model):
        self.model = model

    def _metadata(self):
        return {'finish_reason': 'stop', 'atlas_test_model': True}

    async def ainvoke(self, messages, **kwargs):
        await _delay()
        return AIMessage(content=fake_output(kwargs), response_metadata=self._metadata())

    async def astream(self, messages, **kwargs):
        await _delay()
        yield AIMessageChunk(content=fake_output(kwargs), response_metadata=self._metadata())
