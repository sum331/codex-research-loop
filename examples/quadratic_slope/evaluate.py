"""Independently enumerate finite error laws. All scientific arithmetic is rational."""
import importlib.util
import itertools
import json
import random
import sys
from fractions import Fraction as Q
from pathlib import Path

NODES = (0, 1, 3)
METRICS = ("max_abs_bias", "max_abs_variance_error")


class CandidateFailure(Exception):
    pass


def load_candidate(folder):
    try:
        spec = importlib.util.spec_from_file_location("tested_estimator", Path(folder) / "candidate.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.estimate, module.mean_repeats
    except Exception as exc:
        raise CandidateFailure(f"Candidate import: {type(exc).__name__}: {exc}") from exc


def candidate_result(function, *args):
    try:
        estimate, variance = function(*args)
        return Q(estimate), Q(variance)
    except Exception as exc:
        raise CandidateFailure(f"Candidate call: {type(exc).__name__}: {exc}") from exc


def variance_cases(panel, rng):
    development = panel["partition"] == "multiple-seven"
    for number, values in enumerate(itertools.product(range(1, 10), repeat=3)):
        if (number % 7 == 0) == development:
            yield tuple(map(Q, values)), "integer"
    denominator = panel["fraction_denominator"]
    interior = [Q(k, denominator) for k in range(denominator + 1, 9 * denominator)
                if k % denominator]
    used = set()
    while len(used) < panel["fraction_count"]:
        triple = tuple(rng.choice(interior) for _ in NODES)
        if triple not in used:
            used.add(triple)
            yield triple, "fractional"


def noise_law(variance, mass_zero, t):
    # Conditional on a nonzero error, use a mean-zero two-atom law.
    active = 1 - mass_zero
    conditional_variance = variance / active
    q_left = conditional_variance / (t * t + conditional_variance)
    atoms = [(-t, active * q_left), (conditional_variance / t, active * (1 - q_left))]
    if mass_zero:
        atoms.append((Q(0), mass_zero))
    assert sum(p for _, p in atoms) == 1
    assert sum(e * p for e, p in atoms) == 0
    assert sum(e * e * p for e, p in atoms) == variance
    return atoms


def single_rows(estimate, params, variances, masses, rng):
    a, b, c = params
    means = tuple(a + b * x + c * x * x for x in NODES)
    laws = [noise_law(v, z, Q(rng.randint(1, 4), rng.randint(1, 3)))
            for v, z in zip(variances, masses)]
    for (e0, p0), (e1, p1), (e3, p3) in itertools.product(*laws):
        readings = (means[0] + e0, means[1] + e1, means[2] + e3)
        candidate = candidate_result(estimate, readings, variances)
        baseline = (readings[1] - readings[0], variances[0] + variances[1])
        yield p0 * p1 * p3, (candidate, baseline)


def repeated_rows(combine, left, right):
    for (p, (candidate_left, base_left)), (q, (candidate_right, base_right)) in itertools.product(left, right):
        candidate = candidate_result(combine, (candidate_left, candidate_right))
        baseline = ((base_left[0] + base_right[0]) / 2, (base_left[1] + base_right[1]) / 4)
        yield p * q, (candidate, baseline)


def moments(rows, truth):
    means = [Q(0), Q(0)]
    squares = [Q(0), Q(0)]
    reported = [set(), set()]
    total_mass = Q(0)
    size = 0
    for probability, results in rows:
        total_mass += probability
        size += 1
        for i, (estimate, variance) in enumerate(results):
            means[i] += probability * estimate
            squares[i] += probability * estimate * estimate
            reported[i].add(variance)
    assert total_mass == 1
    result = []
    for i in range(2):
        central_variance = squares[i] - means[i] * means[i]
        error = max(abs(supplied - central_variance) for supplied in reported[i])
        result.append((abs(means[i] - truth), error, means[i], central_variance))
    return result, size


def update_maxima(maxima, result):
    for i in range(2):
        for j in range(2):
            maxima[i][j] = max(maxima[i][j], result[i][j])


def evaluate(request):
    estimate, combine = load_candidate(request["candidate"])
    panel = request["panel"]
    rng = random.Random(panel["seed"])
    cases = list(variance_cases(panel, rng))
    masses = tuple(Q(x) for x in panel["mass_zero"])
    curvatures = tuple(Q(x) for x in panel["curvatures"])
    maxima = [[Q(0), Q(0)], [Q(0), Q(0)]]
    total_states = 0
    for i, (variances, _) in enumerate(cases):
        a = Q(rng.randint(-90, 90), rng.randint(1, 5))
        b = Q(rng.randint(-48, 48), rng.randint(1, 6))
        c = curvatures[i % len(curvatures)]
        results, n = moments(single_rows(estimate, (a, b, c), variances, masses, rng), b)
        update_maxima(maxima, results)
        total_states += n

    params = tuple(Q(number) for number in panel["repeat_abc"])
    left_v, right_v = cases[0][0], cases[-1][0]
    left = tuple(single_rows(estimate, params, left_v, masses, rng))
    right = tuple(single_rows(estimate, params, right_v, masses, rng))
    repeated, n = moments(repeated_rows(combine, left, right), params[1])
    update_maxima(maxima, repeated)
    return {
        "candidate": dict(zip(METRICS, map(float, maxima[0]))),
        "baseline": dict(zip(METRICS, map(float, maxima[1]))),
        "observations": {
            "integer_variance_triples": sum(kind == "integer" for _, kind in cases),
            "other_rational_variance_triples": sum(kind == "fractional" for _, kind in cases),
            "single_joint_noise_states": total_states,
            "repeated_joint_noise_states": n,
            "exact_maxima_candidate": list(map(str, maxima[0])),
            "exact_maxima_baseline": list(map(str, maxima[1])),
            "two_repeat_check": {
                "left_variances": list(map(str, left_v)), "right_variances": list(map(str, right_v)),
                "true_b": str(params[1]), "candidate_mean": str(repeated[0][2]),
                "candidate_central_variance": str(repeated[0][3]),
                "candidate_max_report_gap": str(repeated[0][1]),
            },
        },
    }


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    try:
        output = evaluate(json.load(sys.stdin))
    except CandidateFailure as error:
        output = {"candidate_error": str(error)}
    print(json.dumps(output, allow_nan=False))
