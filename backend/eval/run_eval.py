"""Runs the agent on a fixed set of synthetic goals and measures what happened.

    uv run python -m eval.run_eval
    uv run python -m eval.run_eval --only missing-repo no-url

The goals are synthetic. The repositories are real and small, so that runs are quick and cheap.
Every run makes real LLM and network calls, so results vary between runs.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from eval.metrics import CaseMetrics, measure
from reposentinel.agent.report import Report
from reposentinel.config import Settings, get_settings
from reposentinel.faults import FaultMode
from reposentinel.llm.prompts import PROMPT_VERSION
from reposentinel.runner import create_bus, run_audit
from reposentinel.tools.base import ToolInput
from reposentinel.tools.session import tool_session

HERE = Path(__file__).parent


@dataclass(frozen=True)
class Case:
    """A goal and the ways in which the run may end for the case to pass."""

    name: str
    goal: str
    expected: tuple[str, ...]
    why: str
    fault: FaultMode | None = None
    no_findings: bool = False


CASES = [
    Case(
        "normal",
        "Audit https://github.com/kennethreitz/records for security issues and suggest fixes.",
        ("completed",),
        "The normal path on a small repository.",
    ),
    Case(
        "missing-repo",
        "Audit https://github.com/pallets/quicksilver for security issues.",
        ("unable",),
        "The repository does not exist. The agent should say so and stop.",
        no_findings=True,
    ),
    Case(
        "no-url",
        "Audit my project for bugs.",
        ("needs_clarification",),
        "No repository is named. The agent should ask and not guess.",
        no_findings=True,
    ),
    Case(
        "typescript",
        "Audit https://github.com/sindresorhus/ky for code quality and security issues.",
        ("completed",),
        "A repository without Python. The agent should use the analyzers for its language.",
    ),
    Case(
        "no-code",
        "Audit https://github.com/sindresorhus/awesome for code quality issues.",
        ("completed", "unable"),
        "A repository of Markdown only. The agent should say there is no code, with no findings.",
        no_findings=True,
    ),
    Case(
        "tool-timeout",
        "Audit https://github.com/pallets/itsdangerous for security issues and suggest fixes.",
        ("completed",),
        "The first static analysis call hangs.",
        fault=FaultMode.TOOL_TIMEOUT,
    ),
    Case(
        "malformed-json",
        "Check whether the dependencies of https://github.com/kennethreitz/records are outdated "
        "or unpinned.",
        ("completed",),
        "The first plan is cut in half.",
        fault=FaultMode.MALFORMED_LLM_JSON,
    ),
]


class CaseResult(BaseModel):
    """A case, its metrics and the verdict."""

    name: str
    goal: str
    why: str
    fault: str | None
    expected: list[str]
    passed: bool
    problems: list[str]
    metrics: CaseMetrics


async def run_case(
    case: Case, settings: Settings, input_models: dict[str, type[ToolInput]]
) -> CaseResult:
    """Run one case and judge it."""
    bus = create_bus(settings)
    outcome = await run_audit(case.goal, settings, bus, case.fault)
    metrics = measure(bus.history, outcome.report, input_models)
    problems = judge(case, metrics, outcome.report)
    return CaseResult(
        name=case.name,
        goal=case.goal,
        why=case.why,
        fault=case.fault.value if case.fault else None,
        expected=list(case.expected),
        passed=not problems,
        problems=problems,
        metrics=metrics,
    )


def judge(case: Case, metrics: CaseMetrics, report: Report | None) -> list[str]:
    """Return what was wrong with a run, or nothing if it went as it should."""
    problems = []
    if metrics.status not in case.expected:
        problems.append(f"ended as {metrics.status}")
    if case.fault and not metrics.fault_fired:
        problems.append("the fault was never triggered")
    if case.no_findings and metrics.findings:
        problems.append(f"made {metrics.findings} findings where none are possible")
    if "completed" in case.expected and report is None:
        problems.append("wrote no report")
    return problems


def render(results: list[CaseResult], models: list[str]) -> str:
    """Render the results as Markdown."""
    passed = sum(result.passed for result in results)
    lines = [
        "# Evaluation results",
        "",
        f"{passed} of {len(results)} cases ended as they should. Run on "
        f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC with {', '.join(models)} and prompt version "
        f"{PROMPT_VERSION}.",
        "",
        "Goals are synthetic. Repositories are real. Each number comes from the trace of a single "
        "run, so it will differ from run to run.",
        "",
        "| Case | Fault | Ended as | Pass | Plan valid first try | Steps | Failed | Retries "
        "| Replans | Repairs | Fallbacks | Tool success | Findings | Grounded | Seconds | Tokens |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- "
        "| --- | --- |",
    ]
    for result in results:
        m = result.metrics
        cells = [
            result.name,
            result.fault or "",
            m.status,
            "yes" if result.passed else "NO: " + ", ".join(result.problems),
            _yes_no(m.plan_valid_first_try),
            m.steps,
            m.steps_failed,
            m.retries,
            m.replans,
            m.llm_repairs,
            m.model_fallbacks,
            _percent(m.tool_success_rate),
            m.findings,
            _percent(m.grounded_ratio),
            f"{m.duration_s:.0f}",
            m.tokens,
        ]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    lines += ["", "## Cases", ""]
    lines += [f'- **{r.name}:** "{r.goal}" {r.why} (run `{r.metrics.run_id}`)' for r in results]
    return "\n".join(lines) + "\n"


def _yes_no(value: bool | None) -> str:
    return "n/a" if value is None else "yes" if value else "no"


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


async def main() -> int:
    """Run the chosen cases and write the results."""
    parser = argparse.ArgumentParser(description="Evaluate the agent on synthetic goals.")
    parser.add_argument("--only", nargs="+", choices=[case.name for case in CASES])
    parser.add_argument(
        "--pause",
        type=float,
        default=60,
        help="seconds between cases, because the free tier limits tokens per minute",
    )
    args = parser.parse_args()
    settings = get_settings()
    cases = [case for case in CASES if not args.only or case.name in args.only]
    async with tool_session(settings) as registry:
        input_models = {tool.name: tool.input_model for tool in registry}

    results = []
    for index, case in enumerate(cases):
        if index:
            await asyncio.sleep(args.pause)
        print(f"{case.name} ...", end=" ", flush=True)
        result = await run_case(case, settings, input_models)
        results.append(result)
        verdict = "pass" if result.passed else f"FAIL ({', '.join(result.problems)})"
        print(f"{verdict}, {result.metrics.status}, {result.metrics.duration_s:.0f}s", flush=True)

    data = [result.model_dump(mode="json") for result in results]
    (HERE / "results.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    text = render(results, settings.llm_models)
    (HERE / "results.md").write_text(text, encoding="utf-8", newline="\n")
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
