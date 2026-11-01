"""Parser configuration and evidence checks; no model inference or hosted calls."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

import pytest

from app.services.docling_options import DoclingOptions, configured_options, load_options
from app.services.document_validation import Expectations, compare_results, inspect_result, numeric_sign_equivalent, read_json


@pytest.mark.parametrize("change", [{"threads":0},{"threads":True},{"layout_batch_size":9},
    {"ocr_batch_size":"2"},{"table_mode":"best"},{"queue_max_size":0},{"remote_url":"https://example.com"},
    {"export_page_images":"true"},{"page_image_scale":4}])
def test_profile_rejects_invalid_or_unknown_settings(change):
    with pytest.raises(ValueError):
        DoclingOptions.model_validate(change)


def test_editable_profile_keeps_baseline_and_child_receives_every_setting(monkeypatch):
    import os
    from docling_job import worker_environment
    monkeypatch.setattr(os,"process_cpu_count",lambda:4)
    default = load_options(Path(__file__).resolve().parents[2]/"deploy/docling.json")
    assert (default.threads,default.table_mode,default.ocr_mode) == (2,"fast","auto")
    assert default.export_page_images
    options = DoclingOptions(threads=4,ocr_batch_size=2,layout_batch_size=3,table_batch_size=4,
                            queue_max_size=6,table_mode="accurate",ocr_mode="full",document_timeout_seconds=300)
    env = worker_environment(4,options)
    monkeypatch.setenv("ATLAS_DOCLING_OPTIONS",env["ATLAS_DOCLING_OPTIONS"])
    monkeypatch.setenv("DOCLING_NUM_THREADS",env["DOCLING_NUM_THREADS"])
    assert configured_options() == options
    assert env["LANGSMITH_TRACING"] == env["LANGCHAIN_TRACING_V2"] == "false"


def test_native_checkpoint_and_previews_survive_conversion_failure(monkeypatch,tmp_path):
    from app.services import document_worker as worker
    from test_document_qa import pdf_bytes
    data = pdf_bytes(["Unselected page.","Serial ZX-0007 has a -0.2 V lower limit.","Third physical page."])
    source = tmp_path/"source.pdf"
    source.write_bytes(data)
    monkeypatch.setattr(worker,"configured_options",lambda:DoclingOptions(export_page_images=True,page_image_scale=1.0))
    def fail(*args,**kwargs): raise RuntimeError("Simulated model failure")
    monkeypatch.setattr(worker,"_get_converter",fail)
    with pytest.raises(RuntimeError):
        worker.convert_pages(source,tmp_path/"document.json",[2,3])
    evidence = read_json(tmp_path/"source-evidence.json")
    assert evidence["source_sha256"] == hashlib.sha256(data).hexdigest()
    assert [p["page"] for p in evidence["native_pages"]] == [2,3]
    assert "ZX-0007" in evidence["native_pages"][0]["text"]
    assert [p["page"] for p in evidence["page_images"]] == [2,3]
    for image in evidence["page_images"]:
        assert hashlib.sha256((tmp_path/image["path"]).read_bytes()).hexdigest() == image["sha256"]
    assert source.read_bytes() == data


def sample():
    evidence = {"source_sha256":"a"*64,"native_pages":[{"page":1,"text":"ZX-0007 -0.2 V"}],"page_images":[],"warnings":[]}
    cells = [{"start_row_offset_idx":0,"end_row_offset_idx":1,"start_col_offset_idx":col,"end_col_offset_idx":col+1,"text":value}
             for col,value in enumerate(("ZX-0007","-0.2 V"))]
    result = {"source_evidence":evidence,"documents":[{"physical_pages":[1],"status":"success","document":{"pictures":[]}}],
              "chunks":[{"page":1,"text":"ZX-0007 -0.2 V","provenance":[{"page_no":1}]}],
              "tables":[{"page":1,"columns":["Serial","Minimum"],"rows":[],"cells":cells,"warnings":[],"provenance":[{"page_no":1}]}]}
    expected = Expectations.model_validate({"source_sha256":"a"*64,"text_spans":[{"page":1,"text":"ZX-0007"}],
        "table_cells":[{"page":1,"table_index":0,"row":0,"column":1,"text":"-0.2 V"}]})
    return result,evidence,expected


def test_labelled_values_pass_but_do_not_certify_losslessness(tmp_path):
    result,evidence,expected = sample()
    checked = inspect_result(result,evidence,[1],tmp_path,expected)
    assert checked["status"] == "labelled_checks_passed"
    assert not checked["errors"] and checked["human_review_required"]
    unlabelled = inspect_result(result,evidence,[1],tmp_path)
    assert unlabelled["status"] == "needs_review"


def test_swapped_cells_fail_even_when_every_word_and_number_survives(tmp_path):
    original,evidence,expected = sample()
    candidate = deepcopy(original)
    cells = candidate["tables"][0]["cells"]
    cells[0]["text"],cells[1]["text"] = cells[1]["text"],cells[0]["text"]
    baseline_check = inspect_result(original,evidence,[1],tmp_path,expected)
    candidate_check = inspect_result(candidate,evidence,[1],tmp_path,expected)
    compared = compare_results(original,candidate,baseline_check,candidate_check)
    assert compared["missing_baseline_tokens"] == {}
    assert compared["lost_or_changed_cells"] and not compared["mechanical_retention_pass"]
    assert not compared["labelled_checks_pass"] and not compared["automatic_promotion"]


def test_identifier_and_sign_changes_are_visible(tmp_path):
    original,evidence,expected = sample()
    candidate = deepcopy(original)
    candidate["chunks"][0]["text"] = "ZX-00070 0.2 V"
    for cell in candidate["tables"][0]["cells"]:
        cell["text"] = cell["text"].replace("ZX-0007","ZX-00070").replace("-0.2","0.2")
    checked = inspect_result(candidate,evidence,[1],tmp_path,expected)
    assert {"ZX-0007","-0.2"}.issubset(checked["missing_native_tokens"]["1"])
    assert checked["errors"] and not all(c["passed"] for c in checked["labelled_checks"])


@pytest.mark.parametrize("expected,actual,equivalent",[("–0.2","-0.2",True),("−65","-65",True),
    ("–60"," -60 ",True),("–60","60",False),("–60","+60",False),("–60","-65",False),
    ("SN–0007","SN-0007",False),("1–3","1-3",False),("–60 V","-60 V",False),
    ("–060","-60",False),("–0.20","-0.2",False),("–1e-3","-1e-3",False),("–60","--60",False)])
def test_sign_diagnostic_only_compares_complete_literals(expected,actual,equivalent):
    assert numeric_sign_equivalent(expected,actual) is equivalent


def test_minus_glyph_diagnostic_does_not_repair_sources_or_relax_acceptance(tmp_path):
    result,evidence,expected = sample()
    result["tables"][0]["cells"][1]["text"]="-0.2"
    expected = Expectations.model_validate({**expected.model_dump(),"table_cells":[
        {"page":1,"table_index":0,"row":0,"column":1,"text":"–0.2"}]})
    original = deepcopy(result),expected.model_dump()
    checked = inspect_result(result,evidence,[1],tmp_path,expected)
    assert checked["check_summary"]=={"total":2,"strict_passed":1,"numeric_sign_only_differences":1,"other_failures":0}
    cell = checked["labelled_checks"][1]
    assert cell["observed"]==["-0.2"] and not cell["passed"] and cell["numeric_sign_equivalent"]
    assert checked["status"]=="failed" and checked["errors"]
    assert result==original[0] and expected.model_dump()==original[1]
    compared = compare_results(result,result,checked,checked)
    assert not compared["labelled_checks_pass"] and not compared["mechanical_retention_pass"]


@pytest.mark.parametrize("changed_source",[False,True])
def test_reinspection_checks_custody_and_preserves_old_reports(monkeypatch,tmp_path,changed_source):
    from app.services import document_validation as validation
    data,evidence,expected = sample()
    original = b"Explicit retained source byte fixture; no parser inference"
    source_hash = hashlib.sha256(original).hexdigest()
    evidence["source_sha256"] = source_hash
    expected = Expectations.model_validate({**expected.model_dump(),"source_sha256":source_hash})
    files={"document.json":data,"source-evidence.json":evidence,
           "manifest.json":{"source_sha256":source_hash,"physical_pages":[1]},
           "expected.json":expected.model_dump(),"validation.json":{"original_report":True}}
    for name,value in files.items():
        (tmp_path/name).write_text(json.dumps(value),encoding="utf-8")
    (tmp_path/"source.pdf").write_bytes(original+b"changed" if changed_source else original)
    before={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    output=tmp_path/"review.json"
    monkeypatch.setattr(sys,"argv",["document_validation.py",str(tmp_path),"--expectations",str(tmp_path/"expected.json"),"--output",str(output)])
    if changed_source:
        with pytest.raises(SystemExit) as error: validation.main()
        assert error.value.code==2 and not output.exists()
    else:
        assert validation.main()==0
        checked=read_json(output)
        assert checked["check_summary"]["strict_passed"]==2 and not checked["parser_rerun"]
        assert checked["source_sha256"]==source_hash
        saved=output.read_bytes()
        with pytest.raises(SystemExit) as error: validation.main()
        assert error.value.code==2 and output.read_bytes()==saved
    assert all((tmp_path/name).read_bytes()==value for name,value in before.items())


def test_source_revision_pages_and_cell_bounds_cannot_pass(tmp_path):
    result,evidence,expected = sample()
    evidence = {**evidence,"source_sha256":"b"*64}
    result["documents"][0]["status"] = "partial_success"
    result["chunks"][0]["provenance"] = [{"page_no":9}]
    result["tables"][0]["cells"][0]["end_row_offset_idx"] = 0
    checked = inspect_result(result,evidence,[1],tmp_path,expected)
    assert len(checked["errors"]) >= 4 and checked["status"] == "failed"


def test_preview_paths_cannot_escape_the_job_directory(tmp_path):
    result,evidence,_ = sample()
    outside = tmp_path.parent/"outside-parser-test.bin"
    evidence["page_images"] = [{"path":"../outside-parser-test.bin","sha256":"a"*64}]
    checked = inspect_result(result,evidence,[1],tmp_path)
    assert any("unsafe artifact path" in error for error in checked["errors"])
    assert not outside.exists()


def test_figures_and_missing_native_text_require_review(tmp_path):
    result,evidence,_ = sample()
    evidence["native_pages"][0]["text"] = ""
    result["documents"][0]["document"]["pictures"] = [{"prov":[{"page_no":1}]}]
    checked = inspect_result(result,evidence,[1],tmp_path)
    assert checked["figure_review_pages"] == [1]
    assert any("OCR fidelity" in warning for warning in checked["warnings"])
    assert any("diagram interpretation" in warning for warning in checked["warnings"])


def test_comparison_keeps_removed_warnings_and_requires_source_identity(tmp_path):
    result,evidence,_ = sample()
    checked = inspect_result(result,evidence,[1],tmp_path)
    baseline = {**checked,"warnings":["Inspect an ambiguous header"]}
    compared = compare_results(result,result,baseline,checked)
    assert compared["removed_warnings"] and not compared["mechanical_retention_pass"]
    candidate = deepcopy(result)
    candidate["source_evidence"]["source_sha256"] = "b"*64
    assert not compare_results(result,candidate,checked,checked)["same_source_pages"]


def test_profile_and_artifact_size_limits(tmp_path):
    path = tmp_path/"oversized.json"
    path.write_bytes(b" "*17000)
    with pytest.raises(ValueError): load_options(path)
    with pytest.raises(ValueError): read_json(path,limit=100)
    path.write_text('{"threads":2,"threads":4}',encoding="utf-8")
    with pytest.raises(ValueError,match="Duplicate"):
        load_options(path)


def test_missing_picture_or_page_evidence_blocks_retention(tmp_path):
    original,evidence,_ = sample()
    original["documents"][0]["document"]["pictures"] = [{"prov":[{"page_no":1,"bbox":{"l":1,"r":5}}]}]
    candidate = deepcopy(original)
    candidate["documents"][0]["document"]["pictures"] = []
    candidate["chunks"][0]["provenance"] = []
    before = inspect_result(original,evidence,[1],tmp_path)
    after = inspect_result(candidate,evidence,[1],tmp_path)
    compared = compare_results(original,candidate,before,after)
    assert len(compared["lost_page_or_picture_provenance"])==2
    assert not compared["mechanical_retention_pass"]


def test_comparison_plan_does_not_start_a_worker(monkeypatch,tmp_path,capsys):
    import compare_parsing
    source = tmp_path/"source.pdf"
    source.write_bytes(b"%PDF-explicit-test-fixture")
    monkeypatch.setattr(sys,"argv",["compare_parsing.py",str(source),"--pages","1","--output",str(tmp_path/"runs"),"--plan-only"])
    monkeypatch.setattr(compare_parsing.subprocess,"Popen",lambda *a,**kw:pytest.fail("Plan must not start inference"))
    assert compare_parsing.main() == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["total_jobs"] == 9 and plan["warmup_runs"] == 1
    configs = plan["configurations"]
    assert configs["baseline"]["threads"] == 2 and configs["threads4"]["threads"] == 4
    assert configs["batch2"]["layout_batch_size"] == 2 and configs["batch4"]["table_batch_size"] == 4
    assert len({c["table_mode"] for c in configs.values()}) == 1
    assert not (tmp_path/"runs").exists()


def simulated_comparison(monkeypatch,tmp_path,*,failure=None,labelled=True):
    """Stub subprocess boundaries only; these artifacts are not parser measurements."""
    import compare_parsing as runner
    from types import SimpleNamespace
    source = tmp_path/"source.pdf"
    source.write_bytes(b"%PDF-unit-test-only")
    output = tmp_path/"comparison"
    monkeypatch.setattr(sys,"argv",["compare_parsing.py",str(source),"--pages","1","--output",str(output)])
    monkeypatch.setenv("CODESPACES","true")
    monkeypatch.setattr(sys,"platform","linux")
    monkeypatch.setattr(runner,"docling_threads",lambda count:count)
    calls = []
    def start(command,**kwargs):
        calls.append((command,kwargs["env"]))
        return SimpleNamespace(command=command)
    def finish(process,**kwargs):
        command = process.command
        directory = Path(command[command.index("--output")+1])
        directory.mkdir()
        options = read_json(Path(command[command.index("--config")+1]))
        data,evidence,_ = sample()
        evidence["source_sha256"] = runner.sha256(source)
        checked = inspect_result(data,evidence,[1],directory)
        checked["labelled_checks"] = [{"passed":True}] if labelled else []
        manifest = {"source_sha256":runner.sha256(source),"physical_pages":[1],"versions":{"docling":"unit-stub"},
                    "pipeline_options":options,"failure":None,"total_seconds":10 if options["threads"]==2 else 5}
        if len(calls)==2:
            if failure=="validation": manifest["failure"]="validation_failed"
            if failure=="configuration": manifest["pipeline_options"]={}
            if failure=="version": manifest["versions"]={"docling":"changed-unit-stub"}
        for name,value in (("document",data),("validation",checked),("manifest",manifest)):
            (directory/f"{name}.json").write_text(json.dumps(value),encoding="utf-8")
        return {"exit_code":0,"failure":None,"peak_rss_mib":100}
    monkeypatch.setattr(runner.subprocess,"Popen",start)
    monkeypatch.setattr(runner,"supervise",finish)
    return runner,output,calls


def test_comparison_excludes_warmup_and_freezes_downloads_for_timed_runs(monkeypatch,tmp_path):
    runner,output,calls = simulated_comparison(monkeypatch,tmp_path)
    assert runner.main()==0
    report = read_json(output/"comparison.json")
    assert [r["name"] for r in report["runs"]]==["warmup","baseline-1","threads4-1","batch2-1","batch4-1",
        "batch4-2","batch2-2","threads4-2","baseline-2"]
    assert len(calls)==9 and "retention" not in report["runs"][0]
    for _,env in calls[1:]:
        assert env["HF_HUB_OFFLINE"]==env["TRANSFORMERS_OFFLINE"]=="1"
        assert env["LANGSMITH_TRACING"]==env["LANGCHAIN_TRACING_V2"]=="false"
    assert report["summary"]["baseline"]["median_total_seconds"]==10
    assert report["summary"]["baseline"]["pages_per_minute"]==6
    assert report["summary"]["threads4"]["candidate_for_human_review"]
    assert not report["automatic_promotion"] and report["human_review_required"]


@pytest.mark.parametrize("failure",["validation","configuration","version"])
def test_comparison_stops_without_retries_and_keeps_partial_reports(monkeypatch,tmp_path,failure):
    runner,output,calls = simulated_comparison(monkeypatch,tmp_path,failure=failure)
    assert runner.main()==1
    report = read_json(output/"comparison.json")
    assert report["stopped"] and len(calls)==2
    assert (output/"baseline-1"/"manifest.json").is_file()
    assert "completed" not in report and not report["automatic_promotion"]


def test_unlabelled_speedup_is_never_a_quality_candidate(monkeypatch,tmp_path):
    runner,output,_ = simulated_comparison(monkeypatch,tmp_path,labelled=False)
    assert runner.main()==0
    report = read_json(output/"comparison.json")
    assert report["summary"]["threads4"]["speedup_vs_baseline"]==2
    assert not any(item["candidate_for_human_review"] for item in report["summary"].values())


def test_public_source_labels_include_signs_and_distinct_table_relationships():
    path = Path(__file__).parent/"fixtures/parsing/ti-lm35.json"
    labels = Expectations.model_validate(read_json(path))
    assert {c.page for c in [*labels.text_spans,*labels.table_cells]}=={4}
    assert {c.text for c in labels.table_cells}>={"–0.2","–60","–65","4","30","35","V"}
    assert "Not independent teacher labels" in labels.label_origin


@pytest.mark.parametrize("failure",[None,"profile","worker"])
def test_controller_retains_source_and_rejects_untrusted_worker_output(monkeypatch,tmp_path,failure):
    import importlib.metadata
    import os
    import pypdfium2 as pdfium
    import docling_job as job
    from app.services.document_worker import source_evidence
    from test_document_qa import pdf_bytes
    from types import SimpleNamespace
    original = pdf_bytes(["ZX-0007 -0.2 V"])
    source = tmp_path/"input.pdf"
    source.write_bytes(original)
    output = tmp_path/"run"
    monkeypatch.setattr(sys,"argv",["docling_job.py",str(source),"--pages","1","--output",str(output)])
    monkeypatch.setattr(sys,"platform","linux")
    monkeypatch.setenv("CODESPACES","true")
    monkeypatch.setattr(os,"process_cpu_count",lambda:4)
    monkeypatch.setattr(job.psutil,"virtual_memory",lambda:SimpleNamespace(available=8*1024**3))
    monkeypatch.setitem(sys.modules,"fcntl",SimpleNamespace(LOCK_EX=1,LOCK_NB=2,flock=lambda *a:None))
    monkeypatch.setattr(importlib.metadata,"version",lambda name:"unit-stub")
    calls = []
    def start(command,**kwargs):
        calls.append(command)
        config = DoclingOptions.model_validate_json(kwargs["env"]["ATLAS_DOCLING_OPTIONS"])
        with pdfium.PdfDocument(output/"source.pdf") as pdf:
            evidence = source_evidence(pdf,output/"source.pdf",output/"document.json",[1],config)
        data,_,_ = sample()
        data.update(source_evidence=evidence,pipeline_options=config.model_dump())
        if failure=="profile": data["pipeline_options"]={}
        if failure=="worker": data={"error_type":"DoclingConversionIncomplete"}
        (output/"document.json").write_text(json.dumps(data),encoding="utf-8")
        return SimpleNamespace()
    monkeypatch.setattr(job.subprocess,"Popen",start)
    monkeypatch.setattr(job,"supervise",lambda process:{"exit_code":0,"failure":None,"peak_rss_mib":1})
    assert job.main()==int(bool(failure))
    manifest = read_json(output/"manifest.json")
    assert len(calls)==1 and (output/"source.pdf").read_bytes()==original
    assert (output/"source-evidence.json").is_file() and (output/"pages/p0001.png").is_file()
    assert manifest["failure"] == {None:None,"profile":"invalid_worker_output","worker":"DoclingConversionIncomplete"}[failure]
    if failure is None:
        assert manifest["validation"]["human_review_required"]
