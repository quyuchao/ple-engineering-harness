"""V3 delivery checks. The same function runs in task Python and in the notebook."""
import inspect
import json
import posixpath
import re

import taskbridge
from src.task_result import request


def audit_workbooks(path, project, model=None, summary=None, display_name=None):
    """Read final bytes; compare with issued templates and independently check evidence."""
    import io
    import math
    import re
    import zipfile
    from pathlib import Path
    from xml.etree import ElementTree as ET
    from collections import defaultdict

    project = Path(project).resolve()
    templates = {}
    for directory in ("templates", "Templates", "template"):
        folder = project / directory
        if folder.is_dir() and not folder.is_symlink():
            for x in folder.glob("*.xlsx"):
                if x.is_file() and not x.is_symlink():
                    name = re.sub(r"(?i)(?:[_ -]template$|^template[_ -])", "", x.stem)
                    templates[name.casefold()] = x

    def tables(stream):
        """Parse string, inline and numeric cells with their actual worksheet coordinates."""
        import posixpath
        from itertools import islice
        with zipfile.ZipFile(stream) as z:
            paths = {entry.attrib["Id"]: entry.attrib.get("Target", "")
                     for entry in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            def text(node):
                return "".join(
                    t.text or "" for t in node.findall(".//{*}t"))
            shared = []
            if "xl/sharedStrings.xml" in z.namelist():
                shared = [text(x) for x in ET.fromstring(z.read("xl/sharedStrings.xml"))]
            for sheet in ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet"):
                rel = next(v for k,v in sheet.attrib.items() if k.endswith("}id"))
                entry = posixpath.normpath(posixpath.join("xl", paths[rel])).lstrip("/")
                if "worksheets/" not in entry:
                    continue
                if z.getinfo(entry).file_size > 24 * 1024**2:
                    raise ValueError("sheet too large for bounded inspection")
                records = {}
                xml = ET.fromstring(z.read(entry))
                sheet_rows=xml.findall(".//{*}sheetData/{*}row")
                if len(sheet_rows)>5000:
                    issue("inspection truncated",sheet.get("name","?")+" exceeds 5000 rows")
                for row in islice(sheet_rows, 5000):
                    cells = {}
                    for cell in row.findall("{*}c"):
                        idx = 0
                        for ch in re.match("[A-Z]+",cell.get("r", "A1")).group():
                            idx = 26*idx + ord(ch)-64
                        kind = cell.get("t","n")
                        raw = cell.findtext("{*}v") or ""
                        if kind == "inlineStr":
                            raw = text(cell)
                        elif kind == "s" and raw:
                            raw = shared[int(raw)]
                        elif kind == "e":
                            raw = "#ERROR:" + raw
                        elif not raw and cell.find("{*}f") is not None:
                            raw = "=UNCOMPUTED"
                        if raw.strip():
                            cells[idx] = raw.strip()
                    if cells:
                        records[int(row.get("r", "1"))] = cells
                yield sheet.get("name"), records

    issues = defaultdict(list)
    counts = defaultdict(int)
    def issue(group, desc):
        issues[group].append(desc)

    def norm(s):
        return " ".join(str(s).casefold().split())

    def doc_key(s):
        # Treat spaces, punctuation and OCR separators alike; retain revision numbers.
        return "".join(ch for ch in norm(s) if ch.isalnum())

    sources = defaultdict(set)
    for folder in ("project", "library", "inputs", "input", "documents", "references"):
        directory = project / folder
        if not directory.is_dir() or directory.is_symlink():
            continue
        for p in directory.rglob("*"):
            if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(directory):
                for key in {p.name, p.stem, p.relative_to(project).as_posix()}:
                    sources[doc_key(key)].add(p)

    def names_near(label):
        # Suggestions are never counted as matched evidence.
        from difflib import get_close_matches
        key=doc_key(label)
        if not key or len(key)>200:
            return ""
        matches=get_close_matches(key,sources.keys(),n=2,cutoff=.52)
        options=sorted({p.name for k in matches for p in sources[k]})[:2]
        return ("; inspect "+", ".join(options)[:145]) if options else ""

    cache = {}
    def evidence_text(p):
        if p not in cache:
            body = ""
            try:
                ext = p.suffix.lower()
                if p.stat().st_size > 32*1024**2:
                    return ""
                if ext in (".txt",".md",".csv",".xml"):
                    body = p.read_text(encoding="utf-8", errors="replace")
                elif ext == ".pdf":
                    try:
                        import pymupdf as fitz
                    except ImportError:
                        import fitz
                    with fitz.open(p) as pdf:
                        body = "\n".join(page.get_text() for page in pdf)
                elif ext == ".dxf":
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                    body = " ".join(v for k,v in zip(lines[::2],lines[1::2]) if k.strip() in ("1","3"))
                elif ext == ".docx":
                    with zipfile.ZipFile(p) as doc:
                        body = " ".join(x.text or "" for x in
                            ET.fromstring(doc.read("word/document.xml")).findall(".//{*}t"))
                elif ext == ".xlsx":
                    body = "\n".join(sheet + " " + " ".join(v for row in rows.values() for v in row.values())
                                     for sheet, rows in tables(p))
            except (ImportError, OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile, ET.ParseError):
                body = ""
            cache[p] = norm(body[:4000000])
        return cache[p]

    verified=set()
    citations=set()
    scenario_sets={}
    empty_results={}
    summaries=[]
    details=[]
    model=model or {}
    index={}
    pending=re.compile(r"(?i)\b(?:interim baseline|pending (?:full |final )?(?:\w+ )?(?:run|analysis|solve|calculation)|"
                       r"(?:carry|contain|using|remain)\b[^\n]{0,55}\bplaceholders?\b|results? (?:pending|not computed))\b")

    def check_register(row, loc):
        counts["rows"]+=1
        doc, clause = row["document"], row["clause"]
        if not doc.strip() or not clause.strip() or not row["requirement"].strip():
            issue("incomplete citation",loc)
            return
        files = sources.get(doc_key(doc), set())
        if len(files) != 1:
            hint=names_near(doc) if len(issues["source unresolved"])<4 else ""
            issue("source unresolved",loc+" "+doc[:62]+hint)
            return
        original = next(iter(files))
        if re.search(r"(?i)superseded|obsolete|withdrawn", original.relative_to(project).as_posix()):
            issue("obsolete revision", loc+" "+doc[:62])
            return
        body = evidence_text(original)
        if not body:
            issue("manual evidence needed", loc+" "+doc[:50])
            return
        parts=[x.strip(" §") for x in re.split("[;,]",norm(clause)) if x.strip(" §")]
        if not parts or len(parts)>32 or any(len(x)>200 for x in parts):
            issue("clause unresolved",loc+" "+clause[:60])
            return
        nearby=[]
        for part in parts:
            from itertools import islice
            found=list(islice(re.finditer(r"(?<![\w.])"+re.escape(part)+r"(?!\w|\.\d)",body),12))
            if not found:
                issue("clause unresolved",loc+" "+part[:60])
                return
            nearby.extend(body[x.end():x.end()+400] for x in found[:12])
        counts["located"]+=1
        # Proximity is only a screening check. Never infer a governing clause from a number alone.
        raw=row.get("value","")
        unit=norm(row.get("units") or row.get("unit",""))
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?",raw):
            matches=[piece for piece in nearby if any(
                math.isclose(float(hit),float(raw),rel_tol=1e-9,abs_tol=1e-10)
                for hit in re.findall(r"(?<![\w.+-])[-+]?\d+(?:\.\d+)?(?![\w.]|\.\d)",piece))]
            if not matches or (unit and unit not in ("-","1","n/a") and not any(
                    re.search(r"(?<![a-z])"+re.escape(unit)+r"(?![a-z])",piece) for piece in matches)):
                issue("value or unit unconfirmed",loc+" "+raw[:35]+" "+unit[:16])
                return
        counts["screened"]+=1
        for part in parts:
            citations.add((original,part))

    def number(value):
        try:
            x=float(value)
            return x if math.isfinite(x) else None
        except (TypeError,ValueError,OverflowError):
            return None

    def inspect_results(filename,sheet,labels,data):
        case_cols=[i for i,k in labels.items() if k in
                   ("scenario","scenario_id","load_case","loadcase","case_id","case","operating_case")]
        outputs=[i for i,k in labels.items() if re.search(
            r"(?:^|_)(?:load|shear|reaction|force|moment|deflection|displacement|drift|stress|"
            r"velocity|loss|pressure|result|demand|elements|flow|power|response|torque|settlement)(?:_|$)",k)]
        rows=[r for i,r in data.items() if i>1]
        title=filename+"/"+sheet
        if case_cols and outputs and rows:
            cases={row.get(case_cols[0],"") for row in rows}
            if "" in cases:
                issue("unnamed result case",title)
            scenario_sets[title]=cases-{""}
        if not outputs or not rows or not (case_cols or any(
                x in labels.values() for x in ("level","mesh_size","iteration","mesh_level"))):
            return
        values=[number(r.get(k)) for r in rows for k in outputs]
        counts["result_cells"]+=len(values)
        if None in values:
            issue("missing result values",f"{title} ({values.count(None)} of {len(values)})")
        if len(values)>=3 and all(x==0 for x in values):
            empty_results[title]=len(values)
        if any(v=="=UNCOMPUTED" for r in rows for v in r.values()):
            issue("uncalculated formulas",title)

    def workbook(filename, stream):
        target = Path(filename).stem.casefold()
        template = templates.get(target)
        actual = dict(tables(stream))
        if model.get("links"):
            index[filename]=actual
        expected = dict(tables(template)) if template else {}
        for sheet, data in expected.items():
            prefix = filename + "/" + sheet
            if sheet not in actual:
                issue("sheet missing",prefix)
                continue
            header = data.get(1,{})
            if len(header) < 2 or not all(isinstance(x,str) for x in header.values()):
                continue
            first = actual[sheet].get(1,{})
            wrong = [value for col,value in header.items() if first.get(col)!=value]
            if wrong:
                issue("header mismatch",prefix+" row 1: "+", ".join(wrong)[:130])
            if not any(i>1 for i in actual[sheet]):
                issue("no data",prefix)
        for sheet, data in actual.items():
            header = expected.get(sheet,{}).get(1) or data.get(1,{})
            labels = {k:norm(v).replace(" ","_") for k,v in header.items()}
            columns = set(labels.values())
            register = {"document","clause","requirement"} <= columns
            money = next((x for x in sorted(columns) if re.fullmatch(r"total(?:_cost)?(?:_[a-z]{3})?",x)),None)
            rate = next((x for x in sorted(columns) if re.fullmatch(r"unit_(?:cost|price)(?:_[a-z]{3})?",x)),None)
            inspect_results(filename,sheet,labels,data)
            if any(pending.search(value[:400]) for row in data.values() for value in row.values()):
                issue("unfinished results",filename+"/"+sheet)
            if "cost_usd" in columns and "quantity" not in columns:
                col=next(k for k,label in labels.items() if label=="cost_usd")
                amounts=[number(r.get(col)) for i,r in data.items() if i>1]
                if amounts and None not in amounts:
                    details.append((sheet,math.fsum(amounts)))
            values, totals = [], []
            for num, cells in data.items():
                if num==1:
                    continue
                row = {name:cells.get(k,"") for k,name in labels.items()}
                loc = sheet+"!"+str(num)
                if any(re.fullmatch(r"(?i)[+-]?(nan|inf|infinity)|#ERROR:.*",v) for v in cells.values()):
                    issue("invalid number or Excel error",loc)
                if register:
                    check_register(row, loc)
                if rate and money and "quantity" in columns and row.get(money):
                    try:
                        amount = float(row[money])
                        if row["quantity"] and row[rate]:
                            product = float(row["quantity"])*float(row[rate])
                            if not math.isclose(product,amount,rel_tol=1e-7,abs_tol=.51):
                                issue("line arithmetic",loc+" %.3f vs %.3f"%(product,amount))
                            values.append(amount)
                            summaries.append((norm(row.get("item","")),loc,amount))
                        elif re.match(r"(?i)^(?:grand )?total\b",cells.get(1,"")):
                            totals.append(amount)
                    except ValueError:
                        issue("unverifiable cost",loc)
            if len(totals)==1 and values and abs(math.fsum(values)-totals[0]) > max(.51,len(values)*.51):
                issue("total arithmetic",sheet+" %.3f vs %.3f"%(math.fsum(values),totals[0]))

    path = Path(path)
    archive_members=set()
    text_files={}
    if path.suffix.lower()==".xlsx":
        workbook(display_name or path.name,path)
        archive_members.add(display_name or path.name)
    elif path.suffix.lower()==".zip":
        with zipfile.ZipFile(path) as z:
            archive_members=set(z.namelist())
            for name in sorted(archive_members):
                ext=Path(name).suffix.lower()
                if ext==".xlsx":
                    workbook(name,io.BytesIO(z.read(name)))
                elif ext in (".txt",".md",".csv",".json",".dxf",".pdf"):
                    if z.getinfo(name).file_size>8*1024**2:
                        continue
                    if ext==".pdf":
                        if not any(b["member"]==name for b in model.get("links",[])):
                            continue
                        try:
                            try:
                                import pymupdf as fitz
                            except ImportError:
                                import fitz
                            with fitz.open(stream=z.read(name),filetype="pdf") as pdf:
                                text_files[name]="\n".join(page.get_text() for page in pdf)
                        except (ImportError,RuntimeError,ValueError):
                            issue("unreadable bound PDF",name)
                        continue
                    text_files[name]=z.read(name).decode("utf-8-sig",errors="replace")
                    if ext in (".md",".txt") and pending.search(text_files[name]):
                        issue("unfinished results",name)
    elif path.suffix.lower() in (".md",".txt",".csv",".json",".dxf"):
        name=display_name or path.name
        archive_members.add(name)
        if path.stat().st_size<=8*1024**2:
            text_files[name]=path.read_text(encoding="utf-8-sig",errors="replace")
            if path.suffix.lower() in (".md",".txt") and pending.search(text_files[name]):
                issue("unfinished results",name)
    elif not model:
        return []

    # Compare sources declared before solving with the actual rows in delivered registers.
    for name in model.get("required",[]):
        ref=model.get("sources",{}).get(name)
        if not ref:
            issue("requirement without citation",name)
            continue
        files=sources.get(doc_key(ref["document"]),set())
        if len(files)!=1:
            issue("requirement source unresolved",name)
            continue
        f=next(iter(files))
        revision=doc_key(ref["revision"])
        if not revision or (revision not in doc_key(f.name) and
                revision not in doc_key(evidence_text(f)[:3000])):
            issue("revision unresolved",name)
            continue
        if (f,norm(ref["clause"]).strip(" §")) not in citations:
            issue("requirement not linked to register",name)
        else:
            verified.add(name)
    counts["unique_citations"]=len(citations)
    counts["requirements"]=len(model.get("required",[]))
    counts["requirements_linked"]=len(verified)

    # Compare only like-named schedules. Ambiguous scope requires review.
    for title,total in details:
        key=re.sub(r"(?i)(?:schedule|details?|items?|zones?)$","",title).lower()
        matches=[(loc,n) for label,loc,n in summaries if len(key)>=4 and
                 re.search(r"\b"+re.escape(key)+r"\b",label)]
        if len(matches)==1 and not math.isclose(matches[0][1],total,rel_tol=1e-7,abs_tol=.51):
            issue("detail total mismatch",f"{title} {total:.2f} vs {matches[0][0]} {matches[0][1]:.2f}")
    if scenario_sets:
        expected=set(model.get("cases",[]))
        union=set.union(*scenario_sets.values())
        for title,cases in scenario_sets.items():
            missing=(expected or union)-cases
            if missing:
                issue("planned cases absent" if expected else "scenario coverage differs",
                      title+" "+str(sorted(missing)[:12]))
        counts["observed_cases"]=len(union)
    for title,n in empty_results.items():
        if title in model.get("zero_notes",{}):
            issue("zero rationale requires review",title+" "+model["zero_notes"][title][:100])
        else:
            issue("all-zero result block",f"{title} ({n} values)")
    counts["zero_cells_in_blocks"]=sum(empty_results.values())
    counts["zero_blocks"]=len(empty_results)
    counts["bindings"]=len(model.get("links",[]))
    counts["examples"]=len(model.get("examples",{}))
    counts["planned_cases"]=len(model.get("cases",[]))
    for b in model.get("links",[]):
        member,loc=b["member"],b["locator"]
        try:
            if member not in archive_members:
                raise ValueError("missing file")
            ext=Path(member).suffix.lower()
            if ext==".xlsx":
                sheet,cell=loc.rsplit("!",1)
                col,row=re.fullmatch(r"([A-Z]+)([1-9]\d*)",cell).groups()
                idx=0
                for ch in col:
                    idx=26*idx+ord(ch)-64
                x=index[member][sheet][int(row)][idx]
            elif ext==".json":
                import json
                obj=json.loads(text_files[member])
                for k in loc.split("."):
                    obj=obj[int(k)] if isinstance(obj,list) else obj[k]
                if type(obj) not in (int,float):
                    raise ValueError("expected a number")
                x=obj
            elif ext==".csv":
                import csv
                from itertools import islice
                row,col=map(int,loc.split(","))
                if min(row,col)<1:
                    raise ValueError("one-based CSV coordinates")
                x=next(islice(csv.reader(io.StringIO(text_files[member])),row-1,row))[col-1]
            else:
                hits=re.findall(r"(?m)^\s*"+re.escape(loc)+r"\s*[:=]\s*([-+]?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?)(?=\s|$)",text_files[member])
                if len(hits)!=1:
                    raise ValueError("expected one labelled number")
                x=hits[0]
            observed=number(x)
            if observed is None or abs(observed-b["value"])>b["atol"]:
                issue("binding mismatch",f"{member} {loc} got {observed}, expected {b['value']}")
        except (KeyError,IndexError,TypeError,ValueError,AttributeError,StopIteration,OverflowError):
            issue("binding unresolved",member+" "+loc)
    provisional={"unfinished results","requirement without citation","requirement source unresolved",
                 "revision unresolved","requirement not linked to register","planned cases absent",
                 "unnamed result case","incomplete citation","inspection truncated"}
    if len(empty_results)>=2 and scenario_sets and all(k in empty_results for k in scenario_sets):
        provisional.add("all-zero result block")
    if model.get("cases"):
        provisional.update(("missing result values","uncalculated formulas"))
    review = {"manual evidence needed","clause unresolved","source unresolved","unverifiable cost",
              "line arithmetic","value or unit unconfirmed","all-zero result block",
              "zero rationale requires review","scenario coverage differs","missing result values",
              "uncalculated formulas","detail total mismatch"}
    reports=[]
    for group,details in issues.items():
        level="INCOMPLETE" if group in provisional else ("REVIEW" if group in review else "ERROR")
        reports.append(f"{level} {group} ({len(details)}): "+"; ".join(details[:4]))
    if summary is not None:
        summary.update(counts)
    return sorted(reports)


def check_file(path, members=(), candidate=None, project=None, warnings=None, model=None, summary=None, display_name=None):
    """Read-only by default. Publish only a validated, same-format candidate."""
    import ast
    import io
    import json
    import os
    import shutil
    import tempfile
    import zipfile
    from pathlib import Path
    from xml.etree import ElementTree as ET

    def verify(name, stream, size, required=()):
        if not 0 < size <= 95 * 1024**2:
            raise ValueError("empty or oversized file")
        ext = Path(name).suffix.lower()
        office = {".xlsx": "xl/workbook.xml", ".docx": "word/document.xml",
                  ".pptx": "ppt/presentation.xml"}
        if ext in office or ext == ".zip":
            with zipfile.ZipFile(stream) as archive:
                files = [f for f in archive.infolist() if not f.is_dir()]
                names = {f.filename for f in files}
                if not files or len(names) != len(files) or len(files) > 4000:
                    raise ValueError("empty, duplicate or excessive archive entries")
                if sum(f.file_size for f in files) > 192 * 1024**2:
                    raise ValueError("expanded archive too large to audit")
                if any(n.startswith("/") or ".." in n.split("/") for n in names):
                    raise ValueError("invalid archive path")
                if archive.testzip():
                    raise ValueError("CRC error")
                if ext in office:
                    ET.fromstring(archive.read(office[ext]))
                    ET.fromstring(archive.read("[Content_Types].xml"))
                    if ext == ".xlsx":
                        sheets = [n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
                        if not any(re.search(rb"<(?:\w+:)?(?:v|f|t)\b[^>]*>[^<]+", archive.read(n)) for n in sheets):
                            raise ValueError("workbook has no populated cells")
                else:
                    absent = set(required) - names
                    if absent:
                        raise ValueError("missing members: " + str(sorted(absent))[:400])
                    if not any(f.file_size for f in files):
                        raise ValueError("all members empty")
                    for f in files:
                        if f.filename in required and not f.file_size:
                            raise ValueError("empty required member: " + f.filename)
                        if Path(f.filename).suffix.lower() in (*office, ".pdf", ".json", ".py", ".ifc"):
                            verify(f.filename, io.BytesIO(archive.read(f)), f.file_size)
        elif ext == ".pdf":
            if b"%PDF-" not in stream.read(1024):
                raise ValueError("missing PDF header")
            stream.seek(max(0, size - 2048))
            if b"%%EOF" not in stream.read():
                raise ValueError("incomplete PDF")
        elif ext == ".ifc":
            if b"ISO-10303-21;" not in stream.read(1024):
                raise ValueError("missing IFC header")
            stream.seek(max(0, size - 2048))
            if b"END-ISO-10303-21;" not in stream.read():
                raise ValueError("incomplete IFC")
        elif ext == ".json":
            json.load(stream)
        elif ext == ".py":
            tree = ast.parse(stream.read(),filename=name)
            compile(tree,name,"exec")
            if not tree.body or all(isinstance(s,ast.Expr) and isinstance(s.value,ast.Constant)
                                    for s in tree.body):
                raise ValueError("empty script")
            # Only reject long verbatim cycles of top-level constant assignments.
            # Repeated operations with side effects are not equivalent.
            run=[]
            for node in tree.body:
                if (not isinstance(node,ast.Assign) or len(node.targets)!=1
                        or not isinstance(node.targets[0],ast.Name)
                        or not isinstance(node.value,ast.Constant)):
                    run.clear()
                    continue
                run.append((node.targets[0].id,node.value.value))
                if len(run)>72:
                    run.pop(0)
                if len(run)>=12:
                    for width in range(1,min(12,len(run)//6)+1):
                        count=max(6,(12+width-1)//width)
                        if run[-width*count:]==run[-width:]*count:
                            raise ValueError(f"repeated constant assignments near line {node.lineno}, "
                                             "possible truncated generation. Rebuild using loops.")
        elif ext in (".txt", ".md", ".csv") and not stream.read().strip():
            raise ValueError("blank text")

    import re
    target = Path(path)
    source = Path(candidate) if candidate else target
    if project is None:
        project = target.parent
        if project.name.lower() in ("output","outputs","submission","deliverables"):
            project = project.parent

    def review_staged(file):
        if not model and target.suffix.lower() not in (".zip",".xlsx",".txt",".md"):
            return
        issues = audit_workbooks(file,project,model,summary,display_name or target.name)
        if candidate and warnings is None and any(s.startswith("INCOMPLETE ") for s in issues):
            raise ValueError("incomplete engineering results: "+" | ".join(issues)[:1000])
        if any(reason.startswith("ERROR") for reason in issues):
            raise ValueError(" | ".join(issues)[:1250])
        if warnings is not None:
            warnings.extend(issues)
    if target.is_symlink() or source.is_symlink() or not source.is_file():
        raise ValueError("missing regular file or symbolic link")
    if candidate:
        if source.suffix.lower() != target.suffix.lower():
            raise ValueError("candidate extension differs")
        # Stage within the target directory so replacement is atomic even across mounts.
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=target.suffix, delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            with source.open("rb") as inp, staged.open("wb") as out:
                if source.stat().st_size > 95 * 1024**2:
                    raise ValueError("candidate too large")
                shutil.copyfileobj(inp, out)
            with staged.open("rb") as f:
                verify(target.name, f, staged.stat().st_size, members)
            review_staged(staged)
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    else:
        with source.open("rb") as f:
            verify(target.name, f, source.stat().st_size, members)
        review_staged(source)
    return target.stat().st_size


def compare_values(rows):
    """Cross-check independent results in one dimension per pair."""
    import math
    scales = {"m": ("length", 1), "mm": ("length", .001), "ft": ("length", .3048),
              "in": ("length", .0254), "cm": ("length", .01),
              "N": ("force", 1), "kN": ("force", 1000), "lbf": ("force", 4.44822161526),
              "Pa": ("pressure", 1), "kPa": ("pressure", 1000), "MPa": ("pressure", 1e6),
              "W": ("power", 1), "kW": ("power", 1000), "MW": ("power", 1e6),
              "V": ("voltage", 1), "kV": ("voltage", 1000),
              "A": ("current", 1), "mA": ("current", .001), "1": ("ratio", 1), "%": ("ratio", .01)}
    out = []
    for row in rows:
        u, v = row["unit"], row["check_unit"]
        a, b = scales[u], scales[v]
        x = float(row["value"]) * a[1]
        y = float(row["independent"]) * b[1]
        tol = float(row["abs_tol"]) * a[1]
        if a[0] != b[0] or tol < 0 or not all(map(math.isfinite, [x, y, tol])):
            raise ValueError("incompatible units, invalid tolerance or nonfinite value")
        out.append({"name": row["name"], "delta": (x-y)/a[1], "unit": u,
                    "pass": math.isclose(x, y, abs_tol=tol, rel_tol=1e-12)})
    return out


class Review:
    def __init__(self, session, steps, token_cap):
        self.session = session
        self.steps, self.token_cap = steps, token_cap
        self.start = session.time_left()
        self.tokens = 0
        self.repairs = 0
        self.targets = {}
        self.pending = set()
        self.verified = False
        self.next_check = 0.15
        self.contracts = {}
        self.last_issues = []
        self.last_warning = None
        self.last_notice = None
        # Infer only explicit file destinations, never a catalog of dev task paths.
        pattern = r"(?:write|create|save|deliver|submit|export|return)\b[^.\n`]{0,70}`([^`\n]+\.[a-zA-Z0-9]{1,8})`"
        paths = [p for p in re.findall(pattern,session.instruction,re.I)[:12]
                 if len(p) <= 2048 and "\0" not in p]
        absolute = {self.resolve(p) for p in paths if posixpath.isabs(p)}
        for p in paths:
            # A brief may repeat an absolute destination as a project-relative path.
            matches = [x for x in absolute if x.endswith("/"+posixpath.normpath(p))]
            if not posixpath.isabs(p) and len(matches)==1:
                continue
            self.targets[self.resolve(p)] = []

    def resolve(self, path):
        if not isinstance(path, str) or not path.strip() or "\0" in path or len(path) > 2048:
            raise ValueError("expected an explicit file path")
        if re.match(r"^[A-Za-z]:/", self.session.workdir) and re.match(r"^[A-Za-z]:/", path):
            return posixpath.normpath(path)
        if not posixpath.isabs(path):
            aliases = [x for x in self.targets if x.endswith("/"+posixpath.normpath(path))]
            if len(aliases)==1:
                return aliases[0]
        return posixpath.normpath(posixpath.join(self.session.workdir, path))

    def fraction(self, step):
        left = self.session.time_left()
        time_part = 1 - left/self.start if self.start and left is not None else 0
        return max(step/max(1, self.steps), time_part,
                   self.tokens/self.token_cap if self.token_cap else 0)

    async def files(self, candidate=None, target=None):
        if not self.targets:
            return []
        jobs = [(p,m,candidate if p==target else None,self.contracts.get(p))
                for p,m in self.targets.items()]
        program = inspect.getsource(audit_workbooks) + "\n" + inspect.getsource(check_file) + "\nimport json\njobs=" + repr(jobs) + """
errors = []
from pathlib import Path
import hashlib
for p, m, c, contract in jobs:
    try:
        model=None
        if contract and not c:
            if contract.get("record"):
                record=Path(contract["record"])
                if record.is_symlink() or record.stat().st_size>8*1024**2:
                    raise ValueError("invalid engineering record")
                payload=record.read_bytes()
                if hashlib.sha256(payload).hexdigest()!=contract["record_hash"]:
                    raise ValueError("engineering record changed after publication")
                model=json.loads(payload)
            if Path(p).is_symlink() or not Path(p).is_file() or Path(p).stat().st_size>95*1024**2:
                raise ValueError("invalid protected file")
            with open(p,"rb") as stream:
                h=hashlib.sha256()
                for block in iter(lambda:stream.read(1048576),b""):
                    h.update(block)
                if h.hexdigest()!=contract["sha"]:
                    raise ValueError("delivered bytes changed, use build_delivery to update")
        check_file(p, m, c, warnings=errors, model=model)
    except Exception as exc:
        errors.append(p + ': ' + str(exc)[:1250])
"""
        try:
            errors=await request(self.session,program,"errors",list)
            if not all(isinstance(x,str) and x for x in errors):
                raise ValueError("invalid finding")
            return errors
        except ValueError as exc:
            return ["File audit unavailable. "+str(exc)[:250]]

    async def audit(self, **args):
        for item in args.get("files", []):
            p = self.resolve(item["path"])
            members = item.get("members", [])
            if not isinstance(members, list) or not all(isinstance(n, str) for n in members):
                raise ValueError("members must be a list of exact names")
            if members or p not in self.targets:
                self.targets[p] = members
        rows = args.get("checks", [])
        comparisons = compare_values(rows)
        for result in comparisons:
            if result["pass"]:
                self.pending.discard(result["name"])
            else:
                self.pending.add(result["name"])
        candidate = args.get("candidate")
        target = self.resolve(args["target"]) if candidate else None
        if candidate and target not in self.targets:
            raise ValueError("register the intended final path first")
        if candidate and self.pending:
            return "Not published. Repair mismatches: " + str(sorted(self.pending))
        errors = await self.files(self.resolve(candidate) if candidate else None, target)
        self.verified = not (errors or self.pending)
        self.last_issues = errors
        return json.dumps(dict(file_errors=errors, compared=comparisons,
                               unresolved=sorted(self.pending), registered=list(self.targets),
                               scope="Checks include accessible templates, reference locators and arithmetic. Not a proof of engineering compliance."))

    async def message(self, step, final=False):
        part = self.fraction(step)
        closing = part >= .80
        if not final and part < self.next_check:
            return ""
        self.next_check = part + (.035 if closing else .10 if self.last_issues or part < .25 else .15)
        try:
            issues = await self.files()
        except (ValueError, RuntimeError, KeyError, OSError, taskbridge.TaskError):
            issues = ["audit failed, verify deliverables manually"]
        if self.pending:
            issues.append("Unresolved discrepancies: " + str(sorted(self.pending)))
        if not self.targets and not self.verified and (self.session.mcp_servers or
                re.search(r"(?i)\b(?:save|deliver|write|export|create|submit)\b[^.\n]{0,80}\b(?:archive|workbook|file|attachment|zip|pdf|spreadsheet)\b",self.session.instruction)):
            issues.append("Register required outputs via engineering_review. For app-only or text-only outputs, check task requirements and call with files=[].")
        self.last_issues = issues
        if not final:
            if not issues:
                self.last_notice=None
                return ""
            signature=(tuple(str(x) for x in issues),closing)
            if self.last_notice==signature:
                return ""
            if self.targets and all("missing regular file" in str(x) for x in issues) and not closing:
                return ""
            self.last_notice=signature
        if final:
            if not issues:
                return ""
            if all(str(issue).startswith("REVIEW ") for issue in issues):
                # A citation that cannot be extracted is not evidence that it is wrong.
                if part >= 1 or issues == self.last_warning:
                    return ""
                self.last_warning = issues.copy()
                return "Verify these advisory items against the original sources. Explain unresolved items in the final reply: " + str(issues)[:1200]
            if part >= 1:
                return "UNVERIFIED: " + str(issues)[:1200]
            self.repairs += 1
        if issues:
            if all(str(issue).startswith("REVIEW ") for issue in issues):
                return "Review citations, applicable revisions, rounding policy and values. Do not discard valid evidence merely because automated extraction failed. " + str(issues)[:1400]
            if any(x.startswith("INCOMPLETE ") for x in issues):
                return ("Provisional only. Repair the solver or missing evidence, rebuild all dependent "
                        "files and call engineering_review after saving. "+str(issues)[:1400])
            missing = any("missing regular file" in str(e) for e in issues)
            if missing and closing:
                self.next_check = part + .055
                return "Output still missing. Save the best supported version and recheck it. "+str(issues)[:800]
            return ("Repair before finishing. Reopen the actual ZIP, compare row 1 to each issued template, "
                    "check citations against the original files and recompute discrepancies. " + str(issues)[:1400])
        return ""
