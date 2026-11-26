"""Command line entry point: `python -m reposentinel.cli "Audit https://github.com/owner/repo"`."""

import argparse
import asyncio
import logging
import sys
from io import StringIO
from pathlib import Path

from rich.console import Console

from reposentinel.agent.loop import RunOutcome, RunStatus
from reposentinel.config import PROJECT_ROOT, Settings, get_settings
from reposentinel.console import ConsoleRenderer
from reposentinel.faults import DESCRIPTIONS, FaultMode
from reposentinel.llm.client import LLMError, unavailable_models
from reposentinel.logging_setup import configure_logging
from reposentinel.runner import create_bus, run_audit
from reposentinel.trace import REPORT_MARKDOWN

logger = logging.getLogger(__name__)

_TRANSCRIPT_WIDTH = 120


def build_parser() -> argparse.ArgumentParser:
    """Describe the command line."""
    faults = "\n".join(f"  {mode.value:20} {text}" for mode, text in DESCRIPTIONS.items())
    parser = argparse.ArgumentParser(
        prog="reposentinel",
        description="Audit a public code repository on GitHub.",
        epilog=f"failure modes:\n{faults}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("goal", help="what to audit, in plain language, with a GitHub URL")
    parser.add_argument(
        "--inject-failure",
        metavar="MODE",
        choices=[mode.value for mode in FaultMode],
        help="deliberately cause one failure, to see the agent recover",
    )
    parser.add_argument(
        "--transcript", type=Path, metavar="FILE", help="also save the terminal output as text"
    )
    return parser


async def warn_about_models(settings: Settings) -> None:
    """Log a warning for each configured model the provider does not offer."""
    try:
        for model in await unavailable_models(settings):
            logger.warning("Model %s is not offered by the provider. Check LLM_MODEL", model)
    except LLMError as exc:
        logger.warning("Could not check model availability: %s", exc)


async def run(goal: str, fault: FaultMode | None, consoles: list[Console]) -> RunOutcome:
    """Run an audit and render it live. The first console also gets a spinner."""
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.groq_api_key is not None:
        await warn_about_models(settings)
    bus = create_bus(settings)
    renderers = [ConsoleRenderer(console) for console in consoles]
    renderers[0].start()
    try:
        task = asyncio.create_task(run_audit(goal, settings, bus, fault))
        async for event in bus.subscribe():
            for renderer in renderers:
                renderer.render(event)
        outcome = await task
    finally:
        renderers[0].stop()
    if outcome.report:
        path = settings.runs_dir / bus.run_id / REPORT_MARKDOWN
        if path.is_relative_to(PROJECT_ROOT):
            path = path.relative_to(PROJECT_ROOT)
        for renderer, console in zip(renderers, consoles, strict=True):
            renderer.report(outcome.report)
            console.print(f"\nReport: {path.as_posix()}", soft_wrap=True, highlight=False)
    return outcome


def main() -> int:
    """Parse arguments and run. Returns a process exit code."""
    args = build_parser().parse_args()
    for stream in (sys.stdout, sys.stderr):
        # Windows consoles may default to a code page that cannot show the symbols used here.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    fault = FaultMode(args.inject_failure) if args.inject_failure else None
    screen = Console()
    # A separate console, because recording the first one would also capture its spinner.
    transcript = Console(file=StringIO(), width=_TRANSCRIPT_WIDTH)
    try:
        outcome = asyncio.run(run(args.goal, fault, [screen, transcript]))
    except KeyboardInterrupt:
        screen.print("[yellow]Cancelled[/]")
        return 130
    if args.transcript:
        args.transcript.parent.mkdir(parents=True, exist_ok=True)
        lines = transcript.file.getvalue().splitlines()
        text = "\n".join(line.rstrip() for line in lines)
        args.transcript.write_text(text + "\n", encoding="utf-8", newline="\n")
    return 1 if outcome.status is RunStatus.FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
