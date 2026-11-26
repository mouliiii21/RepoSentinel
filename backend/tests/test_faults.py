"""Every fault mode is injected into the whole agent, and the normal code has to recover.

The scripted verifier reacts to what it is shown, as a model would. It does not know which fault
was injected, and neither does anything else in the agent.
"""

import re

import pytest
from fakes import FALLBACK, PRIMARY, REPO, FakeLLM, finding, plan, report, run_agent, step, verdict
from test_loop import repo_dir  # noqa: F401

from reposentinel import faults as faults_module
from reposentinel.agent.loop import RunStatus
from reposentinel.faults import DESCRIPTIONS, FaultMode


def sensible_verifier(request):
    """Retry what looks temporary, fix what was rejected, and distrust an empty listing."""
    prompt = request.messages[-1]["content"]
    result = prompt.split("Result of the step:")[1]
    if "Error (invalid_input)" in result:
        action = re.search(r'"action":"(\w+)"', prompt).group(1)
        return verdict("retry_with_changes", {"action": action, "repo_url": REPO})
    if 'status="error"' in result or "0 files" in result:
        return verdict("retry_with_changes")
    return verdict("continue")


def citing_reporter(request):
    """Cite the static analysis call that succeeded, whatever its number turned out to be."""
    pattern = r'id="(obs_\d+)" step="\w+" tool="static_analysis" status="ok"'
    reference = re.search(pattern, request.messages[-1]["content"]).group(1)
    return report([finding(evidence_ref=reference)])


async def run_with(fault, directory, **kwargs):
    llm = FakeLLM(verifier=[sensible_verifier], reporter=[citing_reporter])
    run = await run_agent(llm, directory, fault=fault, **kwargs)
    assert run.outcome.status is RunStatus.COMPLETED
    assert [event.fault for event in run.of("fault_injected")] == [fault.value]
    assert run.report.findings[0].line == 3, "the audit itself must survive the fault"
    return run


async def test_tool_timeout(repo_dir, monkeypatch):  # noqa: F811
    monkeypatch.setattr(faults_module, "_HANG_TIMEOUT_S", 0.1)
    run = await run_with(FaultMode.TOOL_TIMEOUT, repo_dir)
    error = run.of("tool_error")[0]
    assert (error.tool, error.error["kind"]) == ("static_analysis", "timeout")
    assert "0.1 seconds" in error.error["message"]
    assert run.of("retry")[0].delay_s >= 1
    assert run.step_statuses == ["done", "done", "retried", "done"]


async def test_github_rate_limit(repo_dir):  # noqa: F811
    run = await run_with(FaultMode.GITHUB_RATE_LIMIT, repo_dir)
    error = run.of("tool_error")[0].error
    assert error["kind"] == "rate_limited"
    assert error["details"]["retry_after_s"] == 3
    assert run.of("retry")[0].delay_s == 3
    assert run.step_statuses[0] == "retried"


async def test_bad_tool_args(repo_dir):  # noqa: F811
    run = await run_with(FaultMode.BAD_TOOL_ARGS, repo_dir)
    error = run.of("tool_error")[0].error
    assert error["kind"] == "invalid_input"
    assert "repository" in error["message"]
    assert run.of("retry")[0].args_changed
    assert run.step_statuses[0] == "retried"


async def test_malformed_llm_json(repo_dir):  # noqa: F811
    run = await run_with(FaultMode.MALFORMED_LLM_JSON, repo_dir)
    repair = run.of("llm_repair")[0]
    assert repair.purpose == "planner"
    assert "not valid JSON" in repair.error
    assert run.step_statuses == ["done"] * 4
    assert run.report.recovery_log[0].outcome.endswith("answered")


async def test_llm_429(repo_dir):  # noqa: F811
    run = await run_with(FaultMode.LLM_429, repo_dir)
    fallback = run.of("model_fallback")[0]
    assert (fallback.from_model, fallback.to_model) == (PRIMARY, FALLBACK)
    assert run.llm.requests[0][1] == FALLBACK
    assert FALLBACK in run.report.model_used


async def test_empty_result(repo_dir):  # noqa: F811
    run = await run_with(FaultMode.EMPTY_RESULT, repo_dir)
    listings = [o for o in run.state.store.all() if o.args.get("action") == "list_tree"]
    assert [o.full["tree"]["file_count"] for o in listings] == [0, 1]
    assert run.step_statuses[1] == "retried"


@pytest.mark.parametrize("mode", list(FaultMode))
async def test_each_fault_fires_only_once(repo_dir, monkeypatch, mode):  # noqa: F811
    monkeypatch.setattr(faults_module, "_HANG_TIMEOUT_S", 0.1)
    steps = [step(), step(action="list_tree"), step("static_analysis"), step(action="list_tree")]
    llm = FakeLLM(planner=[plan(steps)], verifier=[sensible_verifier])
    run = await run_agent(llm, repo_dir, fault=mode)
    assert run.types.count("fault_injected") == 1


async def test_a_fault_that_does_not_apply_never_fires(repo_dir):  # noqa: F811
    llm = FakeLLM(planner=[plan([step()])])
    run = await run_agent(llm, repo_dir, fault=FaultMode.EMPTY_RESULT)
    assert run.types.count("fault_injected") == 0


def test_every_mode_is_described():
    assert set(DESCRIPTIONS) == set(FaultMode)
