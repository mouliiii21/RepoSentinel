"""Works out what the user wants, or that it has to be asked."""

from reposentinel.agent.state import GoalAnalysis
from reposentinel.llm import prompts
from reposentinel.llm.structured import StructuredLLM
from reposentinel.tools.repo_ref import RepoRef


class GoalAnalyzer:
    """Extracts the repository and the intent from a goal."""

    def __init__(self, llm: StructuredLLM) -> None:
        self._llm = llm

    async def analyze(self, goal: str) -> GoalAnalysis:
        """Return the analysis. The model decides whether clarification is needed.

        The check is a guardrail against a guessed repository. Models know many projects by name
        and will happily produce a plausible URL for one the user never mentioned.
        """

        def check(analysis: GoalAnalysis) -> str | None:
            if analysis.needs_clarification:
                return (
                    None if analysis.question else "question is required with needs_clarification"
                )
            if not analysis.repo_url:
                return "repo_url is missing. Set needs_clarification and ask for it"
            try:
                repo = RepoRef.parse(analysis.repo_url)
            except ValueError as exc:
                return f"{exc}. If the goal has no valid URL, set needs_clarification"
            if repo.slug.lower() not in goal.lower():
                return (
                    f"{repo.slug} does not appear in the goal. Do not guess a repository. "
                    "Set needs_clarification and ask which repository is meant"
                )
            return None

        analysis = await self._llm.call_json(
            prompts.analyzer_messages(goal, GoalAnalysis.model_json_schema()),
            GoalAnalysis,
            purpose="analyzer",
            max_tokens=900,
            patience_s=10,
            check=check,
        )
        if analysis.repo_url and not analysis.needs_clarification:
            analysis.repo_url = RepoRef.parse(analysis.repo_url).url
        return analysis
