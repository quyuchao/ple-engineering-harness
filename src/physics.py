"""Dimensioned screening calculations, with no default site parameters or design factors."""
import math

# Explicit units prevent accidental interpretation of e.g. pounds of mass as force.
UNITS = {
    "N":{"N":1,"kN":1000,"lbf":4.4482216152605},
    "N*m":{"N*m":1,"kN*m":1000},"m":{"m":1,"mm":0.001,"cm":0.01,"ft":0.3048},
    "m2":{"m2":1,"mm2":1e-6,"cm2":1e-4},"m3":{"m3":1,"L":.001},
    "s":{"s":1,"min":60,"h":3600},"kg/s":{"kg/s":1,"kg/h":1/3600},
    "m3/s":{"m3/s":1,"L/s":.001,"m3/h":1/3600},
    "m/s":{"m/s":1,"km/h":1/3.6,"mph":.44704},
    "kg/m3":{"kg/m3":1},"Pa":{"Pa":1,"kPa":1000,"MPa":1e6},
    "W":{"W":1,"kW":1000,"MW":1e6},"J/(kg*K)":{"J/(kg*K)":1,"kJ/(kg*K)":1000},
    "K":{"K":1,"delta_degC":1},"V":{"V":1,"kV":1000,"mV":.001},
    "A":{"A":1,"mA":.001},"ohm":{"ohm":1,"mohm":.001},
    "1":{"1":1,"%":.01}
}
# (inputs in canonical units, output, physical scope)
RULES = {
    "wind_q": ({"density":"kg/m3","speed":"m/s"},"Pa",
        "Dynamic pressure 0.5*rho*v^2 only. Use the prescribed wind standard for design pressure."),
    "resultant": ({"pressure":"Pa","area":"m2"},"N",
        "Uniform signed net pressure on the specified tributary area. Check directions separately."),
    "moment": ({"force":"N","lever":"m"},"N*m",
        "One signed force times perpendicular arm. Sum other contributions independently."),
    "capacity": ({"demand":"N","capacity":"N"},"1",
        "Magnitude ratio for one mode and one consistent design basis. Check each connection separately."),
    "mass_rate": ({"density":"kg/m3","area":"m2","velocity":"m/s"},"kg/s",
        "Uniform density and mean normal velocity. Reconcile branches and storage independently."),
    "storage_change": ({"inflow":"m3/s","outflow":"m3/s","duration":"s"},"m3",
        "Net volume change over a constant-rate interval. Include initial volume and limits separately."),
    "heat_rate": ({"mass_rate":"kg/s","cp":"J/(kg*K)","delta_t":"K"},"W",
        "Sensible heat only, constant specific heat, no phase change. Temperature difference only."),
    "pump_input": ({"flow":"m3/s","rise":"Pa","efficiency":"1"},"W",
        "Steady hydraulic power divided by total efficiency. Use an actual operating point."),
    "dc_drop": ({"current":"A","loop_resistance":"ohm"},"V",
        "Steady DC, full loop at applicable temperature. Not an AC or transient model."),
    "loss": ({"rms_current":"A","resistance":"ohm"},"W",
        "Resistive loss in the specified resistance only. Check thermal conditions separately."),
    "slope": ({"fall":"m","run":"m"},"1",
        "Signed fall divided by horizontal length. Check intermediate elevations and flow direction."),
    "clear_gap": ({"separation":"m","extent_a":"m","extent_b":"m","allowance":"m"},"m",
        "One-axis free gap after envelope extents and stated allowance. Verify 3D geometry separately.")
}


def number(value, unit, expected):
    if type(value) not in (int,float) or not math.isfinite(value):
        raise ValueError("expected a finite numeric quantity")
    if unit not in UNITS[expected]:
        raise ValueError(f"{unit} incompatible with {expected}. Allowed units {list(UNITS[expected])}")
    x=value*UNITS[expected][unit]
    if not math.isfinite(x):
        raise ValueError("conversion overflow")
    return x


def compute(law, q):
    for name in ("density","area","capacity","cp","duration","run","efficiency"):
        if name in q and q[name]<=0:
            raise ValueError(name+" must be positive")
    for name in ("speed","demand","flow","rise","mass_rate","rms_current","resistance",
                 "loop_resistance","inflow","outflow","separation","extent_a","extent_b","allowance"):
        if name in q and q[name]<0:
            raise ValueError(name+" must be nonnegative")
    if q.get("efficiency",1)>1:
        raise ValueError("efficiency exceeds unity")
    if law=="wind_q": return .5*q["density"]*q["speed"]**2
    if law=="resultant": return q["pressure"]*q["area"]
    if law=="moment": return q["force"]*q["lever"]
    if law=="capacity": return q["demand"]/q["capacity"]
    if law=="mass_rate": return q["density"]*q["area"]*q["velocity"]
    if law=="storage_change": return (q["inflow"]-q["outflow"])*q["duration"]
    if law=="heat_rate": return q["mass_rate"]*q["cp"]*q["delta_t"]
    if law=="pump_input": return q["flow"]*q["rise"]/q["efficiency"]
    if law=="dc_drop": return q["current"]*q["loop_resistance"]
    if law=="loss": return q["rms_current"]**2*q["resistance"]
    if law=="slope": return q["fall"]/q["run"]
    if law=="clear_gap": return q["separation"]-q["extent_a"]-q["extent_b"]-q["allowance"]
    raise ValueError("unknown law")


def describe(law):
    fields,unit,scope=RULES[law]
    return {"inputs":fields,"result_unit":unit,"scope":scope,
            "units":{k:list(UNITS[k]) for k in sorted(set(fields.values())|{unit})}}


def assess(law, quantities, comparison, threshold=None):
    fields,unit,scope=RULES[law]
    if comparison not in ("min","max","compute"):
        raise ValueError("comparison must be min, max or compute")
    if not isinstance(quantities,list) or len(quantities)>12:
        raise ValueError("provide a bounded quantity list")
    q={}
    for item in quantities:
        k=item["name"]
        if k in q or k not in fields:
            raise ValueError(f"duplicate or unknown quantity {k}, expected {list(fields)}")
        if not isinstance(item.get("source"),str) or not item["source"].strip():
            raise ValueError("each quantity needs a locator or explicit assumption")
        q[k]=number(item["value"],item["unit"],fields[k])
    missing=sorted(fields.keys()-q.keys())
    if missing or (comparison!="compute" and threshold is None):
        return {"status":"unknown","missing":missing+(
            ["threshold"] if threshold is None and comparison!="compute" else []),"scope":scope}
    value=compute(law,q)
    if not math.isfinite(value):
        raise ValueError("nonfinite physical result")
    r={"status":"computed","value":value,"unit":unit,"scope":scope}
    if comparison!="compute":
        limit=number(threshold["value"],threshold["unit"],unit)
        margin=(value-limit) if comparison=="min" else (limit-value)
        if not math.isfinite(margin):
            raise ValueError("nonfinite margin")
        r.update(status="pass" if margin>=0 else "fail",margin=margin,limit=limit)
    return r


class Cases:
    """Per-task checks. A saved file is not evidence that a new design still passes."""
    def __init__(self):
        self.rows={}
        self.revision=0

    def run(self, name, law, mode, basis, comparison, quantities, threshold=None):
        if (mode not in ("required","sensitivity") or not name.strip() or len(name)>100
                or not basis.strip() or len(basis)>400 or (name not in self.rows and len(self.rows)>=80)):
            raise ValueError("supply a stable case name, mode and traceable basis")
        if len(quantities)>12 or any(len(str(q.get("source","")))>400 for q in quantities):
            raise ValueError("keep each case and its source locators bounded")
        if mode=="required" and comparison=="compute":
            raise ValueError("required checks need a cited bound. Use sensitivity for exploration")
        prev=self.rows.get(name)
        if prev and prev["mode"]=="required":
            # Never leave a stale pass active after an invalid recheck.
            prev["status"]="unknown"
        result=assess(law,quantities,comparison,threshold)
        if prev and prev["mode"]=="required" and (
                mode!="required" or prev["law"]!=law or comparison!=prev["comparison"] or
                ("limit" in prev and prev["limit"]!=result.get("limit",prev["limit"]))):
            raise ValueError("cannot weaken or redefine a required check")
        if prev and "limit" in prev and mode=="required":
            result.setdefault("limit",prev["limit"])
        row=dict(result,law=law,mode=mode,basis=basis,comparison=comparison,
                 revision=self.revision,quantities=quantities)
        self.rows[name]=row
        return dict(result,mode=mode,review="Check input and threshold sources against the brief.")

    def outstanding(self):
        return {name:("recheck" if r["revision"]!=self.revision else r["status"])
                for name,r in self.rows.items() if r["mode"]=="required" and
                (r["revision"]!=self.revision or r["status"]!="pass")}
