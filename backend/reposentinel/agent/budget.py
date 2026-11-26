"""Hard limits on a run. These are guardrails: they bound the agent but never decide for it."""

from dataclasses import dataclass

from reposentinel.config import Settings


@dataclass(frozen=True)
class BudgetLimits:
    """Upper bounds for one run."""

    plan_steps: int = 10
    tool_calls: int = 25
    llm_calls: int = 40
    retries_per_step: int = 2
    replans: int = 2
    wall_s: float = 300
    report_llm_calls: int = 4
    report_wall_s: float = 120

    @classmethod
    def from_settings(cls, settings: Settings) -> "BudgetLimits":
        """Read limits from configuration."""
        return cls(
            plan_steps=settings.budget_plan_steps,
            tool_calls=settings.budget_tool_calls,
            llm_calls=settings.budget_llm_calls,
            retries_per_step=settings.budget_retries_per_step,
            replans=settings.budget_replans,
            wall_s=settings.budget_wall_s,
        )


class BudgetExceeded(Exception):
    """A limit was reached. The run stops investigating and writes a partial report."""

    def __init__(self, budget: str, limit: float) -> None:
        super().__init__(f"The {budget} budget of {limit:g} is used up")
        self.budget = budget
        self.limit = limit


class Budget:
    """Counts spending against the limits."""

    def __init__(self, limits: BudgetLimits) -> None:
        self.limits = limits
        self._tool_calls = 0
        self._llm_calls = 0
        self._llm_limit = limits.llm_calls
        self._replans = 0

    def spend_tool_call(self) -> None:
        """Record a tool call, or raise if none are left."""
        if self._tool_calls >= self.limits.tool_calls:
            raise BudgetExceeded("tool call", self.limits.tool_calls)
        self._tool_calls += 1

    def spend_llm_call(self) -> None:
        """Record an LLM call, or raise if none are left."""
        if self._llm_calls >= self._llm_limit:
            raise BudgetExceeded("LLM call", self._llm_limit)
        self._llm_calls += 1

    def open_report_reserve(self) -> None:
        """Allow a few more LLM calls, so a run that hit a limit can still explain itself."""
        self._llm_limit = max(self._llm_limit, self._llm_calls + self.limits.report_llm_calls)

    def spend_replan(self) -> None:
        """Record a plan revision. Callers check `replans_left` first."""
        self._replans += 1

    @property
    def replans_left(self) -> int:
        return max(0, self.limits.replans - self._replans)

    def retries_left(self, attempts: int) -> int:
        """Return how many retries a step with this many attempts has left."""
        return max(0, self.limits.retries_per_step - (attempts - 1))
