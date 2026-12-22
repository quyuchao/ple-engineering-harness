"""Synthetic package regressions. No task inputs, model calls or network access."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock
from test_v3 import DeliveryTests as _Builder
from test_v4 import Session
from src.solution import EngineeringModel
from src.task_result import decode, request
from engineering import improves
import serve
from harness import audit_workbooks, check_file

xlsx=_Builder.xlsx
del _Builder
WARNING="warning: The "+chr(96)+"fitz"+chr(96)+" API is deprecated and will be removed in future."


class Results(unittest.TestCase):
    def test_frame_and_legacy(self):
        self.assertEqual(decode(WARNING+'\n{"ok":true}\n',dict),{"ok":True})
        self.assertEqual(decode(WARNING+"\nFLAG=[1]\nwarning: extra message\n",list,"FLAG="),[1])
        for broken in ('FLAG=[1','FLAG=[NaN]','FLAG=[1]\nFLAG=[2]','[1]','FLAG={}', 'FLAG=[1] extra'):
            with self.assertRaises(ValueError):
                decode(broken,list,'FLAG=')

    def test_line_resultants(self):
        x=[0,2,5]
        rows=EngineeringModel.line_load(x,[0,-4])
        self.assertEqual(rows,[(0,-4),(0,-10),(0,-6)])
        self.assertEqual(sum(s*r[1] for s,r in zip(x,rows)),-50)
        self.assertEqual(EngineeringModel.line_load([1,3],[4,2,-1]),[(4,2,-1)]*2)
        for stations,q in [([0,0],[1,2]),([2,1],[0,0]),([1,2],[float("nan"),1]),([2],[0,1])]:
            with self.assertRaises(ValueError):
                EngineeringModel.line_load(stations,q)

    def test_solver_shape_and_units(self):
        m=EngineeringModel()
        m.plan(["u","v"],["disp"],verify=True)
        with self.assertRaisesRegex(ValueError,"example"):
            m.result("u","disp",1,"mm","solver")
        m.example("fixture",1.02,1,.03,"mm","hand calculation")
        for bad in (0.,[4.],[[1,2]],[[1],[float('inf')]]):
            with self.assertRaises(ValueError):
                m.result("u","disp",bad,"mm","solver",(2,1))
        m.result("u","disp",[[1],[2]],"mm","solver",(2,1))
        self.assertEqual(m.value("u","disp",1,0),2)
        with self.assertRaises(ValueError):
            m.value("u","disp",1,0,0)
        for val,unit,shape in (([[1],[2]],"ft",(2,1)),([1,2],"mm",(2,))):
            with self.assertRaises(ValueError):
                m.result("v","disp",val,unit,"solver",shape)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,"missing solver"):
                m.save(Path(tmp)/"model.json")

    def test_reference_example_must_pass(self):
        m=EngineeringModel()
        m.plan(["u"],["force"],verify=True)
        with self.assertRaisesRegex(ValueError,"failed"):
            m.example("point",1,2,.05,"N","worked example")
        with self.assertRaisesRegex(ValueError,"unresolved"):
            m.result("u","force",1,"N","solver")

    def test_cost_cannot_buy_away_coverage(self):
        base=dict(checks={},metric="cost",direction="min",value=10,warnings=1,
                  coverage={"A"},summary={"unique_citations":4},blockers=[])
        for update in [dict(coverage=set()),dict(summary={}),dict(blockers=["interim"])]:
            self.assertFalse(improves(base,dict(base,value=1,**update)))
        self.assertTrue(improves(dict(base,blockers=["pending"]),dict(base,value=11)))


class Files(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        s=Session()
        s.workdir=self.folder.as_posix()
        self.agent=serve.Agent(s)
        self.ctrl=self.agent.control
        self.ctrl.scratch=(self.folder/"state").as_posix()
        self.output=self.folder/"out"/"final.zip"
        self.output.parent.mkdir()

    async def test_truncation_cannot_pass(self):
        session=AsyncMock()
        for flags in [dict(truncated=True),dict(timed_out=True),dict(exit_code=1)]:
            session.exec.return_value={**dict(output="[]",exit_code=0),**flags}
            with self.assertRaises(ValueError):
                await request(session,"","[]",list)

    async def test_noise_through_review_and_publish(self):
        original=self.agent.session.exec
        async def noisy(cmd,timeout):
            response=await original(cmd,timeout)
            response["output"]=WARNING+"\n"+response["output"]+"\nwarning: trailing diagnostic"
            return response
        self.agent.session.exec=noisy
        self.ctrl.round=1
        await self.ctrl.build(members=["value.txt"],program="(OUT/'value.txt').write_text('42')")
        self.ctrl.round=2
        result=json.loads(await self.agent.run_tool("engineering_review",dict(files=[])))
        self.assertEqual(result['file_errors'],[])
        self.assertFalse(self.ctrl.needs_audit)

    async def test_provisional_is_repairable_not_final(self):
        c=self.ctrl
        c.round=1
        args=dict(members=["report.md","results.xlsx"],metric="cost",direction="min",value=2)
        book=xlsx([["scenario","reaction_kN"],["a",0],["b",0],["c",0]])
        program="(OUT/'report.md').write_text('Status: interim baseline')\n(OUT/'results.xlsx').write_bytes("+repr(book)+")"
        msg=json.loads(await c.build(program=program,**args))
        self.assertIn("provisional",msg["status"])
        self.assertEqual(msg["engineering"]["zero_cells_in_blocks"],3)
        self.assertTrue(self.output.is_file())
        self.assertIn("bash",[t["function"]["name"] for t in c.choose(99,self.agent.tools)])
        self.assertEqual(c.phase,"recover")
        await self.agent.run_tool("engineering_review",dict(files=[]))
        self.assertTrue(c.needs_audit)
        self.assertIn("declined",c.stop_gate(""))
        self.assertIn("UNVERIFIED",await self.agent.finish("time limit"))
        fixed=program.replace("Status: interim baseline","Calculated zero response under unloaded conditions")
        fixed+="\nMODEL.explain_zero('results.xlsx','Data','unloaded symmetric case')"
        await c.build(program=fixed,**dict(args,value=3))
        c.round+=1
        await self.agent.run_tool("engineering_review",dict(files=[]))
        self.assertFalse(c.needs_audit)
        good=self.output.read_bytes()
        self.assertIn("Retained",await c.build(program=program,**args))
        self.assertEqual(good,self.output.read_bytes())

    def test_all_zero_tables_and_independent_costs(self):
        with zipfile.ZipFile(self.output,"w") as z:
            for filename in ["first.xlsx","second.xlsx"]:
                z.writestr(filename,xlsx([["case","force"],["x",0],["y",0],["z",0]]))
            z.writestr("amount.xlsx",xlsx([["quantity","unit_price","total","item"],[3,2,7,"data"]]))
            z.writestr("lines.xlsx",xlsx([["item","cost_usd"],["a",10],["b",15]]))
        findings=audit_workbooks(self.output,self.folder)
        for group in ("INCOMPLETE all-zero","detail total mismatch","line arithmetic"):
            self.assertIn(group,str(findings))
        with self.assertRaisesRegex(ValueError,"incomplete"):
            check_file(self.output.with_name("copy.zip"),candidate=self.output)

    def test_citations_coverage_and_revision(self):
        p=self.folder/'project'
        p.mkdir()
        doc='Guide Rev 2.txt'
        (p/doc).write_text("4.2 Maximum flow 25 L/s")
        m=EngineeringModel()
        m.plan(["x"],["capacity"],["flow requirement"])
        m.cite("flow requirement",doc,"4.2","Rev 2")
        header=["document","clause","requirement","value","units"]
        for v,unit,expected in ((25,"L/s",1),(26,"L/s",0),(25,"kg",0)):
            with zipfile.ZipFile(self.output,"w") as z:
                z.writestr("evidence.xlsx",xlsx([header,[doc,"4.2","flow",v,unit]]))
            summary={}
            issues=audit_workbooks(self.output,self.folder,vars(m),summary)
            self.assertEqual(summary["requirements_linked"],expected)
            if not expected:
                self.assertIn("INCOMPLETE",str(issues))
        m.sources["flow requirement"]["revision"]="Rev 3"
        self.assertIn("revision unresolved",str(audit_workbooks(self.output,self.folder,vars(m))))

    async def test_bound_values_reopened_and_versioned(self):
        c=self.ctrl
        c.round=1
        book=xlsx([["case","reaction"],["peak",15]])
        generator="""MODEL.plan(['peak'],['force'],verify=True)
MODEL.example('fixture',2,2,0,'N','example 2')
MODEL.result('peak','force',15,'N','solver')
MODEL.bind('peak','force','table.xlsx','Data!B2')
MODEL.bind('peak','force','note.txt','force')
MODEL.bind('peak','force','output.json','v.0')
MODEL.bind('peak','force','table.csv','2,2')
(OUT/'note.txt').write_text('force = 15 N')
(OUT/'output.json').write_text('{"v":[15]}')
(OUT/'table.csv').write_text('case,N\\npeak,15')
(OUT/'table.xlsx').write_bytes("""+repr(book)+")"
        members=["table.xlsx","note.txt","output.json","table.csv"]
        r=json.loads(await c.build(members=members,program=generator))
        self.assertEqual(r["engineering"]["bindings"],4)
        self.assertEqual(await self.agent.review.files(),[])
        good=self.output.read_bytes()
        for before,after in [("force = 15","force = 16"),("peak,15","peak,16"),("[15]","[16]"),("Data!B2","Data!B5")]:
            with self.assertRaisesRegex(ValueError,"binding"):
                await c.build(members=members,program=generator.replace(before,after))
            self.assertEqual(good,self.output.read_bytes())
        record=Path(next(iter(self.agent.review.contracts.values()))["record"])
        record.write_text("{}")
        self.assertIn("record changed",str(await self.agent.review.files()))

    async def test_repair_after_solver_crash(self):
        c=self.ctrl
        c.review.steps=120  # Match the development budget, independently of the submission default.
        c.round=66
        msg=c.observe("build_delivery",{},"error: TypeError: 'float' object is not subscriptable")
        self.assertIn("shape",msg)
        for turn in range(67,70):
            self.assertIn("bash",[t["function"]["name"] for t in c.choose(turn,self.agent.tools)])
        self.assertIn("bash",[t["function"]["name"] for t in c.choose(70,self.agent.tools)])
        self.assertTrue({"build_delivery","bash"}<={t["function"]["name"] for t in c.choose(90,self.agent.tools)})

    def test_missing_declared_case(self):
        m=EngineeringModel()
        m.plan(["x","y"],["load"])
        with zipfile.ZipFile(self.output,"w") as z:
            z.writestr("one.xlsx",xlsx([["scenario","load"],["x",10]]))
        self.assertIn("planned cases absent",str(audit_workbooks(self.output,self.folder,vars(m))))
