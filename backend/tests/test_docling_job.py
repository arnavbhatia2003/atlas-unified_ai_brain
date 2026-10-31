"""Exercise resource control without importing or running the heavy parser."""
import subprocess
import sys
import argparse

import pytest

from docling_job import pages_arg, supervise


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
