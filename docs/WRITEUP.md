# Write-up

## Design decisions

RepoSentinel audits code repositories on GitHub. I wrote the control loop by hand so that every
transition is visible in one file. The model makes a few narrow decisions (understand the goal, plan,
judge a result, review the evidence, write the report), and each one returns JSON that is validated
and, if necessary, repaired. Tools know nothing about the model. They take validated input, return
typed output, and raise one error type with a kind the agent can reason about. Failures become
observations like any other result, so there is a single recovery path.

Models see short summaries. The full output of every call is stored, and the report may only cite what
is stored. After the report is written, code checks each finding against it. This came from watching
real runs. A valid citation was not enough, because the model rated warnings "critical" without having
seen the code. So the review step must first list which serious issues are unconfirmed, the report
says what each finding rests on, and a finding cannot be rated above its evidence.

## How it stays autonomous without hardcoded rules

No prompt names a tool, a lint rule or a repository, and no code maps a kind of error to a kind of
recovery. The verifier decides whether to continue, retry with new arguments, replan or skip. Code sets
limits (steps, calls, retries, replans, time), chooses how long to wait, and checks claims. In one
sample run the agent guessed a wrong path, noticed the `src/` layout, and corrected itself. In another
it read the code behind two alarming warnings and dismissed both.

## Failure handling

Six failures can be injected, and the agent cannot tell them from real ones. Development produced
plenty of real ones too: per-minute and daily quotas, a model that answered with a tool call instead
of JSON, another that dropped a required field, and two models that had been retired. When a budget
runs out or the model is unreachable, the run still ends with a report that says what is missing.

## Limitations

- Public repositories only. Python gets the deepest analysis. Other languages get complexity,
  secrets and dependency checks, but no bug or security rules. Analyzers do not follow data across
  files.
- "Confirmed" means the model read the source and judged it so. It can still be wrong. In particular,
  it tends to overstate what weak hashes such as SHA-1 allow an attacker to do.
- Quality depends on the model. The smallest fallback is noticeably more literal as a verifier.
- The free tier's quotas limit how much evidence fits in a prompt.
- Known vulnerabilities are only checked for exact versions, because the version a range resolves
  to is not in the manifest. Maven, Gradle, RubyGems and Composer files are reported but not parsed.
- The evaluation is one run per case. It measures behaviour, not whether findings are correct.

## What I would do with more time

- Read lock files, so that known vulnerabilities can be checked for ranges too.
- Add bug and security rules for other languages, for example with Semgrep.
- Build a labelled set of repositories with known issues, and measure precision and recall.
- Run independent steps in parallel, and use a small model for easy verdicts.
- Compare findings between two commits, so that an audit can run on a pull request.
- Run the analyzers in a container, as a second layer around untrusted code.
