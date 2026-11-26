# Architecture

## Control flow

Blue boxes are decisions made by the model. Grey boxes are plain code.

```mermaid
flowchart TB
    G(["Goal in plain language"]) --> AN["Goal analyzer"]
    AN -->|"no repository named"| ASK(["Ask the user"])
    AN -->|"repository and intent"| PL["Planner"]
    PL -->|"plan, shown before anything runs"| EX["Executor<br/>validate arguments, call tool, record"]
    EX <-->|"call and result"| TO["Tools<br/>github_repo, static_analysis, dependency_check"]
    EX -->|"observation"| VE["Verifier<br/>Is the result sound? What next?"]
    VE -->|"retry"| EX
    VE -->|"continue or skip: next step"| EX
    VE -->|"replan: rewrite the remaining steps"| PL
    VE -->|"no steps left"| RV["Review<br/>Is the evidence enough?"]
    RV -->|"no: add steps, for example read the code"| PL
    RV -->|"yes"| RE["Reporter<br/>findings, dismissed warnings, fixes"]
    RE --> GR["Grounding check<br/>drop or correct what the evidence does not support"]
    GR --> OUT(["report.json and report.md"])
    LIM["Budgets: steps, calls, retries, replans, time"] -.->|"limit reached: partial report"| RE

    classDef model fill:#dbeafe,stroke:#2563eb,color:#0f172a
    classDef code fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef edge fill:#ffffff,stroke:#0f172a,color:#0f172a
    class AN,PL,VE,RV,RE model
    class EX,TO,GR,LIM code
    class G,ASK,OUT edge
```

![Control flow](architecture.png)

## Components

```mermaid
flowchart TB
    UI["React UI"] --> API["FastAPI<br/>runs, event stream, history"]
    API --> RUN["Runner<br/>wires one run together"]
    CLI["CLI"] --> RUN
    EV["Eval harness"] --> RUN
    RUN --> LOOP["Agent loop<br/>analyzer, planner, executor, verifier, reporter"]
    LOOP --> SL["LLM layer<br/>schema, repair, retry, model fallback"]
    LOOP --> T1["github_repo"]
    LOOP --> T2["static_analysis"]
    LOOP --> T3["dependency_check"]
    LOOP --> ST["Observation store<br/>and grounding check"]
    LOOP --> BUS["Event bus<br/>streams to the CLI and the API"]
    SL --> GQ[("Groq")]
    T1 --> GH[("GitHub")]
    T2 --> CL[("Shallow clone<br/>ruff, radon, bandit,<br/>lizard, detect-secrets")]
    T3 --> PY[("PyPI and deps.dev")]
    ST --> RP[("report.json<br/>report.md")]
    BUS --> TR[("trace.jsonl")]

    classDef box fill:#f1f5f9,stroke:#64748b,color:#0f172a
    classDef ext fill:#ecfdf5,stroke:#059669,color:#0f172a
    class UI,CLI,EV,API,RUN,LOOP,SL,T1,T2,T3,ST,BUS box
    class GQ,GH,CL,PY,RP,TR ext
```

![Components](components.png)

The fault injector is not drawn because nothing depends on it. It wraps the HTTP transport, one tool,
or the LLM client when a run is started with a fault, and the agent cannot tell the difference.

## One step that fails and recovers

This is what happens when a tool times out. The same path handles every other failure, real or
injected.

```mermaid
sequenceDiagram
    autonumber
    participant L as Loop
    participant E as Executor
    participant T as Tool
    participant S as Observation store
    participant V as Verifier (LLM)
    participant B as Event bus

    L->>B: step_started
    L->>E: execute(step, args)
    E->>E: validate args against the input model
    E->>B: tool_call, attempt 1
    E->>T: invoke(args) under the tool's timeout
    T--xE: ToolError(timeout)
    E->>S: store obs_4, not ok
    E->>B: tool_error
    E-->>L: obs_4
    L->>V: goal, step, obs_4, earlier results, retries left
    V-->>L: not sound, retry_with_changes, new_args
    L->>L: new_args valid? retries left?
    L->>B: verification, retry
    L->>E: wait out the backoff, then execute(step, new_args)
    E->>B: tool_call, attempt 2
    E->>T: invoke(new_args)
    T-->>E: full output and summary
    E->>S: store obs_5, ok
    E->>B: tool_result
    E-->>L: obs_5
    L->>V: the same question about obs_5
    V-->>L: sound, continue
    L->>B: verification, step_finished(retried)
```

## Who decides what

| Decision | Made by |
| --- | --- |
| Which repository, or whether to ask | LLM (analyzer) |
| Which tools to call, in which order, with which arguments | LLM (planner) |
| Whether a result can be trusted | LLM (verifier) |
| Retry, replan, skip or continue, and any new arguments | LLM (verifier) |
| Whether the evidence is enough, or code should be read | LLM (review) |
| What is a finding, what is a false alarm, how severe, how to fix it | LLM (reporter) |
| Whether arguments and outputs match a schema | Code |
| How long to wait, how often to retry, when to stop | Code |
| Whether a finding's evidence exists and says what is claimed | Code |
| Whether a finding may be rated above its evidence | Code |

No prompt names a tool, a rule or a repository. Tool descriptions and schemas are generated from the
registry.

## Modules

| Module | Responsibility |
| --- | --- |
| `agent/loop.py` | The control loop |
| `agent/analyzer.py`, `planner.py`, `verifier.py`, `reporter.py` | One LLM decision each |
| `agent/executor.py` | Turns every tool outcome into an observation |
| `agent/grounding.py` | Checks findings against stored output |
| `agent/state.py`, `budget.py`, `events.py`, `recorder.py`, `report.py` | Data, limits, events, bookkeeping, report models |
| `llm/client.py` | Provider client, retries and model fallback |
| `llm/structured.py` | Validated JSON output and the repair loop |
| `llm/prompts.py` | Every prompt, versioned |
| `tools/` | The three tools, their registry, clones and subprocesses |
| `faults.py` | Deliberate faults, applied only at the boundary |
| `runner.py` | Composition root, shared by CLI, API and eval |
| `trace.py` | Files a run leaves behind |
| `api/` | HTTP, server-sent events, run history |
| `console.py`, `cli.py` | Terminal interface |
