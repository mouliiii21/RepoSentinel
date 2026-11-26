"""Run one tool by hand, without the agent or an LLM.

Arguments are key=value pairs, because quoting JSON in PowerShell is painful. A value that parses
as JSON is used as JSON, and anything else is a plain string. Examples:

    uv run python -m scripts.try_tool github_repo action=list_tree repo_url=github.com/psf/requests
    uv run python -m scripts.try_tool static_analysis repo_url=github.com/psf/requests path=src
    uv run python -m scripts.try_tool dependency_check repo_url=github.com/psf/requests
"""

import asyncio
import json
import sys
import time

from pydantic import ValidationError

from reposentinel.config import get_settings
from reposentinel.logging_setup import configure_logging
from reposentinel.tools.base import ToolError
from reposentinel.tools.session import tool_session


def parse_value(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        return text


async def main(tool_name: str, pairs: list[str]) -> int:
    raw = {key: parse_value(value) for key, _, value in (pair.partition("=") for pair in pairs)}
    settings = get_settings()
    configure_logging(settings.log_level)
    async with tool_session(settings) as registry:
        started = time.perf_counter()
        try:
            tool = registry.get(tool_name)
            result = await tool.invoke(tool.input_model.model_validate(raw))
        except ToolError as exc:
            print("TOOL ERROR", json.dumps(exc.to_dict(), indent=2))
            return 1
        except ValidationError as exc:
            print("INVALID ARGUMENTS\n", exc)
            return 2
        print(result.summary)
        print(f"\n({time.perf_counter() - started:.1f}s)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main(sys.argv[1], sys.argv[2:])))
