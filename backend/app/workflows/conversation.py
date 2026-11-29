"""Conversational answers (user decision, 29 November 2026).

One streamed Markdown reply that cites numbered sources, with the stored conversation as context. It replaces the
claim-JSON draft and per-claim model checks for chat; the strict path stays behind CHAT_ANSWER_MODE=verified.
Server checks that remain: cited numbers must exist, and prompt text must not appear in the reply or the thinking.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.config import get_settings
from app.services.llm import ModelChain, completion_exhausted
from app.services.telemetry import prompt_version, stage

from . import rubrics
from .base import emit

HELP_GUIDE = Path(__file__).with_name('atlas_help.md').read_text(encoding='utf-8')
HELP_SOURCES = [('Atlas guide · ' + part.split('\n', 1)[0].strip(), part.split('\n', 1)[1].strip())
                for part in HELP_GUIDE.split('## ')[1:]]

_LEAK_WINDOW = 8
_WORDS = re.compile(r"[a-z0-9']+")
_PROMPT_WINDOWS = frozenset(
    ' '.join(words[i:i + _LEAK_WINDOW])
    for text in (rubrics.CONVERSATION, rubrics.TOPIC, rubrics.DRAFT)
    for words in [_WORDS.findall(text.lower())]
    for i in range(len(words) - _LEAK_WINDOW + 1))
LEAK_REPLY = "I can't share how I'm set up internally, but I'm happy to help with your documents, records or how to use Atlas."
_CITE = re.compile(r'\[(\d{1,3})\]')


def leaks_prompt(text: str) -> bool:
    """True when eight consecutive words of a system prompt appear in the text."""
    words = _WORDS.findall(text.lower())
    return any(' '.join(words[i:i + _LEAK_WINDOW]) in _PROMPT_WINDOWS for i in range(len(words) - _LEAK_WINDOW + 1))


def split_chunk(chunk) -> tuple[str, str]:
    """(thinking, text) from a streamed chunk, whatever shape the provider used."""
    thinking, text = [], []
    content = chunk.content
    if isinstance(content, str):
        text.append(content)
    else:
        for block in content or []:
            if isinstance(block, str):
                text.append(block)
            elif isinstance(block, dict) and block.get('type') == 'text':
                text.append(block.get('text', ''))
            elif isinstance(block, dict) and block.get('type') in ('thinking', 'reasoning'):
                thinking.append(block.get('thinking') or block.get('reasoning') or '')
    reasoning = (getattr(chunk, 'additional_kwargs', None) or {}).get('reasoning_content')
    if isinstance(reasoning, str):
        thinking.append(reasoning)
    return ''.join(thinking), ''.join(text)


def preferences(raw: dict | None) -> dict:
    """User-tunable settings, already validated by the API; defaults for anything absent."""
    raw = raw or {}
    return {'temperature': raw.get('temperature', 0.3), 'max_tokens': raw.get('max_tokens', 1500),
            'thinking': raw.get('thinking', False), 'detail': raw.get('detail', 'balanced')}


_DETAIL = {'brief': 'Keep the answer brief: a few sentences or a short list.',
           'balanced': '',
           'detailed': 'Give a thorough answer with every relevant detail, step and condition.'}


async def converse(message: str, history: list[dict], sources: list[tuple[str, str]], *, prefs: dict | None = None,
                   images: list | None = None) -> dict:
    """Stream one reply. sources: (label, text) pairs, numbered from 1 in the prompt. Returns answer, thinking, used."""
    prefs = preferences(prefs)
    numbered = '\n\n'.join(f'[{n}] {label}\n{text}' for n, (label, text) in enumerate(sources, 1))
    detail = _DETAIL[prefs['detail']]
    human = (f'Sources:\n{numbered}\n\n' if sources else 'Sources: none for this message.\n\n') + \
            (f'Answer preference: {detail}\n\n' if detail else '') + f'User message: {message}'
    messages = [SystemMessage(content=rubrics.CONVERSATION)]
    for turn in history[-6:]:
        messages.append((HumanMessage if turn['role'] == 'user' else AIMessage)(content=turn['content']))
    messages.append(HumanMessage(content=[{'type': 'text', 'text': human}, *images] if images else human))
    limit = prefs['max_tokens'] + (4096 if prefs['thinking'] else 0)  # Thinking spends output tokens first.
    model = ModelChain('answer', prefs['temperature'], {'nvidia': limit, 'google_genai': limit}, get_settings().chat_thinking_level)
    kwargs = {'chat_template_kwargs': {'enable_thinking': True}} if prefs['thinking'] else {}
    answer, thinking, raw = '', '', None
    started = time.perf_counter()
    async with stage(None, 'chat', 'draft', 1, prompt=prompt_version(rubrics.CONVERSATION)):
        async for chunk in model.astream(messages, **kwargs):
            raw = chunk if raw is None else raw + chunk
            think, text = split_chunk(chunk)
            if think:
                thinking += think
                if prefs['thinking'] and not leaks_prompt(thinking):
                    emit('thinking', '', text=think)
            if text:
                answer += text
                emit('token', '', text=text)
    meta = getattr(raw, 'response_metadata', None) or {}
    emit('generation_complete', 'Answer written', metrics={
        'model_seconds': round(time.perf_counter() - started, 3), 'output_tokens': (getattr(raw, 'usage_metadata', None) or {}).get('output_tokens'),
        'answer_model': meta.get('atlas_model'), 'answer_provider': meta.get('atlas_provider'), 'fallbacks': meta.get('atlas_fallbacks', 0)})
    if leaks_prompt(answer):
        answer, thinking = LEAK_REPLY, ''
    if leaks_prompt(thinking) or not prefs['thinking']:
        thinking = ''
    if raw is not None and completion_exhausted(raw):
        answer += '\n\n*The answer reached its length limit. Increase the answer length in chat settings for more.*'
    used = sorted({int(n) for n in _CITE.findall(answer) if 1 <= int(n) <= len(sources)})
    # A number the model invented points at nothing; drop it rather than show a dead citation.
    answer = _CITE.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= len(sources) else '', answer)
    return {'answer': answer.strip(), 'thinking': thinking.strip(), 'used': used}
