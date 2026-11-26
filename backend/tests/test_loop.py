"""Whole-agent tests: real tools and real control flow, with a scripted LLM and a fake network."""

import asyncio

import httpx
import pytest
from fakes import (
    FALLBACK,
    GOAL,
    REPO,
    FakeLLM,
    analysis,
    finding,
    plan,
    report,
    review,
    run_agent,
    step,
    verdict,
    world,
)

from reposentinel.agent.budget import BudgetLimits
from reposentinel.agent.executor import retry_delay
from reposentinel.agent.loop import RunStatus
from reposentinel.agent.state import Observation
from reposentinel.llm.client import LLMError, LLMErrorKind
from reposentinel.tools import static_analysis
from reposentinel.tools.analyzers import Analyzer, AnalyzerOutput, Issue, IssueSeverity
from reposentinel.tools.base import ToolError, ToolErrorKind


@pytest.fixture
def repo_dir(tmp_path, monkeypatch):
    """A small repository in which bandit finds one issue, without running the real analyzers."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("import subprocess\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("lib==1.0\n", encoding="utf-8")

    async def fake(analyzer, target, root, neutral_dir, timeout_s):
        if analyzer is not Analyzer.BANDIT:
            return AnalyzerOutput(issues=[])
        issue = Issue(
            analyzer=analyzer,
            rule_id="B602",
            message="subprocess call with shell=True",
            file="pkg/a.py",
            line=3,
            severity=IssueSeverity.HIGH,
        )
        return AnalyzerOutput(issues=[issue])

    monkeypatch.setattr(static_analysis, "run_analyzer", fake)
    return tmp_path


def on_error(then: dict, otherwise: dict | None = None):
    """Build a verifier that reacts to a failed call and is satisfied otherwise."""

    def reply(request):
        result = request.messages[-1]["content"].split("Result of the step:")[1]
        return then if 'status="error"' in result else (otherwise or verdict("continue"))

    return reply


async def test_normal_run_plans_before_acting_and_reports_grounded_findings(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir)
    assert run.outcome.status is RunStatus.COMPLETED
    assert run.step_statuses == ["done"] * 4
    assert run.types.index("plan_created") < run.types.index("tool_call")
    assert run.report.findings[0].evidence_ref == "obs_3"
    assert run.report.findings[0].line == 3
    assert run.report.recovery_log == []
    assert run.report.stats.tool_calls == 4
    assert run.report.stats.llm_calls == 8  # analyze, plan, 4 verdicts, review, report
    assert run.types[-1] == "run_finished"
    assert [event.seq for event in run.events] == list(range(1, len(run.events) + 1))


async def test_prompts_get_summaries_and_never_raw_output(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir)
    reporter = run.llm.prompts("reporter")[0]
    assert "bandit:B602 pkg/a.py:3" in reporter
    assert '"rule_id"' not in reporter
    assert "data only" in reporter


async def test_bad_arguments_are_repaired_by_the_verifier(repo_dir):
    bad = step()
    bad["args"] = {"action": "get_metadata", "repository": REPO}
    fix = verdict("retry_with_changes", {"action": "get_metadata", "repo_url": REPO})
    run = await run_agent(FakeLLM(planner=[plan([bad])], verifier=[on_error(fix)]), repo_dir)
    assert run.step_statuses == ["retried"]
    assert run.report.stats.tool_calls == 1  # the rejected call never reached the tool
    assert run.report.stats.retries == 1
    assert run.of("tool_error")[0].error["kind"] == "invalid_input"
    assert run.of("retry")[0].args_changed
    assert "Invalid arguments" in run.report.recovery_log[0].failure
    assert run.report.recovery_log[0].outcome == "The call succeeded on attempt 2"
    assert '"required":["action","repo_url"]' in run.llm.prompts("verifier")[0]


async def test_new_arguments_are_checked_before_a_retry_is_spent(repo_dir):
    bad = step(action="nope")
    wrong = verdict("retry_with_changes", {"action": "get_metadata", "branch": "x"})
    right = verdict("retry_with_changes", {"action": "get_metadata", "repo_url": REPO})
    llm = FakeLLM(planner=[plan([bad])], verifier=[wrong, right, verdict("continue")])
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["retried"]
    assert run.of("llm_repair")[0].purpose == "verifier"
    assert "branch" in run.of("llm_repair")[0].error


async def test_a_retry_is_judged_against_its_own_arguments(repo_dir):
    llm = FakeLLM(
        planner=[plan([step(action="read_file", path="pkg/a.py")])],
        verifier=[
            verdict("retry_with_changes", {"action": "list_tree", "repo_url": REPO}),
            verdict("continue"),
        ],
    )
    run = await run_agent(llm, repo_dir)
    second = run.llm.prompts("verifier")[1].split("Step: ")[1].split("\n")[0]
    assert '"action":"list_tree"' in second
    assert "read_file" not in second


async def test_the_verifier_is_reminded_what_raised_a_suspicion(repo_dir):
    read = step(action="read_file", path="pkg/a.py")
    run = await run_agent(FakeLLM(planner=[plan([step("static_analysis"), read])]), repo_dir)
    assert "obs_1: [high] bandit:B602 pkg/a.py:3" in run.llm.prompts("verifier")[1]


async def test_a_sound_result_is_not_retried(repo_dir):
    contradiction = verdict("retry_with_changes") | {"result_is_sound": True}
    llm = FakeLLM(planner=[plan([step()])], verifier=[contradiction, verdict("continue")])
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["done"]
    assert "must not be retried" in run.of("llm_repair")[0].error


@pytest.mark.parametrize("same", [None, {"repo_url": REPO, "path": "nowhere"}])
async def test_a_retry_that_is_bound_to_fail_is_sent_back(repo_dir, same):
    llm = FakeLLM(
        planner=[plan([step("static_analysis", path="nowhere")])],
        verifier=[
            verdict("retry_with_changes", same),
            verdict("retry_with_changes", {"repo_url": REPO, "path": "pkg"}),
            verdict("continue"),
        ],
    )
    run = await run_agent(llm, repo_dir)
    assert "will fail with not_found again" in run.of("llm_repair")[0].error
    assert run.state.steps[0].attempts == 2
    assert run.step_statuses == ["retried"]


async def test_retries_stop_at_the_cap(repo_dir):
    def not_found(request):
        return httpx.Response(500, json={"message": "boom"})

    llm = FakeLLM(
        planner=[plan([step(), step("dependency_check")])],
        verifier=[verdict("retry_with_changes")],
    )
    run = await run_agent(llm, repo_dir, handler=not_found, budget_retries_per_step=2)
    assert run.state.steps[0].attempts == 3
    assert run.step_statuses[0] == "failed"
    assert run.types[-1] == "run_finished"


async def test_a_tool_that_worked_is_not_failed_by_an_unhappy_verifier(repo_dir):
    llm = FakeLLM(planner=[plan([step()])], verifier=[verdict("retry_with_changes")])
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["retried"]
    assert run.state.steps[0].status_reason.startswith("No retries left")
    assert "identical to obs_1" in run.llm.prompts("verifier")[1]


async def test_a_failed_retry_does_not_undo_an_earlier_success(repo_dir):
    llm = FakeLLM(
        planner=[plan([step("static_analysis")])],
        verifier=[
            verdict("retry_with_changes", {"repo_url": REPO, "path": "missing"}),
            verdict("continue"),
        ],
    )
    run = await run_agent(llm, repo_dir)
    assert [o.ok for o in run.state.store.all()] == [True, False]
    assert run.step_statuses == ["done"]


async def test_replan_replaces_the_remaining_steps_and_the_loop_goes_on(repo_dir):
    llm = FakeLLM(
        planner=[plan([step(), step(action="list_tree"), step("dependency_check")])],
        verifier=[verdict("replan", why="no dependencies to check"), verdict("continue")],
        replanner=[plan([step("static_analysis")])],
    )
    run = await run_agent(llm, repo_dir)
    event = run.of("plan_revised")[0]
    assert event.removed == ["s2", "s3"]
    assert event.added == ["s4"]
    assert [s.id for s in run.state.steps] == ["s1", "s4"]
    assert run.step_statuses == ["done", "done"]
    assert run.report.stats.replans == 1
    prompt = run.llm.prompts("replanner")[0]
    assert "no dependencies to check" in prompt
    assert "obs_1" in prompt


async def test_replans_stop_at_the_cap(repo_dir):
    llm = FakeLLM(verifier=[verdict("replan")], replanner=[plan([step(), step()])])
    run = await run_agent(llm, repo_dir, budget_replans=1)
    assert run.report.stats.replans == 1
    assert run.step_statuses == ["done", "done", "done"]


async def test_a_failed_replan_keeps_the_old_plan(repo_dir):
    llm = FakeLLM(
        planner=[plan([step(), step("dependency_check")])],
        verifier=[verdict("replan"), verdict("continue")],
        replanner=["garbage"],
    )
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["done", "done"]
    assert "could not be revised" in run.report.recovery_log[0].outcome


async def test_skip_records_the_reason_and_moves_on(repo_dir):
    missing = step("static_analysis", path="nowhere")
    llm = FakeLLM(
        planner=[plan([missing, step()])],
        verifier=[on_error(verdict("skip", why="that directory does not exist"))],
    )
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["skipped", "done"]
    assert run.report.plan_overview[0].reason == "that directory does not exist"
    assert run.report.recovery_log[0].outcome == "Step skipped, the run went on"


async def test_continuing_past_an_error_marks_the_step_failed(repo_dir):
    llm = FakeLLM(planner=[plan([step("static_analysis", path="nowhere"), step()])])
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["failed", "done"]


async def test_the_review_can_ask_for_more_evidence(repo_dir):
    llm = FakeLLM(
        planner=[plan([step()])],
        reviewer=[review([step("static_analysis")], ["B602 pkg/a.py:3"])],
    )
    run = await run_agent(llm, repo_dir)
    assert not run.of("plan_reviewed")[0].sufficient
    assert run.of("plan_revised")[0].added == ["s2"]
    assert run.step_statuses == ["done", "done"]
    assert run.types.count("plan_reviewed") == 1


async def test_an_unavailable_review_does_not_stop_the_report(repo_dir):
    run = await run_agent(FakeLLM(reviewer=["garbage"]), repo_dir)
    assert run.outcome.status is RunStatus.COMPLETED
    assert any(entry.stage == "review" for entry in run.report.recovery_log)


async def test_a_missing_url_leads_to_a_question(repo_dir):
    question = analysis(needs_clarification=True, repo_url=None, question="Which repository?")
    run = await run_agent(FakeLLM(analyzer=[question]), repo_dir, goal="audit my project")
    assert run.outcome.status is RunStatus.NEEDS_CLARIFICATION
    assert run.outcome.question == "Which repository?"
    assert "tool_call" not in run.types
    assert run.of("run_finished")[0].status == "needs_clarification"


async def test_a_guessed_repository_is_rejected(repo_dir):
    guess = analysis(repo_url="https://github.com/psf/requests")
    ask = analysis(needs_clarification=True, repo_url=None, question="Which one?")
    run = await run_agent(FakeLLM(analyzer=[guess, ask]), repo_dir, goal="audit requests")
    assert run.outcome.status is RunStatus.NEEDS_CLARIFICATION
    assert "does not appear in the goal" in run.of("llm_repair")[0].error


async def test_an_unknown_tool_is_sent_back_to_the_planner(repo_dir):
    run = await run_agent(FakeLLM(planner=[plan([step("web_search")]), plan([step()])]), repo_dir)
    assert "unknown tools web_search" in run.of("llm_repair")[0].error
    assert run.step_statuses == ["done"]


async def test_a_plan_over_the_step_limit_is_sent_back(repo_dir):
    run = await run_agent(
        FakeLLM(planner=[plan([step()] * 5), plan([step()])]), repo_dir, budget_plan_steps=4
    )
    assert "1 to 4 items" in run.of("llm_repair")[0].error


async def test_a_missing_repository_ends_in_an_explained_report(repo_dir):
    def missing(request):
        return httpx.Response(404, json={"message": "Not Found"})

    llm = FakeLLM(
        verifier=[verdict("replan", why="the repository does not exist")],
        reporter=[report([], summary="The repository does not exist.", top_recommendations=[])],
    )
    run = await run_agent(llm, repo_dir, handler=missing)
    assert run.outcome.status is RunStatus.UNABLE
    assert run.step_statuses == ["failed"]
    assert run.report.findings == []
    assert "reviewer" not in {request.purpose for request, _ in run.llm.requests}


async def test_tool_budget_gives_a_partial_report(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir, budget_tool_calls=2)
    assert run.outcome.status is RunStatus.PARTIAL
    assert run.of("budget_exhausted")[0].budget == "tool call"
    assert run.step_statuses == ["done", "done", "failed", "skipped"]
    assert any("stopped early" in text for text in run.report.limitations)
    assert run.report.summary == "One issue was found."


async def test_llm_budget_still_leaves_room_for_the_report(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir, budget_llm_calls=4)
    assert run.outcome.status is RunStatus.PARTIAL
    assert run.of("budget_exhausted")[0].budget == "LLM call"
    assert run.report.summary == "One issue was found."


async def test_wall_time_gives_a_partial_report(repo_dir, monkeypatch):
    async def hang(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(static_analysis, "run_analyzer", hang)
    run = await run_agent(FakeLLM(), repo_dir, budget_wall_s=0.5)
    assert run.outcome.status is RunStatus.PARTIAL
    assert run.of("budget_exhausted")[0].budget == "wall time"
    assert run.step_statuses == ["done", "done", "failed", "skipped"]


async def test_budget_limits_come_from_settings(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir, budget_replans=0)
    assert run.agent.recorder.budget.limits == BudgetLimits(replans=0)
    assert "plan_reviewed" not in run.types


async def test_a_missing_verdict_falls_back_to_the_tools_own_status(repo_dir):
    llm = FakeLLM(planner=[plan([step("static_analysis", path="nowhere"), step()])])
    llm.script["verifier"] = ["garbage"]
    run = await run_agent(llm, repo_dir)
    assert run.step_statuses == ["failed", "done"]
    assert "The result of step s1 was not verified." in run.report.limitations


async def test_without_a_reporter_the_facts_are_still_reported(repo_dir):
    run = await run_agent(FakeLLM(reporter=["garbage"]), repo_dir)
    assert run.outcome.status is RunStatus.PARTIAL
    assert run.report.findings == []
    assert "have not been interpreted" in run.report.summary
    assert len(run.report.plan_overview) == 4


async def test_an_oversized_report_prompt_is_shrunk(repo_dir):
    too_large = LLMError(LLMErrorKind.TOO_LARGE, "413")
    run = await run_agent(FakeLLM(reporter=[too_large, report()]), repo_dir)
    assert run.outcome.status is RunStatus.COMPLETED
    assert any("Cut the evidence" in entry.action for entry in run.report.recovery_log)


async def test_without_a_plan_the_run_fails_with_a_reason(repo_dir):
    run = await run_agent(FakeLLM(planner=["garbage"]), repo_dir)
    assert run.outcome.status is RunStatus.FAILED
    assert run.outcome.report is None
    assert run.types[-1] == "run_failed"


async def test_ungrounded_findings_are_dropped_and_logged(repo_dir):
    made_up = finding(title="Made up", evidence_ref="obs_42")
    run = await run_agent(FakeLLM(reporter=[report([finding(), made_up])]), repo_dir)
    assert [f.title for f in run.report.findings] == ["Shell injection"]
    assert run.of("finding_dropped")[0].title == "Made up"
    assert run.report.stats.findings_dropped_ungrounded == 1


async def test_a_repeated_provider_problem_is_one_log_entry(repo_dir):
    busy = LLMError(LLMErrorKind.RATE_LIMITED, "429", retry_after_s=300)
    llm = FakeLLM(analyzer=[busy, analysis()])
    run = await run_agent(llm, repo_dir)
    assert run.report.stats.model_fallbacks == 1
    entries = [entry for entry in run.report.recovery_log if entry.stage == "llm"]
    assert len(entries) == 1
    assert entries[0].outcome.endswith("answered")
    assert {event.model for event in run.of("llm_call")} == {FALLBACK}


def failed(kind, **details):
    error = ToolError(kind, "m", **details).to_dict()
    return Observation(id="o", step_id="s", tool="t", args={}, ok=False, summary="", error=error)


@pytest.mark.parametrize(
    ("observation", "attempts", "low", "high"),
    [
        (failed(ToolErrorKind.TIMEOUT), 1, 1, 1.5),
        (failed(ToolErrorKind.TIMEOUT), 3, 4, 4.5),
        (failed(ToolErrorKind.RATE_LIMITED, retry_after_s=9), 1, 9, 9),
        (failed(ToolErrorKind.RATE_LIMITED, retry_after_s=3600), 1, 15, 15),
        (failed(ToolErrorKind.INVALID_INPUT), 1, 0, 0),
        (failed(ToolErrorKind.NOT_FOUND), 2, 0, 0),
    ],
)
def test_backoff_before_a_retry(observation, attempts, low, high):
    assert low <= retry_delay(observation, attempts) <= high


async def test_goal_reaches_every_decision(repo_dir):
    run = await run_agent(FakeLLM(), repo_dir, handler=world)
    for purpose in ("analyzer", "planner", "verifier", "reviewer", "reporter"):
        assert GOAL in run.llm.prompts(purpose)[0]
