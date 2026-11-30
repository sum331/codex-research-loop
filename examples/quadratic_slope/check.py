"""Finite exact program checks, independent of the moment-enumeration judge."""
import importlib.util
import json
import sys
from fractions import Fraction as Q
from pathlib import Path


def check(request):
    path = Path(request["candidate"]) / "candidate.py"
    spec = importlib.util.spec_from_file_location("test_program", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    conditions = ((Q(1), Q(9), Q(2)), (Q(17, 3), Q(2), Q(7)))
    bases = [((1, 1, 1), 0), ((0, 1, 3), 1), ((0, 1, 9), 0)]
    basis_ok = True
    propagation_ok = True
    for v in conditions:
        for vector, target in bases:
            basis_ok &= module.estimate(tuple(map(Q, vector)), v)[0] == target
        weights = [module.estimate(tuple(Q(i == j) for i in range(3)), v)[0] for j in range(3)]
        propagation = sum(w * w * variance for w, variance in zip(weights, v))
        propagation_ok &= module.estimate((Q(-4), Q(8), Q(11)), v)[1] == propagation
    pair_ok = module.mean_repeats(((Q(7), Q(1)), (Q(-3), Q(9)))) == (Q(2), Q(5, 2))
    return {"checks": {"polynomial_basis": bool(basis_ok), "impulse_variance": bool(propagation_ok),
                       "two_repeat_scaling": bool(pair_ok)},
            "detail": "Exact rational basis/impulse checks on two variance triples and one arithmetic-mean pair; finite executable checks."}


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    print(json.dumps(check(json.load(sys.stdin))))
