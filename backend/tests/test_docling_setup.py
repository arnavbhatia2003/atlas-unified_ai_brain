"""Run setup with stub installers; no packages, models or system changes."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize("codespaces,failure,expected",[("true","none",0),("true","import",23),
    ("false","none",1),("true","sources",1),("true","apt",31)])
def test_codespace_setup_checks_runtime_imports_before_claiming_success(tmp_path,codespaces,failure,expected):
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
    harness.write_text('test() { if [[ "$*" == "-r /etc/apt/sources.list.d/debian.sources" ]]; then [ "$MISSING_SOURCES" != "1" ]; else builtin test "$@"; fi; }\n'
                       'sudo() { printf "sudo %s\\n" "$*" >> "$SETUP_TRACE"; if [[ "$*" == *" update" ]] && [ "$FAIL_UPDATE" = "1" ]; then return 31; fi; }\n'
                       'python() { printf "bootstrap %s\\n" "$*" >> "$SETUP_TRACE"; }\n'
                       'source deploy/setup-docling-codespace.sh\n',encoding="utf-8",newline="\n")
    env={**os.environ,"CODESPACES":codespaces,"SETUP_TRACE":(tmp_path/"trace.txt").as_posix(),
         "IMPORT_FAILURE":"1" if failure=="import" else "0",
         "MISSING_SOURCES":"1" if failure=="sources" else "0","FAIL_UPDATE":"1" if failure=="apt" else "0"}
    result=subprocess.run([str(bash),"-c",harness.read_text(),"deploy/setup-docling-codespace.sh"],
                          cwd=tmp_path,env=env,text=True,capture_output=True,timeout=20)
    assert result.returncode==expected,result.stderr
    assert ("Parser installed." in result.stdout)==(expected==0)
    if codespaces!="true" or failure=="sources":
        assert not (tmp_path/"trace.txt").exists()
        return
    commands=(tmp_path/"trace.txt").read_text().splitlines()
    assert commands[0].startswith("sudo apt-get ") and commands[0].endswith(" update")
    assert "APT::Update::Error-Mode=any" in commands[0]
    assert "APT::Get::List-Cleanup=0" in commands[0]
    if failure=="apt":
        assert len(commands)==1
        return
    for command in commands[:2]:
        assert "Dir::Etc::sourcelist=/etc/apt/sources.list.d/debian.sources" in command
        assert "Dir::Etc::sourceparts=-" in command
        assert "allow-unauthenticated" not in command and "trusted=yes" not in command
    assert "install -y --no-install-recommends libglib2.0-0 libgl1" in commands[1]
    assert commands[2]=="bootstrap -m venv backend/.venv-docling"
    assert commands[-2]=="parser -m pip check"
    assert commands[-1].startswith("parser -c import cv2; from rapidocr import EngineType, RapidOCR; import onnxruntime;")
