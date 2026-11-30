"""Analytic variance for two correlated measurements of a common mean."""
import json
import math
import subprocess
import sys
from pathlib import Path


def weights(candidate, cases):
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(candidate / "candidate.py")],
        input=json.dumps(cases), text=True, capture_output=True, timeout=5,
    )
    if child.returncode:
        raise ValueError("candidate.py failed: " + child.stderr.strip()[-400:])
    pairs = json.loads(child.stdout)
    if not isinstance(pairs, list) or len(pairs) != len(cases):
        raise ValueError("Return one weight pair per covariance matrix")
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2 or not all(
            type(w) in (int, float) and math.isfinite(w) for w in pair
        ):
            raise ValueError("Weights must be pairs of finite numbers")
    return pairs


def assess(request):
    candidate = Path(request["candidate"])
    is_math = request["phase"] == "math"
    cases = [[3, 3, 0], [1, 4, 1], [4, 1, 1]] if is_math else request["panel"]["covariances"]
    try:
        pairs = weights(candidate, cases)
    except (ValueError, subprocess.TimeoutExpired) as exc:
        if is_math:
            return {"checks": {"candidate_runs": False}, "detail": str(exc)}
        return {"candidate_error": str(exc)}
    if is_math:
        invariant = max(abs(sum(p) - 1) for p in pairs) <= 1e-12
        symmetric = abs(pairs[0][0] - 0.5) <= 1e-12
        swap = all(abs(a - b) <= 1e-12 for a, b in zip(pairs[1], reversed(pairs[2])))
        return {"checks": {"unbiased_on_probes": invariant, "equal_variance_symmetry": symmetric,
                           "swap_equivariance_on_probes": swap}, "detail": "Three explicit covariance probes."}
    observations = []
    for (v1, v2, cov), (w1, w2) in zip(cases, pairs):
        eq_variance = (v1 + v2 + 2 * cov) / 4
        variance = v1*w1*w1 + v2*w2*w2 + 2*cov*w1*w2
        observations.append({"covariance": [v1, v2, cov], "weights": [w1, w2],
                             "bias_coefficient": abs(w1 + w2 - 1), "variance_ratio": variance / eq_variance})
    return {"candidate": {"max_bias_coefficient": max(r["bias_coefficient"] for r in observations),
                          "mean_variance_ratio": sum(r["variance_ratio"] for r in observations) / len(cases)},
            "baseline": {"max_bias_coefficient": 0, "mean_variance_ratio": 1}, "observations": observations}


if __name__ == "__main__":
    print(json.dumps(assess(json.load(sys.stdin)), allow_nan=False))
