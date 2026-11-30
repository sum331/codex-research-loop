"""Replay two fixed hypotheses through the real evaluator. Run with --project PATH."""
import argparse
import json
import subprocess
import sys
from pathlib import Path


FRAME = {"objects": "Two unbiased measurements of a common mean mu, with known covariance matrix S.",
         "observables": "x1, x2 and the positive-definite noise covariance (v1,v2,c).",
         "objective": "Minimize w^T S w subject to w1+w2=1.",
         "constraints": "Linear estimator. Weights may be negative. Same input and budget as equal weights.",
         "assumptions": ["E[x]=mu*1.", "S is known and positive definite."],
         "routes": ["Diagonal inverse-variance weights as an approximation.", "Optimize the full quadratic form."],
         "discriminating_test": "Change c while keeping marginal variances fixed and compare achieved variance."}


def response(task):
    phase = task["phase"]
    if phase == "frame":
        return FRAME
    if phase == "derive":
        if not task["archive"]:
            return {"parent": None, "route": "diagonal approximation",
                    "assumptions": ["The diagonal model is exact at c=0 and may approximate these panels."],
                    "claim": "Ignoring correlation gives the diagonal-model optimum. Its adequacy away from c=0 is empirical.",
                    "derivation": ["Write w2=1-w1.", "At c=0 stationarity gives w1*v1=(1-w1)*v2."],
                    "method": "Set w1=v2/(v1+v2) and w2=1-w1.",
                    "prediction": "Working conjecture: mean variance ratio <=0.4 and unit response.",
                    "falsifier": "A measured ratio above 0.4 on the development panel.",
                    "change": "Try a baseline using only marginal variances."}
        return {"parent": task["archive"][-1]["id"], "route": "full covariance",
                "assumptions": ["The supplied S is the true positive-definite covariance."],
                "claim": "The constrained quadratic has a unique global minimizer for each S.",
                "derivation": ["V(w)=w²v1+(1-w)²v2+2w(1-w)c.",
                               "V'(w)=2[(v1+v2-2c)w+c-v2].",
                               "The second derivative is 2 Var(x1-x2)>0 by positive definiteness."],
                "method": "Set w1=(v2-c)/(v1+v2-2c) and w2=1-w1.",
                "prediction": "Unit response, zero derivative and lower mean ratio on the registered panels.",
                "falsifier": "Non-unit weights, a nonzero stationary residual, or a failed panel threshold.",
                "change": "Include the previously omitted cross term and permit negative weights."}
    if phase == "review":
        diagonal = task["trial"]["route"] == "diagonal approximation"
        return {"decision": "advance", "reason": "Test the bounded empirical prediction." if diagonal else "Stationarity and positive curvature give the unique minimum.",
                "boundary_case": "At equal marginal variances both weights are 1/2. If Var(x1-x2)=0 the strict optimum need not be unique.",
                "independent_check": "In the full model orthogonality Cov(estimate,x1-x2)=0 yields the same stationarity equation; diagonal weights satisfy it at c=0."}
    if phase == "implement":
        diagonal = task["trial"]["route"] == "diagonal approximation"
        term = "u/(v+u)" if diagonal else "(u-c)/(v+u-2*c)"
        program = ("import json, sys\npairs = []\nfor v, u, c in json.load(sys.stdin):\n"
                   "    w = " + term + "\n    pairs.append([w, 1-w])\nprint(json.dumps(pairs))\n")
        return {"files": {"candidate.py": program}, "correspondence": "Compute the derived scalar weight from each input and impose unit response algebraically."}
    if phase == "diagnose":
        metrics = task["observed"][-1]["metrics"]
        return {"mismatch": f"Measured mean variance ratio {metrics['mean_variance_ratio']['candidate']:.6f} exceeds 0.4.",
                "cause": "The diagonal-model stationary point omits the covariance cross term.",
                "competing_cause": "A loss of unit response would also change the measured variance.",
                "discriminating_evidence": "The bias-coefficient metric passes. The archived positive-covariance cases retain excess variance; the derivative contains c(1-2w).",
                "next_change": "Retain the unbiasedness constraint and differentiate the full covariance quadratic."}
    raise ValueError("Unexpected replay phase " + phase)


def main():
    if len(sys.argv) == 1:
        print(json.dumps(response(json.load(sys.stdin)), ensure_ascii=True))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True, help="A new or existing project with no 'channels' study")
    project = parser.parse_args().project.resolve()
    project.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).resolve()
    cli = [sys.executable, str(here.parents[2] / "scripts" / "research_loop.py"), "--cwd", str(project), "discover"]
    subprocess.run([*cli, "start", "--study", "channels", "--question", "How should two correlated measurements be combined?",
                    "--goal", "Keep unit response; mean variance ratio <=0.4 versus equal weights on both panels.",
                    "--protocol", str(here.with_name("protocol.json")), "--max-trials", "2"], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([*cli, "run", "--study", "channels", "--driver", json.dumps([sys.executable, str(here)])],
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run([*cli, "report", "--study", "channels"], check=True)


if __name__ == "__main__":
    main()
