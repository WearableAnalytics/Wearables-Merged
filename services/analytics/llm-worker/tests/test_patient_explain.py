"""patient_explain: a physician asks about one patient and a range of days. Measurements come from the VitalsReader,
the model (a fake OpenAI-compatible server) only writes the summary, citing evidence ids."""

import json
import re
from collections.abc import Iterator

import pytest

from llm_worker.fake_llm import FakeLLM
from llm_worker.semantic import LLMUnavailable, LotusModel
from llm_worker.tasks.handlers.patient_explain import PatientExplain
from llm_worker.tasks.output import PatientExplainOutput

from .worker_support import deps, mock_patient, run_of

FLU = mock_patient("progressive_flu")  # Apple Watch: resting HR up over the last nights
STABLE = mock_patient("stable_control")  # Polar: nothing differs
MISSING = mock_patient("missing_coverage")  # Apple Watch: SpO2 missing on 03-14
WHOOP = mock_patient("alcohol_documented")  # WHOOP: no steps
LEAK = mock_patient("future_note_leak")  # a note written on 03-16 about 03-14 must not be read
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture
def fake_llm() -> Iterator[FakeLLM]:
    server = FakeLLM()
    yield server
    server.close()


def explain(fake_llm, patient: str, start="2026-03-08", end="2026-03-14", prompt="How was the last week?"):
    model = LotusModel(base_url=fake_llm.base_url, model="fake-heavy")
    handler = PatientExplain(deps(heavy=model, light=model))
    params = {"patient_id": patient, "start": start, "end": end}
    [outcome] = handler.run([run_of(3, "patient_explain", params, "chat", prompt=prompt)])
    return outcome


def output(outcome) -> PatientExplainOutput:
    return PatientExplainOutput.model_validate(outcome.result)


def prompts(fake_llm) -> str:
    return "\n".join(m["content"] for r in fake_llm.requests for m in r["messages"])


def test_a_deviating_patient_gets_measurements_and_a_cited_ai_summary(fake_llm):
    outcome = explain(fake_llm, FLU)

    out = output(outcome)
    assert out.patient_id == FLU and (out.start.isoformat(), out.end.isoformat()) == ("2026-03-08", "2026-03-14")
    rhr = next(m for m in out.metrics if m.metric == "rhr")
    assert rhr.unit == "bpm" and rhr.kind == "series" and rhr.source_key == "mock:apple_watch"
    assert [d.day.isoformat() for d in rhr.days][-1] == "2026-03-14"
    assert any(d.verdict == "deviates" for d in rhr.days)
    assert out.summary is not None and out.summary.tier == "heavy" and out.summary.model == "fake-heavy"
    assert out.summary.cited_ids and out.summary.invalid_cited_ids == []
    known = {e.id for e in out.evidence}
    assert set(out.summary.cited_ids) <= known
    assert outcome.answer == out.summary.text and outcome.model == "fake-heavy"


def test_every_number_in_the_evidence_comes_from_the_serving_data(fake_llm):
    out = output(explain(fake_llm, FLU))

    cells = {f"d{(out.end - d.day).days}:{m.metric}": d for m in out.metrics for d in m.days}
    for e in out.evidence:
        if e.kind == "daily":
            cell = cells[e.id]
            assert cell.evidence_id == e.id
            assert f"{cell.value:g}" in e.text


def test_no_patient_identifier_reaches_the_model(fake_llm):
    explain(fake_llm, FLU, prompt=f"Is P-010 ({FLU}) getting worse than P-003?")

    sent = prompts(fake_llm)
    assert fake_llm.requests
    assert not UUID.search(sent)
    assert "P-010" not in sent and "P-003" not in sent
    assert "this patient" in sent and "another patient" in sent


def test_the_model_gets_short_excerpts_of_the_5_minute_data_not_the_series(fake_llm):
    out = output(explain(fake_llm, FLU))

    assert out.excerpts
    excerpt = out.excerpts[0]
    assert excerpt.points and excerpt.signal == "hr" and excerpt.evidence_id.startswith("s")
    assert excerpt.evidence_id in {e.id for e in out.evidence}
    sent = prompts(fake_llm)
    assert sent.count(excerpt.evidence_id) <= 4  # one line per prompt, not a line per bucket
    assert len(sent) < 20_000


def test_a_missing_day_is_marked_and_a_metric_the_device_lacks_is_not_evaluable(fake_llm):
    missing = output(explain(fake_llm, MISSING))
    whoop = output(explain(fake_llm, WHOOP))

    spo2 = next(m for m in missing.metrics if m.metric == "spo2")
    assert spo2.days[-1].value is None and spo2.days[-1].verdict == "no_data"
    steps = next(m for m in whoop.metrics if m.metric == "steps")
    assert steps.kind is None and steps.days == []
    assert whoop.counts["not_evaluable"] > 0


def test_a_range_without_data_does_not_call_the_model(fake_llm):
    outcome = explain(fake_llm, FLU, start="2026-01-01", end="2026-01-07")

    out = output(outcome)
    assert fake_llm.requests == []
    assert out.summary is None and out.days_with_data == 0
    assert "2026-03-14" in out.note  # where the data ends


def test_nothing_differs_from_the_baseline_does_not_call_the_model(fake_llm):
    out = output(explain(fake_llm, STABLE))

    assert fake_llm.requests == []
    assert out.summary is None and "baseline" in out.note
    assert out.counts["deviates"] == 0


def test_context_written_after_the_range_is_never_read(fake_llm):
    out = output(explain(fake_llm, LEAK))

    ids = {e.id for e in out.evidence if e.kind == "context"}
    assert "c:601" in ids and "c:602" not in ids
    assert "flu shot" not in prompts(fake_llm).lower()


def test_made_up_evidence_ids_are_kept_apart(fake_llm):
    fake_llm.answer = lambda messages: "Resting heart rate rose [d0:rhr] [d9:spo2] [c:999]."

    out = output(explain(fake_llm, FLU))

    assert out.summary.cited_ids == ["d0:rhr"]
    assert out.summary.invalid_cited_ids == ["d9:spo2", "c:999"]


def test_an_empty_model_answer_falls_back_to_the_evidence(fake_llm):
    fake_llm.answer = lambda messages: ""

    out = output(explain(fake_llm, FLU))

    assert out.summary.fallback is True and "d0:rhr" in out.summary.text


def test_a_model_that_is_down_raises_so_the_worker_retries(fake_llm):
    fake_llm.mode = "error"

    with pytest.raises(LLMUnavailable):
        explain(fake_llm, FLU)


def test_an_unknown_patient_finishes_with_a_note(fake_llm):
    out = output(explain(fake_llm, "00000000-0000-4000-8000-999999999999"))

    assert out.summary is None and "no data" in out.note.lower()
    assert fake_llm.requests == []


def test_the_output_is_json(fake_llm):
    assert json.loads(json.dumps(explain(fake_llm, FLU).result))


AGG = "from multiple documents"  # the LOTUS sem_agg prompt: the summary step


def summary_prompts(fake_llm) -> list[str]:
    return [
        "\n".join(str(m["content"]) for m in r["messages"])
        for r in fake_llm.requests
        if any(AGG in str(m["content"]) for m in r["messages"])
    ]


def test_the_summary_step_sees_every_day_of_every_metric_not_only_the_deviating_ones(fake_llm):
    explain(fake_llm, FLU, prompt="Do the steps change over time?")

    [sent] = summary_prompts(fake_llm)
    for ago in range(7):
        assert f"d{ago}:steps" in sent and f"d{ago}:rhr" in sent


def test_a_metric_the_device_lacks_is_said_to_be_not_measured(fake_llm):
    explain(fake_llm, WHOOP, prompt="Do the steps change over time?")

    [sent] = summary_prompts(fake_llm)
    assert re.search(r"Steps: not measured", sent)


def test_the_metrics_named_in_the_question_come_first(fake_llm):
    explain(fake_llm, FLU, prompt="Do the steps change over time?")
    explain(fake_llm, FLU, prompt="Is the HRV going back to normal?")

    steps_first, hrv_first = summary_prompts(fake_llm)
    assert steps_first.index("Steps:") < steps_first.index("Resting heart rate:")
    assert hrv_first.index("HRV (SDNN):") < hrv_first.index("Resting heart rate:")


def test_a_summary_without_a_valid_evidence_id_is_asked_for_once_more(fake_llm):
    calls = []

    def answer(messages):
        content = "\n".join(str(m["content"]) for m in messages)
        if AGG not in content:
            return "Resting heart rate is up [d0:rhr]."
        calls.append(content)
        return "Heart rate rose [Day_line] [c:999]." if len(calls) == 1 else "Heart rate rose [d0:rhr]."

    fake_llm.answer = answer
    out = output(explain(fake_llm, FLU))

    assert len(calls) == 2
    assert "d0:rhr" in calls[1].rsplit("Instruction:", 1)[-1]  # the retry names the ids it may cite
    assert out.summary.fallback is False and out.summary.cited_ids == ["d0:rhr"]


def test_the_fallback_answers_with_the_metrics_asked_about(fake_llm):
    fake_llm.answer = lambda messages: "No ids here."

    steps = output(explain(fake_llm, FLU, prompt="Do the steps change over time?")).summary
    hrv = output(explain(fake_llm, FLU, prompt="Is the HRV going back to normal?")).summary

    assert steps.fallback is True and hrv.fallback is True
    assert "d6:steps" in steps.text and "d0:steps" in steps.text
    assert "d6:hrv_sdnn" in hrv.text and "d6:steps" not in hrv.text  # Apple Watch: SDNN
    assert "d0:rhr" in steps.text  # what differs from the baseline is still listed
    assert set(steps.cited_ids) >= {"d6:steps", "d0:rhr"}
