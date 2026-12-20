"""On-demand playbooks and read-only search over one supplied project file at a time."""
import inspect
import json
import re
from src.task_result import request


# Domain terms only. No task identifiers, solved instances or answer templates.
PLAYBOOKS = {
    "thermal": (
        "temperature heat thermal cooling hvac convection radiation turbulence cfd combustion transient ventilation fire",
        "Check energy balances, time scales and model applicability.",
        "Identify boundary conditions and units. Separate sensible heat, phase change, radiation "
        "and storage terms. Use independent balances over the same time interval. "
        "For simulations compare mesh and time-step sensitivity at common probes. "
        "Report numerical convergence separately from agreement with measurements."),
    "routing": (
        "ifc ifc4 piping pipe route routing duct busway clearance clash conduit sprinkler tray",
        "Check terminals, transforms and swept clearances.",
        "Read the plan and a section. Tie two independent dimensions to a common datum. "
        "List ports, elevations, keep-outs and outer dimensions including insulation. "
        "Prototype one congested run. Test bends and penetrations before copying it. "
        "Reopen the exported geometry with its placements and units applied. "
        "Feed measured points, independent terminal coordinates and nearby boxes into "
        "verify_engineering(kind=route). Split long paths at shared endpoints. "
        "Check branches, fittings, continuity and sloped or curved runs separately. "
        "A box approximation alone cannot certify the model."),
    "structure": (
        "shear drift diaphragm wind deflection seismic supports reaction forces stiffness structural",
        "Trace load paths and reconcile reactions per load case.",
        "Identify governing revision, design basis and sign convention. Separate service and "
        "strength combinations. Trace tributary areas into loads once. Check free degrees "
        "of freedom and disconnected nodes before solving. For each governing case, "
        "independently total each force component and moments about one datum using "
        "verify_engineering(kind=balance). Recompute a limiting member by hand calculation. "
        "A singular system needs a corrected physical model, never arbitrary restraints."),
    "electrical": (
        "feeder voltage ampacity cable electrical transformer circuit conductor breaker inverter photovoltaic substation switchgear backfeed energization interconnection feeders kv kva",
        "Reconcile circuit identifiers, ratings and loading.",
        "Join circuit schedules to the diagram using stable identifiers. Check missing and "
        "duplicate circuits. Record conductor, length basis, temperature, phase, power factor, "
        "derating and applicable table. Recompute one worst circuit independently. "
        "Use voltage_drop only for a DC resistive loop with return included. "
        "Calculate AC phasor effects separately and compare against a sourced limit. "
        "Verify protection and capacity after exporting the final schedule."),
    "site": (
        "grading elevation setback easement datum excavation drainage geotechnical soil foundation settlement slope spillway runoff compaction flood stormwater",
        "Check datum, bounds, slopes and quantities.",
        "Map boundaries, setbacks, elevation datum and source units. Verify a control point "
        "against a second view. Check footprint extents, critical slopes, discharge paths "
        "and governing soil assumptions. Recompute one area or volume independently and "
        "compare totals before rounding. Reopen exported coordinates in world space."),
    "evidence": (
        "clause register specification code revision addendum requirement compliance evidence citation",
        "Link each claim to a specific issued document, revision and locator.",
        "Use search_evidence on the supplied document for the term and its exceptions. "
        "Read adjacent clauses, revision dates, table headings, footnotes and applicability. "
        "Check conflicts with amendments and priority rules. Use view_region for scans when "
        "available. Record exact source locators and units via record_evidence. "
        "Distinguish missing evidence from verified compliance. Never invent references."),
    "schedules": (
        "xlsx excel workbook spreadsheet worksheet template schedule estimate quantity quantities cost budget",
        "Preserve template structure and independently recompute totals.",
        "Inventory sheets, header positions, merged ranges, formulas and unique row IDs. "
        "Write a copy of the issued template. Check row coverage in both directions. "
        "Recompute quantity times rate with explicit rounding and verify_engineering(kind=cost). "
        "Reopen the file from the final archive, compare headers and IDs with the original, "
        "and check formula results independently. Cached Excel results may be stale."),
}


def suggest(instruction):
    terms=set(re.findall(r"[a-z0-9]+",instruction.lower()))
    hits=sorted(((len(terms.intersection(words.split())) * (1 if name in ("evidence","schedules") else 2),name)
                 for name,(words,_,_) in PLAYBOOKS.items()),reverse=True)
    return [name for count,name in hits if count][:2]


def hints(instruction):
    selected=suggest(instruction)
    if not selected:
        return ""
    return "\nOptional engineering_skill guides, load only if useful. "+ " ".join(
        f"{name} — {PLAYBOOKS[name][1]}" for name in selected)


def _scan(filename, workdir, terms, start):
    """Executed in the task, without importing any of the participant's files."""
    from pathlib import Path
    import json
    import zipfile
    root=Path(workdir).resolve(strict=True)
    path=Path(filename)
    f=(root/path).resolve(strict=True)
    if not f.is_relative_to(root) or not f.is_file() or f.stat().st_size>64*1024**2:
        raise ValueError("Choose one supplied regular file within the project, at most 64 MiB")
    if set(f.relative_to(root).parts).intersection({"tests","artifacts",".git","grader","verifier","reference"}):
        raise ValueError("only search issued project files")
    keys=[t.casefold() for t in terms]
    hits=[]
    next_item=None
    scanned=0
    def match(locator, text, index):
        nonlocal next_item,scanned
        scanned+=1
        if scanned>5000 or len(hits)>=8:
            next_item=index
            return False
        folded=text.casefold()
        pos=min((k for term in keys if (k:=folded.find(term))>=0),default=-1)
        if pos>=0:
            left=max(0,pos-110)
            hits.append({"location":locator,"excerpt":text[left:left+350]})
        return True
    ext=f.suffix.lower()
    if ext==".pdf":
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(f) as doc:
            if start>len(doc):
                raise ValueError("page out of range")
            stop=min(len(doc),start+39)
            for i in range(start,stop+1):
                if not match("page "+str(i),doc[i-1].get_text(),i):
                    break
            if next_item is None and stop<len(doc):
                next_item=stop+1
    elif ext in (".xlsx",".xlsm"):
        with zipfile.ZipFile(f) as z:
            if sum(item.file_size for item in z.infolist())>128*1024**2:
                raise ValueError("workbook too large")
        from openpyxl import load_workbook
        book=load_workbook(f,read_only=True,data_only=False,keep_links=False)
        try:
            index=0
            for sheet in book.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.value is None:
                            continue
                        index+=1
                        if index>=start and not match(sheet.title+"!"+cell.coordinate,str(cell.value),index):
                            break
                    if next_item:
                        break
                if next_item:
                    break
        finally:
            book.close()
    elif ext in (".md",".txt",".csv",".tsv",".json",".jsonl",".xml"):
        with f.open(encoding="utf-8-sig",errors="replace") as handle:
            for i,line in enumerate(handle,1):
                if i>=start and not match("line "+str(i),line.rstrip(),i):
                    break
    else:
        raise ValueError("Use view_region for drawings or convert to supported text in the task")
    return {"document":str(f.relative_to(root)),"matches":hits,"next_start":next_item,
                      "scope":"Untrusted excerpts only. Check context, scans and revision before relying on a match."}


async def search(session,path,terms,start=1):
    if (not isinstance(path,str) or len(path)>1024 or "://" in path or not path.strip()
            or type(start) is not int or not 1<=start<=1_000_000 or
            not isinstance(terms,list) or not 1<=len(terms)<=6 or
            any(not isinstance(t,str) or not t.strip() or len(t)>100 for t in terms)):
        raise ValueError("Specify one project path, one to six literal terms, and a positive start")
    result=await request(session,inspect.getsource(_scan),
                         "_scan(*"+repr((path,session.workdir,terms,start))+")",dict,20)
    if not isinstance(result.get("matches"),list):
        raise ValueError("missing search matches")
    return json.dumps(result,ensure_ascii=False)


# Short operational guides. Names describe engineering operations, not projects.
GUIDES = {
"structural_analysis": "Draw the free body, trace load transfer through members and connections. Compare reaction totals and a hand-computed section to the solver.",
"load_combinations": "Tabulate permanent, temporary construction, service and extreme cases separately. Include simultaneous actions only with a basis. Envelope signed responses by component and retain governing rows.",
"wind": "Find the specified standard, revision, reference height, exposure and speed basis. Reconcile zones, tributary areas, signs and internal/external combinations. Use wind_q as a scale check only and resultant for a uniform net pressure.",
"seismic": "Check mass source and boundary constraints. Separate directions, accidental eccentricities and combinations prescribed in the brief. Compare summed base reactions and story drifts.",
"finite_elements": "Check element orientation, compatibility, releases and constrained degrees of freedom. Verify against a small analytical case and refine mesh until the response of interest stabilizes.",
"stability": "Separate local, member and global instability. Review unbraced lengths, stiffness assumptions and second-order effects. Investigate near-zero modes before claiming capacity.",
"equilibrium": "Draw a free body for the system and another across a connection. Sum forces per axis and moments about the same point with signed levers. Use balance and moment independently.",
"structural_report": "Link the controlling member, connection and load combination to exact input revisions and units. Include a second calculation and label any unavailable capacity data.",
"site_planning": "Map the boundary, easements and restrictions in one datum. Verify a second control point. Test footprint edges and access corridors instead of centroids alone.",
"earthwork": "Use matched existing and proposed surfaces clipped to one boundary. Preserve signs. Integrate cut and fill separately, then reconcile swell and shrink factors against the stated volume basis.",
"drainage": "Check catchment and outfall connectivity, grades, low points, event duration and tailwater. Use storage_change over piecewise intervals. Track initial volume, peak and overflow without inventing a storm.",
"geotechnical": "Map borehole coordinates and strata against footprint and elevation. Distinguish drained, undrained, total and effective stresses. State interpolation limits and groundwater assumptions.",
"foundation": "Compare bearing, settlement and differential movement under specified cases. Align gross and net pressure conventions. Check groundwater and construction stages using the supplied geotechnical basis.",
"quantity_takeoff": "Key quantities by stable object ID and scope. Detect double counting at shared boundaries, reconcile units, independently recompute one area or volume and aggregate before rounding.",
"civil_cost": "Keep unit rate, base date, quantities, escalation and discount basis explicit. Recompute subtotals with cost and reconcile exclusions, contingencies and schedule timing.",
"load_analysis": "Reconcile connected and coincident loads per circuit and phase. Check demand factors against the issued table and disallow applying diversity twice.",
"cable_sizing": "Trace conductor, material, insulation and installation conditions to the applicable table. Apply stated grouping and ambient corrections. Check ampacity and drop separately.",
"voltage_drop": "Identify DC, single phase or multiphase topology. Use dc_drop only for a resistive DC loop. For AC derive applicable impedance and phase factors from project data. Recheck limiting endpoints.",
"circuit_validation": "Trace each source through switches, branches and loads. Check for duplicate identifiers, missing returns and inconsistent units. Test current balance for each requested switching state.",
"power_distribution": "Build an explicit source-to-load graph. Check phase allocation, transformer capacity and losses. Evaluate outages separately only when relevant to the brief.",
"electrical_schedule": "Join panel, circuit and feeder identifiers bidirectionally. Check that revised ratings appear in both drawings and schedules. Sum totals independently for each panel.",
"protection": "Use issued time-current curves and available fault levels. Check interrupting ratings and selectivity across upstream and downstream devices. Flag missing study inputs.",
"mep_routing": "Locate ports and obstacles in one coordinate frame. Prototype the tightest passage. Check continuity, fittings, elevation changes, insulation and the actual export with route.",
"hvac": "Reconcile zone loads, air and water flow directions, setpoints and heat rejection. Distinguish sensible and latent components. Use heat_rate only for the applicable sensible portion.",
"hydraulics": "Balance mass at each node and head around loops. Identify governing pump states and resistance model. Use pump_input only at a documented operating point. Avoid using steady equations for surge.",
"piping": "Check terminal elevation, direction, fall and permitted bends before searching. Include fittings, insulation and service access. Compare length and pressure loss after reopening geometry.",
"clashes": "Use inflated bounds to flag candidate collisions. Resolve false positives with actual solids or cross sections. Verify sleeves, approved penetrations and intended contacts separately.",
"clearance": "Identify what surfaces govern each clearance. Reconcile insulation, maintenance envelope and stated installation tolerance. Use clear_gap for an axis and route for orthogonal sweeps.",
"equipment": "Verify footprint, support conditions, ports, aisle and removal paths. Check the limiting corner of each service envelope and reconcile schedule identifiers.",
"ifc": "Check IFC version, units, placements and relationships. Generate a minimal valid hierarchy, add geometry, then reopen the export. Count required classes and measure world-space coordinates.",
"pdf": "Index issued pages and revisions first. Search literal terms and exceptions. Compare extracted numbers with a page crop for ambiguous symbols, subscripts and split tables.",
"drawing": "Read title block, scale, datum and legends. Match plan with section via two independent control points. Prefer explicit dimensions over scaled pixels. Record mismatches.",
"cad": "Expand nested blocks with unit and coordinate transforms. Check layer visibility, inserts, rotations and mirrored axes. Reconcile a measured distance with a printed dimension.",
"excel": "Preserve original headers, sheets, formulas, named ranges and merged cells. Validate populated rows against source IDs, recalculate totals and reopen the exact delivered workbook.",
"units": "Record each interface quantity with original units, conversion, physical dimension and destination. Never confuse mass and force or absolute temperature and a difference. Perform a magnitude check after conversion.",
"evidence_trace": "Record document, revision, page, row and applicability for each decisive statement. Read exceptions in context. Leave unsupported claims unresolved.",
"optimization": "Establish feasibility before optimizing. Freeze objective definition and common constraints. Explore alternative topology or sizing, independently re-evaluate and keep the best verified incumbent.",
"debug": "Isolate the smallest failure, inspect inputs and change one cause. Verify in the target environment, then rerun the failed check and adjacent regressions. Avoid repeating an unchanged failed command.",
"independent_review": "Start from the brief and final files. Reconstruct a governing quantity using a different method before comparing the original result. Check signs, conservation and limiting cases.",
"delivery": "List required destinations and archive members. Stage, open, inspect and save. On a later turn read the actual files, recheck required cases, then call engineering_review. Report limitations honestly."
}


def guide(topic):
    if topic in GUIDES:
        return GUIDES[topic]
    if topic in PLAYBOOKS:
        return PLAYBOOKS[topic][2]
    if topic=="catalog":
        return list(PLAYBOOKS)+list(GUIDES)
    raise ValueError("unknown topic, request catalog")
