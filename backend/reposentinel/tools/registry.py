"""Holds the available tools and describes them to the planner."""

from collections.abc import Iterator
from typing import Any

from reposentinel.tools.base import Tool, ToolError, ToolErrorKind

AnyTool = Tool[Any, Any]


class ToolRegistry:
    """A name to tool mapping.

    The planner prompt is generated from this, so adding a tool here is enough to make it
    available to the agent. No prompt text mentions a specific tool.
    """

    def __init__(self, tools: list[AnyTool] | None = None) -> None:
        self._tools: dict[str, AnyTool] = {}
        for tool in tools or []:
            self.register(tool)

    def register(self, tool: AnyTool) -> None:
        """Add a tool, refusing duplicates because a silent override would be hard to spot."""
        if tool.name in self._tools:
            raise ValueError(f"Tool {tool.name!r} is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> AnyTool:
        """Look up a tool.

        An unknown name raises `ToolError`, since the usual cause is the LLM inventing a tool and
        it needs to see the real list in order to correct itself.
        """
        try:
            return self._tools[name]
        except KeyError:
            raise ToolError(
                ToolErrorKind.INVALID_INPUT,
                f"Unknown tool {name!r}",
                available_tools=self.names(),
            ) from None

    def names(self) -> list[str]:
        """Return tool names in registration order."""
        return list(self._tools)

    def describe(self) -> list[dict[str, Any]]:
        """Export names, descriptions and input JSON schemas for the planner prompt."""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_model.model_json_schema(),
            }
            for tool in self
        ]

    def __iter__(self) -> Iterator[AnyTool]:
        return iter(self._tools.values())
