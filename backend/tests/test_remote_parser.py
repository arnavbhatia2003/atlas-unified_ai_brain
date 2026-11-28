"""Codespace parsing transport with a fake gh runner; no Codespace, Docling or hosted model is used."""
import asyncio
import base64
import hashlib
import io
import json
import re
from pathlib import Path
from uuid import uuid4

import asyncpg
import pypdfium2 as pdfium
import pytest

from app.config import get_settings
from app.services import documents, remote_parser
from test_document_qa import pdf_bytes, scanned_pdf_bytes

NAME = "unit-codespace"


def mixed_pdf():
    mixed = pdfium.PdfDocument.new()
    for data in (pdf_bytes(["Selectable first page with inspection details."]), scanned_pdf_bytes()):
        source = pdfium.PdfDocument(data)
        mixed.import_pages(source)
        source.close()
    stream = io.BytesIO()
    mixed.save(stream)
    mixed.close()
    return stream.getvalue()


class FakeGh:
    """Simulates `gh codespace` list/ssh/cp against an in-memory remote file system."""

    def __init__(self, state="Available", tamper=None):
        self.state, self.tamper, self.calls, self.files = state, tamper, [], {}

    async def __call__(self, args, timeout, cwd):
        self.calls.append(args)
        assert args[0] == "codespace" and "start" not in args
        if args[1] == "list":
            return 0, json.dumps([{"name": NAME, "state": self.state, "repository": "owner/atlas-repo"}]), ""
        if args[1] == "cp":
            assert args[2] == "-e"  # gh must not quote remote paths: legacy scp checks the downloaded file name.
            args = [*args[:2], *args[3:]]
        assert args[2:9] == ["-c", NAME, "--", "-i", str(Path.home() / ".ssh" / "codespaces.auto"), "-o", "BatchMode=yes"]
        if args[1] == "ssh":
            command = args[-1]
            job = re.search(r"docling_job\.py (\S+) --pages (\S+) --output (\S+)$", command)
            if job:
                assert command.startswith("cd /workspaces/atlas-repo/backend && ")
                self.job(job[1], [int(p) for p in job[2].split(",")], job[3])
            return 0, "", ""
        assert args[9] == "-O"  # Legacy scp protocol: the remote shell removes gh's path quoting.
        *sources, dest = args[10:]
        for source in sources:
            if source.startswith("remote:"):
                path = source.removeprefix("remote:")
                if path not in self.files:
                    return 1, "", "scp: no such file"
                Path(cwd, dest, Path(path).name).write_bytes(self.files[path])
            else:
                self.files[dest.removeprefix("remote:")] = Path(cwd, source).read_bytes()
        return 0, "", ""

    def job(self, source, pages, output):
        digest = hashlib.sha256(self.files[source]).hexdigest()
        document = {"chunks": [{"index": 0, "text": "Scanned inspection interval is 17 days.", "page": pages[0], "section": "", "kind": "text",
                                "provenance": [{"page_no": pages[0]}]}],
                    "tables": [], "sections": [], "documents": [{"physical_pages": pages, "status": "success", "document": {}}],
                    "source_evidence": {"source_sha256": digest, "warnings": []}}
        payload = json.dumps(document).encode()
        manifest = {"exit_code": 0, "failure": None, "source_sha256": digest, "physical_pages": pages,
                    "artifact_sha256": hashlib.sha256(payload).hexdigest(), "total_seconds": 1.0,
                    "validation": {"status": "needs_review", "errors": 0, "warnings": 1}}
        if self.tamper:
            self.tamper(manifest)
        self.files[f"{output}/document.json"] = payload
        self.files[f"{output}/manifest.json"] = json.dumps(manifest).encode()
        self.files[f"{output}/validation.json"] = json.dumps({"warnings": ["Page 2: no native text reference; OCR fidelity needs visual review"]}).encode()


def configure(monkeypatch, fake):
    monkeypatch.setenv("DOCLING_ENABLED", "false")
    monkeypatch.setenv("REMOTE_PARSER_CODESPACE", NAME)
    monkeypatch.setattr(remote_parser, "run_gh", fake)

    async def no_key():  # Never write to the real ~/.ssh in tests.
        pass
    monkeypatch.setattr(remote_parser, "ensure_key", no_key)


def test_missing_key_is_created_without_a_passphrase(monkeypatch, tmp_path):
    calls = []

    class Done:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def exec_(*args, **kwargs):
        calls.append(args)
        return Done()
    monkeypatch.setattr(remote_parser.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(remote_parser.shutil, "which", lambda name: name)
    monkeypatch.setattr(remote_parser.asyncio, "create_subprocess_exec", exec_)
    asyncio.run(remote_parser.ensure_key())
    assert calls == [("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "atlas-codespace", "-f", str(tmp_path / ".ssh" / "codespaces.auto"))]
    (tmp_path / ".ssh" / "codespaces.auto").write_text("key")
    (tmp_path / ".ssh" / "codespaces.auto.pub").write_text("pub")
    asyncio.run(remote_parser.ensure_key())  # An existing pair is reused, not regenerated.
    assert len(calls) == 1


def test_scanned_pages_use_codespace_and_keep_native_pages(monkeypatch):
    fake, events = FakeGh(), []
    configure(monkeypatch, fake)
    data = mixed_pdf()
    parsed = asyncio.run(documents.parse_pdf(data, "mixed.pdf", progress=lambda step, message: events.append(step)))
    assert [(c.page, c.text) for c in parsed.chunks] == [(1, "Selectable first page with inspection details."), (2, "Scanned inspection interval is 17 days.")]
    assert parsed.raw["remote_parser"]["physical_pages"] == [2] and parsed.raw["ocr_pages"] == [2] and not parsed.raw["unreadable_pages"]
    assert base64.b64decode(parsed.raw["original_pdf_b64"]) == data and parsed.sha256 == hashlib.sha256(data).hexdigest()
    assert any("OCR fidelity needs visual review" in w for w in parsed.raw["parse_warnings"])
    assert events == ["waiting_remote_parser"]
    assert fake.calls[-1][-1].startswith("rm -rf -- /tmp/atlas-remote-parser/")


def test_text_only_pdf_never_calls_gh(monkeypatch):
    fake = FakeGh()
    configure(monkeypatch, fake)
    parsed = asyncio.run(documents.parse_pdf(pdf_bytes(["Only selectable text."]), "text.pdf"))
    assert parsed.chunks and not fake.calls


def test_stopped_codespace_fails_visibly_without_starting_it(monkeypatch):
    fake = FakeGh(state="Shutdown")
    configure(monkeypatch, fake)
    with pytest.raises(ValueError, match="Shutdown.*does not start it.*Scanned page\\(s\\) 2 were not read"):
        asyncio.run(documents.parse_pdf(mixed_pdf(), "mixed.pdf"))
    assert [call[1] for call in fake.calls] == ["list"]


def test_missing_gh_fails_visibly(monkeypatch):
    configure(monkeypatch, remote_parser.run_gh)
    monkeypatch.setattr(remote_parser.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="GitHub CLI \\(gh\\) is not installed"):
        asyncio.run(documents.parse_pdf(mixed_pdf(), "mixed.pdf"))


@pytest.mark.parametrize("tamper, reason", [
    (lambda m: m.update(source_sha256="0" * 64), "source hash"),
    (lambda m: m.update(physical_pages=[1]), "pages do not match"),
    (lambda m: m.update(failure="memory_limit"), "memory_limit"),
    (lambda m: m.update(artifact_sha256="0" * 64), "artifact hash"),
])
def test_invalid_remote_results_are_rejected_and_cleaned_up(monkeypatch, tamper, reason):
    fake = FakeGh(tamper=tamper)
    configure(monkeypatch, fake)
    with pytest.raises(ValueError, match=reason):
        asyncio.run(documents.parse_pdf(mixed_pdf(), "mixed.pdf"))
    assert fake.calls[-1][-1].startswith("rm -rf -- /tmp/atlas-remote-parser/")


def test_validation_failure_reports_the_workers_reasons(monkeypatch):
    def failed(manifest):
        manifest.update(failure="validation_failed", validation={"status": "failed", "errors": 1, "warnings": 1})
    fake = FakeGh(tamper=failed)
    configure(monkeypatch, fake)
    real_job = fake.job

    def job(source, pages, output):
        real_job(source, pages, output)
        fake.files[f"{output}/validation.json"] = json.dumps({"errors": ["Page 2: no extracted text; original requires review"]}).encode()
    fake.job = job
    with pytest.raises(ValueError, match="validation_failed for page\\(s\\) \\[2\\]. Validation errors: Page 2: no extracted text"):
        asyncio.run(documents.parse_pdf(mixed_pdf(), "mixed.pdf"))
    assert not any(call[1] == "cp" and any("document.json" in arg for arg in call) for call in fake.calls)  # Never imported.
    assert fake.calls[-1][-1].startswith("rm -rf -- /tmp/atlas-remote-parser/")


@pytest.mark.parametrize("state", ["Available", "Shutdown"])
def test_upload_job_shows_remote_wait_and_keeps_native_text(monkeypatch, state):
    from app import db
    from app.services.document_ingest import ingest_documents_events
    configure(monkeypatch, FakeGh(state=state))

    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5)
        monkeypatch.setattr(db, "get_pool", lambda: pool)
        system = "__test_remote_parser__" + uuid4().hex
        data = mixed_pdf() + b"\n% " + system.encode()
        try:
            events = [event async for event in ingest_documents_events([(system, "mixed.pdf", data)])]
            steps = [event["step"] for event in events]
            async with pool.acquire() as conn:
                row = await conn.fetchrow("select id,status,parsed from document_parses where system=$1", system)
                pages = {r["page"] for r in await conn.fetch("select page from document_chunks where document_id=(select id from document_parses where system=$1)", system)}
                original = await conn.fetchval("select bytes from document_originals where document_id=$1", row["id"])
            assert bytes(original) == data and "original_pdf_b64" not in json.loads(row["parsed"])["raw"]
            if state == "Available":
                assert steps.index("searchable") < steps.index("waiting_remote_parser") < steps.index("extracted")
                assert row["status"] == "processed" and pages == {1, 2} and steps[-1] == "done"
            else:
                failure = next(event["message"] for event in events if event["step"] == "doc_error")
                assert "Shutdown" in failure and "waiting_remote_parser" not in steps
                assert row["status"] == "error" and pages == {1} and steps[-1] == "error"
        finally:
            async with pool.acquire() as conn:
                await conn.execute("delete from document_parses where system=$1", system)
                await conn.execute("delete from connectors where name=$1", system)
            await pool.close()
    asyncio.run(scenario())
