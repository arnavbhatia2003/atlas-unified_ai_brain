"""Exercise resource control without importing or running the heavy parser."""
import subprocess
import sys
import argparse

import pytest

from docling_job import pages_arg, supervise, worker_environment
from app.services.documents import docling_threads


@pytest.mark.parametrize("cpus,requested,accepted", [(2,2,True),(2,4,False),(4,4,True),(4,8,False),(4,0,False),(4,-1,False),(4,"bad",False)])
def test_inference_threads_respect_reported_cpu_capacity(monkeypatch, cpus, requested, accepted):
    import os
    monkeypatch.setattr(os, "process_cpu_count", lambda: cpus)
    if accepted:
        assert docling_threads(requested) == requested
    else:
        with pytest.raises(ValueError):
            docling_threads(requested)


def test_worker_overrides_both_inference_thread_settings(monkeypatch):
    import os
    monkeypatch.setattr(os, "process_cpu_count", lambda: 4)
    monkeypatch.setenv("OMP_NUM_THREADS", "2")
    monkeypatch.setenv("DOCLING_NUM_THREADS", "2")
    env = worker_environment(4)
    assert env["OMP_NUM_THREADS"] == env["DOCLING_NUM_THREADS"] == "4"
    monkeypatch.setenv("DOCLING_NUM_THREADS", env["DOCLING_NUM_THREADS"])
    assert docling_threads() == 4
    from app.services.documents import docling_status
    assert docling_status()["threads"] == 4


def test_default_inference_threads_stay_at_two(monkeypatch):
    import os
    monkeypatch.setattr(os, "process_cpu_count", lambda: 4)
    monkeypatch.delenv("DOCLING_NUM_THREADS", raising=False)
    assert docling_threads() == 2


def test_converter_receives_thread_count_and_caches_it_separately(monkeypatch):
    """Check constructor wiring with model loading replaced, not parser quality."""
    import os
    from types import SimpleNamespace
    from app.services import documents
    monkeypatch.setattr(os, "process_cpu_count", lambda: 4)
    monkeypatch.setattr(documents, "_converters", {})
    monkeypatch.setattr(documents, "_set_ocr_mode", lambda *a: None)
    created = []
    class Converter:
        def __init__(self, format_options):
            self.options = format_options["pdf"].pipeline_options
            created.append(self)
        def initialize_pipeline(self, *args): pass
    modules = {
        "docling.datamodel.base_models": SimpleNamespace(InputFormat=SimpleNamespace(PDF="pdf")),
        "docling.datamodel.pipeline_options": SimpleNamespace(
            PdfPipelineOptions=lambda: SimpleNamespace(table_structure_options=SimpleNamespace()),
            TableFormerMode=SimpleNamespace(FAST="fast",ACCURATE="accurate"), RapidOcrOptions=lambda **kw: kw),
        "docling.datamodel.accelerator_options": SimpleNamespace(
            AcceleratorDevice=SimpleNamespace(CPU="cpu"), AcceleratorOptions=lambda **kw: SimpleNamespace(**kw)),
        "docling.document_converter": SimpleNamespace(DocumentConverter=Converter, PdfFormatOption=lambda **kw: SimpleNamespace(**kw)),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setenv("DOCLING_NUM_THREADS", "4")
    four = documents._get_converter(True)
    assert four.options.accelerator_options.num_threads == 4
    monkeypatch.setenv("DOCLING_NUM_THREADS", "2")
    two = documents._get_converter(True)
    assert two.options.accelerator_options.num_threads == 2
    monkeypatch.setenv("DOCLING_NUM_THREADS", "4")
    assert documents._get_converter(True) is four and len(created) == 2
    from app.services.docling_options import DoclingOptions
    settings = DoclingOptions(threads=4,ocr_batch_size=2,layout_batch_size=3,table_batch_size=4,
        queue_max_size=6,table_mode="accurate",ocr_mode="full",document_timeout_seconds=300)
    monkeypatch.setenv("ATLAS_DOCLING_OPTIONS",settings.model_dump_json())
    forced = []
    monkeypatch.setattr(documents,"_set_ocr_mode",lambda converter,force:forced.append(force))
    changed = documents._get_converter(True)
    assert changed is not four and len(created)==3
    assert (changed.options.ocr_batch_size,changed.options.layout_batch_size,changed.options.table_batch_size)==(2,3,4)
    assert changed.options.queue_max_size==6 and changed.options.document_timeout==300
    assert changed.options.table_structure_options.mode=="accurate" and forced==[True]


@pytest.mark.parametrize("value", ["0", "1,1", ",".join(str(i) for i in range(1,12))])
def test_page_selection_is_bounded(value):
    with pytest.raises(argparse.ArgumentTypeError):
        pages_arg(value)


def test_job_deadline_kills_only_its_child(monkeypatch):
    from types import SimpleNamespace
    import docling_job
    monkeypatch.setattr(docling_job.psutil, "virtual_memory", lambda: SimpleNamespace(available=2*1024**3))
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    result = supervise(process, seconds=0)
    assert result["failure"] == "time_limit"
    assert process.poll() is not None


def test_job_memory_limit_is_terminal():
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    result = supervise(process, memory_mib=0)
    assert result["failure"] == "memory_limit"
    assert process.poll() is not None


def test_batch_manifest_hash_matches_the_inspected_worker_bytes(monkeypatch, tmp_path):
    import hashlib
    import importlib.metadata
    import json
    from pathlib import Path
    from types import SimpleNamespace
    import pypdfium2 as pdfium
    import docling_job
    from app.services.figure_hints import read_figure_hints

    source, output = tmp_path / "sample.pdf", tmp_path / "job"
    with pdfium.PdfDocument.new() as pdf:
        pdf.new_page(200, 200).close()
        pdf.save(source)

    def stub_worker(args, *, env, **kwargs):
        original, artifact = Path(args[-3]), Path(args[-2])
        options = json.loads(env["ATLAS_DOCLING_OPTIONS"])
        artifact.write_text(json.dumps({"pipeline_options":options,
            "documents":[{"status":"success","physical_pages":[1]}],
            "chunks":[{"page":1,"text":"Figure 2: sample layout"}]}), encoding="utf-8")
        artifact.with_name("source-evidence.json").write_text(json.dumps({
            "source_sha256":hashlib.sha256(original.read_bytes()).hexdigest(),
            "native_pages":[{"page":1,"text":""}],
        }), encoding="utf-8")

    config = tmp_path / "parser.json"
    config.write_text('{"export_page_images":false}', encoding="utf-8")
    monkeypatch.setenv("CODESPACES", "true")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "argv", ["docling_job.py", str(source), "--pages", "1", "--config", str(config), "--output", str(output)])
    monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(LOCK_EX=1, LOCK_NB=2, flock=lambda *args: None))
    monkeypatch.setattr(docling_job.psutil, "virtual_memory", lambda: SimpleNamespace(available=3 * 1024**3))
    monkeypatch.setattr(docling_job.subprocess, "Popen", stub_worker)
    monkeypatch.setattr(docling_job, "supervise", lambda process: {"exit_code":0, "failure":None})
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "test")

    assert docling_job.main() == 0
    manifest = json.loads((output / "manifest.json").read_bytes())
    assert manifest["artifact_sha256"] == hashlib.sha256((output / "document.json").read_bytes()).hexdigest()
    assert read_figure_hints(output)[1][1]["figures"] == ["2"]
