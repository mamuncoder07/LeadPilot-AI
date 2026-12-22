import json

from dashboard.data import crm_rows, public_rows
from evaluation import run
from evaluation.report import metrics


def test_frozen_dataset():
    cases = json.loads(run.DATA.read_text(encoding="utf-8"))
    assert len({c["id"] for c in cases}) == len(cases) >= 40
    assert len({c["payload"]["message"] for c in cases}) == len(cases)
    for split in ("held_out","development"):
        partition = [c for c in cases if c["split"] == split]
        assert {c["expected"]["category"] for c in partition} == {None,"Hot","Warm","Cold"}
        assert all("expected" not in c["payload"] for c in partition)


def test_report_denominators():
    cases = json.loads(run.DATA.read_text(encoding="utf-8"))[:2]
    row = dict(id=cases[0]["id"],complete=True,category="Warm",route="act_warm",
               fields={},first_route="act_warm",json_valid=[True],seconds=1,api_errors=[])
    failure = dict(id=cases[1]["id"],complete=False,json_valid=[],seconds=2,api_errors=["quota"])
    result = metrics(cases,[row,failure])
    assert result["accuracy"] == {"correct":0,"total":1,"rate":0}
    assert result["failed"] == result["api_errors"] == 1


def test_checkpoint_retries_only_incomplete(monkeypatch,tmp_path):
    statuses = iter([False,True])
    monkeypatch.setattr(run,"evaluate",lambda *args: {"complete":next(statuses)})
    args = (tmp_path/"case.json",{"id":"demo"},"v1","test-model",0)
    assert not run.checkpoint(*args)["complete"]
    assert run.checkpoint(*args)["complete"]
    assert run.checkpoint(*args)["complete"]


def test_dashboard_filter_and_projection():
    rows = [dict(id="a",source="website",lead_category="Hot",email="private")]
    assert crm_rows(rows,"instagram") == []
    assert "email" not in crm_rows(rows)[0]
    assert public_rows(rows,["id"]) == [{"id":"a"}]


def test_provider_failure_is_not_a_prediction(monkeypatch):
    def exhausted(self, prompt):
        raise RuntimeError("429 quota exceeded")

    monkeypatch.setattr(run.GeminiLLMClient, "generate_json", exhausted)
    case = json.loads(run.DATA.read_text(encoding="utf-8"))[0]
    result = run.evaluate(case, "v1", "gemini-3.5-flash-lite", 0)
    assert result["complete"] is False
    assert result["api_errors"] == ["quota"]
    assert result["json_valid"] == []
