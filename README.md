# RepoSentinel

RepoSentinel is an autonomous agent that audits public code repositories on GitHub, in Python,
JavaScript, TypeScript, Go, Rust, Java, C, C++, C# and about twenty other languages. You give it a
goal in plain language. It writes a plan, runs real tools, checks every result, recovers when
something breaks, and produces a report in which each finding cites the tool output it came from.

The control loop is written by hand, without an agent framework. All planning, judging and recovery
decisions are made by the LLM. Code only sets limits and checks claims.

![The landing page](docs/images/landing.png)

![The trace of a run that recovers from an injected timeout](docs/images/run.png)

![The report of an audit](docs/images/report.png)

## Quick start

You need Python 3.11 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/), git,
and a free [Groq API key](https://console.groq.com/keys). Copy `.env.example` to `.env` and put the
key in it. Then:

```
cd backend
uv sync
uv run python -m reposentinel.cli "Audit https://github.com/pallets/itsdangerous for security issues and suggest the top fixes."
```

The plan, every tool call and every decision are printed as they happen. The report is saved under
`runs/`.

## What it does

- **Plans before acting.** The plan is shown as a table with the tool, the arguments, the reason and
  the expected outcome of each step.
- **Uses three tools.** `github_repo` (GitHub over HTTP), `static_analysis` (analyzers run on a
  shallow clone) and `dependency_check` (manifests compared with their registries and with known
  security advisories).
- **Corrects itself.** After each step a verifier decides whether the result is sound, and whether to
  continue, retry with other arguments, replan or skip. When all steps have run, a review decides
  whether the evidence is enough. It often adds steps that read the code behind a warning.
- **Separates real problems from false alarms.** Warnings that turn out to be harmless once the code
  has been read are listed as dismissed, with the reason.
- **Backs every claim.** A check in code drops findings whose evidence does not exist, removes line
  numbers no tool reported, and does not let a finding be rated above its evidence.
- **Survives failure.** Timeouts, rate limits, invalid arguments, broken model output, a busy or
  retired model, missing repositories and exhausted budgets all end in an explained report.
- **Shows its work.** Every run leaves a JSONL trace, all tool outputs, and the report as JSON and
  Markdown.
- **Treats the repository as hostile.** Nothing in it is executed, its configuration files are
  ignored, and its text is marked as untrusted in every prompt.

## Languages

| What | Python | JavaScript, TypeScript, Go, Rust, Java, C, C++, C#, Ruby, PHP, Swift, Kotlin and more |
| --- | --- | --- |
| Likely bugs | ruff | not covered |
| Overly complex functions | radon | lizard |
| Security issues in code | bandit | not covered |
| Credentials written into the source | detect-secrets | detect-secrets |
| Dependencies: outdated, yanked, deprecated, unpinned | PyPI (`requirements*.txt`, `pyproject.toml`) | npm (`package.json`), Go (`go.mod`), Cargo (`Cargo.toml`) |
| Known vulnerabilities of pinned versions | deps.dev | deps.dev |

The agent sees which languages a repository uses and plans accordingly. Analyzers for a language
the code does not use are skipped. Java, Ruby and PHP dependency files are reported as present but
not checked.

## Installation

### 1. Get the code and create the configuration

Windows (PowerShell):

```powershell
git clone https://github.com/SheinRG/Node1.git
cd Node1
Copy-Item .env.example .env
notepad .env
```

Linux or macOS:

```bash
git clone https://github.com/SheinRG/Node1.git
cd Node1
cp .env.example .env
nano .env
```

Set `GROQ_API_KEY`. Everything else has a working default and is explained in the file.
`GITHUB_TOKEN` is optional. Without it GitHub allows 60 API requests per hour, and a run uses two or
three.

### 2. Install the backend

With uv, on any platform:

```
cd backend
uv sync
```

Without uv, on Windows (PowerShell):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Without uv, on Linux or macOS:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The commands below start with `uv run`. Leave that out if you use an activated virtual environment.

### 3. Install the frontend (only for the UI)

You need Node 20.19 or newer.

```
cd frontend
npm install
npm run build
```

## Running it

All backend commands are run from the `backend` directory.

### Command line

```
uv run python -m reposentinel.cli "Audit https://github.com/kennethreitz/records for code quality"
uv run python -m reposentinel.cli "Audit my project for bugs."
uv run python -m reposentinel.cli "Find security problems in the django/utils folder of https://github.com/django/django."
uv run python -m reposentinel.cli --help
```

The second goal names no repository, so the agent asks for one. The third repository is far over the
size limit, so the agent has to narrow its analysis to one directory. Add `--transcript out.txt` to
save what is printed.

### User interface, one server

After `npm run build`, the backend serves the UI as well:

```
uv run python -m reposentinel.api
```

Open http://127.0.0.1:8000. Use `--port` to change the port.

### User interface, development mode

In one terminal:

```
cd backend
uv run python -m reposentinel.api
```

In another:

```
cd frontend
npm run dev
```

Open http://localhost:5173. Requests to `/api` are forwarded to the backend.

## Watching it recover from failures

Each mode causes one deliberate failure. In the UI, choose it under "Advanced". On the command line:

```
uv run python -m reposentinel.cli "Audit https://github.com/pallets/itsdangerous for security issues" --inject-failure tool_timeout
```

| Mode | What breaks | What to look for |
| --- | --- | --- |
| `tool_timeout` | The first `static_analysis` call hangs | A `timeout` error, a verdict, a backoff and a second attempt |
| `github_rate_limit` | The first GitHub request gets a 403 rate-limit response | A `rate_limited` error and a retry after the delay GitHub asked for |
| `bad_tool_args` | The arguments of the first step are corrupted | An `invalid_input` error, and new arguments written by the verifier |
| `malformed_llm_json` | The first plan is cut in half | A repair of the planner output before anything runs |
| `llm_429` | The main model refuses the first request | A fallback to the next model |
| `empty_result` | The first file listing is empty | A verdict that the result cannot be right, and a retry |

Faults are applied only at the boundary, around HTTP, a tool or the LLM client. No recovery code knows
about them. Each one is labelled in the trace and recorded in the report's recovery log.

## Tests and evaluation

```
uv run pytest
uv run ruff check .
```

The tests use a scripted LLM and a fake network, so they need no key and make no requests. To run them
without uv, install `requirements-dev.txt` first. Frontend tests run with `npm test`.

The evaluation runs the real agent on seven goals and measures what happened. It needs an API key and
about ten minutes, most of which is pauses to stay within the free tier:

```
uv run python -m eval.run_eval
```

The goals are synthetic and listed in `backend/eval/run_eval.py`. The latest results are in
[backend/eval/results.md](backend/eval/results.md).

Each tool can also be tried alone, without a model:

```
uv run python -m scripts.try_tool github_repo action=list_tree repo_url=github.com/psf/requests
uv run python -m scripts.try_tool static_analysis repo_url=github.com/psf/requests path=src
uv run python -m scripts.try_tool dependency_check repo_url=github.com/psf/requests
```

## Documentation

- [Project overview and setup guide (PDF)](RepoSentinel-Project-Overview.pdf): the approach, the
  pipeline, the tools, the evaluation, and step-by-step setup for a fork, in one document
- [Architecture](docs/architecture.md), with diagrams of the control flow and of one step that fails
- [Write-up](docs/WRITEUP.md): design decisions, limitations and next steps on one page
- [Decisions](docs/DECISIONS.md): the choices that are not obvious from the code
- [Assumptions](docs/ASSUMPTIONS.md): what is assumed, synthetic or injected, and why
- [Samples](samples/README.md): unedited transcripts of five real runs

## Project structure

```
backend/
  reposentinel/
    agent/      control loop, planner, executor, verifier, reporter, grounding check
    llm/        provider client, structured output, prompts
    tools/      the three tools and what they are built on
    api/        FastAPI app
    faults.py   fault injection
    runner.py   wires a run together
    cli.py      command line
  tests/        unit tests and whole-agent tests
  eval/         evaluation harness and results
  scripts/      try one tool, record a sample
frontend/       React UI
docs/           architecture, write-up, decisions, assumptions
samples/        transcripts, traces and reports of real runs
runs/           output of your own runs (created on first use)
```

## Troubleshooting

- **`GROQ_API_KEY is not set`:** `.env` must be in the project root, next to this file.
- **A run takes longer than a minute:** the free tier allows 8,000 tokens per minute per model. The
  agent waits or uses another model, and says so. A run needs 8,000 to 25,000 tokens, and each model
  has a daily quota, so about ten full runs per day are possible on one model.
- **A model is not offered:** Groq retires models from time to time. The CLI warns at startup. Set
  `LLM_MODEL` and `LLM_FALLBACK_MODEL` to names from https://console.groq.com/docs/models.
- **GitHub rate limit:** set `GITHUB_TOKEN`. A token without any scopes is enough.
- **PowerShell refuses to activate the environment:** run
  `Set-ExecutionPolicy -Scope Process Bypass` first, or use uv.
