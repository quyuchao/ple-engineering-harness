"""Offline tests. Synthetic quantities only, never used as project design defaults."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import serve
from test_v4 import Session
from src import physics, skills


def values(**pairs):
    return [dict(name=k,value=v,unit=u,source="synthetic input") for k,(v,u) in pairs.items()]


def case(mode="required",speed=36):
    return dict(name="case A",mode=mode,basis="synthetic bound",comparison="max",
                threshold=dict(value=.1,unit="kPa"),law="wind_q",
                quantities=values(density=(1.2,"kg/m3"),speed=(speed,"km/h")))


class Laws(unittest.TestCase):
    def test_all_laws_with_mixed_units(self):
        tests=[
            ("wind_q",60,dict(speed=(36,"km/h"),density=(1.2,"kg/m3"))),
            ("resultant",2000,dict(pressure=(2,"kPa"),area=(1,"m2"))),
            ("moment",-1000,dict(force=(-2,"kN"),lever=(500,"mm"))),
            ("capacity",.5,dict(demand=(500,"N"),capacity=(1,"kN"))),
            ("mass_rate",2,dict(density=(1000,"kg/m3"),area=(10,"cm2"),velocity=(2,"m/s"))),
            ("storage_change",.6,dict(inflow=(2,"L/s"),outflow=(1,"L/s"),duration=(10,"min"))),
            ("heat_rate",42000,dict(mass_rate=(7200,"kg/h"),cp=(4.2,"kJ/(kg*K)"),delta_t=(5,"delta_degC"))),
            ("pump_input",2000,dict(flow=(10,"L/s"),rise=(100,"kPa"),efficiency=(50,"%"))),
            ("dc_drop",1,dict(current=(10,"A"),loop_resistance=(100,"mohm"))),
            ("loss",10,dict(rms_current=(10000,"mA"),resistance=(.1,"ohm"))),
            ("slope",.01,dict(fall=(10,"mm"),run=(1,"m"))),
            ("clear_gap",.35,dict(separation=(1,"m"),extent_a=(300,"mm"),
                                  extent_b=(300,"mm"),allowance=(50,"mm")))]
        self.assertEqual(set(physics.RULES),{x[0] for x in tests})
        for law,expected,q in tests:
            with self.subTest(law=law):
                self.assertAlmostEqual(physics.assess(law,values(**q),"compute")["value"],expected)
                self.assertTrue(physics.describe(law)["scope"])

    def test_dimensional_errors_and_domains(self):
        for args in [("dc_drop",values(current=(2,"V"),loop_resistance=(1,"ohm"))),
                     ("capacity",values(capacity=(0,"N"),demand=(1,"N"))),
                     ("wind_q",values(speed=(float("nan"),"m/s"),density=(1,"kg/m3"))),
                     ("pump_input",values(flow=(1,"L/s"),rise=(1,"Pa"),efficiency=(101,"%"))),
                     ("heat_rate",values(cp=(1,"J/(kg*K)"),mass_rate=(2,"kg/s"),delta_t=(30,"degC")))]:
            with self.assertRaises(ValueError):
                physics.assess(*args,"compute")

    def test_sensitivity_does_not_block(self):
        c=physics.Cases()
        self.assertEqual(c.run(**case("sensitivity",72))["status"],"fail")
        self.assertEqual(c.outstanding(),{})
        self.assertAlmostEqual(c.run(**case())["margin"],40)
        self.assertEqual(c.run(**case(speed=72))["value"],240)
        self.assertEqual(c.outstanding(),{"case A":"fail"})
        with self.assertRaises(ValueError):
            c.run(**case("sensitivity",36))
        with self.assertRaises(ValueError):
            c.run(**dict(case(),threshold={"value":400,"unit":"Pa"}))
        self.assertEqual(c.run(**dict(case(),quantities=[]))["status"],"unknown")
        self.assertEqual(c.outstanding(),{"case A":"unknown"})

    def test_invalid_recheck_never_reuses_success(self):
        cases=physics.Cases()
        cases.run(**case())
        bad=case()
        bad["quantities"][1]["unit"]="N"
        with self.assertRaises(ValueError):
            cases.run(**bad)
        self.assertEqual(cases.outstanding(),{"case A":"unknown"})
        self.assertEqual(skills.suggest("current phase of the thermal simulation"),["thermal"])

    def test_skills_are_methods(self):
        self.assertEqual(len(skills.GUIDES),40)
        self.assertTrue(all(len(skills.guide(k))>60 for k in skills.guide("catalog")))
        self.assertIn("structure",skills.suggest("Wind shear and structural loads"))
        self.assertEqual(skills.suggest("Hello"),[])
        self.assertLessEqual(len(skills.suggest("wind soil voltage routing clause")),2)


class V5Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.s=Session()
        self.s.instruction="Write to "+chr(96)+"design.json"+chr(96)
        self.s.workdir=self.root.as_posix()
        with patch.dict("os.environ",{"ENABLE_SKILLS":"1"}):
            self.a=serve.Agent(self.s)
        self.c=self.a.control
        self.c.scratch=(self.root/"scratch").as_posix()

    async def test_search_local_and_bounded(self):
        f=self.root/"spec.txt"
        f.write_text("Data only\n"+"Review clearance here\n"*10)
        req=dict(path=f.name,terms=["Clearance"])
        first=json.loads(await self.a.run_tool("search_evidence",req))
        self.assertEqual(first["matches"][0]["location"],"line 2")
        self.assertEqual(len(first["matches"]),8)
        req["start"]=first["next_start"]
        second=json.loads(await self.a.run_tool("search_evidence",req))
        self.assertEqual(len(second["matches"]),2)
        for path in ("https://invalid.example","../outside.txt","tests/test.txt"):
            with self.assertRaises(ValueError):
                await skills.search(self.s,path,["abc"])

    async def test_new_candidate_needs_new_case(self):
        self.c.round=1
        self.assertEqual(json.loads(await self.a.run_tool("physics_case",case()))["status"],"pass")
        await self.c.build("design.json",program="TARGET.write_text('{\"speed\":36}')")
        self.c.round=2
        await self.a.run_tool("engineering_review",dict(files=[]))
        self.assertTrue(self.c.needs_audit)
        self.assertEqual(self.c.cases.outstanding(),{"case A":"recheck"})
        self.assertIn("declined",self.c.stop_gate(""))
        data=json.loads((self.root/"design.json").read_text())
        await self.a.run_tool("physics_case",case(speed=data["speed"]))
        await self.a.run_tool("engineering_review",dict(files=[]))
        self.assertFalse(self.c.needs_audit)
        self.assertFalse(self.c.stop_gate(""))

    async def test_can_recover_evidence_in_delivery(self):
        self.c.observe("build_delivery",{},"error: missing file")
        self.c.observe("build_delivery",{},"error: missing file")
        self.c.choose(self.a.review.steps//2,self.a.tools)
        self.assertEqual(self.c.phase,"recover")
        self.assertTrue(self.c.allows("search_evidence",{}))
        self.assertIn("density",await self.a.run_tool("engineering_skill",{"topic":"wind_q"}))

    def test_ablation(self):
        with patch.dict("os.environ",{"ENABLE_SKILLS":"0"}):
            b=serve.Agent(self.s)
        self.assertNotIn("physics_case",{t["function"]["name"] for t in b.tools})
        self.assertIn("physics_case",{t["function"]["name"] for t in self.a.tools})
