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
            TableFormerMode=SimpleNamespace(FAST="fast"), RapidOcrOptions=lambda **kw: kw),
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
