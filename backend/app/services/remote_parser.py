"""Read scanned PDF pages in the user's own Codespace through the authenticated GitHub CLI.

Transport is `gh codespace ssh` / `gh codespace cp` only: no tunnel, service or third party.
Atlas never starts the Codespace; its $0 stop budget needs the user's decision.
The remote side is the existing bounded backend/docling_job.py on the parser branch.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shlex
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

Runner = Callable[[list[str], float, str], Awaitable[tuple[int, str, str]]]
ARTIFACT_LIMIT = 16 * 1024**2  # Same bound as the reviewed figure-hint import.
JOB_SECONDS = 960  # docling_job.py stops itself after 900 s; leave room for the SSH session.


def _key() -> Path:
    return Path.home() / ".ssh" / "codespaces.auto"  # gh's own automatic key name


def _ssh_flags() -> list[str]:
    # A passphrase-free key; BatchMode fails instead of waiting for a key prompt.
    return ["-i", str(_key()), "-o", "BatchMode=yes"]


async def ensure_key() -> None:
    """Create gh's automatic key if missing; gh 2.104 on Windows does not create it when given -i."""
    if _key().exists() and Path(f"{_key()}.pub").exists():  # with_suffix would replace ".auto"
        return
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        raise RemoteParserUnavailable("ssh-keygen is not available to create the Codespace SSH key; scanned pages were not read")
    _key().parent.mkdir(mode=0o700, exist_ok=True)
    process = await asyncio.create_subprocess_exec(keygen, "-q", "-t", "ed25519", "-N", "", "-C", "atlas-codespace", "-f", str(_key()),
                                                   stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                   stderr=asyncio.subprocess.PIPE)
    _, err = await asyncio.wait_for(process.communicate(), 60)
    if process.returncode:
        raise RemoteParserUnavailable(f"Could not create the Codespace SSH key (ssh-keygen exit {process.returncode}). {_tail(err.decode('utf-8', 'replace'))}")


class RemoteParserUnavailable(ValueError):
    pass


def configured_codespace() -> str:
    return os.getenv("REMOTE_PARSER_CODESPACE", "").strip()


async def run_gh(args: list[str], timeout: float, cwd: str) -> tuple[int, str, str]:
    gh = shutil.which("gh")
    if not gh:
        raise RemoteParserUnavailable("GitHub CLI (gh) is not installed or not on PATH; scanned pages were not read")
    process = await asyncio.create_subprocess_exec(gh, *args, cwd=cwd, stdin=asyncio.subprocess.DEVNULL,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout)
    except BaseException:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise
    return process.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _read(path: Path, limit: int):
    with path.open("rb") as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"Remote parser {path.name} exceeds {limit // 1024**2} MiB")
    return payload, json.loads(payload.decode("utf-8"))


def _tail(text: str) -> str:
    return " ".join(text.split())[-300:]


async def codespace_state(name: str, runner: Runner, cwd: str) -> dict:
    try:
        code, out, err = await runner(["codespace", "list", "--json", "name,state,repository"], 60, cwd)
    except TimeoutError:
        raise RemoteParserUnavailable("GitHub CLI did not list Codespaces within 60 seconds") from None
    if code:
        raise RemoteParserUnavailable(f"GitHub CLI could not list Codespaces (exit {code}); check `gh auth status`. {_tail(err)}")
    found = next((item for item in json.loads(out or "[]") if item.get("name") == name), None)
    if found is None:
        raise RemoteParserUnavailable(f"Codespace {name} was not found for the authenticated GitHub account")
    return found


async def parse_remote(pdf: bytes, pages: list[int], *, progress=None, runner: Runner | None = None) -> dict:
    """Return worker batches for the selected physical pages, or raise a visible failure."""
    runner = runner or run_gh
    name = configured_codespace()
    digest = hashlib.sha256(pdf).hexdigest()
    with tempfile.TemporaryDirectory(prefix="atlas-remote-") as local:
        found = await codespace_state(name, runner, local)
        if found.get("state") != "Available":
            raise RemoteParserUnavailable(
                f"Codespace {name} is {found.get('state') or 'unknown'}. Atlas does not start it because of the $0 stop budget; "
                "start it yourself, then retry this job")
        await ensure_key()
        backend = "/workspaces/" + str(found.get("repository", "")).split("/")[-1] + "/backend"
        remote = f"/tmp/atlas-remote-parser/{uuid4().hex}"

        async def gh(args, timeout, action):  # args[0] is the gh codespace subcommand
            try:
                # Without -e gh quotes remote cp paths. OpenSSH 9 scp defaults to SFTP, which keeps those quotes, and legacy
                # scp rejects a download whose quoted name does not match the received file. Remote paths here are only
                # /tmp/atlas-remote-parser/<hex>/..., so they need no quoting; -O makes the remote shell read them.
                cp = args[0] == "cp"
                code, _, err = await runner(["codespace", args[0], *(["-e"] if cp else []), "-c", name, "--", *_ssh_flags(),
                                             *(["-O"] if cp else []), *args[1:]], timeout, local)
            except TimeoutError:
                raise RemoteParserUnavailable(f"Remote parser {action} exceeded {int(timeout)} seconds") from None
            if code:
                raise RemoteParserUnavailable(f"Remote parser {action} failed (gh exit {code}). {_tail(err)}")

        Path(local, "source.pdf").write_bytes(pdf)
        result = {"chunks": [], "tables": [], "sections": [], "documents": [], "warnings": [], "jobs": []}
        try:
            await gh(["ssh", f"mkdir -p {shlex.quote(remote)}"], 120, "connection")
            # Relative local paths: scp would read a Windows drive letter as a host name.
            await gh(["cp", "source.pdf", f"remote:{remote}/source.pdf"], 300, "upload")
            for start in range(0, len(pages), 10):
                batch = pages[start:start + 10]
                output, folder = f"{remote}/job-{start // 10 + 1}", Path(local, f"job-{start // 10 + 1}")
                folder.mkdir()
                if progress:
                    progress("waiting_remote_parser", f"Waiting for remote parser: Codespace {name} is reading scanned page(s) "
                             + ", ".join(map(str, batch)) + "; native text for other pages is already searchable")
                command = (f"cd {shlex.quote(backend)} && .venv-docling/bin/python docling_job.py {shlex.quote(remote + '/source.pdf')}"
                           f" --pages {','.join(map(str, batch))} --output {shlex.quote(output)}")
                job_error = None
                try:
                    from .telemetry import stage
                    async with stage(None, 'upload', 'page_extraction', batch[0], extractor='remote_docling', pages=batch):
                        await gh(["ssh", command], JOB_SECONDS, "job")
                except RemoteParserUnavailable as exc:
                    job_error = exc  # A failed job usually still writes its manifest with the reason.
                try:
                    await gh(["cp", f"remote:{output}/manifest.json", f"job-{start // 10 + 1}/"], 120, "result download")
                except RemoteParserUnavailable as exc:
                    raise job_error or exc from None
                _, manifest = _read(folder / "manifest.json", 1024**2)
                if manifest.get("source_sha256") != digest:
                    raise ValueError("Remote parser source hash does not match the saved original")
                if manifest.get("physical_pages") != batch:
                    raise ValueError("Remote parser pages do not match the requested physical pages")
                if manifest.get("failure") or manifest.get("exit_code"):
                    detail = ""
                    if manifest.get("failure") == "validation_failed":  # The manifest has only an error count; the reasons are here.
                        try:
                            await gh(["cp", f"remote:{output}/validation.json", f"job-{start // 10 + 1}/"], 120, "validation download")
                            _, report = _read(folder / "validation.json", 1024**2)
                            detail = ". Validation errors: " + _tail("; ".join(map(str, report["errors"][:10])))
                        except (OSError, ValueError, KeyError, TypeError, AttributeError):
                            detail = ". The validation report could not be downloaded"
                    raise ValueError(f"Remote parser reported {manifest.get('failure') or 'worker_failed'} for page(s) {batch}{detail}")
                await gh(["cp", f"remote:{output}/document.json", f"remote:{output}/validation.json", f"job-{start // 10 + 1}/"], 300, "result download")
                payload, data = _read(folder / "document.json", ARTIFACT_LIMIT)
                artifact = hashlib.sha256(payload).hexdigest()
                if manifest.get("artifact_sha256") not in (None, artifact):
                    raise ValueError("Remote parser artifact hash does not match its manifest")
                if "error_type" in data or (data.get("source_evidence") or {}).get("source_sha256") != digest:
                    raise ValueError("Remote parser output failed custody checks")
                if any(item.get("status") != "success" for item in data.get("documents", [])):
                    raise ValueError(f"Remote parser partially completed page(s) {batch}")
                if any(item.get("page") not in batch for key in ("chunks", "tables") for item in data.get(key, [])):
                    raise ValueError("Remote parser returned content outside the requested pages")
                _, validation = _read(folder / "validation.json", 1024**2)
                for key in ("chunks", "tables", "sections", "documents"):
                    result[key].extend(data.get(key, []))
                result["warnings"].extend(validation.get("warnings", []))
                result["warnings"].extend((data.get("source_evidence") or {}).get("warnings", []))
                result["jobs"].append({"physical_pages": batch, "artifact_sha256": artifact, "seconds": manifest.get("total_seconds"),
                                       "peak_rss_mib": manifest.get("peak_rss_mib"), "validation": manifest.get("validation"),
                                       "versions": manifest.get("versions"), "pipeline_options": manifest.get("pipeline_options")})
        except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Remote parser result could not be read ({type(exc).__name__})") from None
        finally:
            with suppress(Exception):
                await runner(["codespace", "ssh", "-c", name, "--", *_ssh_flags(), f"rm -rf -- {shlex.quote(remote)}"], 60, local)
    result["codespace"] = name
    return result
