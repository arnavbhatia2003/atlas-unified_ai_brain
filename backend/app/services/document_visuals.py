"""Bound original-page inputs without loading OCR or sharing PDFium across threads."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

MAX_VISUAL_PAGES = 4
MAX_VISUAL_BYTES = 8 * 1024**2
# Derived PNG for providers that cannot read PDF pages; capped separately at MAX_VISUAL_BYTES.
RENDER_DPI = 150
MAX_RENDER_PIXELS = 4_000_000
# A page without a native text layer also gets its derived PNG turned 90 degrees each way (never a source).
# On the sideways handwritten coop scan Super VL read 27/32 gold fields with them, 22-23 without
# (evaluation-results/remaining-fixes-20261125/ocr). Copies use only the cap left after every selected page.
ROTATIONS_OMITTED = 'Turned copies of this scanned page were omitted to stay within 8 MiB; the original page is attached.'
_FILE_BYTES = 50 * 1024**2
# The render cache key: this file holds the renderer and its settings, so any change to it is a new render.
_RENDERER = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class VisualEvidenceError(ValueError):
    pass


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _packet(document_id, source_hash, page, data, mime, estimated_tokens=32768, page_image=None):
    digest = _digest(data)
    packet = {'id': 'V'+_digest(f'{source_hash}:{page}:{digest}'.encode())[:16],
              'citation': f'PDF:{document_id}:p{page}:visual', 'document_id': document_id,
              'source_sha256': source_hash, 'physical_page': page, 'payload_sha256': digest,
              'mime_type': mime, 'estimated_tokens':estimated_tokens, 'data': base64.b64encode(data).decode('ascii')}
    if page_image is not None:
        packet['page_image'] = page_image  # Derived PNG transport; custody and citation stay on the original page bytes.
    return packet


def visual_description(packet: dict) -> dict:
    return {key: value for key, value in packet.items() if key not in ('data', 'page_image', 'page_image_rotations')}


def visual_content(packets: list[dict]) -> list[dict]:
    blocks = []
    for packet in packets:
        extras = {'atlas_estimated_tokens':packet['estimated_tokens']}
        if 'page_image' in packet:
            extras['atlas_page_image'] = {'base64': packet['page_image'], 'mime_type': 'image/png'}
        if packet.get('page_image_rotations'):
            extras['atlas_page_image_rotations'] = [{'base64': copy, 'mime_type': 'image/png'} for copy in packet['page_image_rotations']]
        blocks.extend([{'type': 'text', 'text': 'Original visual evidence: '+json.dumps(visual_description(packet))},
                       {'type': 'file', 'base64': packet['data'], 'mime_type': packet['mime_type'], 'extras':extras}])
    return blocks


async def _pdf_pages(data: bytes, pages: list[int]) -> list[dict]:
    import psutil
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-m', 'app.services.document_visuals', ','.join(map(str, pages)),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, 'LANGSMITH_TRACING': 'false', 'LANGCHAIN_TRACING_V2': 'false'},
    )
    transfer = asyncio.create_task(process.communicate(data))
    deadline = asyncio.get_running_loop().time()+20
    try:
        while not transfer.done():
            await asyncio.wait({transfer}, timeout=.1)
            if asyncio.get_running_loop().time() > deadline:
                raise VisualEvidenceError('Page preparation timed out. Select fewer pages; originals are retained.')
            try:
                resident = psutil.Process(process.pid).memory_info().rss
            except psutil.NoSuchProcess:
                resident = 0
            if resident > 384*1024**2 or psutil.virtual_memory().available < 512*1024**2:
                raise VisualEvidenceError('Page preparation reached its memory limit. Originals are retained.')
        output, _ = await transfer
        if process.returncode != 0 or len(output) > 2*MAX_VISUAL_BYTES*4//3+8192:
            raise VisualEvidenceError('Original pages could not be prepared within the size limit. Select fewer pages.')
        result = json.loads(output)
        if [item['physical_page'] for item in result] != pages:
            raise VisualEvidenceError('Prepared page mapping does not match the original selection.')
        return result
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()
        if not transfer.done():
            transfer.cancel()
        await asyncio.gather(transfer, return_exceptions=True)


async def prepare_visual_pages(conn, selections: list[dict], allowed_ids: list[int]) -> dict[str, dict]:
    import psutil
    from app.services import cache
    pairs = [(item['document_id'], item['page']) for item in selections]
    if not 1 <= len(pairs) <= MAX_VISUAL_PAGES or len(set(pairs)) != len(pairs) or any(id not in allowed_ids or type(page) is not int or page <= 0 for id, page in pairs):
        raise VisualEvidenceError('Choose up to four distinct physical pages from the selected manuals.')
    packets, total, rendered, turned = {}, 0, 0, []
    for id in dict.fromkeys(pair[0] for pair in pairs):
        pages = sorted(page for selected_id, page in pairs if selected_id == id)
        row = await conn.fetchrow("""
            select p.sha256,p.page_count,o.mime,o.size
            from document_parses p left join document_originals o on o.document_id=p.id where p.id=$1
        """, id)
        if not row or max(pages) > row['page_count'] or not row['size']:
            raise VisualEvidenceError('A selected physical page or its original bytes are unavailable.')
        if row['size'] > _FILE_BYTES or psutil.virtual_memory().available < 512*1024**2 + row['size']*4:
            raise VisualEvidenceError('Insufficient memory or source size exceeds the page-preparation limit.')
        data = bytes(await conn.fetchval("select bytes from document_originals where document_id=$1", id))
        if _digest(data) != row['sha256']:
            raise VisualEvidenceError('Original source hash changed. Re-upload or review the saved source.')
        if row['mime'] in ('image/png','image/jpeg'):
            if pages != [1]:
                raise VisualEvidenceError('An uploaded image has one physical page.')
            import io
            from PIL import Image
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.width * image.height > 16_000_000 or Image.MIME.get(image.format) != row['mime']:
                        raise VisualEvidenceError('Original image exceeds 16 million pixels or its media type changed.')
            except (OSError, Image.DecompressionBombError) as exc:
                raise VisualEvidenceError('Original image cannot be inspected safely.') from exc
            items = [{'physical_page': 1, 'data': base64.b64encode(data).decode('ascii'), 'mime_type': row['mime'], 'estimated_tokens':65536}]
        else:
            if b'%PDF-' not in data[:1024]:
                raise VisualEvidenceError('Original PDF signature is invalid.')
            # D-08: the same source hash, page selection and renderer reuse the stored render.
            entry = cache.key(row['sha256'], pages, MAX_VISUAL_BYTES, _RENDERER)
            if (items := await cache.page_get(entry)) is None:
                items = await _pdf_pages(data, pages)
                cache.page_put(entry, items)
        del data
        for item in items:
            content = base64.b64decode(item['data'], validate=True)
            total += len(content)
            rendered += len(base64.b64decode(item.get('image', ''), validate=True))
            if total > MAX_VISUAL_BYTES or rendered > MAX_VISUAL_BYTES:
                raise VisualEvidenceError('Selected original pages exceed 8 MiB. Choose fewer pages.')
            packet = _packet(id, row['sha256'], item['physical_page'], content, item['mime_type'], item['estimated_tokens'], item.get('image'))
            packets[packet['id']] = packet
            turned.append((packet, item.get('rotations') or [], item.get('rotations_omitted')))
    # Turned copies only use the cap left after every selected page, so they never reject a selection.
    for packet, rotations, omitted in turned:
        size = sum(len(base64.b64decode(copy, validate=True)) for copy in rotations)
        if rotations and rendered + size <= MAX_VISUAL_BYTES:
            rendered += size
            packet.update(page_image_rotations=rotations, derived_rotations=['cw90', 'ccw90'])
        elif rotations or omitted:
            packet['derived_notice'] = ROTATIONS_OMITTED
    return packets


def _subset_main():
    import io
    import pypdfium2 as pdfium
    pages = [int(value) for value in sys.argv[1].split(',')]
    if not 1 <= len(pages) <= MAX_VISUAL_PAGES or min(pages) < 1:
        raise ValueError('Invalid page selection')
    data = sys.stdin.buffer.read(_FILE_BYTES+1)
    if len(data) > _FILE_BYTES:
        raise ValueError('Source size limit')
    original = pdfium.PdfDocument(data)
    results, total, rendered_total, scanned = [], 0, 0, []
    try:
        if max(pages) > len(original):
            raise ValueError('Page unavailable')
        for page in pages:
            original_page = original[page-1]
            text_page = original_page.get_textpage()
            try:
                native_bytes = len(text_page.get_text_range().encode())
                # Derived transport for providers without PDF input; never a source or citation target.
                width, height = original_page.get_size()
                scale = min(RENDER_DPI/72, (MAX_RENDER_PIXELS/max(1, width*height))**.5)
                image = original_page.render(scale=scale).to_pil()
                rendered = io.BytesIO()
                image.save(rendered, format='PNG')
                image.close()
                rendered = rendered.getvalue()
            finally:
                text_page.close()
                original_page.close()
            subset = pdfium.PdfDocument.new()
            try:
                subset.import_pages(original, pages=[page-1])
                stream = io.BytesIO()
                subset.save(stream)
                output = stream.getvalue()
            finally:
                subset.close()
            total += len(output)
            rendered_total += len(rendered)
            if total > MAX_VISUAL_BYTES or rendered_total > MAX_VISUAL_BYTES:
                raise ValueError('Prepared page size limit')
            # Visual tokenization depends on model/resolution, not PDF container byte size.
            results.append({'physical_page': page, 'mime_type':'application/pdf', 'estimated_tokens':32768+native_bytes, 'data':base64.b64encode(output).decode('ascii'),
                            'image': base64.b64encode(rendered).decode('ascii')})
            if not native_bytes:
                scanned.append((results[-1], rendered))
    finally:
        original.close()
    from PIL import Image
    for result, rendered in scanned:
        copies = []
        with Image.open(io.BytesIO(rendered)) as image:
            for angle in (-90, 90):  # clockwise, counterclockwise
                stream = io.BytesIO()
                image.rotate(angle, expand=True).save(stream, format='PNG')
                copies.append(stream.getvalue())
        if rendered_total + sum(map(len, copies)) <= MAX_VISUAL_BYTES:
            rendered_total += sum(map(len, copies))
            result['rotations'] = [base64.b64encode(copy).decode('ascii') for copy in copies]
        else:
            result['rotations_omitted'] = True
    sys.stdout.write(json.dumps(results))


if __name__ == '__main__':
    _subset_main()
