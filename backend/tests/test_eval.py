from fakes import FakeLLM, finding, plan, report, run_agent, step, verdict
from test_loop import repo_dir  # noqa: F401

from eval.metrics import measure
from eval.run_eval import CASES, Case, CaseResult, judge, render
from reposentinel.faults import FaultMode


async def measured(llm, directory, **kwargs):
    run = await run_agent(llm, directory, **kwargs)
    models = {tool.name: tool.input_model for tool in run.agent.planner._registry}
    return measure(run.events, run.outcome.report, models), run


async def test_metrics_of_a_clean_run(repo_dir):  # noqa: F811
    metrics, _ = await measured(FakeLLM(), repo_dir)
    assert metrics.status == "completed"
    assert metrics.plan_valid_first_try is True
    assert (metrics.steps, metrics.steps_failed) == (4, 0)
    assert (metrics.tool_success_rate, metrics.grounded_ratio) == (1.0, 1.0)
    assert metrics.tokens == 8 * 15
    assert metrics.fault_fired is False


async def test_metrics_of_a_troubled_run(repo_dir):  # noqa: F811
    llm = FakeLLM(
        planner=["garbage", plan([step("static_analysis", path="nowhere"), step()])],
        verifier=[verdict("skip"), verdict("continue")],
        reporter=[report([finding(evidence_ref="obs_2", file=None, line=None), finding()])],
    )
    metrics, _ = await measured(llm, repo_dir)
    assert metrics.plan_valid_first_try is False
    assert metrics.llm_repairs == 1
    assert metrics.tool_success_rate == 0.5
    assert (metrics.findings, metrics.grounded_ratio) == (1, 0.5)


async def test_a_plan_with_bad_arguments_is_not_valid(repo_dir):  # noqa: F811
    llm = FakeLLM(planner=[plan([step(action="nope")])], verifier=[verdict("skip")])
    metrics, _ = await measured(llm, repo_dir)
    assert metrics.plan_valid_first_try is False


async def test_metrics_of_a_run_without_a_plan(repo_dir):  # noqa: F811
    metrics, _ = await measured(FakeLLM(analyzer=["garbage"]), repo_dir)
    assert metrics.status == "failed"
    assert metrics.plan_valid_first_try is None
    assert metrics.tool_success_rate is None


async def test_judging_and_rendering(repo_dir):  # noqa: F811
    metrics, run = await measured(FakeLLM(), repo_dir, fault=FaultMode.BAD_TOOL_ARGS)
    good = Case("good", "goal", ("completed",), "why", fault=FaultMode.BAD_TOOL_ARGS)
    bad = Case("bad", "goal", ("unable",), "why", no_findings=True)
    assert judge(good, metrics, run.report) == []
    problems = judge(bad, metrics, run.report)
    assert problems == ["ended as completed", "made 1 findings where none are possible"]
    quiet = metrics.model_copy(update={"fault_fired": False})
    assert judge(good, quiet, run.report) == ["the fault was never triggered"]

    results = [
        CaseResult(
            name=case.name,
            goal=case.goal,
            why=case.why,
            fault=None,
            expected=list(case.expected),
            passed=not found,
            problems=found,
            metrics=metrics,
        )
        for case, found in ((good, []), (bad, problems))
    ]
    text = render(results, ["m"])
    assert "1 of 2 cases" in text
    assert "NO: ended as completed" in text


def test_case_names_are_unique():
    assert len({case.name for case in CASES}) == len(CASES)
