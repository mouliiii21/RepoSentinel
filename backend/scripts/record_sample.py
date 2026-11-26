"""Run the CLI for real and keep everything it produced under samples/.

    uv run python -m scripts.record_sample 1-normal-audit "Audit https://github.com/owner/repo"
    uv run python -m scripts.record_sample 2-timeout "Audit ..." --inject-failure tool_timeout

Nothing is edited afterwards. The trace and the report are copied from the run directory as is.
"""

import shutil
import subprocess
import sys

from reposentinel.config import PROJECT_ROOT, get_settings


def main(name: str, cli_args: list[str]) -> int:
    target = PROJECT_ROOT / "samples" / name
    target.mkdir(parents=True, exist_ok=True)
    runs = get_settings().runs_dir
    before = set(runs.iterdir()) if runs.is_dir() else set()
    command = [sys.executable, "-m", "reposentinel.cli", *cli_args]
    result = subprocess.run([*command, "--transcript", str(target / "transcript.txt")])
    new = set(runs.iterdir()) - before
    if len(new) != 1:
        print(f"expected one new run, found {len(new)}", file=sys.stderr)
        return 1
    for source in new.pop().iterdir():
        shutil.copy2(source, target / source.name)
    return result.returncode


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2:]))
