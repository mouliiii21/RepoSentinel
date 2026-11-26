# Sample runs

Five real runs, recorded on 2026-11-26 (local time) with `backend/scripts/record_sample.py`, which
runs the CLI and copies what the run produced. Nothing was edited afterwards.

Each directory holds the terminal output (`transcript.txt`), the full event trace (`trace.jsonl`), and
every tool output (`observations.json`). Runs that reached a report also have `report.md` and
`report.json`.

| Directory | Goal | Shows |
| --- | --- | --- |
| [1-normal-audit](1-normal-audit/transcript.txt) | Audit `kennethreitz/records` | A complete audit. The review asks to read the code behind the two most serious warnings, and the report dismisses both with reasons. |
| [2-injected-timeout](2-injected-timeout/transcript.txt) | Audit `pallets/itsdangerous`, with `--inject-failure tool_timeout` | A tool that hangs and is retried. Also an unplanned failure: the agent guesses a wrong path, sees the `src/` layout and corrects itself, and later replans. |
| [3-missing-repository](3-missing-repository/transcript.txt) | Audit `pallets/quicksilver`, which does not exist | The agent drops the steps that cannot work and reports that nothing could be audited. |
| [4-ambiguous-goal](4-ambiguous-goal/transcript.txt) | "Audit my project for bugs." | The agent asks which repository is meant, and does not guess. |
| [5-typescript-audit](5-typescript-audit/transcript.txt) | Audit `sindresorhus/ky`, a TypeScript library | A repository without Python. The planner picks the analyzers for TypeScript, and the review reads the code behind the two most complex functions. |

## Which models were used

Samples 1 to 4 were recorded with `LLM_MODEL=qwen/qwen3.8-27b` and
`LLM_FALLBACK_MODEL=openai/gpt-oss-20b`, because the default main model, `openai/gpt-oss-120b`, had
used up its daily free quota during development. Sample 5 was recorded later the same day with the default
models. The model names are also in each trace and report.

The model fallbacks in samples 1 to 3 were not injected. They are real rate limits of the free tier,
which allows Qwen 1,000 output tokens per minute.

## Commands

Run from `backend`:

```
uv run python -m scripts.record_sample 1-normal-audit "Audit https://github.com/kennethreitz/records for code quality and security issues and suggest the top fixes."
uv run python -m scripts.record_sample 2-injected-timeout "Audit https://github.com/pallets/itsdangerous for security issues and suggest the top fixes." --inject-failure tool_timeout
uv run python -m scripts.record_sample 3-missing-repository "Audit https://github.com/pallets/quicksilver for security issues."
uv run python -m scripts.record_sample 4-ambiguous-goal "Audit my project for bugs."
uv run python -m scripts.record_sample 5-typescript-audit "Audit https://github.com/sindresorhus/ky for code quality, hardcoded secrets and risky dependencies."
```

Running them again will give different wording and may give different findings.
