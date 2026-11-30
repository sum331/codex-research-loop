---
name: research-loop
description: Discover and test mathematical methods for a fixed research goal when the approach is unknown, or resume an existing .research-loop project. Triggers include 方法探索 and 开始困难问题推进.
---

# Research Loop

## Method discovery

When the question and goal are clear but the method is open, use the executable discovery loop. Read relevant project records first. Keep the user's original objective, domain, data restrictions, and compute budget visible throughout the search.

1. Use `research_method_discovery` or `python <runtime> --cwd <project> discover`. For an existing study, read `next`. For a new study, use `start --question "..." --goal "..."`. Supply an existing trusted evaluator with `--protocol` and relevant specifications or data manifests with repeatable `--context`. Otherwise design and review a runnable evaluator inside the loop.
2. Follow `next`. For a model task, reason from the project and submit its JSON response at the advertised revision. For an experiment, call `evaluate`. Continue within the user's compute and candidate budgets. In a CLI session with a model driver, `run` alternates generation and execution automatically.
3. Derive a method from an explicit mathematical claim. Name the assumptions on which the claim depends, work through the critical equations and boundary cases, then identify a measurable prediction that separates plausible explanations. Seek an independent derivation for the review. Mark conjectures, finite checks and proofs accurately.
4. Link candidate code to the derivation. When observed results contradict it, use the archived cases, metrics and logs to distinguish a wrong assumption from a numerical or implementation failure. Change one relevant premise or explore another route. Report the effect on the original metric.
5. Keep the confirmation panel reserved until the candidate passes development. Report accepted scope, uncertainty and unresolved checks from `report`. When essential data are missing, record the concrete blocker and the evidence needed to resume. A failed final check requires fresh independent evidence for a subsequent study.

For the evaluator contract, step examples and exit conditions, read [Method discovery](references/method-discovery.md). The generic Chinese shortcut uses the active question. Use `开始低样本采样方案推进` for the matched-precision sampling preset.

## Resume or start the project

- Identify the active project directory and the user's current objective. Treat the latest user direction, the project contract, and verified artifacts as the basis for decisions.
- For an existing project, request `research_loop_resume` with `read_only: true`, or run `python <runtime> --cwd <project> resume --read-only`. Follow the reported checkpoint and handoff paths, then inspect the underlying files, metrics, and logs needed for the next action.
- For a new project, initialize `.research-loop` when the user requests persistent research tracking. Use the existing project layout and write a brief acceptance contract before new experiments.
- Run the installed skill's `scripts/research_loop.py` with a working Python 3 interpreter. In a plugin checkout, use the plugin root's `scripts/research_loop.py`. A portable installation may set that root in `$env:CODEX_RESEARCH_LOOP_HOME` on Windows or `CODEX_RESEARCH_LOOP_HOME` on other hosts.

## Work against evidence

1. Record the question, baseline, dataset or source version, split, seeds, metrics and thresholds, compute budget, and the expected deliverable. Use the same evaluation protocol for a candidate and its baseline. Label results from changed protocols as separate comparisons.
2. Reuse matching completed runs. For a new run, record the command, code and data identifiers, log path, output paths, and measured result. Track remote job IDs and check the scheduler state and artifacts before recording a job as complete.
3. For an unexplained result, write down competing mechanisms, their assumptions, observable predictions, and a test that separates them. Change one relevant factor at a time. Check quantitative predictions with a derivation, limiting case, or independent computation. Keep negative results with the tested configuration and failure evidence.
4. Check the artifact or recompute the metric before accepting a claim. Reuse the registered harness when present. Treat an empty report, a plan, an unverified citation, or a reviewer suggestion as an open check. When a measured report fails, keep the stage open and select the next discriminating test or diagnosis.
5. Continue with executable next actions within the user's scope and budget. Use an active Codex Goal for the continuation lifecycle when available. Stop at measured acceptance, budget exhaustion, or a concrete blocker requiring input. Record the blocker and the most useful remaining action.
6. At a meaningful handoff, record the best supported result, evidence paths, unresolved checks, and the next runnable action. Write a checkpoint when the project stage or accepted result changes.

## Load additional commands as needed

Read a relevant section of [the command reference](references/command-reference.md).

| Need | Reference sections |
| --- | --- |
| Maintain project records, checkpoints, or handoffs | Core Commands, Research Records, Resume Protocol |
| Ingest sources or verify claim links | Content Ingest, Research Source Hub, Claim Evidence Verifier |
| Compare explanations or validate code and math | Mechanistic OPHIS Layer, Advanced Research Nodes, Problem Loop |
| Run opt-in orchestration | Deep Loop Protocol, Unattended Auto Loop, One-Shot Autopilot |
| Configure project layout or integrations | Storage Policy, Lifecycle Hooks |

Use advanced routing for an explicitly requested deep workflow or a reproduced blocker that needs isolated diagnosis. Prefer a small testable increment and independent review of the underlying evidence for high-consequence conclusions. Launch background executors or external supervisors only when the user authorizes that execution.
