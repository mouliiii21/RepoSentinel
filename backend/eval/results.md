# Evaluation results

7 of 7 cases ended as they should. Run on 2026-11-26 10:16 UTC with openai/gpt-oss-120b, qwen/qwen3.8-27b, openai/gpt-oss-20b and prompt version 2026-11-26.12.

Goals are synthetic. Repositories are real. Each number comes from the trace of a single run, so it will differ from run to run.

| Case | Fault | Ended as | Pass | Plan valid first try | Steps | Failed | Retries | Replans | Repairs | Fallbacks | Tool success | Findings | Grounded | Seconds | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| normal |  | completed | yes | yes | 6 | 0 | 0 | 1 | 0 | 0 | 100% | 4 | 100% | 96 | 17573 |
| missing-repo |  | unable | yes | yes | 1 | 1 | 0 | 1 | 0 | 0 | 0% | 0 | n/a | 6 | 6307 |
| no-url |  | needs_clarification | yes | n/a | 0 | 0 | 0 | 0 | 0 | 0 | n/a | 0 | n/a | 1 | 406 |
| typescript |  | completed | yes | yes | 4 | 0 | 0 | 0 | 0 | 0 | 100% | 3 | 100% | 34 | 12651 |
| no-code |  | completed | yes | yes | 2 | 0 | 0 | 0 | 0 | 0 | 100% | 0 | n/a | 8 | 7712 |
| tool-timeout | tool_timeout | completed | yes | yes | 6 | 0 | 1 | 1 | 0 | 0 | 86% | 5 | 100% | 69 | 20023 |
| malformed-json | malformed_llm_json | completed | yes | no | 3 | 0 | 0 | 0 | 1 | 0 | 100% | 1 | 100% | 28 | 11548 |

## Cases

- **normal:** "Audit https://github.com/kennethreitz/records for security issues and suggest fixes." The normal path on a small repository. (run `20261126-100626-8f7d`)
- **missing-repo:** "Audit https://github.com/pallets/quicksilver for security issues." The repository does not exist. The agent should say so and stop. (run `20261126-100902-6a6a`)
- **no-url:** "Audit my project for bugs." No repository is named. The agent should ask and not guess. (run `20261126-101008-3e44`)
- **typescript:** "Audit https://github.com/sindresorhus/ky for code quality and security issues." A repository without Python. The agent should use the analyzers for its language. (run `20261126-101109-ee26`)
- **no-code:** "Audit https://github.com/sindresorhus/awesome for code quality issues." A repository of Markdown only. The agent should say there is no code, with no findings. (run `20261126-101242-981e`)
- **tool-timeout:** "Audit https://github.com/pallets/itsdangerous for security issues and suggest fixes." The first static analysis call hangs. (run `20261126-101350-e262`)
- **malformed-json:** "Check whether the dependencies of https://github.com/kennethreitz/records are outdated or unpinned." The first plan is cut in half. (run `20261126-101559-c9c1`)
