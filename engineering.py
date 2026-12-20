"""Independent, deterministic checks. Only validates quantities supplied by the caller."""
import math


def evaluate(kind, inputs):
    """Return a residual and a Boolean result in the units documented by the tool."""
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 4096:
        raise ValueError("inputs must be a bounded list of numbers")
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in inputs):
        raise ValueError("all inputs must be finite")
    if kind == "balance":
        # Signed loads/reactions or flows in ONE unit and ONE axis.
        tol, *terms = inputs
        if len(terms) < 2 or tol < 0:
            raise ValueError("provide absolute tolerance and at least two signed contributions")
        value = math.fsum(terms)
        passed = abs(value) <= tol
    elif kind == "clearance":
        # Two axis-aligned 3-D bounding boxes. Touching is allowed at zero clearance.
        if len(inputs) != 13:
            raise ValueError("expected gap, then two xyz-min + xyz-max boxes")
        gap, a, b = inputs[0], inputs[1:7], inputs[7:13]
        if gap < 0 or any(box[j] >= box[j+3] for box in (a,b) for j in range(3)):
            raise ValueError("invalid gap or box dimensions")
        sep = [max(a[j]-b[j+3], b[j]-a[j+3]) for j in range(3)]
        distance = math.hypot(*(max(0, x) for x in sep))
        value = (max(sep) if max(sep) < 0 else distance) - gap
        passed = value >= 0
    elif kind == "route":
        # One continuous rectilinear centreline, swept with axis-aligned
        # rectangular envelopes. Endpoints and obstacle list are independent.
        if len(inputs)<14 or type(inputs[7]) is not int or not 2<=inputs[7]<=256:
            raise ValueError("expected gap, half-size xyz, start xyz, point count, points xyz, end xyz, boxes")
        gap, half, start, n = inputs[0],inputs[1:4],inputs[4:7],inputs[7]
        end_index = 8+3*n
        tail = inputs[end_index+3:]
        if (min(half)<=0 or gap<0 or len(inputs)<end_index+3 or len(tail)%6
                or len(tail)>6*256):
            raise ValueError("invalid envelope, point list or obstacle boxes")
        pts=[inputs[i:i+3] for i in range(8,end_index,3)]
        end=inputs[end_index:end_index+3]
        if pts[0]!=start or pts[-1]!=end:
            raise ValueError("route endpoints differ from independently specified terminals")
        boxes=[tail[i:i+6] for i in range(0,len(tail),6)]
        worst=None
        lengths=[]
        for j,(a,b) in enumerate(zip(pts,pts[1:]),1):
            if sum(x!=y for x,y in zip(a,b))!=1:
                raise ValueError(f"segment {j} must change exactly one coordinate")
            lengths.append(math.dist(a,b))
            envelope=([min(x,y)-r for x,y,r in zip(a,b,half)] +
                      [max(x,y)+r for x,y,r in zip(a,b,half)])
            for k,box in enumerate(boxes,1):
                margin=evaluate("clearance",[gap]+envelope+box)["residual"]
                if worst is None or margin<worst[0]:
                    worst=(margin,j,k)
        total=math.fsum(lengths)
        if not math.isfinite(total):
            raise ValueError("nonfinite route length")
        return {"passed":worst is None or worst[0]>=0, "length":total,
                "residual":worst[0] if worst else None, "obstacles":len(boxes),
                "nearest_segment":worst[1] if worst else None,
                "nearest_obstacle":worst[2] if worst else None}
    elif kind == "voltage_drop":
        # Resistive DC loop. Resistance includes the full return path.
        current, total_ohms, allowed_volts = inputs
        if min(current,total_ohms,allowed_volts) < 0:
            raise ValueError("use nonnegative magnitudes")
        value = current * total_ohms - allowed_volts
        passed = value <= 0
    elif kind == "limit":
        actual, low, high = inputs
        if low > high:
            raise ValueError("lower bound exceeds upper bound")
        value = min(actual-low,high-actual)
        passed = value >= 0
    elif kind == "cost":
        reported, tol, *terms = inputs
        if not terms or len(terms)%2 or tol < 0:
            raise ValueError("cost requires reported total, tolerance, quantity/price pairs")
        value = math.fsum(q*p for q,p in zip(terms[::2],terms[1::2])) - reported
        passed = abs(value) <= tol
    else:
        raise ValueError("unknown check")
    if not math.isfinite(value):
        raise ValueError("nonfinite output")
    return {"passed": passed, "residual": value}


def verify(rows):
    """Use stable labels so a later proposal cannot silently drop a failed constraint."""
    results={}
    for row in rows:
        label=row["name"].strip()
        origin=row["source"].strip()
        if not label or not origin or label in results or len(label)>120:
            raise ValueError("provide a unique name and a source for each check")
        results[label] = dict(kind=row["kind"], source=origin[:220],
                              **evaluate(row["kind"], row["inputs"]))
    return results


def improves(old, new):
    """Conservative dominance test. Never trade a failed check for a cheaper candidate."""
    if any(not r["passed"] for r in new["checks"].values()):
        return False
    if not old:
        return True
    if any(name not in new["checks"] or new["checks"][name]["kind"] != item["kind"]
           for name,item in old["checks"].items()):
        return False
    # Feasibility and independently traced requirements take priority over cost.
    if not set(old.get("coverage",())) <= set(new.get("coverage",())):
        return False
    a,b=old.get("summary",{}),new.get("summary",{})
    if any(b.get(k,0)<a.get(k,0) for k in
           ("requirements_linked","unique_citations","bindings","examples","observed_cases")):
        return False
    was,now=len(old.get("blockers",())),len(new.get("blockers",()))
    if now!=was:
        return now<was
    if new["warnings"] > old["warnings"]:
        return False
    if not old.get("metric"):
        return True
    if (old["metric"],old["direction"]) != (new["metric"],new["direction"]):
        return False
    # A wider check set must never hide a worse objective.
    if new["value"] == old["value"]:
        return (new["warnings"] < old["warnings"] or
                len(new["checks"]) > len(old["checks"]))
    return (new["value"] < old["value"] if old["direction"] == "min"
            else new["value"] > old["value"])
