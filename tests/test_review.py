"""No network, credentials or competition data. Real task-side parser, scripted replies."""
import asyncio
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve
import taskbridge
from src import assurance as qa, evidence as ev, inspect_task as it


def message(text="", calls=()):
    r = serve.Reply()
    r.text, r.finish = text, "tool_calls" if calls else "stop"
    for i, (name, args) in enumerate(calls):
        r.calls[i] = dict(name=name, arguments=json.dumps(args), id=str(i),
                          extra={}, function_extra={})
    return r


def archive(name, value):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as f:
        f.writestr(name, value)
    return buf.getvalue()


class Session:
    instruction = "Read design.txt and save output/summary.zip."
    workdir = "/project"
    mcp_servers = []
    limits = {}
    left = 1800
    final_message = ""

    def __init__(self, folder):
        self.folder = folder
        self.logs, self.notes, self.operations = [], {}, []

    async def exec(self, command, timeout_sec):
        args = shlex.split(command)
        assert args[:4] == ["python3", "-I", "-B", "-c"] and args[4] == qa.PROGRAM
        self.operations.append(json.loads(args[5])[0])
        r = await asyncio.to_thread(
            subprocess.run, [sys.executable, *args[1:]], cwd=self.folder, timeout=timeout_sec,
            text=True, capture_output=True, check=True)
        return {"exit_code":r.returncode, "output":r.stdout}

    def time_left(self):
        return self.left

    async def log(self, text):
        self.logs.append(text)

    async def write_file(self, path, data, append=False):
        self.notes[path] = data
        return len(data)


class Offline(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.session = Session(self.p)
        self.src = self.p/"design.txt"
        self.src.write_text("Revision B\nLimit 32 kW\n", encoding="utf8")
        self.dst = self.p/"output/summary.zip"
        self.dst.parent.mkdir()
        self.original = archive("decision.md", "Limit 23 kW")
        self.proof = dict(source=1, target=2, evidence="Limit 32 kW", observed="Limit 23 kW", kind="quantity")
        self.probes = message(calls=[
            ("inspect_file", dict(path="design.txt")),
            ("inspect_file", dict(path="output/summary.zip", member="decision.md")),
            ("calculate", dict(expression="4 8 *"))])
        self.calls = []

    async def simulate(self, findings, fail=None):
        case = self
        async def stream(agent, messages, mode, reserve, head=None):
            names = [x["function"]["name"] for x in agent.tools]
            case.calls.append((names, mode, str(messages)))
            if len(case.calls) == 1:
                return message("solver-only", [("write_file",dict(path="output/summary.zip",content="stub"))])
            if "inspect_file" in names:
                if fail is not None:
                    raise fail
                if len(case.calls) == 2:
                    return case.probes
                if len(case.calls) == 3:
                    return message(json.dumps(findings))
                raise RuntimeError("duplicate reviewer")
            return message("original final answer")

        async def publish(agent, name, args):
            case.dst.write_bytes(case.original)
            return "saved"
        with patch.object(serve.Agent, "stream", stream), patch.object(serve.Agent, "run_tool", publish):
            result = await serve.solve(self.session)
        self.assertEqual(result, "original final answer")
        self.assertEqual(self.dst.read_bytes(), self.original)
        self.assertTrue(set(self.session.operations) <= {"inventory","describe","probe","handoff"})
        self.assertEqual(len(self.calls[0][0]), 4)
        return self.calls[-1][2]

    async def test_read_only_review_before_finish(self):
        txt = await self.simulate(self.proof)
        self.assertIn("32000 vs 23000 W",txt)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[1][0], ["inspect_file","calculate"])
        self.assertNotIn("solver-only",self.calls[1][2])
        self.assertEqual(self.calls[-1][0],self.calls[0][0])

    async def test_room_number_cannot_change_power(self):
        self.src.write_text("Room number 32\nLimit 23 kW")
        txt = await self.simulate(dict(self.proof, evidence="Room number 32", new="Limit 32 kW"))
        self.assertNotIn("Read-only review",txt)

    async def test_unequal_units_report_base_units_only(self):
        self.src.write_text("Limit 32 W")
        txt = await self.simulate(dict(self.proof, evidence="Limit 32 W", new="Limit 32 kW"))
        self.assertIn("32 vs 23000 W",txt)
        self.assertNotIn("Limit 32 kW",txt)

    async def test_no_direct_write_api(self):
        with self.assertRaises(ValueError):
            await qa.sandbox(self.session,"repair",new="Limit 99 kW")
        self.assertFalse(hasattr(it,"repair"))
        self.assertFalse(hasattr(it,"revise_text"))
        self.assertEqual(qa.calculate("99"),{})

    async def test_malicious_review_cannot_trigger_patch(self):
        txt = await self.simulate({"source":"design.txt","new":"Limit 99 kW","approve":True})
        self.assertNotIn("Limit 99",txt)

    async def test_fabricated_evidence(self):
        self.assertNotIn("Read-only review",await self.simulate(dict(self.proof,evidence="Limit 99 kW")))

    async def test_timeout_falls_back_to_solver(self):
        await self.simulate({},asyncio.TimeoutError())
        self.assertTrue(any("review skipped" in l for l in self.session.logs))

    async def test_cancel_propagates(self):
        with self.assertRaises(taskbridge.Cancelled):
            await self.simulate({},taskbridge.Cancelled())
        self.assertEqual(self.dst.read_bytes(),self.original)

    async def test_short_task_skips_review(self):
        self.session.left = 200
        await self.simulate({})
        self.assertEqual(self.session.operations, ["handoff"])

    async def test_directory_only_and_header_only(self):
        self.session.instruction="Save the final files under output/"
        self.original=archive("quantities.csv","name,quantity\n")
        txt=await self.simulate({})
        self.assertIn("only 1 nonempty row",txt)
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.session.operations.count("handoff"),2)

    async def test_existing_template_is_ignored(self):
        self.dst.write_bytes(self.original)
        await self.simulate({})
        self.assertEqual(len(self.calls),2)

    async def test_mcp_receipt_no_replay(self):
        self.session.mcp_servers=[{}]
        r=qa.Review(self.session)
        await r.start()
        r.observe("mcp_call",{"tool":"docs__update_document"},"success")
        self.assertIn("read-only",await r.feedback(serve))
        self.assertEqual(await r.feedback(serve),"")
        self.assertEqual(self.session.operations, [])

    async def test_mcp_read_observed(self):
        self.session.mcp_servers=[{}]
        r=qa.Review(self.session)
        await r.start()
        r.observe("sheet__create",{},'{"id":"A"}')
        r.observe("sheet__get",{"id":"A"},'{"id":"A","name":"Revision B"}')
        self.assertIn("returned app object",await r.feedback(serve))
        self.assertEqual(self.session.operations, [])

    async def test_unsupported_task_skips_inventory(self):
        self.session.instruction="Answer in one paragraph."
        await qa.Review(self.session).start()
        self.assertEqual(self.session.operations, [])

    async def test_disabled(self):
        with patch.dict(os.environ,EVIDENCE_REVIEW="0"):
            await self.simulate({})
        self.assertEqual(self.session.operations, [])

    async def test_protected_anchors_across_summaries(self):
        a=serve.Agent(self.session)
        a.review.observe("read_file",{"path":"design.txt"},"Revision B\nLimit 32 kW\npassword=secret")
        a.messages=[{"role":"user","content":str(i)} for i in range(21)]
        for _ in range(2):
            with patch.object(a,"stream",return_value=message("Short summary without units.")):
                self.assertTrue(await a.compact(force=True))
            notes=a.messages[2]["content"]
            self.assertIn("Limit 32 kW",notes)
            self.assertIn("design.txt",notes)
            self.assertIn("Limit 32 kW",self.session.notes[a.notes_path])
            self.assertNotIn("password",notes)
            a.messages += [{"role":"user","content":str(i)} for i in range(16)]
        other=serve.Agent(self.session)
        self.assertEqual(other.review.trail.snapshot(),"")
        self.assertNotEqual(a.notes_path,other.notes_path)

    async def test_source_changes_veto_stale_evidence(self):
        r=qa.Review(self.session)
        await r.start()
        self.src.write_text("Updated 55 W")
        self.assertNotEqual(r.files["design.txt"],it.digest(self.src.read_bytes()))

    async def test_reject_unsafe_path(self):
        for path in ("../design.txt", ".env", "/etc/hosts"):
            self.assertEqual(await qa.sandbox(self.session,"probe",path=path),{})

    async def test_readonly_zip_dangerous_paths(self):
        with self.assertRaises(ValueError):
            it.members(archive("../out.csv","no"))

    async def test_python_without_execution(self):
        self.assertIn("syntax error",it.inspect_bytes("solution.py",b"a = ("))
        self.assertEqual(it.inspect_bytes("solution.py",b"raise AssertionError"),"")

    async def test_ifc_markers(self):
        self.assertTrue(it.inspect_bytes("model.ifc",b"wrong"))
        self.assertEqual(it.inspect_bytes("model.ifc",b"ISO-10303-21;\nEND-ISO-10303-21;"),"")

    async def test_docx_text(self):
        doc=archive("word/document.xml",'<w:document xmlns:w="urn:test"><w:p><w:t>Limit 14 kW</w:t></w:p></w:document>')
        self.assertEqual(it.excerpt("a.docx",doc,0),"Limit 14 kW")

    async def test_inventory_solution_and_ifc(self):
        for folder,name in (("output","solution.py"),("submission","model.ifc")):
            target=self.p/folder/name
            target.parent.mkdir(exist_ok=True)
            target.write_text("data")
            index=await qa.sandbox(self.session,"inventory",roots=[folder],outputs=True)
            self.assertIn(folder+"/"+name,index)

    def test_independent_calculator(self):
        self.assertEqual(qa.calculate("12 4 / 2 +"),{"result":5})
        for v in ("3 0 /","-1 sqrt","5 4","nan","1e999","exec()","99"):
            self.assertEqual(qa.calculate(v),{})

    def test_unit_dimensions_and_scope(self):
        for a,b in [("Length 1 m","Length 1000 mm"),("Limit 32 W","Limit 0.032 kW"),
                    ("Room number 32","Limit 23 kW"),("Force 4 kN","Force 4 kW"),
                    ("Zone A 32 W","Zone B 23 W"),("Length 3 miles","Length 2 miles")]:
            self.assertEqual(ev.discrepancy(a,b),"")
        self.assertIn("32 vs 23000 W",ev.discrepancy("Limit 32 W","Limit 23 kW"))

    def test_memory_bounded_no_program_copy(self):
        m=ev.Trail()
        for idx in range(100):
            m.remember("bash",dict(command="cat design.pdf # do not copy me"),"exit code 0\nRevision "+str(idx))
        self.assertLessEqual(len(m.notes),18)
        self.assertIn("Revision 99",m.snapshot())
        self.assertNotIn("do not copy me",m.snapshot())

    async def test_feedback_offered_only_once(self):
        r=qa.Review(self.session)
        await r.start()
        self.dst.write_bytes(archive("list.csv","x,y"))
        r.observe("write_file",dict(path="output/summary.zip"),"saved")
        self.assertIn("nonempty row",await r.feedback(serve))
        r.observe("edit_file",dict(path="output/summary.zip"),"saved")
        self.assertEqual(await r.feedback(serve),"")
        self.assertEqual(self.session.operations.count("describe"),1)

    async def test_other_file_does_not_consume_review(self):
        r=qa.Review(self.session)
        await r.start()
        (self.dst.parent/"draft.csv").write_text("head,only")
        r.observe("write_file",dict(path="output/draft.csv"),"saved")
        self.assertEqual(await r.feedback(serve),"")
        self.assertFalse(r.done)

    async def test_template_requires_unique_unchanged_source(self):
        template=self.p/"counts_template.csv"
        template.write_text("part,units,amount")
        path=self.p/"output/counts.csv"
        path.write_text("part,units\nx,1")
        t={"counts_template.csv":it.digest(template.read_bytes())}
        ok=await qa.sandbox(self.session,"describe",path="output/counts.csv",templates=t)
        self.assertIn("amount",str(ok["observations"]))
        stale=await qa.sandbox(self.session,"describe",path="output/counts.csv",templates={"counts_template.csv":"x"})
        self.assertFalse(stale["observations"])
        t["template_counts.csv"]="y"
        ambiguous=await qa.sandbox(self.session,"describe",path="output/counts.csv",templates=t)
        self.assertFalse(ambiguous["observations"])

    def test_failed_mcp_is_not_a_receipt(self):
        t=ev.Trail()
        t.remember("app__update",{},"error: not saved")
        self.assertIsNone(t.action)

    def test_no_phase_locks(self):
        self.assertFalse(hasattr(serve.Agent(self.session),"control"))
        self.assertEqual(serve.Agent(self.session).tools,serve.TOOLS)


if __name__=="__main__":
    unittest.main()
