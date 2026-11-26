# Assumptions, synthetic inputs and injected failures

The assignment provides no dataset and asks for assumptions, mock data and simulated tools to be
documented.

## Where the data comes from

Everything an audit uses is fetched while it runs. Nothing is bundled or cached between runs.

| Data | Source |
| --- | --- |
| Repository metadata, file listing | GitHub REST API |
| Single files | raw.githubusercontent.com |
| Source for analysis | A shallow git clone, deleted when the run ends |
| Package versions | PyPI JSON API for Python, deps.dev for npm, Go and Cargo |
| Known vulnerabilities | deps.dev, which links versions to GitHub and OSV advisories |
| Plans, verdicts and reports | Groq |

## Assumptions

- **Repositories are public and on GitHub.** A private repository is reported as missing or private.
- **Python is covered best.** Python gets bug, complexity and security analysis. About thirty other
  languages get complexity and secret checks, and npm, Go and Cargo dependencies are checked. A
  language is recognised by file extension. Vendored and generated code, such as `node_modules` or
  minified files, is not counted as source.
- **Exact versions are the only ones checked for known vulnerabilities.** For a range, the version
  that would be installed depends on a lock file that is not read.
- **The default branch is what matters.** No other branch or commit is analyzed.
- **Test code is left out by default,** because asserts and similar patterns are normal there. The
  agent can include it, and the report of the tool always says how many issues were left out.
- **The size GitHub reports is good enough to refuse a clone.** It includes history, so it overstates
  what a shallow clone needs. A directory of a large repository can still be analyzed.
- **Analyzer rules are chosen for likely bugs, complexity and security.** Pure formatting rules are
  left out. The selection is in `tools/analyzers.py`.
- **Repository content is untrusted.** It is never executed, its configuration is ignored, and it is
  marked as data in prompts. A model can still be influenced by what it reads. The tools are
  read-only and the grounding check limits what an influenced model could claim.
- **The user's goal is trusted.**
- **Goals are in English.** Other languages may work but were not tested.

## Synthetic inputs

- **Evaluation goals** (`backend/eval/run_eval.py`) were written by hand to cover two normal paths, a
  Python and a TypeScript repository, and five difficult ones. The repositories they name are real,
  except `pallets/quicksilver`, which was chosen because it does not exist.
- **Analyzer fixtures** (`backend/tests/fixtures/`) are small hand-written files in the output format
  of ruff, radon and bandit.
- **The hostile repository** in `backend/tests/test_analyzers.py` is created by the test itself.

## Mocked in tests, real everywhere else

Tests replace the LLM with a scripted one and HTTP with a fake transport. This makes them free,
repeatable and independent of the network. The tools, the control loop, the retry logic and the fault
injector in those tests are the real ones. One test file runs the real analyzers on a local directory.

Nothing is mocked when the CLI, the API or the evaluation is used.

## Injected failures

`--inject-failure` causes one failure so that recovery can be shown on demand. Waiting for a real
outage is not a useful demonstration.

| Mode | Where it is injected | What is real |
| --- | --- | --- |
| `tool_timeout` | Around one tool | The tool really hangs, and its own timeout ends it (shortened to 2 s) |
| `github_rate_limit` | HTTP transport | The response is made up. Mapping it to an error is the normal code |
| `bad_tool_args` | LLM client | A real plan with one argument renamed |
| `malformed_llm_json` | LLM client | A real plan, cut in half |
| `llm_429` | LLM client | The refusal is made up. The fallback is the normal code |
| `empty_result` | Around one tool | A real listing, replaced by an empty one |

A fault fires once per run. If the plan never uses the part it applies to, the report says so.

## Samples

The files in `samples/` come from real runs and were not edited. See
[samples/README.md](../samples/README.md) for how each one was recorded.
