# PLE V7 · Autonomous engineering with evidence review

## 项目简介

This V7 candidate adapts Google's [custom-openai reference](https://github.com/google-research/ple/tree/main/sample_submissions/custom-openai) under Apache 2.0. It keeps the original agent loop, including MCP discovery, context compression and deadline handling. The four core tools stay available throughout the solve. There is no turn threshold, forced draft, file rotation or required generator. Earlier runs of the reference and controller-based V7 do not measure this revision.

## 环境与依赖

Use Linux, Docker, the [official PLE Kit](https://github.com/google-research/ple) and Python 3.12. Server dependencies are pinned in `requirements.txt`. The task sandbox supplies its own Python and optional document readers. The entry declares `google-cloud/gemini-4-neon` with `xhigh` effort. Model compatibility and scoring require separate verification. Keep every credential outside this repository.

## 安装

From the entry root in a fresh local environment:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests
```

## 运行与使用

From the Kit root, set ENTRY to the absolute path of the clean, committed repository root. Validation and artifact inspection do not call the model. Build uses the locked server dependencies. Full checks and development runs require a valid authorized endpoint and may consume quota.

```sh
python -m kit validate "$ENTRY"
python -m kit build "$ENTRY"
python -m kit artifacts "$ENTRY" --json
```

Run the public dev set with `python eval/run.py "$ENTRY"` only with the intended model configuration. Preserve each export as generated. Commit the resulting artifacts alongside the harness and run `python -m kit check "$ENTRY"` before submission. An entry without artifacts cannot pass the submission gate.

## 目录结构

- [serve.py](serve.py) runs the solver and delivers the final message. The solver retains the standard shell, file and MCP tools and keeps control of its deliverables.
- [src/evidence.py](src/evidence.py) retains a bounded selection of source-linked excerpts outside generated summaries. Exact field names and explicit unit conversions support numerical comparisons.
- [src/assurance.py](src/assurance.py) provides at most one advisory pass on an intermediate result. It may point out conflicting evidence to the solver. It cannot edit, replace or publish a file.
- [src/inspect_task.py](src/inspect_task.py) runs inside the task container. It reads data and compares template names and headers. It parses Python syntax without running generated code.
- [taskbridge.py](taskbridge.py) implements the Kit WebSocket protocol.
- [tests/test_handoff.py](tests/test_handoff.py) covers final inspection, damaged archives, file priority, quantities, evidence retention and matching app receipts.
- [tests/test_review.py](tests/test_review.py) drives the real file helper with synthetic data and scripted replies. Run offline with the command above.

## Review behavior and limits

### Structural load checks

For file tasks about structural loading, [harness.py](harness.py) offers a standalone
[Python module](src/load_audit.py) in the task's temporary directory. The solver can
use it with the existing shell. The module compares case identifiers, directions and
eccentricities with a separately transcribed case table. It integrates constant load
patches over linear edge elements and compares individual nodal force vectors, the
resultant and the first moment. Separate torsional couples and adjacent boundaries
before making this comparison. Use consistent units and a local interior point for
the normal. The caller supplies independent inputs and resolves any source conflict.
The helper adds no model call or mandatory repair step. It skips app tasks and tasks
with less than two minutes left at startup.

The four main tools and the task's MCP tools stay available. Set `EVIDENCE_REVIEW=0` to disable the optional review and handoff checks. Neither the independent reviewer nor the file inspector can write a deliverable. Only the original solver can revise its files.

- With over 600 seconds left, one advisory review may sample a changed candidate against unchanged sources. It uses up to eight read or arithmetic calls in three batches plus a verdict, capped at 300 seconds. A local structural warning can replace this pass.
- Before handing off a file task, a separate deterministic check reads the current files, even if earlier versions passed. The check reserves time for the final response and skips when less than 25 seconds remain. If there is a concrete issue and enough time, the solver receives one consolidated reminder and can correct its work with its usual tools. Its next handoff is checked again, without another repair prompt. There is no automatic writeback or required draft.
- Named targets take priority over scratch files. Directory-only tasks are checked conservatively. Checks include empty files, ZIP readability and CRC, explicit lists of archive members, office container integrity, PDF framing, CSV or TSV structure, template differences, Python syntax and IFC STEP framing. Incomplete scans and unsupported formats are reported separately. The final scan is bounded to twelve prioritized files. The 32 MiB file or expanded-archive limit can exclude larger files.
- App tasks do not invoke file checks or replay actions. An explicit failure or ambiguous receipt is not confirmation. Readback needs a matching service and object identifier. This does not prove the saved values are correct.
- Tool excerpts are ranked by mandatory language, limits, measurements and recency, with at most 18 retained and 10 injected into the next summary. Unit comparisons support common SI and US engineering units, including grouped thousands and compound rates. GPM means US gallons per minute. Unknown units are skipped.

The offline suite uses synthetic fixtures. Local regression and structural checks do not establish a score, model availability or engineering feasibility.
