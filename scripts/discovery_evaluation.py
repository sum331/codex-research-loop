"""Frozen evaluators and immutable candidate bundles for method discovery."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from typing import Any


def digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _stream_hash(stream)


def _stream_hash(stream) -> str:
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(block)
    return result.hexdigest()


def read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def required_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} requires nonempty text")
    return value.strip()


def finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} requires a finite number")
    return float(value)


def write_bundle(directory: Path, files: dict) -> dict[str, str]:
    if not isinstance(files, dict) or not files:
        raise ValueError("Supply a nonempty files object with relative paths and UTF-8 text")
    paths: set[str] = set()
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError("Candidate filenames and contents must be strings")
        parts = name.split("/")
        if any(p in {"", ".", ".."} or p.rstrip(" .") != p or PureWindowsPath(p).is_reserved()
               or any(c in '<>:"\\|?*' or ord(c) < 32 for c in p) for p in parts):
            raise ValueError(f"Invalid bundle path: {name!r}")
        if name.casefold() in paths:
            raise ValueError(f"Duplicate bundle path: {name}")
        paths.add(name.casefold())
    if any("/".join(p.split("/")[:i]) in paths for p in paths for i in range(1, len(p.split("/")))):
        raise ValueError("A bundle path is both a file and a directory")
    directory.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for name, content in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        hashes[name] = file_hash(path)
    return hashes


def executable(spec: dict, key: str) -> dict:
    item = spec.get(key)
    if isinstance(item, str):
        item = {"file": item}
    if not isinstance(item, dict):
        raise ValueError(f"{key} requires a program file")
    file = required_text(item.get("file"), f"{key}.file")
    argv = item.get("argv", ["{python}", "{program}"])
    if not isinstance(argv, list) or "{program}" not in argv or not all(isinstance(a, str) and a for a in argv):
        raise ValueError(f"{key}.argv requires an argument array containing {{program}}")
    return {"file": file, "argv": argv}


def freeze_protocol(project: Path, path: Path) -> dict:
    path = path.resolve(strict=True)
    spec = read_object(path)
    interface = required_text(spec.get("interface"), "protocol.interface")
    evaluator = executable(spec, "evaluator")
    checker = executable(spec, "math_checker") if spec.get("math_checker") is not None else None
    if checker:
        checker["scope"] = required_text(spec.get("math_scope"), "protocol.math_scope")
    panels = spec.get("panels")
    if not isinstance(panels, dict) or set(panels) != {"development", "confirmation"}:
        raise ValueError("Declare a development panel and a confirmation panel")
    panel_files = {key: required_text(value, f"panels.{key}") for key, value in panels.items()}
    reserve = spec.get("confirmation_reserve", [])
    if not isinstance(reserve, list) or not all(isinstance(n, str) and n for n in reserve):
        raise ValueError("confirmation_reserve must list paths to unused confirmation designs")
    all_panels = [*panel_files.values(), *reserve]
    if len({digest(read_object(path.parent / n)) for n in all_panels}) != len(all_panels):
        raise ValueError("Development and every confirmation panel must have distinct evaluation designs")
    metrics = spec.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("Declare at least one acceptance metric")
    for name, rule in metrics.items():
        required_text(name, "metric name")
        if not isinstance(rule, dict) or rule.get("direction") not in {"min", "max"}:
            raise ValueError(f"{name} requires direction min or max")
        if not {"target", "min_gain"}.intersection(rule):
            raise ValueError(f"{name} requires an absolute target or a minimum gain against the baseline")
        for bound in {"target", "min_gain"}.intersection(rule):
            finite(rule[bound], f"{name}.{bound}")
    inputs = spec.get("inputs", [])
    if not isinstance(inputs, list) or not all(isinstance(f, str) and f for f in inputs):
        raise ValueError("inputs must list files or checksum manifests used by the evaluator")
    timeout = finite(spec.get("timeout_seconds", 120), "timeout_seconds")
    if timeout <= 0:
        raise ValueError("timeout_seconds must be positive")
    names = {*inputs, *all_panels, evaluator["file"]}
    if checker:
        names.add(checker["file"])
    fingerprints = {name: file_hash(path.parent / name) for name in sorted(names)}
    identity = digest({"definition": spec, "file_sha256": fingerprints})
    source = str(path.relative_to(project)) if path.is_relative_to(project) else str(path)
    return {"id": identity, "source": source, "interface": interface, "evaluator": evaluator,
            "math_checker": checker, "panels": panel_files, "confirmation_reserve": reserve, "metrics": metrics,
            "file_sha256": fingerprints, "timeout_seconds": timeout}


def check_protocol(project: Path, protocol: dict) -> Path:
    source = project / protocol["source"]
    if freeze_protocol(project, source)["id"] != protocol["id"]:
        raise ValueError("The frozen protocol changed. Restore its registered inputs or start a separate study.")
    return source.parent


def ensure_candidate(folder: Path, hashes: dict) -> None:
    for name, expected in hashes.items():
        if file_hash(folder / name) != expected:
            raise ValueError(f"Archived candidate changed: {name}")


def run_argv(argv: list[str], stdin: str, directory: Path, timeout: float) -> int:
    """Run a local adapter with file-backed logs and a wall-clock budget."""
    directory.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with (directory / "stdout.log").open("wb") as out, (directory / "stderr.log").open("wb") as err:
        proc = subprocess.Popen(argv, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err, **options)
        try:
            proc.communicate(stdin.encode("utf-8"), timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.kill()
            proc.wait()
            raise
    return proc.returncode


def invoke(program: dict, base: Path, request: dict, directory: Path, timeout: float) -> dict:
    replacement = {"{python}": sys.executable, "{program}": str((base / program["file"]).resolve())}
    argv = [replacement.get(a, a) for a in program["argv"]]
    request_text = json.dumps(request, ensure_ascii=False, allow_nan=False)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "request.json").write_text(request_text, encoding="utf-8")
    code = run_argv(argv, request_text, directory, timeout)
    if code:
        raise ValueError(f"Evaluator exited {code}. Inspect {directory / 'stderr.log'}")
    return read_object(directory / "stdout.log")


def grade(payload: dict, rules: dict) -> dict:
    if "candidate_error" in payload:
        return {"passed": False, "candidate_error": required_text(payload["candidate_error"], "candidate_error")}
    values, baseline = payload.get("candidate"), payload.get("baseline", {})
    if not isinstance(values, dict) or not isinstance(baseline, dict):
        raise ValueError("Evaluator must return candidate metrics and any required baseline metrics")
    measurements = {}
    for name, rule in rules.items():
        actual = finite(values.get(name), f"candidate.{name}")
        reference = finite(baseline[name], f"baseline.{name}") if name in baseline else None
        sign = 1 if rule["direction"] == "max" else -1
        gain = sign * (actual - reference) if reference is not None else None
        if "min_gain" in rule and gain is None:
            raise ValueError(f"Evaluator omitted the baseline required for {name}")
        meets_target = "target" not in rule or sign * (actual - rule["target"]) >= 0
        meets_gain = "min_gain" not in rule or gain >= rule["min_gain"]
        measurements[name] = {"candidate": actual, "baseline": reference, "gain": gain,
                              "passed": meets_target and meets_gain}
    return {"passed": all(m["passed"] for m in measurements.values()), "metrics": measurements}


def measure(project: Path, study: Path, state: dict, trial: dict, phase: str, output: Path) -> dict:
    protocol = state["protocol"]
    base = check_protocol(project, protocol)
    source = study / trial["bundle"]
    ensure_candidate(source, trial["files"])
    candidate = output / "candidate"
    candidate.mkdir(parents=True, exist_ok=False)
    for name in trial["files"]:
        dest = candidate / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)
    request = {"project": str(project), "candidate": str(candidate), "phase": phase,
               "protocol_id": protocol["id"], "trial": trial["id"]}
    if phase == "math":
        program = protocol["math_checker"]
        request["derivation"] = trial["theory"]
        raw = invoke(program, base, request, output / "judge", protocol["timeout_seconds"])
        checks = raw.get("checks")
        if not isinstance(checks, dict) or not checks or not all(type(v) is bool for v in checks.values()):
            raise ValueError("Math checker must return named boolean checks")
        result = {"passed": all(checks.values()), "checks": checks, "scope": program["scope"],
                  "detail": required_text(raw.get("detail"), "checker detail")}
    else:
        panel_file = (state["running"]["panel_file"] if phase == "confirmation" else protocol["panels"][phase])
        request["panel"] = read_object(base / panel_file)
        raw = invoke(protocol["evaluator"], base, request, output / "judge", protocol["timeout_seconds"])
        result = grade(raw, protocol["metrics"])
        result["panel_sha256"] = protocol["file_sha256"][panel_file]
        if "observations" in raw:
            observations = raw["observations"]
            if not isinstance(observations, (dict, list)):
                raise ValueError("Evaluator observations must be a JSON object or array")
            digest(observations)
            result["observations"] = observations
    ensure_candidate(candidate, trial["files"])
    check_protocol(project, protocol)
    return {**result, "phase": phase, "protocol_id": protocol["id"], "code_sha256": digest(trial["files"]),
            "artifacts": output.relative_to(study).as_posix()}
