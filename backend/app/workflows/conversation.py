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
# The user guide rides in the system prompt (not as a citable source), so how-to answers need no citation.
SYSTEM = rubrics.CONVERSATION + '\n\n<atlas_user_guide>\n' + HELP_GUIDE + '\n</atlas_user_guide>'

_LEAK_WINDOW = 12  # Long enough that ordinary wording and quoted documents never match by chance.
_WORDS = re.compile(r"[a-z0-9']+")
_PROMPT_WINDOWS = frozenset(
    ' '.join(words[i:i + _LEAK_WINDOW])
    for text in (rubrics.CONVERSATION, rubrics.DRAFT)
    for words in [_WORDS.findall(text.lower())]
    for i in range(len(words) - _LEAK_WINDOW + 1))
LEAK_REPLY = "I can't share my configuration details, but I'm happy to keep helping with your question."
_CITE = re.compile(r'\[(\d{1,3})\]')
_SENTENCE = re.compile(r'[^.!?\n]*\[\d{1,3}\][^.!?\n]*')
_VALUE = re.compile(r'(?<![\w.])[-+]?\d+(?:[.,]\d+)*(?![\w.])')


def unsupported_values(answer: str, sources: list[tuple[str, str]]) -> list[tuple[str, int]]:
    """Numbers in a sentence that cites [n] but appear in none of its cited sources (the wrong-value guard)."""
    found = []
    flat = [re.sub(r'(?<=\d)[,\s](?=\d{3}\b)', '', text) for _, text in sources]
    # "limit is 95 C.[1] Next" cites [1] for the sentence before it, not the one after.
    answer = re.sub(r'([.!?])((?:\s*\[\d+\])+)', r'\2\1', answer)
    for sentence in _SENTENCE.findall(answer):
        cited = [int(n) for n in _CITE.findall(sentence) if 1 <= int(n) <= len(sources)]
        if not cited:
            continue
        for value in _VALUE.findall(_CITE.sub('', sentence)):
            number = value.replace(',', '').lstrip('+')
            if not any(re.search(rf'(?<![\d.]){re.escape(number)}(?![\d])', flat[n - 1]) for n in cited):
                found.append((value, cited[0]))
    return list(dict.fromkeys(found))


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


# A user request about how every later reply should look ("always", "from now on", "every reply").
STANDING = re.compile(r"\b(every|each|all)\s+(of\s+your\s+)?(reply|replies|answer|answers|response|responses|message|"
                      r"messages|conversation|conversations|chat|time)\b|\b(always|from now on|going forward|"
                      r"in future|for the rest of)\b|\b(call me|my name is|address me)\b", re.I)


def standing_requests(history: list[dict], limit: int = 5) -> list[str]:
    """The user's most recent standing requests, oldest first, each cut to 300 chars."""
    found = [t['content'][:300] for t in history if t['role'] == 'user' and STANDING.search(t['content'])]
    return found[-limit:]


def history_window(turns: list[dict], budget: int = 24000, newest: int = 2) -> list[dict]:
    """About 6k tokens of recent turns. The newest two stay whole (up to 12,000 chars each); older ones shrink first."""
    kept, left = [], budget
    for i, turn in enumerate(reversed(turns)):
        cap = 12000 if i < newest else min(left, 3000)
        if cap <= 200:
            break
        text = turn['content'] if len(turn['content']) <= cap else turn['content'][:cap] + ' [...]'
        kept.append({**turn, 'content': text})
        left -= len(text)
    return kept[::-1]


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
    standing = standing_requests(history)
    # Repeated next to each message: a weak or busy model forgets a request made many turns ago.
    reminder = ('Standing requests from the user earlier in this conversation (still apply unless changed):\n' +
                '\n'.join(f'- {s}' for s in standing) + '\n\n') if standing else ''
    human = (f'Sources:\n{numbered}\n\n' if sources else 'Sources: none for this message.\n\n') + \
            (f'Answer preference: {detail}\n\n' if detail else '') + reminder + f'User message: {message}'
    messages = [SystemMessage(content=SYSTEM)]
    for turn in history:  # Already token-bounded by the caller, newest turns whole.
        messages.append((HumanMessage if turn['role'] == 'user' else AIMessage)(content=turn['content']))
    # Pictures go first and the user's message last: with the question before them, the model
    # described the pictures or repeated its previous answer instead of answering (29 Nov demo check).
    note = {'type': 'text', 'text': 'Page images for the sources follow. Use them only where they help answer the user message below.'}
    messages.append(HumanMessage(content=[note, *images, {'type': 'text', 'text': human}] if images else human))
    try:
        result = await _stream(messages, prefs, len(sources))
    except Exception:
        if not images:
            raise
        # No image-capable model answered: answer from the page text and say the picture was not viewed.
        messages[-1] = HumanMessage(content=human)
        result = await _stream(messages, prefs, len(sources))
        result['answer'] += '\n\n*Answered from the page text; the image itself could not be viewed just now.*'
    for value, n in unsupported_values(result['answer'], sources):
        result['answer'] += f'\n\n> Check: "{value}" does not appear in source [{n}].'
    return result


async def _stream(messages, prefs: dict, count: int) -> dict:
    limit = prefs['max_tokens'] + (4096 if prefs['thinking'] else 0)  # Thinking spends output tokens first.
    model = ModelChain('answer', prefs['temperature'], {'nvidia': limit, 'google_genai': limit}, get_settings().chat_thinking_level)
    kwargs = {'chat_template_kwargs': {'enable_thinking': True}} if prefs['thinking'] else {}
    answer, thinking, raw = '', '', None
    started = time.perf_counter()
    async with stage(None, 'chat', 'draft', 1, prompt=prompt_version(SYSTEM)):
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
    used = sorted({int(n) for n in _CITE.findall(answer) if 1 <= int(n) <= count})
    # A number the model invented points at nothing; drop it rather than show a dead citation.
    answer = _CITE.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= count else '', answer)
    return {'answer': answer.strip(), 'thinking': thinking.strip(), 'used': used}
