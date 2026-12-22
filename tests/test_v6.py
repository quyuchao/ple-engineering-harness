"""Offline tests of delivery across turns, constraint provenance and hard limits."""
from pathlib import Path
import json
import tempfile
import unittest
import zipfile
import serve
from src.requirements import Requirements
from src.solution import EngineeringModel
from test_v4 import Session

ROW=dict(id="height",document="Basis.pdf",clause="1.2",revision="A",rule="Maximum height 8 m")

class Register(unittest.TestCase):
    def test_leads_need_confirmation(self):
        b=Requirements("Roof shall withstand 30 kPa. See appendix.")
        b.update(document="A",excerpt="Beam must meet the limit. Beam must meet the limit.")
        self.assertEqual(len(b.hints),2)
        self.assertFalse(b.rows)
        with self.assertRaises(ValueError):
            b.update(rows=[ROW,dict(ROW,id="other",revision="")])
        self.assertFalse(b.rows)
        b.update(rows=[ROW])
        m=EngineeringModel()
        m.attach(b.rows)
        self.assertEqual(m.required,["height"])
        with self.assertRaisesRegex(ValueError,"conflicting"):
            m.attach({"height":dict(ROW,clause="2")})

    def test_screen_before_optimizing(self):
        m=EngineeringModel()
        m.plan(["cold","hot"],["drift"])
        m.limit("drift",lower=-2,upper=2,source="spec rev B")
        def pair(x):
            return dict(cold=dict(drift=0),hot=dict(drift=x))
        opts={"over":(1,pair(-3)),"nan":(0,pair(float("nan"))),
              "missing":(0,{"cold":{"drift":0}}),"bad_cost":(float("inf"),pair(1))}
        self.assertIsNone(m.shortlist(opts)["winner"])
        opts.update({"ok":(90,pair(2)),"reserve":(100,pair(1))})
        self.assertEqual(m.shortlist(opts)["eligible"],["ok","reserve"])
        self.assertEqual(m.shortlist(opts,direction="max")["winner"],"reserve")

    def test_upper_lower_every_component(self):
        m=EngineeringModel()
        m.plan(["load","reverse"],["travel"])
        m.limit("travel",lower=-2,upper=2,source="Basis section 4")
        m.result("load","travel",[2,-2],"mm","calc",(2,))
        m.result("reverse","travel",[1,-3],"mm","calc",(2,))
        self.assertIn("reverse/travel",m.violations()[0])
        with self.assertRaisesRegex(ValueError,"hard limits"):
            m.save("unused")
        with self.assertRaises(ValueError):
            m.limit("travel",lower=-5,source="relaxed")

class AcrossTurns(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        s=Session()
        s.workdir=self.home.as_posix()
        self.a=serve.Agent(s)
        self.c=self.a.control
        self.c.scratch=(self.home/"state").as_posix()
        self.target=self.home/"out"/"final.zip"
        self.members=["note.txt","cost.json"]
        self.first="(OUT/'note.txt').write_text('Source A, section 2')"
        self.second="(OUT/'cost.json').write_text('{\"value\":30}')"

    async def partial(self):
        with self.assertRaisesRegex(ValueError,"Draft A saved"):
            await self.c.build(draft="A",members=self.members,program=self.first)
        self.assertFalse(self.target.exists())

    async def test_merge_only_same_design(self):
        await self.partial()
        with self.assertRaisesRegex(ValueError,"note.txt"):
            await self.c.build(draft="B",program=self.second)
        await self.c.build(draft="A",program=self.second)
        with zipfile.ZipFile(self.target) as z:
            self.assertEqual(set(z.namelist()),set(self.members))
            self.assertEqual(z.read("note.txt"),b"Source A, section 2")
        self.assertFalse(self.c.drafts)
        self.assertTrue(self.c.needs_audit)

    async def test_modification_rejected(self):
        await self.partial()
        path,_=next(iter(self.c.drafts.values()))
        Path(path,"note.txt").write_text("changed")
        self.assertIn("draft changed",await self.c.build(draft="A",program=self.second))
        self.assertFalse(self.target.exists())

    async def test_register_is_not_silently_lost(self):
        self.c.select_target("out/final.zip",self.members)
        msg=await self.a.run_tool("requirements_board",dict(rows=[ROW]))
        self.assertEqual(json.loads(msg)["confirmed"],1)
        with self.assertRaisesRegex(ValueError,"citation checks"):
            await self.c.build(existing="out/final.zip")
        self.assertTrue(self.c.stop_gate(""))
        await self.c.build(program="assert REGISTER['height']['revision']=='A'\n"+self.first+"\n"+self.second)
        self.assertTrue(self.c.best[self.target.as_posix()]["blockers"])

    async def test_cost_does_not_override_limit(self):
        code=("MODEL.plan(['hot'],['gap'])\n"
              "MODEL.limit('gap',upper=5,source='basis p.1')\n"
              "MODEL.result('hot','gap',4,'mm','solver')\n"+self.first+"\n"+self.second)
        await self.c.build(program=code,members=self.members,metric="cost",value=30)
        initial=self.target.read_bytes()
        fail=await self.c.build(program=code.replace(",4,",",6,"),metric="cost",value=1)
        self.assertIn("hard limits failed",fail)
        weakened=await self.c.build(program=code.replace("upper=5","upper=8"),metric="cost",value=1)
        self.assertIn("Retained incumbent",weakened)
        self.assertEqual(initial,self.target.read_bytes())
