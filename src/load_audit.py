# SPDX-License-Identifier: Apache-2.0
"""Independent checks for planar structural load assembly. Standard library only.

Use one straight boundary at a time. Stations are distances along that boundary.
Use signed loads and one consistent system of units. Rebuild the expected inputs
from the source documents independently of the solver's assembled force vector.
"""
from bisect import bisect_right
from math import fsum, hypot, isclose, isfinite


def inward(start, end, inside):
    """Return a unit normal toward a known local interior point in the same frame.

    Use a point adjacent to this edge. A global centroid can be outside a
    concave structure or on the other side of an interior cutout.
    """
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    length = hypot(dx, dy)
    if not isfinite(length) or not length:
        raise ValueError("Invalid edge")
    nx, ny = -dy / length, dx / length
    offset = (inside[0] - x)*nx + (inside[1] - y)*ny
    if not isfinite(offset) or abs(offset) <= 1e-12 * length:
        raise ValueError("Interior side is ambiguous")
    return (nx, ny) if offset > 0 else (-nx, -ny)


def project(stations, patches):
    """Integrate (start, end, signed intensity) patches onto linear edge nodes.

    Constant patches may overlap and add. Gaps carry zero load. Use the actual
    mesh stations, including both ends. Returns scalar forces in station order.
    """
    x = list(stations)
    if (len(x) < 2 or not all(map(isfinite, x))
            or any(a >= b for a, b in zip(x, x[1:]))):
        raise ValueError("Expected finite, strictly increasing stations")
    forces = [0.0] * len(x)
    for start, end, q in patches:
        if not all(map(isfinite, (start, end, q))) or not x[0] <= start < end <= x[-1]:
            raise ValueError("Invalid patch or incompatible station range")
        i = bisect_right(x, start) - 1
        while x[i] < end:
            left, right = x[i], x[i + 1]
            a, b = max(left, start), min(right, end)
            total = q * (b - a)
            fraction = ((a - left) + (b - left)) / (2 * (right - left))
            forces[i] += total * (1 - fraction)
            forces[i + 1] += total * fraction
            i += 1
    return forces


def audit(stations, patches, normal, applied, *, atol, rtol=1e-6):
    """Compare actual (Fx,Fy) nodes to signed patches times a source unit normal.

    Check the boundary contribution alone, before separate couples or other
    boundaries are added. atol uses force units. Moment is about station zero.
    """
    x, patches, actual = list(stations), list(patches), list(applied)
    nx, ny = normal
    if not isclose(nx*nx + ny*ny, 1.0, rel_tol=1e-6):
        raise ValueError("Expected a unit normal")
    if not all(isfinite(t) and t >= 0 for t in (atol, rtol)):
        raise ValueError("Invalid tolerance")
    predicted = project(x, patches)
    if len(actual) != len(x) or any(len(v) != 2 or not all(map(isfinite, v)) for v in actual):
        raise ValueError("Expected one finite force vector per station")
    bad = []
    for i, (f, (fx, fy)) in enumerate(zip(predicted, actual)):
        if not (isclose(f*nx, fx, abs_tol=atol, rel_tol=rtol)
                and isclose(f*ny, fy, abs_tol=atol, rel_tol=rtol)):
            bad.append(i)
    along = [nx*fx + ny*fy for fx, fy in actual]
    return {
        "mismatched_nodes": bad,
        "normal_force_error": fsum(along) - fsum(q*(b-a) for a,b,q in patches),
        "first_moment_error": fsum(s*f for s,f in zip(x, along))
                              - fsum(q*(b-a)*(a+b)/2 for a,b,q in patches),
    }


def case_errors(expected, used):
    """Compare independent case_id -> (direction_degrees, signed eccentricity).

    Use the same angular convention and eccentricity units on both sides.
    """
    issues = {}
    for name, (angle, eccentricity) in expected.items():
        if name not in used:
            issues[name] = "missing"
            continue
        actual, offset = used[name]
        if not all(map(isfinite, (actual, offset, angle, eccentricity))):
            issues[name] = "non-finite case data"
        elif abs((actual-angle+180) % 360 - 180) > 1e-7:
            issues[name] = "direction"
        elif not isclose(offset, eccentricity, abs_tol=1e-9):
            issues[name] = "eccentricity"
    for name in used.keys() - expected.keys():
        issues[name] = "unexpected"
    return issues
