"""Which programming language a file is written in, judged by its extension."""

from pathlib import PurePosixPath

PYTHON = "Python"

# Every language here can be measured by lizard. Python is measured by radon instead.
_EXTENSIONS: dict[str, str] = {
    ".py": PYTHON,
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".vue": "Vue",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".scala": "Scala",
    ".c": "C/C++",
    ".h": "C/C++",
    ".cc": "C/C++",
    ".cpp": "C/C++",
    ".cxx": "C/C++",
    ".hh": "C/C++",
    ".hpp": "C/C++",
    ".cs": "C#",
    ".fs": "F#",
    ".fsx": "F#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".mm": "Objective-C",
    ".dart": "Dart",
    ".lua": "Lua",
    ".pl": "Perl",
    ".pm": "Perl",
    ".r": "R",
    ".sol": "Solidity",
    ".erl": "Erlang",
    ".hrl": "Erlang",
    ".zig": "Zig",
    ".ml": "OCaml",
    ".gd": "GDScript",
    ".f90": "Fortran",
    ".f95": "Fortran",
}

# Generated or minified code, which says nothing about the quality of the source.
_GENERATED_SUFFIXES = (".min.js", ".bundle.js", ".pb.go", "_pb2.py", ".d.ts")


def language_of(path: str) -> str | None:
    """Return the language of a source file, or None for anything else."""
    lowered = path.lower()
    if lowered.endswith(_GENERATED_SUFFIXES):
        return None
    return _EXTENSIONS.get(PurePosixPath(lowered).suffix)


def generated_patterns() -> list[str]:
    """Return glob patterns for generated files, for analyzers to skip."""
    return [f"*{suffix}" for suffix in _GENERATED_SUFFIXES]
