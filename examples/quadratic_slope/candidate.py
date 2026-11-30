"""Estimate the linear coefficient of a quadratic observed at x = 0, 1, 3.

The command-line entry reads a JSON object with readings and variances or
a repeats array of such objects. Results are exact rational strings.
"""
import json
import sys
from decimal import Decimal
from fractions import Fraction


def estimate(readings, variances):
    """Return (slope coefficient, theoretical variance) for one triplet."""
    y0, y1, y3 = map(Fraction, readings)
    v0, v1, v3 = map(Fraction, variances)
    if any(v < 1 or v > 9 for v in (v0, v1, v3)):
        raise ValueError("Each variance must lie in [1, 9].")
    slope = (-8 * y0 + 9 * y1 - y3) / 6
    variance = (64 * v0 + 81 * v1 + v3) / 36
    return slope, variance


def mean_repeats(pairs):
    """Combine independent triplet estimates that have the same expectation."""
    total = Fraction(0)
    variance_sum = Fraction(0)
    count = 0
    for value, variance in pairs:
        total += Fraction(value)
        variance_sum += Fraction(variance)
        count += 1
    if count == 0:
        raise ValueError("At least one triplet is required.")
    return total / count, variance_sum / (count * count)


def main():
    request = json.load(sys.stdin, parse_float=Decimal)
    if "repeats" in request:
        result = mean_repeats(estimate(row["readings"], row["variances"])
                              for row in request["repeats"])
    else:
        result = estimate(request["readings"], request["variances"])
    print(json.dumps({"estimate": str(result[0]), "variance": str(result[1])}))


if __name__ == "__main__":
    main()
