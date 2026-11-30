"""State machine for turning a fixed research goal into a measured, reproducible method."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from discovery_evaluation import (check_protocol, digest, ensure_candidate, finite, freeze_protocol,
                                 measure, read_object, required_text, run_argv, write_bundle)


TERMINAL = {"validated_for_protocol", "budget_exhausted", "confirmation_failed", "inconclusive", "blocked"}
EXPERIMENT = {"calibrate", "math", "development", "confirmation"}
FIELDS = {
    "frame": ("objects", "observables", "objective", "constraints", "assumptions", "routes", "discriminating_test"),
    "derive": ("route", "assumptions", "claim", "derivation", "method", "prediction", "falsifier", "change"),
    "diagnose": ("mismatch", "cause", "competing_cause", "discriminating_evidence", "next_change"),
    "review": ("decision", "reason", "boundary_case", "independent_check"),
    "review_protocol": ("decision", "goal_alignment", "baseline_check", "split_check", "failure_probe"),
}
DIRECTIONS = {
    "control": "Provide a runnable, deliberately wrong but well-formed implementation for the frozen interface. It should run successfully and violate a specific registered metric on development data. Return files, metric and expected_failure. A crash does not demonstrate that the metric discriminates.",
    "frame": "Translate the fixed goal into mathematical objects and observables. Specify the loss, constraints, identifiability and domain. Give at least two materially different routes and an observation that could distinguish them.",
    "design_protocol": "Design a runnable evaluator for the original goal before proposing candidate code. Return text files including protocol.json, evaluator and distinct development and confirmation manifests. Use an independent baseline, actual measurements, meaningful thresholds and an explicit candidate interface. Justify data selection, leakage controls, uncertainty and compute budget. Use the provided protocol format.",
    "review_protocol": "Audit the evaluator against the ORIGINAL goal. Inspect its source, development cases and confirmation design metadata. Challenge a deliberately bad solution, check baseline comparability, uncertainty, split independence, and whether passing actually addresses the goal. Return approve or revise with concrete reasons. Never relax a user constraint.",
    "derive": "Select a route (new or from the archive). Derive a checkable result from the assumptions. State a prediction with units or tolerance, a counterexample or falsifier, and translate the conclusion into an implementable method. Explain how prior evidence changes this attempt. Supply parent as a prior trial ID when building on it, otherwise null.",
    "review": "Re-derive the critical step independently. Challenge the most fragile assumption with a limiting case, competing model or counterexample. Explain exactly what can be claimed. Return advance or revise. A bounded empirical conjecture may advance when its falsifier can be run. This review by itself is not a proof.",
    "diagnose": "Compare the failed prediction with the measured evidence and the competing explanation. Identify the failed assumption or implementation step. Distinguish what the data support from a provisional explanation. Give the smallest next test or method change that could distinguish them.",
    "implement": "Implement the reviewed method against the frozen interface. Return files mapping relative filenames to full UTF-8 contents, and correspondence explaining how the implementation follows the derived result. Ignore confirmation data and do not modify the judge.",
}
PROTOCOL_FORMAT = {"interface": "candidate entry point, inputs and outputs", "evaluator": "evaluate.py",
                   "panels": {"development": "development.json", "confirmation": "confirmation.json"},
                   "metrics": {"error": {"direction": "min", "target": 0.1, "min_gain": 0.01}},
                   "inputs": [], "timeout_seconds": 120}
JUDGE_IO = ("Evaluator reads a single JSON object from stdin with project, candidate (directory), phase, "
            "trial, protocol_id and panel (object). Print JSON with candidate and baseline metric dictionaries, "
            "or candidate_error for a measured candidate failure. A tool error must exit nonzero. "
            "Optional math_checker and math_scope: checker receives candidate and derivation; returns checks "
            "(named booleans) and detail. List evaluator dependencies/data or their authenticated manifests in inputs. "
            "Set thresholds and directions to the actual user goal; the example numbers carry no authority.")


def study_path(project: Path, name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise ValueError("Study name requires 1–64 letters, digits, underscores or hyphens")
    path = project / ".research-loop" / "method-search" / name
    if not path.resolve().is_relative_to(project.resolve()):
        raise ValueError("Study directory resolves outside the project")
    return path


@contextmanager
def writer(study: Path):
    # A persistent lock file with an OS-held lock also releases cleanly on process death.
    with (study / "writer.lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ValueError("Another process is updating this study") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Another process is updating this study") from exc
        yield


def save(study: Path, state: dict) -> None:
    state["revision"] += 1
    raw = json.dumps(state, ensure_ascii=False, allow_nan=False, indent=2)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=study, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            Path(name).unlink(missing_ok=True)
            raise
    try:
        os.replace(name, study / "state.json")
    finally:
        Path(name).unlink(missing_ok=True)


def load_state(study: Path, revision=None) -> dict:
    state = read_object(study / "state.json")
    if revision is not None and state["revision"] != revision:
        raise ValueError(f"Stale revision {revision}; read next at revision {state['revision']}")
    return state


def start(project, study, question, goal, max_trials, protocol=None, context=()) -> dict:
    question, goal = required_text(question, "question"), required_text(goal, "goal")
    if max_trials < 1:
        raise ValueError("max-trials must be positive")
    frozen = freeze_protocol(project, protocol) if protocol else None
    sources = []
    for name in context:
        path = (project / name).resolve(strict=True)
        if path.stat().st_size > 64 * 1024:
            raise ValueError("Use a text excerpt or a manifest up to 64 KiB per context file")
        content = path.read_text(encoding="utf-8-sig")
        sources.append({"source": str(name), "text": content, "text_sha256": digest(content)})
    study.mkdir(parents=True, exist_ok=True)
    with writer(study):
        if (study / "state.json").exists():
            raise ValueError("Study already exists; resume it with next or choose a new study name")
        state = {"version": 1, "study": study.name, "question": question, "goal": goal,
                 "context": sources, "frame_history": [], "max_trials": max_trials, "revision": 0, "phase": "frame", "frame": None,
                 "protocol": frozen, "protocol_reviews": [], "trials": [], "diagnostics": []}
        save(study, state)
        return state


def listed(value, label, minimum=1):
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f"{label} requires at least {minimum} entries")
    return [required_text(v, label) for v in value]


def fields(response: dict, phase: str) -> dict:
    result = {}
    for key in FIELDS[phase]:
        if key in {"assumptions", "routes", "derivation"}:
            result[key] = listed(response.get(key), key, 2 if key == "routes" else 1)
        else:
            result[key] = required_text(response.get(key), key)
    if phase == "frame" and len(set(result["routes"])) < 2:
        raise ValueError("Provide distinct candidate routes")
    return result


def failed(state, trial, kind):
    trial["outcome"] = kind
    state["phase"] = "derive" if len(state["trials"]) < state["max_trials"] else "budget_exhausted"


def store_files(study, prefix, files):
    path = study / (prefix + "-" + uuid.uuid4().hex[:12])
    hashes = write_bundle(path, files)
    return path.name, hashes


def submit(project: Path, study: Path, response: dict, revision: int, *, origin=None) -> dict:
    if not isinstance(response, dict):
        raise ValueError("Response must be a JSON object")
    with writer(study):
        state = load_state(study, revision)
        phase = state["phase"]
        trial = state["trials"][-1] if state["trials"] else None
        if "blocker" in response and phase in DIRECTIONS:
            reason = required_text(response["blocker"], "blocker")
            state["blocker"] = {"from_phase": phase, "reason": reason,
                                "evidence": required_text(response.get("evidence"), "evidence"),
                                "needed": required_text(response.get("needed"), "needed")}
            state["phase"] = "blocked"
        elif phase == "frame":
            state["frame"] = fields(response, phase)
            state.setdefault("frame_history", []).append({"frame": state["frame"], "reason": "Initial mathematical formulation"})
            state["phase"] = "derive" if state["protocol"] else "design_protocol"
        elif phase == "design_protocol":
            files = response.get("files")
            if not isinstance(files, dict) or "protocol.json" not in files:
                raise ValueError("Protocol design requires files including protocol.json")
            rationale = required_text(response.get("rationale"), "rationale")
            folder, hashes = store_files(study, "judge", files)
            frozen = freeze_protocol(project, study / folder / "protocol.json")
            state["draft"] = {"folder": folder, "files": hashes, "rationale": rationale, "id": frozen["id"]}
            state["phase"] = "review_protocol"
        elif phase == "review_protocol":
            review = fields(response, phase)
            if review["decision"] not in {"approve", "revise"}:
                raise ValueError("Protocol decision must be approve or revise")
            draft = state["draft"]
            ensure_candidate(study / draft["folder"], draft["files"])
            frozen = freeze_protocol(project, study / draft["folder"] / "protocol.json")
            if frozen["id"] != draft["id"]:
                raise ValueError("Draft protocol changed after submission")
            state["protocol_reviews"].append({**draft, "review": review})
            del state["draft"]
            if review["decision"] == "revise":
                state["phase"] = "design_protocol"
            else:
                state.update(protocol=frozen, phase="control")
        elif phase == "control":
            metric = required_text(response.get("metric"), "metric")
            if metric not in state["protocol"]["metrics"]:
                raise ValueError("Select a registered metric for the negative control")
            expected = required_text(response.get("expected_failure"), "expected_failure")
            folder, hashes = store_files(study, "control", response.get("files"))
            state["control"] = {"id": "control", "bundle": folder, "files": hashes, "theory": {},
                                "metric": metric, "expected_failure": expected}
            state["phase"] = "calibrate"
        elif phase == "derive":
            theory = fields(response, phase)
            if "parent" not in response:
                raise ValueError("Specify parent (trial ID or null for an independent route)")
            parent = response["parent"]
            if parent is not None and parent not in {t["id"] for t in state["trials"]}:
                raise ValueError("Unknown parent trial")
            if any(t["theory"]["derivation"] == theory["derivation"] and t["theory"]["method"] == theory["method"]
                   for t in state["trials"]):
                raise ValueError("This derivation and method were already attempted; use the recorded evidence")
            trial = {"id": f"T{len(state['trials'])+1:03d}", "parent": parent, "theory": theory,
                     "frame_revision": len(state.get("frame_history", [])), "evidence": []}
            state["trials"].append(trial)
            state["phase"] = "review"
        elif phase == "review":
            review = fields(response, phase)
            if review["decision"] not in {"advance", "revise"}:
                raise ValueError("Decision must be advance or revise")
            trial["review"] = review
            if review["decision"] == "revise":
                failed(state, trial, "mathematical_objection")
            else:
                state["phase"] = "implement"
        elif phase == "diagnose":
            trial["diagnosis"] = fields(response, phase)
            if "revised_frame" in response:
                if not isinstance(response["revised_frame"], dict):
                    raise ValueError("A revised_frame must use the original frame fields")
                state["frame"] = fields(response["revised_frame"], "frame")
                state.setdefault("frame_history", []).append({"frame": state["frame"], "after": trial["id"],
                                                             "reason": trial["diagnosis"]["discriminating_evidence"]})
            state["phase"] = "derive" if len(state["trials"]) < state["max_trials"] else "budget_exhausted"
        elif phase == "implement":
            correspondence = required_text(response.get("correspondence"), "correspondence")
            folder, hashes = store_files(study, trial["id"], response.get("files"))
            trial.update(bundle=folder, files=hashes, correspondence=correspondence)
            if any(t.get("files") == hashes for t in state["trials"][:-1]):
                failed(state, trial, "repeated_implementation")
            else:
                state["phase"] = "math" if state["protocol"]["math_checker"] else "development"
        else:
            raise ValueError(f"A model submission is not applicable during {phase}")
        state.setdefault("model_steps", []).append({"revision": revision, "phase": phase,
                                                     "origin": origin or {"source": "active_session"}})
        save(study, state)
        return state


def evaluate(project, study, revision=None) -> dict:
    with writer(study):
        state = load_state(study, revision)
        phase = state["phase"]
        if phase not in EXPERIMENT:
            raise ValueError(f"No pending experiment during {phase}")
        protocol = state["protocol"]
        confirmation_panels = [protocol["panels"]["confirmation"], *protocol.get("confirmation_reserve", [])]
        consumed = state.setdefault("confirmations_used", 0)
        trial = state["control"] if phase == "calibrate" else state["trials"][-1]
        if state.get("running"):
            interrupted = state.pop("running")
            state["diagnostics"].append({**interrupted, "error": "Interrupted evaluation"})
            if phase == "confirmation" and consumed >= len(confirmation_panels):
                trial["outcome"] = "confirmation_interrupted"
                state["phase"] = "inconclusive"
                save(study, state)
                return state
        # Verify the frozen files before spending a confirmation attempt.
        check_protocol(project, state["protocol"])
        ensure_candidate(study / trial["bundle"], trial["files"])
        output = study / "runs" / (trial["id"] + "-" + phase + "-" + uuid.uuid4().hex[:8])
        state["running"] = {"phase": phase, "trial": trial["id"], "artifacts": output.relative_to(study).as_posix()}
        if phase == "confirmation":
            if consumed >= len(confirmation_panels):
                raise ValueError("All pre-registered confirmation panels have been consumed")
            state["running"]["panel_file"] = confirmation_panels[consumed]
            state["confirmations_used"] = consumed + 1
        reserve_remains = state["confirmations_used"] < len(confirmation_panels)
        save(study, state)
        try:
            result = measure(project, study, state, trial, "development" if phase == "calibrate" else phase, output)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            state["diagnostics"].append({**state.pop("running"), "error": str(exc)})
            if phase == "calibrate":
                state["protocol_reviews"][-1]["calibration_error"] = str(exc)
                state.update(phase="design_protocol", protocol=None)
                save(study, state)
                return state
            if phase == "confirmation":
                if reserve_remains:
                    save(study, state)
                    return state
                trial["outcome"], state["phase"] = "confirmation_error", "inconclusive"
            save(study, state)
            raise ValueError(f"{phase} evaluator error; {exc}") from exc
        del state["running"]
        if phase == "calibrate":
            measurement = result.get("metrics", {}).get(trial["metric"], {})
            rejected_control = measurement.get("passed") is False
            state["protocol_reviews"][-1]["calibration"] = {**trial, "evidence": result, "discriminates": rejected_control}
            if rejected_control:
                state["phase"] = "derive"
            else:
                state.update(phase="design_protocol", protocol=None)
            save(study, state)
            return state
        trial["evidence"].append(result)
        if phase == "confirmation":
            state["phase"] = "validated_for_protocol" if result["passed"] else "confirmation_failed"
            trial["outcome"] = state["phase"]
            if not result["passed"] and reserve_remains and len(state["trials"]) < state["max_trials"]:
                state["phase"] = "diagnose"
        elif not result["passed"]:
            trial["outcome"], state["phase"] = phase + "_failed", "diagnose"
        else:
            state["phase"] = "development" if phase == "math" else "confirmation"
        save(study, state)
        return state


def brief(state: dict) -> dict:
    return {k: state[k] for k in ("study", "question", "goal", "revision", "phase", "max_trials")} | {
        "trials_used": len(state["trials"]), "protocol_id": (state["protocol"] or {}).get("id")}


def development_evidence(trial: dict) -> list:
    # A failed confirmation only releases its verdict to the next model turn.
    return [{k: e[k] for k in ("phase", "passed", "protocol_id", "panel_sha256") if k in e}
            if e["phase"] == "confirmation" else e for e in trial["evidence"]]


def next_task(study: Path, state: dict) -> dict:
    phase = state["phase"]
    packet = brief(state)
    if phase in TERMINAL:
        return {**packet, "action": "report", "stop": True}
    if phase in EXPERIMENT:
        return {**packet, "action": "evaluate", "trial": "control" if phase == "calibrate" else state["trials"][-1]["id"]}
    packet.update(action="submit", instruction=DIRECTIONS[phase], frame=state["frame"],
                  context=state.get("context", []),
                  blocked_response="If an essential premise, real data, or valid evaluator is unavailable, return blocker, evidence and needed. Preserve the original target. A synthetic proxy needs explicit scope in the goal.")
    if phase in FIELDS:
        packet["response_fields"] = list(FIELDS[phase]) + (["parent"] if phase == "derive" else [])
        packet["array_fields"] = [k for k in FIELDS[phase] if k in {"assumptions", "routes", "derivation"}]
    elif phase in {"design_protocol", "implement"}:
        packet["response_fields"] = ["files", "rationale" if phase == "design_protocol" else "correspondence"]
    if phase == "control":
        protocol = state["protocol"]
        packet.update(response_fields=["files", "metric", "expected_failure"], interface=protocol["interface"],
                      metrics=protocol["metrics"])
    if phase == "design_protocol":
        packet.update(protocol_format=PROTOCOL_FORMAT, judge_io=JUDGE_IO)
        if state["protocol_reviews"]:
            previous = state["protocol_reviews"][-1]
            packet["previous_review"] = {k: previous[k] for k in ("review", "calibration", "calibration_error") if k in previous}
    if phase == "review_protocol":
        draft = state["draft"]
        folder = study / draft["folder"]
        spec = read_object(folder / "protocol.json")
        withheld = {spec["panels"]["confirmation"], *spec.get("confirmation_reserve", [])}
        sealed = {(folder / name).resolve() for name in withheld}
        packet.update(rationale=draft["rationale"],
                      files={p: (folder / p).read_text(encoding="utf-8") for p in draft["files"]
                             if (folder / p).resolve() not in sealed},
                      confirmation_manifests={p: {"sha256": draft["files"].get(p), "fields": sorted(read_object(folder / p))}
                                              for p in sorted(withheld)})
    if phase in {"derive", "review", "implement", "diagnose"}:
        protocol = state["protocol"]
        packet["acceptance"] = {"interface": protocol["interface"], "metrics": protocol["metrics"],
                                "math_scope": (protocol["math_checker"] or {}).get("scope")}
        packet["archive"] = [{"id": t["id"], "parent": t["parent"], "route": t["theory"]["route"],
                              "claim": t["theory"]["claim"], "prediction": t["theory"]["prediction"],
                              "outcome": t.get("outcome"), "review": t.get("review"), "evidence": development_evidence(t),
                              "bundle": t.get("bundle"), "diagnosis": t.get("diagnosis")} for t in state["trials"] if "outcome" in t]
        if phase != "derive":
            packet["trial"] = state["trials"][-1]["theory"]
        if phase == "diagnose":
            packet["observed"] = development_evidence(state["trials"][-1])
            packet["optional_reframing"] = {"field": "revised_frame", "fields": list(FIELDS["frame"]),
                                           "condition": "If evidence challenges the original abstraction, revise it while preserving the original question, goal and evaluation protocol."}
    return packet


def report(state: dict) -> dict:
    out = {**brief(state), "frame": state["frame"], "frame_history": state.get("frame_history", []), "protocol": state["protocol"],
           "protocol_reviews": state["protocol_reviews"], "trials": state["trials"],
           "diagnostics": state["diagnostics"], "confirmations_used": state.get("confirmations_used", 0), "running": state.get("running"), "blocker": state.get("blocker"), "context": state.get("context", [])}
    accepted = state["phase"] == "validated_for_protocol"
    out["accepted_trial"] = state["trials"][-1]["id"] if accepted else None
    out["model_steps"] = state.get("model_steps", [])
    out["interpretation"] = ("Validated on the registered panels and checks under the listed assumptions."
                             if accepted else "The registered goal has no accepted method in this study.")
    return out


def model_response(packet, adapter, timeout, model=None, effort=None):
    # Run the model in a fresh directory, without the private study or prior conversation in its prompt.
    with tempfile.TemporaryDirectory(prefix="rl-model-") as work:
        directory = Path(work)
        if adapter is None:
            codex = shutil.which("codex")
            if not codex:
                raise FileNotFoundError("Codex CLI is unavailable. Use next/submit in the active session or provide --driver.")
            result_file = directory / "reply.json"
            settings = ["--model", model] if model else []
            if effort:
                settings += ["-c", "model_reasoning_effort=" + json.dumps(effort)]
            argv = [codex, "exec", *settings, "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check",
                    "--output-last-message", str(result_file), "-"]
        else:
            result_file = directory / "stdout.log"
            argv = [sys.executable if a == "{python}" else a for a in adapter]
        code = run_argv(argv, json.dumps(packet, ensure_ascii=False), directory, timeout)
        if code:
            detail = (directory / "stderr.log").read_text(encoding="utf-8", errors="replace")[-1500:]
            raise RuntimeError(f"Model driver exited {code}: {detail}")
        response = read_object(result_file)
    return response


def drive(project, study, steps, driver, timeout, model=None, effort=None):
    if steps is None:
        steps = 8 + 8 * load_state(study)["max_trials"]
    if steps < 1 or finite(timeout, "driver timeout") <= 0:
        raise ValueError("A positive step limit and driver timeout are required")
    adapter = json.loads(driver) if driver else None
    if driver and (not isinstance(adapter, list) or not adapter or not all(isinstance(s, str) and s for s in adapter)):
        raise ValueError("driver must be a JSON array of command arguments")
    if driver and (model or effort):
        raise ValueError("Configure the selected model inside a custom driver, or use --model with the built-in Codex driver")
    origin = {"source": "custom_driver"} if driver else {"source": "codex_exec", "model": model or "configured default",
                                                          "effort": effort or "configured default"}
    for _ in range(steps):
        state = load_state(study)
        packet = next_task(study, state)
        if packet["action"] == "report":
            break
        if packet["action"] == "evaluate":
            evaluate(project, study, state["revision"])
            continue
        packet["output"] = "Return exactly one JSON object containing the requested response fields."
        for attempt in range(3):
            try:
                response = model_response(packet, adapter, timeout, model, effort)
                submit(project, study, response, state["revision"], origin=origin)
                break
            except ValueError as exc:
                if attempt == 2 or load_state(study)["revision"] != state["revision"]:
                    raise
                packet["correction"] = str(exc)
    result = next_task(study, load_state(study))
    if not result.get("stop"):
        result["paused_by"] = "run_step_limit"
    return result


def register(subparsers):
    parser = subparsers.add_parser("discover", help="Derive, implement and experimentally confirm a method for a fixed goal.")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("start", "next", "submit", "evaluate", "run", "unblock", "status", "report"):
        sub = actions.add_parser(action)
        sub.add_argument("--study", default="main")
        if action == "start":
            sub.add_argument("--question", required=True)
            sub.add_argument("--goal", required=True)
            sub.add_argument("--protocol", help="Existing trusted protocol.json, relative to the project or absolute")
            sub.add_argument("--context", action="append", default=[], help="Relevant project text/manifest; repeatable")
            sub.add_argument("--max-trials", type=int, default=8)
        elif action == "unblock":
            sub.add_argument("--resolution", required=True)
            sub.add_argument("--revision", required=True, type=int)
        elif action == "submit":
            sub.add_argument("--file", default="-", help="JSON response path or - for stdin")
            sub.add_argument("--revision", required=True, type=int)
        elif action == "evaluate":
            sub.add_argument("--revision", type=int)
        elif action == "run":
            sub.add_argument("--steps", type=int, help="Step limit for this invocation; defaults to 8 + 8 times the trial budget")
            sub.add_argument("--driver", help="Model adapter as JSON argv, reads task on stdin and prints one JSON response")
            sub.add_argument("--model", help="Codex model ID; defaults to the installed CLI configuration")
            sub.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max", "ultra"])
            sub.add_argument("--driver-timeout", type=float, default=300)
        sub.set_defaults(func=command)


def command(args):
    try:
        project = Path(args.cwd or ".").expanduser().resolve(strict=True)
        study = study_path(project, args.study)
        if args.action == "start":
            protocol = project / args.protocol if args.protocol else None
            result = brief(start(project, study, args.question, args.goal, args.max_trials, protocol, args.context))
        elif args.action == "unblock":
            with writer(study):
                state = load_state(study, args.revision)
                if state["phase"] != "blocked":
                    raise ValueError("Study has no outstanding blocker")
                blocker = state.pop("blocker")
                resolution = required_text(args.resolution, "resolution")
                state["phase"] = blocker["from_phase"]
                state["context"].append({"source": "blocker resolution", "text": resolution, "text_sha256": digest(resolution)})
                state["diagnostics"].append({"blocker": blocker, "resolution": resolution})
                save(study, state)
                result = brief(state)
        elif args.action == "submit":
            response = json.load(sys.stdin) if args.file == "-" else read_object(Path(args.file))
            result = brief(submit(project, study, response, args.revision))
        elif args.action == "evaluate":
            result = brief(evaluate(project, study, args.revision))
        elif args.action == "run":
            result = drive(project, study, args.steps, args.driver, args.driver_timeout, args.model, args.effort)
        else:
            state = load_state(study)
            result = next_task(study, state) if args.action == "next" else report(state) if args.action == "report" else brief(state)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
