"""Run setup with stub installers; no packages, models or system changes."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize("codespaces,import_failure,expected",[("true",False,0),("true",True,23),("false",False,1)])
def test_codespace_setup_checks_runtime_imports_before_claiming_success(tmp_path,codespaces,import_failure,expected):
    if os.name=="nt":
        bash = Path(shutil.which("git")).parent.parent/"bin/bash.exe"
    else:
        bash = shutil.which("bash")
    assert bash, "Bash is required to verify the Codespaces setup"
    root = Path(__file__).resolve().parents[2]
    (tmp_path/"deploy").mkdir()
    shutil.copyfile(root/"deploy/setup-docling-codespace.sh",tmp_path/"deploy/setup-docling-codespace.sh")
    parser = tmp_path/"backend/.venv-docling/bin/python"
    parser.parent.mkdir(parents=True)
    parser.write_text('#!/bin/sh\nprintf "parser %s\\n" "$*" >> "$SETUP_TRACE"\n'
                      'if [ "$1" = "-c" ] && [ "$IMPORT_FAILURE" = "1" ]; then exit 23; fi\n',encoding="utf-8",newline="\n")
    parser.chmod(0o755)
    harness = tmp_path/"harness.sh"
    harness.write_text('sudo() { printf "sudo %s\\n" "$*" >> "$SETUP_TRACE"; }\n'
                       'python() { printf "bootstrap %s\\n" "$*" >> "$SETUP_TRACE"; }\n'
                       'source deploy/setup-docling-codespace.sh\n',encoding="utf-8",newline="\n")
    env={**os.environ,"CODESPACES":codespaces,"SETUP_TRACE":(tmp_path/"trace.txt").as_posix(),
         "IMPORT_FAILURE":"1" if import_failure else "0"}
    result=subprocess.run([str(bash),"-c",harness.read_text(),"deploy/setup-docling-codespace.sh"],
                          cwd=tmp_path,env=env,text=True,capture_output=True,timeout=20)
    assert result.returncode==expected,result.stderr
    assert ("Parser installed." in result.stdout)==(expected==0)
    if codespaces!="true":
        assert not (tmp_path/"trace.txt").exists()
        return
    commands=(tmp_path/"trace.txt").read_text().splitlines()
    assert commands[0]=="sudo apt-get update"
    assert "apt-get install -y --no-install-recommends libglib2.0-0 libgl1" in commands[1]
    assert commands[2]=="bootstrap -m venv backend/.venv-docling"
    assert commands[-2]=="parser -m pip check"
    assert commands[-1].startswith("parser -c import cv2; from rapidocr import EngineType, RapidOCR; import onnxruntime;")
