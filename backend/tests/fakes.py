"""A scripted LLM and a small fake world for the real tools to look at."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from conftest import LocalWorkspace

from reposentinel.agent.events import BaseEvent, EventBus
from reposentinel.agent.loop import AuditAgent, RunOutcome, finish_event
from reposentinel.config import Settings
from reposentinel.faults import FaultInjector, FaultMode
from reposentinel.llm.client import LLMRequest, LLMResponse
from reposentinel.runner import build_agent
from reposentinel.tools.dependency_check import DependencyCheckTool, DepsDevClient, PyPIClient
from reposentinel.tools.github_client import GitHubClient
from reposentinel.tools.github_repo import GitHubRepoTool
from reposentinel.tools.registry import ToolRegistry
from reposentinel.tools.static_analysis import StaticAnalysisTool

REPO = "https://github.com/acme/widget"
GOAL = f"Audit {REPO} for security issues"
PRIMARY, FALLBACK = Settings(_env_file=None).llm_models[:2]

Reply = Any
"""A dict or string to return, an exception to raise, or a function of the request."""


class FakeLLM:
    """Replies from a script, one list of replies per purpose. The last reply repeats."""

    def __init__(self, **script: list[Reply]) -> None:
        self.script = {
            "analyzer": [analysis()],
            "planner": [plan()],
            "verifier": [verdict("continue")],
            "reviewer": [review([])],
            "replanner": [plan([])],
            "reporter": [report()],
        } | script
        self.requests: list[tuple[LLMRequest, str]] = []

    async def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.requests.append((request, model))
        replies = self.script[request.purpose]
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResponse(text, model, tokens_in=10, tokens_out=5, latency_ms=1)

    def prompts(self, purpose: str) -> list[str]:
        """Return the text of every request made for a purpose."""
        return [
            "\n".join(message["content"] for message in request.messages)
            for request, _ in self.requests
            if request.purpose == purpose
        ]


def analysis(**overrides: Any) -> dict[str, Any]:
    base = {"needs_clarification": False, "repo_url": REPO, "intent": "Find security issues"}
    return base | overrides


def step(tool: str = "github_repo", **args: Any) -> dict[str, Any]:
    defaults = {"action": "get_metadata"} if tool == "github_repo" and not args else {}
    return {
        "title": f"Use {tool}",
        "tool": tool,
        "args": {"repo_url": REPO} | defaults | args,
        "rationale": "needed for the goal",
        "expected_outcome": "useful data",
    }


DEFAULT_STEPS = [
    step(),
    step(action="list_tree"),
    step("static_analysis"),
    step("dependency_check"),
]


def plan(steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"reasoning": "because", "steps": DEFAULT_STEPS if steps is None else steps}


def review(steps: list[dict[str, Any]], unconfirmed: list[str] | None = None) -> dict[str, Any]:
    return {"unconfirmed": unconfirmed or [], "reasoning": "because", "steps": steps}


def verdict(kind: str, new_args: dict[str, Any] | None = None, why: str = "why") -> dict[str, Any]:
    sound = kind in {"continue", "replan"}
    return {"result_is_sound": sound, "reasoning": why, "verdict": kind, "new_args": new_args}


def finding(**overrides: Any) -> dict[str, Any]:
    base = {
        "title": "Shell injection",
        "category": "security",
        "severity": "high",
        "file": "pkg/a.py",
        "line": 3,
        "evidence_ref": "obs_3",
        "evidence_excerpt": "subprocess call with shell=True",
        "why_it_matters": "It runs a shell",
        "suggested_fix": "Pass a list",
    }
    return base | overrides


def report(findings: list[dict[str, Any]] | None = None, **overrides: Any) -> dict[str, Any]:
    base = {
        "dismissed": [],
        "summary": "One issue was found.",
        "findings": [finding()] if findings is None else findings,
        "top_recommendations": [{"action": "Fix the shell call", "finding_numbers": [1]}],
        "limitations": ["No dynamic analysis"],
    }
    return base | overrides


def world(request: httpx.Request) -> httpx.Response:
    """Answer as GitHub and PyPI would for a small repository."""
    path = request.url.path
    if request.url.host == "pypi.org":
        releases = {"1.0": [{"yanked": False}], "2.0": [{"yanked": False}]}
        return httpx.Response(200, json={"info": {"version": "2.0"}, "releases": releases})
    if path.endswith("/git/trees/HEAD"):
        tree = [{"path": "pkg/a.py", "type": "blob", "size": 90}]
        return httpx.Response(200, json={"tree": tree})
    if path == "/repos/acme/widget":
        return httpx.Response(
            200,
            json={
                "full_name": "acme/widget",
                "default_branch": "main",
                "size": 10,
                "language": "Python",
                "stargazers_count": 1,
                "open_issues_count": 0,
                "archived": False,
            },
        )
    return httpx.Response(404, json={"message": "Not Found"})


class Run:
    """A finished run and everything worth asserting about it."""

    def __init__(self, agent: AuditAgent, bus: EventBus, outcome: RunOutcome, llm: FakeLLM) -> None:
        self.agent = agent
        self.outcome = outcome
        self.llm = llm
        self.events = bus.history
        self.state = agent.state

    @property
    def report(self):
        assert self.outcome.report is not None
        return self.outcome.report

    @property
    def types(self) -> list[str]:
        return [event.type for event in self.events]  # type: ignore[attr-defined]

    def of(self, event_type: str) -> list[BaseEvent]:
        return [event for event in self.events if event.type == event_type]  # type: ignore[attr-defined]

    @property
    def step_statuses(self) -> list[str]:
        return [item.status.value for item in self.state.steps]


async def run_agent(
    llm: FakeLLM,
    repo_dir: Path,
    *,
    goal: str = GOAL,
    fault: FaultMode | None = None,
    handler: Callable[[httpx.Request], httpx.Response] = world,
    **settings: Any,
) -> Run:
    """Run the whole agent with real tools, a fake network and a fake LLM. Sleeps are skipped."""
    config = Settings(_env_file=None, **settings)
    bus = EventBus("test-run")

    def on_inject(name: str, target: str, text: str) -> None:
        from reposentinel.agent.events import FaultInjected

        bus.emit(FaultInjected(fault=name, target=target, description=text))

    async def no_sleep(seconds: float) -> None:
        return None

    faults = FaultInjector(fault, on_inject)
    transport = faults.wrap_transport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as http:
        github = GitHubClient(http)
        workspace = LocalWorkspace(repo_dir)
        registry = ToolRegistry(
            [
                GitHubRepoTool(github, max_file_kb=50, timeout_s=5),
                StaticAnalysisTool(
                    github,
                    workspace,
                    max_repo_size_mb=10,
                    analyzer_timeout_s=5,
                    clone_timeout_s=5,
                ),
                DependencyCheckTool(
                    github,
                    workspace,
                    PyPIClient(http, 4),
                    DepsDevClient(http, 4),
                    max_packages=20,
                    timeout_s=5,
                ),
            ]
        )
        agent = build_agent(
            goal,
            config,
            bus,
            client=faults.wrap_llm(llm),
            registry=faults.wrap_registry(registry),
            sleep=no_sleep,
        )
        outcome = await agent.run()
    bus.emit(finish_event(outcome, agent.state, 0.0))
    return Run(agent, bus, outcome, llm)
