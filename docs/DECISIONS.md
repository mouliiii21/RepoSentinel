# Decisions

A short log of choices that are not obvious from the code. Newest phase last.

## Phase 1: tools

**Default models differ from the original plan.** The plan named `llama-3.3-70b-versatile` and
`llama-3.1-8b-instant`. Groq's deprecation page lists both with a shutdown date of 2026-08-16, so the
main model is the replacement Groq names, `openai/gpt-oss-120b`. The fallbacks are
`qwen/qwen3.8-27b` and then `openai/gpt-oss-20b`. All are environment variables.

**The audited repository is treated as hostile.** No repository code is executed. That takes more
than not calling it, because `python -m` puts the working directory on the import path and analyzers
read configuration from what they scan. Analyzers therefore run with `python -P` from an empty
directory, and repository-owned configuration files are ignored. A test plants shadow modules and
hostile config files and runs the real analyzers against them. Removing each protection makes that
test fail, except that `-P` and the empty directory back each other up, so the import attack only
works when both are gone.

**Inline `noqa` and `nosec` are honoured.** They are a visible decision about one line. The cost is
that a repository can still hide individual lines this way.

**git does nothing except copy files.** Hooks, stored credentials, LFS filters and every protocol
other than HTTPS are turned off. Symlinks are checked out as plain text, so none can point outside
the clone. Only public repositories are supported, and the GitHub token is sent to
`api.github.com` and nowhere else.

**Tools raise one error type.** A tool may only let `ToolError` escape, and its `kind` tells the
agent what sort of fix makes sense. Unexpected exceptions are logged with a traceback and become
`upstream_error`, so a bug costs one step and not the whole run.

**Tool inputs reject unknown fields.** If the planner invents an argument, a validation error it can
repair is better than a call that silently does something else.

**Partial success is a result, total failure is an error.** If bandit times out but ruff and radon
finish, the agent gets their issues plus a record of what failed. The same goes for PyPI lookups.

**Some surprising results are not errors.** Zero source files and zero manifests are valid outputs.
Deciding whether they are a problem is the verifier's job, which keeps that judgement with the LLM.

**The summary takes turns between analyzers.** The LLM only sees a short sample of issues. Sorting by
severity alone let many medium lint issues push out every low-severity security issue.

**Test code is left out by default.** In `psf/requests`, 737 of 896 issues are in tests, mostly
bandit flagging `assert`. The agent can pass `include_tests`, and the summary always states how many
issues were left out.

**Large repositories can be audited in part.** A repository over the size limit is refused before
cloning. With a `path`, a sparse and blobless clone downloads only that directory. The size GitHub
reports includes history, so it overstates what a shallow clone needs, which makes the limit
conservative.

**A rate limit does not block analysis.** If GitHub refuses the size check because of a rate limit,
the tool says it skipped the check and clones anyway. The clone timeout still bounds the cost.

**Severity from a tool is not severity in the report.** Ruff has no severity levels, so rule families
are mapped onto high, medium and low only to sort the sample. Impact on the project is judged by the
reporter.

**File reads use the raw content host.** It does not count against the 60 API calls per hour that
are available without a token. Metadata and listings are cached for one run. Failures are never
cached, so a retry is a real retry.

**Extra modules beyond the planned layout.** `github_client`, `workspace`, `process`, `analyzers`,
`manifests` and `repo_ref` exist so that each tool file stays about the tool. `session` builds the
tools for one run and cleans up after it.

## Phase 2: the agent

**Every failure takes the same path.** Rejected arguments, timeouts, rate limits and missing
repositories all become observations, and the verifier decides what to do. The executor only chooses
how long to wait before a retry the verifier asked for. There is no separate repair path for bad
arguments.

**A retry is for a call that went wrong.** The verdict schema asks first whether the result is sound,
and code rejects a retry of a sound result. Before this, the model kept retrying calls that had worked
but had cleared a suspicion. A result that calls for other steps is a replan.

**A review runs once after the last step.** Each step can look fine by itself while the whole falls
short. The review must list unconfirmed serious issues before it decides whether more evidence is
needed. Asking for that in prose did not work reliably. Putting it first in the schema did.

**Steps that check a suspicion are worded as a question.** An expected outcome such as "shows the
vulnerable query" made the verifier reject code that turned out to be harmless. The same observation
was judged correctly in both replays once the outcome read "shows whether the warning is real".

**The verifier sees the lines that raised a suspicion.** Earlier results are shown as headlines plus
any line that mentions an argument of the current call. Without them it could not tell that the code
in front of it was the code that had been flagged.

**Grounding checks more than the id.** A finding can cite a real observation for something it does not
contain. Code therefore also checks the file, the line and the excerpt, works out whether the source
was read, and lowers a severity that goes beyond the evidence. Each change is stated in the report.

**Dismissed warnings have their own place.** Without one, the model either reported false alarms or
silently dropped them. A dismissal must cite an observation that contains source.

**Field order in schemas is deliberate.** Models write fields in order, so the order decides what they
have settled before they commit: soundness before the verdict, dismissals before findings, evidence
before severity, the summary last.

**Waiting for a model depends on the call.** A report may wait 45 seconds for the main model, a
verdict 15. After that the next model is used. A rate-limited model is remembered, so no request is
wasted on it, and the period is announced once.

**Some provider errors are answers to repair.** Groq returns HTTP 400 when output is not valid JSON or
when the model tried to call a tool by itself. Both go to the repair loop. A 413, and a 429 that says
the request is too large, can never succeed on that model, whatever the `retry-after` header says.

**Organization ids are removed from error messages,** because traces are meant to be shared.

**The report has a reserve.** When a budget runs out, a few LLM calls and some time remain for the
report. If the model cannot be reached at all, a report of plain facts is written. It makes no
findings, because interpreting results is the model's job.

**Event types beyond the plan.** `step_finished`, `llm_call` and `plan_reviewed` were added. The UI
needs the first two, and the third makes the review visible.

## Phase 3: faults

**Faults go through the real code.** The timeout really hangs a tool, and the rate limit is a real
HTTP response on the transport. Tests run the whole agent with real tools for every mode.

## Phase 4: API

**The server starts uvicorn inside `asyncio.run`.** Tools start subprocesses, and on Windows only the
default event loop can do that.

**A stream ends with an explicit `end` event.** Otherwise a browser would reconnect to a finished run
forever.

**The report is saved before it is announced,** so a client that hears about it can fetch it.

## Phase 5: frontend

**The UI is derived from events alone.** One reducer turns the event stream into state. A live run, a
refresh in the middle of a run and a replay from history are therefore the same code path.

**A tool call is one card.** The call, its outcome and the verdict on it are combined, because that is
how a reader thinks about them.

**The open run is in the URL,** so a refresh returns to it.

**Markdown from the model never renders images or HTML.** It can quote a repository nobody has vetted,
and an image would be fetched from a server of the repository's choice.

## After phase 6: other languages

**Other languages are covered by adding analyzers, not by changing the agent.** lizard measures
complexity in about thirty languages and detect-secrets scans any file. Both are pure Python, so
they install with pip and work on Windows. Semgrep would add bug rules for other languages, but it
is much heavier and its Windows support is recent.

**Analyzers are chosen by the code, not by a rule.** The static analysis tool counts languages and
skips analyzers that have nothing to read, saying so in its result. Which analyzers to ask for, and
what to make of the result, is still up to the planner.

**One service for every registry.** deps.dev covers npm, Go, Cargo and PyPI with one API, and links
each version to its security advisories. PyPI is still asked directly, because only PyPI reports
yanked releases.

**Ranges from other ecosystems become PEP 440 specifiers.** npm, Cargo and Poetry carets and tildes
mean the same thing, so one translation serves all three. A range that cannot be translated, such as
`1 || 2`, is kept as written and not compared.

**detect-secrets runs inside the clone.** It silently ignores files outside its working directory.
It reads no configuration from there, and `python -P` keeps it from importing anything. The hostile
repository test plants a `detect_secrets.py` to prove it.

**lizard is told to ignore `.gitignore`.** Newer versions honour it, so a repository could hide all
of its code from the analysis. The hostile repository test caught this the first time it ran.

**Local packages are not flagged.** Members of a Cargo or npm workspace look like dependencies from
an unknown source, but they are the project's own code.

## Phase 6: evaluation

**Cases have an expected ending, not an expected text.** The evaluation checks that a run ends the way
it should and measures how it got there. Whether findings are correct would need labelled data.
