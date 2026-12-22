"""V7 per-task control. All file operations occur inside the evaluator's task container."""
import hashlib
import inspect
import json
import math
import posixpath
import re
import secrets
import shlex
from collections import deque

import taskbridge
from src.requirements import Requirements
from src.physics import Cases
from src.solution import EngineeringModel
from src.task_result import request
from engineering import improves, verify
from harness import audit_workbooks, check_file


def _task_file(action, target, members, work, source):
    """Isolated file worker; never imports or executes a proposed artifact."""
    import hashlib
    import zipfile
    from pathlib import Path, PurePosixPath

    import json
    dst = Path(target)
    stage = Path(work)
    project = dst.parent.parent if dst.parent.name.lower() in (
        "output","outputs","submission","deliverables") else dst.parent
    warnings = []
    def digest(p):
        with p.open("rb") as f:
            h=hashlib.sha256()
            for block in iter(lambda:f.read(1024*1024), b""):
                h.update(block)
            return h.hexdigest()

    record=stage/"model.json"
    proof=None
    model={}
    if action in ("inspect","assemble","publish","checkpoint") and record.exists():
        if record.is_symlink() or not record.is_file() or record.stat().st_size>8*1024**2:
            raise ValueError("invalid result record")
        proof=digest(record)
        model=json.loads(record.read_bytes())
    summary={}
    if action == "assemble":
        if not members or dst.suffix.lower() != ".zip":
            raise ValueError("No explicit member list")
        folder = Path(source)
        stage.mkdir(mode=0o700,parents=True,exist_ok=True)
        candidate = stage / ("bundle" + dst.suffix)
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError("Missing staging directory")
        total = 0
        missing = []
        for name in members:
            rel = PurePosixPath(name)
            item = folder / name
            if (rel.is_absolute() or ".." in rel.parts or "\\" in name or
                    not item.resolve().is_relative_to(folder.resolve()) or
                    item.is_symlink() or not item.is_file() or not item.stat().st_size):
                missing.append(name)
                continue
            total += item.stat().st_size
            if total > 192*1024**2:
                raise ValueError("expanded archive too large")
        if missing:
            hashes={name:digest(folder/name) for name in members if name not in missing}
            return dict(incomplete=missing,hashes=hashes)
        with zipfile.ZipFile(candidate, "w", zipfile.ZIP_DEFLATED) as z:
            for name in members:
                z.write(folder/name,name)
        source=str(candidate)
    if action in ("inspect","assemble","publish"):
        obj = Path(source)
        size = check_file(obj,members,project=project,warnings=warnings,model=model,summary=summary,display_name=dst.name)
        if obj.suffix.lower() != dst.suffix.lower():
            raise ValueError("wrong candidate extension")
        if obj.suffix.lower()==".zip" and members:
            with zipfile.ZipFile(obj) as z:
                if set(members)!={i.filename for i in z.infolist() if not i.is_dir()}:
                    raise ValueError("ZIP contents differ from declared member list")
        if action=="publish":
            dst.parent.mkdir(parents=True,exist_ok=True)
            check_file(dst,members,obj,project=project,warnings=[],model=model)
            obj=dst
        # Compare declared coverage across candidates without returning bulk arrays to the agent.
        def scope():
            for key in ("cases","fields","required"):
                for item in model.get(key,[]):
                    yield (key,item)
            for field,bounds in model.get("limits",{}).items():
                yield ("limits",field,sorted(bounds.items()),model["results"][model["cases"][0]][field]["unit"])
            for name in model.get("examples",{}):
                yield ("example",name)
            # Return one compact coverage signature per linked file, not one per cell.
            by_file={}
            for link in model.get("links",[]):
                item=(link["locator"],link["case"],link["field"],link["index"])
                by_file.setdefault(link["member"],[]).append(item)
            for member,locations in by_file.items():
                yield ("bindings",member,sorted(locations))
        coverage=[hashlib.sha256(json.dumps(item).encode()).hexdigest()[:16] for item in scope()]
        return dict(path=str(obj),size=size,sha=digest(obj),warnings=warnings,summary=summary,
                    coverage=coverage,record=str(record) if proof else None,record_hash=proof)
    if action=="restore":
        saved=Path(source)
        if not saved.is_file() or saved.is_symlink():
            raise ValueError("checkpoint unavailable")
        if dst.is_file() and not dst.is_symlink() and dst.stat().st_size==saved.stat().st_size and digest(dst)==digest(saved):
            return {"restored":False}
        dst.parent.mkdir(parents=True,exist_ok=True)
        check_file(dst,members,saved,project=project,warnings=[])
        return {"restored":True}
    if action=="checkpoint":
        stage.mkdir(mode=0o700,parents=True,exist_ok=True)
        saved=stage/("best"+dst.suffix)
        check_file(saved,members,Path(source),project=project,warnings=[],model=model,display_name=dst.name)
        return {"path":str(saved),"sha":digest(saved)}
    raise ValueError("Unknown file action")


def _safe_members(items):
    if not isinstance(items,list) or len(items)>256:
        raise ValueError("expected a list of member names")
    for name in items:
        if (not isinstance(name,str) or not name or len(name)>500 or
                posixpath.normpath(name)!=name or name.startswith("/") or
                ".." in name.split("/") or "\\" in name or "\x00" in name):
            raise ValueError("invalid member name")
    if len(set(items))!=len(items):
        raise ValueError("duplicate member")
    return items


def _infer_members(text):
    # Only a single ZIP with an explicit, numbered deliverable list.
    tick=chr(96)
    pat = r"(?m)^\s*(?:\*\*)?\d+[.)]\s*(?:\*\*)?"+tick+r"([^"+tick+r"\n]+\.[a-zA-Z0-9]{1,8})"+tick
    names = list(dict.fromkeys(re.findall(pat,text)))
    if not names or any(x.lower().endswith(".zip") for x in names):
        return []
    try:
        return _safe_members(names)
    except ValueError:
        return []


def classify_output(text):
    if re.search(r"Traceback \(most recent call last\)|\b(?:SyntaxError|ModuleNotFoundError):",text):
        return "exception"
    if re.search(r"(?i)matrix is exactly singular|matrixrankwarning|singular matrix",text):
        return "singular"
    if re.search(r"(?i)(?:^|[\s=:\[,])[-+]?(?:nan|inf|infinity)(?=$|[\s\],;])",text):
        return "nonfinite"
    if re.match(r"(?i)(?:error:|exit[ _]code[ =](?!0\b))",text):
        return "execution"
    return ""


class IncompletePackage(ValueError):
    def __init__(self, missing, hashes):
        super().__init__("Missing, empty or invalid members: "+", ".join(missing))
        self.hashes=hashes

def _resume(folder, previous, hashes):
    import hashlib,shutil
    from pathlib import Path
    base=Path(previous)
    for name,expected in hashes.items():
        src=base/name
        dst=folder/name
        if (src.is_symlink() or not src.is_file() or not src.resolve().is_relative_to(base.resolve())
                or not dst.resolve().is_relative_to(folder.resolve()) or dst.exists()
                or dst.is_symlink() or src.stat().st_size>192*1024**2):
            raise ValueError("invalid draft member "+name)
        dst.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(src,dst)
        with dst.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
                raise ValueError("draft changed, start a fresh generation: "+name)

class Controller:
    def __init__(self, review):
        self.review=review
        self.session=review.session
        self.scratch="/tmp/ple-"+secrets.token_hex(8)
        self.best={}
        self.cases=Cases()
        self.delivery_errors=0
        self.repair_until=0
        self.events=deque(maxlen=12)
        self.facts={}
        self.requirements=Requirements(self.session.instruction)
        self.drafts={}
        self.register_target=None
        self.streak=0
        self.previous_issue=""
        self.blocked=set()
        self.phase="survey"
        self.ready=False
        self.round=0
        self.attempt=0
        self.forced=0
        self.published_at=None
        self.notices=[]
        self.restore_failed=False
        self.package_gap={}
        self.next_adopt=.45
        self.refusals=0
        self.request_build=False
        self.needs_audit=False
        self.protected_turn=None
        if len(review.targets)==1:
            p=next(iter(review.targets))
            if p.lower().endswith(".zip"):
                review.targets[p]=_infer_members(self.session.instruction)

    def guide(self):
        text=self.session.instruction.lower()
        groups=[
            ("geometry",r"\b(ifc|routing|clash|clearance|dxf)\b","reconcile coordinate origins; use route checks on measured terminals, swept segments and obstacle boxes; reopen actual geometry"),
            ("structural",r"\b(shear|reaction|deflection|frame|structural)\b","check units, supports, mesh connectivity and force balance"),
            ("electrical",r"\b(voltage|cable|feeder|electrical)\b","reconcile circuit IDs, current, losses and voltage limits"),
            ("civil",r"\b(site|compaction|settlement|estimate|footing)\b","reconcile datum, scope, quantities and evidence"),
            ("cost",r"\b(cost|discount|budget|price)\b","recompute totals and time basis from the issued inputs"),
        ]
        return "; ".join(label+": "+hint for label,pat,hint in groups if re.search(pat,text))

    def context(self):
        state={"register":self.requirements.summary(),"phase":self.phase,"quality":{k:v["summary"] for k,v in self.best.items()},
               "open_findings":self.review.last_issues[:2],"cases_due":self.cases.outstanding(),"targets":self.review.targets,
               "last_events":list(self.events)[-6:],"facts":list(self.facts.values())[-6:],
               "published":list(self.best),"unresolved":sorted(self.review.pending)}
        return json.dumps(state,ensure_ascii=False)[:5500]

    def record_facts(self, facts):
        for row in facts:
            item={k:str(row[k]).strip()[:240] for k in ("name","value","unit","source")}
            if not all(item.values()):
                raise ValueError("each fact needs a name, value, unit and source")
            if len(self.facts)>=80 and item["name"] not in self.facts:
                raise ValueError("consolidate the ledger before adding more facts")
            self.facts[item["name"]]=item
        return self.context()

    def observe(self,tool,args,result):
        issue=classify_output(result)
        if tool=="build_delivery":
            if issue or str(result).lower().startswith(("error","rejected")):
                self.delivery_errors+=1
                if self.delivery_errors>=2 or issue=="exception":
                    self.repair_until=self.round+3
            else:
                self.delivery_errors=0
        if tool=="bash" and not issue:
            zeros=re.findall(r"(?im)^\s*(?:max\s*\|?u[xyz]\|?|max shear|sum(?: all)? spring f|sumf[xyz])\s*[:=]?\s+0(?:\.0+)?\s*$",str(result))
            if len(zeros)>=2:
                self.events.append([self.round,tool,"zero response review",""])
                return ("[V7 zero response. Verify whether zero is physically expected. Compare source "
                        "vectors with assembled loads by global component, check DOF indices, support "
                        "reactions and moments, then test one nonzero load. Never fabricate a response.]")
        if not issue and not str(result).startswith("Rejected:"):
            self.refusals=0
        tag=" ".join(str(args.get("command","")).split())
        if issue:
            self.streak=self.streak+1 if issue==self.previous_issue else 1
            self.previous_issue=issue
            if self.streak>=2 and tool=="bash":
                self.blocked.add(hashlib.sha256(tag.encode()).digest())
        elif tool in ("bash","build_delivery"):
            self.streak=0
            self.previous_issue=""
        self.events.append([self.round,tool,issue or "returned",str(args.get("path",""))[:120]])
        if issue:
            if re.search(r"(?:AttributeError:|has no attribute|missing .*required positional argument)",str(result)):
                self.repair_until=max(self.repair_until,self.round+3)
                return ("[V7 interface failure. Inspect the actual producer and consumer signatures, "
                        "instance fields and array dimensions. Align both implementations and exercise "
                        "one real instance before repeating the full run. Do not invent missing fields.]")
            if "not subscriptable" in str(result) or "shape mismatch" in str(result):
                self.repair_until=self.round+3
                return ("[V7 solver shape error. Inspect type, shape, case and DOF indices before indexing. "
                        "Repair the producer, test the supplied verification example and one case, then "
                        "rerun all cases. Do not broadcast a scalar or fill missing results with zero.]")
            return "[V7 "+issue+": treat this result as unresolved. Check inputs, use a smaller independent check, or switch methods.]"
        return ""

    def choose(self,step,tools):
        self.round=step
        used=self.review.fraction(max(step-1,0))
        left=self.session.time_left()
        closing=used>=.80 or (left is not None and self.review.start and left<min(600,self.review.start*.20))
        file_task=bool(self.review.targets)
        force=file_task and not self.ready and (self.request_build or used>=.72 or (used>=.15 and self.streak>=2) or closing)
        provisional=any(item["blockers"] for item in self.best.values())
        if (provisional and self.ready) or (step<=self.repair_until and used<.97 and file_task):
            self.phase="recover"
            return list(tools)
        if force:
            self.phase="deliver"
            self.forced+=1
            if (self.review.pending or self.restore_failed or self.cases.outstanding()
                    or self.delivery_errors>=2 or self.forced%4==0):
                self.phase="recover"
        elif self.ready and self.needs_audit:
            self.phase="audit"
        elif closing:
            self.phase="finalize"
        elif self.ready:
            self.phase="improve"
        elif used<.12:
            self.phase="survey"
        else:
            self.phase="baseline"
            if file_task and used>=.45:
                self.phase="prepare"
        return list(tools)

    def allows(self,tool,args):
        if tool=="bash":
            cmd=" ".join(str(args.get("command","")).split())
            if hashlib.sha256(cmd.encode()).digest() in self.blocked:
                return False
        return True

    def guidance(self):
        if self.cases.outstanding():
            return ("Reopen the current output, repair or recheck required physics cases using "
                    "physics_case, then run engineering_review. Outstanding "+str(self.cases.outstanding())[:600])
        if self.phase=="deliver":
            gaps=" ".join(self.package_gap.values())[:600]
            if self.drafts:
                gaps+=" Existing drafts by target and ID: "+str([(k[0],k[1]) for k in self.drafts][-4:])[:400]
            return (gaps+" Save the best supported output soon. Use build_delivery or repair missing inputs first.")
        if self.phase=="recover":
            unresolved=[x for record in self.best.values() for x in record["blockers"]]
            if unresolved:
                return ("Incomplete draft protected. Fix the calculation or citations in scratch. "
                        "Regenerate all dependent outputs with build_delivery. No read-only generator. "
                        +str(unresolved[:3])[:900])
            return "Repair the last failure in scratch. Test one case before regenerating the whole package."
        if self.phase=="audit":
            return "Checkpoint saved. Verify the actual output against the brief before finishing."
        if self.phase=="finalize":
            return "Final reserve. Recheck deliverables and finish. Do not start another design."
        if self.phase=="improve":
            return "Baseline protected. Supply the same check names and objective for a competing candidate."
        if self.phase=="prepare":
            return ("Prepare an honest baseline now. Keep tools available for missing inputs. "
                    "Use build_delivery with a stable draft ID for incremental ZIP work. "
                    +self.requirements.summary()+" "+" ".join(self.package_gap.values())[:400])
        return "Identify required files, sources and all cases. "+self.requirements.summary()

    def store(self,target):
        return self.scratch+"/"+hashlib.sha256(target.encode()).hexdigest()[:16]

    async def file_action(self,action,target,source,folder=None):
        names=_safe_members(self.review.targets[target])
        args=(action,target,names,folder or self.store(target),source)
        program=("\n".join(inspect.getsource(fn) for fn in (audit_workbooks,check_file,_task_file))
                 +"\ntry:\n data=_task_file(*"+repr(args)+")"
                 +"\nexcept Exception as exc:\n data={'error':str(exc)[:1200]}")
        msg=await request(self.session,program,"data",dict)
        if action=="assemble" and "incomplete" in msg:
            raise IncompletePackage(msg["incomplete"],msg["hashes"])
        if "error" in msg:
            raise ValueError(str(msg["error"]))
        if action=="restore":
            if type(msg.get("restored")) is not bool:
                raise ValueError("invalid restore response")
        elif not re.fullmatch("[a-f0-9]{64}",str(msg.get("sha",""))) or not msg.get("path"):
            raise ValueError("invalid file response")
        elif action!="checkpoint" and (not isinstance(msg.get("warnings"),list)
                or not isinstance(msg.get("summary"),dict) or not isinstance(msg.get("coverage"),list)):
            raise ValueError("invalid validation summary")
        return msg

    async def protect(self):
        self.restore_failed=False
        for target,item in self.best.items():
            try:
                result=await self.file_action("restore",target,item["backup"])
                if result["restored"]:
                    self.needs_audit=True
                    self.protected_turn=self.round
                    self.events.append([self.round,"restore","restored protected candidate"])
                    self.notices.append("Restored last accepted file. Use build_delivery to replace it.")
            except (taskbridge.TaskError, OSError, KeyError, ValueError, RuntimeError):
                self.restore_failed=True
                self.notices.append("Recovery failed; verify target immediately.")
        self.ready=bool(self.best) and not self.restore_failed and all(t in self.best for t in self.review.targets)

    async def adopt(self):
        """Protect a complete direct write, or assemble exact loose members already on disk."""
        if self.review.pending or self.ready:
            return
        for path,names in list(self.review.targets.items()):
            if path in self.best or path==self.register_target or (path.lower().endswith(".zip") and not names):
                continue
            try:
                await self.build(path,existing=path)
            except (taskbridge.TaskError, OSError, ValueError, KeyError):
                if path.lower().endswith(".zip") and names:
                    try:
                        await self.build(path)
                    except (taskbridge.TaskError, OSError, ValueError, KeyError) as exc:
                        gap=str(exc)[:550]
                        if self.package_gap.get(path)!=gap:
                            self.notices.append("Automatic packaging failed: "+gap)
                        self.package_gap[path]=gap
                        continue

    async def before_turn(self, step):
        self.round=step
        used=self.review.fraction(step-1)
        if self.review.targets and not self.ready and used>=self.next_adopt:
            self.next_adopt=used+.25
            await self.adopt()

    def select_target(self,target,members,register=False):
        if not target and len(self.review.targets)==1:
            target=next(iter(self.review.targets))
        if not target:
            raise ValueError("specify an output target")
        path=self.review.resolve(target)
        if not register and self.review.targets and path not in self.review.targets:
            raise ValueError("register this path with engineering_review first")
        declared=self.review.targets.get(path,[])
        if members:
            _safe_members(members)
            if not set(declared).issubset(members):
                raise ValueError("cannot drop required members")
            declared=members
        if path in self.best and declared!=self.review.targets[path]:
            raise ValueError("cannot redefine a protected package")
        if not register and path.lower().endswith(".zip") and not declared:
            raise ValueError("supply exact member names for the ZIP")
        self.review.targets[path]=declared
        if path not in self.best:
            self.ready=False
        return path

    def stop_gate(self, warning):
        """Reject unsupported stop requests without forcing good solutions to burn all their budget."""
        if self.restore_failed:
            warning="The checkpoint could not be restored. Repair or rebuild the affected file."
        if not warning and self.register_target and self.register_target not in self.best:
            warning="Build and verify the confirmed register via build_delivery(program=...)."
        if not warning and any(x["blockers"] for x in self.best.values()):
            warning="Incomplete draft. "+self.guidance()
        if not warning and self.cases.outstanding():
            warning=self.guidance()
        if not warning and self.needs_audit:
            warning=self.guidance() if self.phase=="audit" else (
                "The last accepted file still needs a separate engineering_review(files=[]) call.")
        if not warning:
            return ""
        self.refusals+=1
        if self.review.targets and not self.ready:
            self.request_build=True
        reason=warning.removeprefix("UNVERIFIED: ")
        if self.refusals>=6 or self.review.fraction(self.round)>=1:
            return "UNVERIFIED: "+reason[:1000]
        return ("Finish declined: "+reason[:1200]+" Take a corrective tool action now. "
                "For missing files use build_delivery or write them directly.")

    def acknowledge_audit(self):
        if (self.ready and self.protected_turn is not None and self.round>self.protected_turn
                and not self.review.pending and not self.restore_failed and not self.cases.outstanding()
                and not any(v["blockers"] for v in self.best.values())
                and all(item.startswith("REVIEW ") for item in self.review.last_issues)):
            self.needs_audit=False
            self.request_build=False
            self.events.append([self.round,"readback","completed"])

    async def build(self, target="", program="", members=None, existing=None, checks=None,
                    metric="", direction="min", value=None, draft=""):
        if not self.review.targets and not target:
            raise ValueError("state the exact requested output path")
        target=self.select_target(target,members)
        if program and existing:
            raise ValueError("provide a generator or an existing candidate, not both")
        if direction not in ("min","max") or (metric and (
                type(value) not in (int,float) or not math.isfinite(value))):
            raise ValueError("name the objective, direction and a finite value")
        results=verify(checks or [])
        for label, row in results.items():
            if row["passed"]:
                self.review.pending.discard("probe:"+label)
        if self.review.pending:
            raise ValueError("unresolved comparisons: "+str(sorted(self.review.pending)))
        if any(not v["passed"] for v in results.values()):
            return "error: failed physical checks "+json.dumps(results)
        self.attempt+=1
        work=self.store(target)+"/trial-"+str(self.attempt)
        out=work+"/files"
        if draft and (not program or not target.lower().endswith(".zip") or
                      not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}",draft)):
            raise ValueError("draft needs a ZIP program and a short design identifier")
        rows=self.requirements.rows if self.register_target==target else {}
        if rows and not program:
            raise ValueError("regenerate the registered target with build_delivery(program=...) for citation checks")
        key=(target,draft,tuple(self.review.targets[target]),hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).digest())
        preload=""
        if draft and key in self.drafts:
            prev,hashes=self.drafts[key]
            preload=inspect.getsource(_resume)+"\n_resume(OUT,"+repr(prev)+","+repr(hashes)+")\n"
        if program:
            if len(program.encode())>80000:
                raise ValueError("generator too long; reuse a prepared helper")
            program=program.strip("\r\n")
            if program.lstrip().startswith(chr(96)*3):
                fence=chr(96)*3
                body=program.strip().splitlines()
                if (body[0].strip().lower() not in (fence, fence+"python", fence+"py")
                        or len(body)<3 or body[-1].strip()!=fence):
                    raise ValueError("unfinished code fence; resend a complete short Python generator")
                program="\n".join(body[1:-1])
            try:
                compile(program,"generator","exec")
            except SyntaxError as exc:
                raise ValueError(f"generator line {exc.lineno}: {exc.msg}; split large work into helpers") from exc
            import zlib,base64
            encoded=base64.b64encode(zlib.compress(json.dumps(rows).encode())).decode()
            script=(inspect.getsource(EngineeringModel)+"\nfrom pathlib import Path\n"
                    "OUT=Path("+repr(out)+")\nOUT.mkdir(parents=True,exist_ok=True)\n"
                    "TARGET=OUT/"+repr(posixpath.basename(target))+"\nMODEL=EngineeringModel()\n"
                    +preload+"import json as _json, zlib as _zl, base64 as _b64\n"
                    "_issued=_json.loads(_zl.decompress(_b64.b64decode("+repr(encoded)+")))\n"
                    "REGISTER=_json.loads(_json.dumps(_issued))\n"+program+
                    "\nMODEL.attach(_issued)\nMODEL.save("+repr(work+"/model.json")+")\n")
            left=self.session.time_left()
            cap=180 if left is None else max(1,min(180,int(left*.25)))
            command="python3 -c "+shlex.quote(script)
            if len(command.encode())>98000:
                raise ValueError("generator command too large after quoting; use a scratch module")
            res=await self.session.exec(command,cap)
            if res.get("exit_code")!=0 or res.get("timed_out") or classify_output(res.get("output","")):
                return "error: generator failed or reported invalid results: "+res.get("output","")[-1800:]
            if res.get("truncated"):
                raise ValueError("generator output truncated, limit diagnostics before retrying")
        if existing:
            file=await self.file_action("inspect",target,self.review.resolve(existing),work)
        elif target.lower().endswith(".zip"):
            folder=out if program else posixpath.dirname(target)
            # Assemble from actual output files only; never manufacture placeholders.
            try:
                file=await self.file_action("assemble",target,folder,work)
            except IncompletePackage as exc:
                if program:
                    self.package_gap[target]=str(exc)[:550]
                if draft and exc.hashes:
                    self.drafts[key]=(out,exc.hashes)
                    raise ValueError(str(exc)+f". Draft {draft} saved {list(exc.hashes)[:12]}. "
                                     "Same design only: reuse draft, regenerate MODEL and missing members.") from exc
                raise
        elif program:
            file=await self.file_action("inspect",target,out+"/"+posixpath.basename(target),work)
        else:
            raise ValueError("a non-ZIP candidate needs program or existing")
        blockers=[s for s in file["warnings"] if s.startswith("INCOMPLETE ")]
        proposal=dict(metric=metric,direction=direction,value=value,checks=results,
                      warnings=len(file["warnings"]),sha=file["sha"],blockers=blockers,
                      summary=file["summary"],coverage=set(file["coverage"]))
        if not improves(self.best.get(target),proposal):
            return ("Retained incumbent. Correct missing checks, evidence or objective regression. "
                    +str(file["warnings"][:4])[:1000])
        # Create a distinct, validated backup before touching the incumbent.
        saved=await self.file_action("checkpoint",target,file["path"],work)
        if saved["sha"]!=proposal["sha"]:
            raise ValueError("checkpoint mismatch")
        published=await self.file_action("publish",target,saved["path"],work)
        if (published["sha"]!=proposal["sha"] or published["record_hash"]!=file["record_hash"]):
            raise ValueError("delivered file or solver record changed during validation")
        self.package_gap.pop(target,None)
        self.drafts={k:v for k,v in self.drafts.items() if k[0]!=target}
        self.best[target]=dict(proposal,backup=saved["path"])
        self.review.contracts[target]={k:published[k] for k in ("sha","record","record_hash")}
        self.review.verified=False
        self.review.last_warning=None
        self.review.next_check=0
        self.repair_until=0
        self.ready=all(t in self.best for t in self.review.targets)
        self.protected_turn=self.round
        self.cases.revision+=1
        self.needs_audit=True
        self.forced=0
        self.request_build=False
        self.blocked.clear()
        if self.ready and self.published_at is None:
            self.published_at=self.round
        status="provisional, repair before finishing" if blockers else "checkpoint; review on next turn"
        return json.dumps({"published":target,"status":status,"bytes":published["size"],"checks":results,
                           "engineering":file["summary"],
                           "warnings":file["warnings"],"first_delivery_turn":self.published_at,
                           "scope":"Integrity and supplied checks only; verify against the brief."})

    async def recover(self):
        """On closing: repair a damaged incumbent or assemble already-issued files."""
        await self.protect()
        if self.review.pending:
            return
        for target, names in list(self.review.targets.items()):
            if target in self.best or target==self.register_target or not names or not target.lower().endswith(".zip"):
                continue
            try:
                await self.file_action("inspect",target,target)
            except (taskbridge.TaskError, OSError, ValueError, KeyError):
                try:
                    await self.build(target)
                except (taskbridge.TaskError, OSError, ValueError, KeyError):
                    pass
