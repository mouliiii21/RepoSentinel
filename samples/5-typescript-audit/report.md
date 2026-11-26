# Audit report: https://github.com/sindresorhus/ky

- **Goal:** Audit https://github.com/sindresorhus/ky for code quality, hardcoded secrets and risky dependencies.
- **Status:** completed
- **Run:** `20261126-100450-ed40`, started 2026-11-26 10:04 UTC, took 70s
- **Model:** openai/gpt-oss-120b, prompt version 2026-11-26.12

## Summary

The audit found two high severity maintainability issues: the Ky constructor and the deepMergeInternal function have excessive cyclomatic complexity. Both make the code hard to understand and increase bug risk. Refactoring these functions and adding targeted tests are the most important next steps. No hard-coded secrets or vulnerable dependencies were detected.

## Top recommendations

1. Refactor the Ky constructor to reduce cyclomatic complexity. (F1)
2. Refactor deepMergeInternal into smaller, well-named helper functions. (F2)
3. Add unit tests covering edge cases for option validation and deep merge behavior. (F1, F2)
4. Update dev dependencies to their latest stable versions.

## Findings (2)

### F1. Excessive cyclomatic complexity in Ky class constructor

**🟧 HIGH** | maintainability | `source/core/Ky.ts:458` | evidence: `obs_5` | confirmed in code

> // eslint-disable-next-line complexity
> constructor(input: Input, options: Options = {}) {

**Why it matters:** A complexity score of 43 makes the constructor hard to understand, test, and maintain, increasing the risk of bugs when options are extended.

**Suggested fix:** Break the constructor into smaller private helper methods (e.g., validateInput, normalizeOptions, initializeHooks) and call them from the constructor.
```ts
constructor(input: Input, options: Options = {}) {
  this.validateInput(input);
  const normalized = this.normalizeOptions(options);
  this.initializeHooks(normalized);
  // other initialization
}
```

### F2. Excessive cyclomatic complexity in deepMergeInternal utility

**🟧 HIGH** | maintainability | `source/utils/merge.ts:339` | evidence: `obs_6` | confirmed in code

> // TODO: Make this strongly-typed (no `any`).
> const deepMergeInternal = <T>(isRoot: boolean, ...sources: Array<Partial<T> | undefined>): T => {

**Why it matters:** A complexity score of 61 indicates the function is difficult to reason about and likely to contain hidden bugs, especially when merging nested objects or arrays.

**Suggested fix:** Refactor the function by extracting distinct merge steps into separate functions and using early returns to reduce nesting.
```ts
function mergeArrays(target: any[], source: any[]): any[] {
  // merge logic
}

function mergeObjects(target: Record<string, any>, source: Record<string, any>): Record<string, any> {
  // merge logic
}

const deepMergeInternal = <T>(isRoot: boolean, ...sources: Array<Partial<T> | undefined>): T => {
  // use the helper functions above
};
```

## Dismissed warnings

None.

## What the agent did

| Step | Tool | Status | Why |
| --- | --- | --- | --- |
| s1. Get repository metadata | github_repo | done | Ensures the repo is not archived, checks size and primary language to decide if full static analysis is feasible. Outcome: The tool returned the requested repository metadata matching the arguments, so the result is sound. |
| s2. List repository file tree | github_repo | done | Provides counts of source files per language and identifies top-level directories and manifest files needed for later steps. Outcome: The tool returned a file tree summary with counts, languages, directories, and notable files as requested, matching the expected outcome. |
| s3. Run static analysis for code quality and secrets | static_analysis | done | Detects overly complex functions (code quality) and scans all files for hard-coded credentials without executing the code. Outcome: The static_analysis tool returned a list of complexity and secret issues as requested, matching the expected format, so the result is sound. |
| s4. Check dependencies for security and version risks | dependency_check | done | Compares declared dependencies (e.g., package.json) against registries to find vulnerable, outdated, yanked, or unpinned versions. Outcome: The tool returned a dependency report for the given repo_url as requested, listing statuses of all dependencies. The output matches the expected format, so it is sound. |
| s5. Inspect high complexity in Ky.ts constructor | github_repo | done | Reading lines around the reported high-complexity constructor will show if the complexity is justified or can be refactored. Outcome: The tool returned the requested file lines including the constructor definition, matching the arguments, so the result is sound and provides the needed context. |
| s6. Inspect high complexity in merge.ts deepMergeInternal | github_repo | done | Reading lines around the deepMergeInternal function will reveal why its complexity is high and whether it can be simplified. Outcome: The tool returned the requested file segment including the deepMergeInternal definition, satisfying the expected outcome. |

## Recovery log

Nothing went wrong in this run.

## Limitations

- Analysis relied solely on static tools; runtime behavior, performance, and actual secret leakage were not tested.
- Only the reported lines were inspected; other parts of the codebase may contain additional complexity or style issues not captured.

## Run statistics

Tool calls 6, LLM calls 10, retries 0, replans 1, output repairs 0, model fallbacks 0, tokens 14629 in and 2513 out, ungrounded findings dropped 0, unsupported line numbers removed 0, severities lowered to match the evidence 0.
