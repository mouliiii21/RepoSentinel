# Audit report: https://github.com/kennethreitz/records

- **Goal:** Audit https://github.com/kennethreitz/records for code quality and security issues and suggest the top fixes.
- **Status:** completed
- **Run:** `20261125-205616-0cb0`, started 2026-11-25 20:56 UTC, took 70s
- **Model:** qwen/qwen3.8-27b, openai/gpt-oss-20b, prompt version 2026-11-26.9

## Summary

The repository has no critical security issues. The two high and medium bandit warnings were confirmed to be false positives after source inspection. The remaining findings are low severity and relate to code quality, such as missing exception chaining, bare except clauses, and an unpinned test dependency. The top recommendations are to replace os.system with subprocess.run, add exception chaining, and pin the pytest dependency.

## Top recommendations

1. Replace os.system with subprocess.run in setup.py to avoid shell invocation. (F2)
2. Add exception chaining with `raise ... from err` in the three except blocks in records.py. (F1)
3. Add a timeout to the requests call in the example script. (F3)
4. Pin the pytest dependency in requirements.txt to a specific version. (F10)
5. Replace bare except and assert statements with explicit exception handling. (F7, F9)

## Findings (10)

### F1. Missing exception chaining in except blocks

**🟨 MEDIUM** | correctness | `records.py:71` | evidence: `obs_3` | analyzer message only

> Within an `except` clause, raise exceptions with `raise ... from err` or `raise ... from None` to distinguish them from errors in exception handling

**Why it matters:** Not chaining exceptions loses the original traceback, making debugging harder. This occurs in three places in records.py (lines 71, 146, 222).

**Suggested fix:** Use `raise ... from err` to preserve the original exception context.

```python
except SomeError as err:
    raise CustomError("message") from err
```

### F2. Shell invocation in setup.py

**🟦 LOW** | security | `setup.py:41` | evidence: `obs_5` | confirmed in code

> os.system("{} setup.py sdist bdist_wheel --universal".format(sys.executable))

**Why it matters:** Using os.system to run build commands is fragile and can be affected by the environment. It is not exploitable here because the command is fixed, but it is a bad practice for a build script.

**Suggested fix:** Replace os.system with subprocess.run using a list of arguments.

```python
subprocess.run([sys.executable, "setup.py", "sdist", "bdist_wheel", "--universal"], check=True)
```

### F3. Missing timeout on requests call

**🟦 LOW** | security | `examples/randomuser-sqlite.py:9` | evidence: `obs_3` | analyzer message only

> Call to requests without timeout

**Why it matters:** A requests call without a timeout can hang indefinitely if the remote server is slow or unresponsive. This is an example script, so the impact is limited, but it is a good habit to set a timeout.

**Suggested fix:** Add a timeout parameter to the requests call.

```python
response = requests.get(url, timeout=10)
```

### F4. Unused import in example

**🟦 LOW** | maintainability | `examples/randomuser-sqlite.py:4` | evidence: `obs_3` | analyzer message only

> `json` imported but unused

**Why it matters:** Unused imports add noise and can confuse readers. Removing them keeps the code clean.

**Suggested fix:** Remove the unused import.

```python
# Remove: import json
```

### F5. zip() without explicit strict parameter

**🟦 LOW** | correctness | `records.py:87` | evidence: `obs_3` | analyzer message only

> `zip()` without an explicit `strict=` parameter

**Why it matters:** Without `strict=True`, zip silently stops at the shortest iterable, which can hide bugs where the iterables are expected to be the same length.

**Suggested fix:** Add `strict=True` if the iterables should be the same length.

```python
for a, b in zip(iterable1, iterable2, strict=True):
    ...
```

### F6. Loop variable overwritten by assignment

**🟦 LOW** | correctness | `records.py:190` | evidence: `obs_3` | analyzer message only

> `for` loop variable `row` overwritten by assignment target

**Why it matters:** Overwriting a loop variable inside the loop body can lead to subtle bugs and makes the code harder to understand.

**Suggested fix:** Use a different variable name for the assignment target.

```python
for row in rows:
    result = process(row)
    # use result instead of row
```

### F7. Use of assert in production code

**🟦 LOW** | correctness | `records.py:35` | evidence: `obs_3` | analyzer message only

> Use of assert detected. The enclosed code will be removed when compiling to optimised byte code.

**Why it matters:** Asserts are removed when Python is run with -O, so any logic that depends on them will silently disappear. They should not be used for input validation or security checks.

**Suggested fix:** Replace assert with an explicit if check that raises an exception.

```python
if not condition:
    raise ValueError("condition must be true")
```

### F8. High cyclomatic complexity in cli function

**🟦 LOW** | complexity | `records.py:460` | evidence: `obs_3` | code read, not confirmed

> function cli has cyclomatic complexity 12

**Why it matters:** A cyclomatic complexity of 12 means the function has many branches, making it harder to test and maintain. Splitting it into smaller functions would improve readability.

**Suggested fix:** Break the cli function into smaller helper functions for parsing arguments, executing the query, and formatting output.

### F9. Bare except clause

**🟦 LOW** | correctness | `records.py:344` | evidence: `obs_3` | analyzer message only

> Do not use bare `except`

**Why it matters:** A bare except catches all exceptions, including SystemExit and KeyboardInterrupt, which can mask bugs and make debugging difficult.

**Suggested fix:** Catch a specific exception type instead.

```python
except (ValueError, TypeError) as err:
    handle_error(err)
```

### F10. Unpinned dependency in requirements.txt

**🟦 LOW** | dependencies | `requirements.txt` | evidence: `obs_4`

> pytest (no constraint) [unpinned] latest 9.2.0

**Why it matters:** An unpinned dependency can lead to unexpected behavior if a new version is released with breaking changes. This is a test dependency, so the impact is limited, but pinning is a good practice.

**Suggested fix:** Pin the dependency to a specific version.

```text
pytest==9.2.0
```

## Dismissed warnings

- **bandit:B605 setup.py:41 Starting a process with a shell, possible injection detected:** The command is built from sys.executable, a fixed interpreter path, so there is no user-controllable input that could lead to shell injection. (`obs_5`)
- **bandit:B608 records.py:463 Possible SQL injection vector through string-based query construction:** Line 463 is a docstring inside the cli function, not SQL construction code, so the warning is a false positive. (`obs_6`)

## What the agent did

| Step | Tool | Status | Why |
| --- | --- | --- | --- |
| s1. Fetch repository metadata | github_repo | done | Cheap check to confirm the repo exists, is not archived, and to learn its size and primary language before committing to a clone-based analysis. Outcome: The github_repo tool returned the requested metadata: primary language Python, size, default branch, stars, last push, and archived flag, matching the expected outcome. |
| s2. List repository tree | github_repo | done | Identifies the top-level layout, Python file distribution, and the location of dependency manifests and tests so later steps can target the right paths. Outcome: The tool returned a structured summary of the repository tree, including file counts, Python file distribution, and notable files, matching the expected outcome. |
| s3. Run static analyzers (ruff, radon, bandit) | static_analysis | done | Core of the audit: ruff surfaces likely bugs and style issues, radon flags overly complex functions, and bandit reports security issues, all without executing the code. Outcome: The static analysis ran successfully across ruff, radon, and bandit, returning 17 kept issues with analyzer, rule, file, line, and severity, which matches the expected outcome. |
| s4. Check declared dependencies against PyPI | dependency_check | done | Complements the static analysis by flagging pinned versions that are outdated or yanked, unconstrained dependencies, and packages missing from PyPI, which are common security and maintainability risks. Outcome: The dependency check successfully parsed requirements.txt and reported the status of the declared dependency (pytest), noting it is unpinned. It also correctly identified setup.py as present but not parsed by this specific tool. The result is sound and provides the expected information about dependency constraints. |
| s5. Check whether setup.py:41 really starts a shell process | github_repo | done | The high-severity B605 finding is the top security concern. Reading the surrounding lines shows whether a shell is actually invoked with user-controllable input or is a benign fixed command. Outcome: The tool returned the requested lines of setup.py. Line 41 uses os.system with sys.executable, which is a fixed path and not user-controllable, so the high-severity B605 finding is a false alarm for injection risk. Line 44 uses a fixed command 'twine upload dist/*', which is also benign. The result is sound and clears the suspicion. |
| s6. Check whether records.py:463 really builds SQL via string formatting | github_repo | done | The B608 SQL-injection finding is the main library-level security concern. Reading the surrounding lines shows whether queries are built with f-strings/concatenation of user input or use parameterized placeholders. Outcome: The tool returned the requested file snippet (lines 445-480). The code at line 463 is a docstring, not SQL construction, so the bandit B608 warning is a false alarm. The result is complete and correct. |

## Recovery log

| Where | What went wrong | Decision | Outcome |
| --- | --- | --- | --- |
| llm (x2) | qwen/qwen3.8-27b returned HTTP 429: Rate limit reached for model `qwen/qwen3.8-27b` in organization `org_hidden` service tier `on_demand` on output tokens per minute (OTPM): Limit 1000, Used 666, Requested 646. Please try again in 18.72s. | Used openai/gpt-oss-20b instead of qwen/qwen3.8-27b | openai/gpt-oss-20b answered |

## Limitations

- The static analysis tool did not provide source code for most findings, so confirmed is set to false for those. Only findings where the source was explicitly checked (setup.py:41, records.py:463) have confirmed set to true or the warning was dismissed.
- The dependency check only parsed requirements.txt and did not parse setup.py, so dependencies declared in setup.py were not checked against PyPI.
- The audit did not perform dynamic analysis or runtime testing, so issues that only manifest at runtime were not detected.

## Run statistics

Tool calls 6, LLM calls 10, retries 0, replans 1, output repairs 0, model fallbacks 2, tokens 14936 in and 4079 out, ungrounded findings dropped 0, unsupported line numbers removed 0, severities lowered to match the evidence 0.
