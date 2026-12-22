"""End-to-end, no live model requests. Exercises real archive writes and recovery."""
import asyncio
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock
import zipfile

from controller import Controller, classify_output
from engineering import evaluate, improves
from harness import Review
import serve
import taskbridge
from vision import view


class Session:
    workdir = ""
    mcp_servers = []
    limits = {"exec_timeout_sec": 60}
    instruction = "Write the result to " + chr(96)+"out/final.zip"+chr(96)+"."
    final_message = ""
    remaining = 7200

    def time_left(self):
        return self.remaining

    async def log(self, _):
        pass

    async def exec(self, cmd, timeout):
        if cmd.startswith("python3 -c "):
            args=shlex.split(cmd)
            assert args[:2]==["python3","-c"]
            proc = subprocess.run([sys.executable, "-X", "utf8", "-"],input=args[2], cwd=self.workdir,
                                  timeout=timeout, capture_output=True, text=True,encoding="utf-8")
        else:
            if os.name=="nt":
                raise AssertionError("unexpected local shell")
            proc=subprocess.run(["bash","-c",cmd], cwd=self.workdir, timeout=timeout,
                                capture_output=True,text=True)
        return dict(exit_code=proc.returncode, output=proc.stdout+proc.stderr)

    async def read_file(self,name):
        return Path(name).read_bytes()


def reply(name=None, **kwargs):
    r=serve.Reply()
    r.finish="stop"
    if name:
        r.calls[0]=dict(name=name,arguments=json.dumps(kwargs),id="fn",
                        extra={},function_extra={})
    else:
        r.text="done"
    return r


class Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.session=Session()
        self.session.workdir=self.path.as_posix()
        self.r=Review(self.session,120,260000)
        self.c=Controller(self.r)
        self.c.scratch=(self.path/"private").as_posix()
        self.target=self.path/"out"/"final.zip"
        self.args=dict(target="out/final.zip",members=["amount.json"],
                       program="(OUT/'amount.json').write_text('{\"amount\":40}')",
                       metric="cost",direction="min",value=40,
                       checks=[dict(name="total",kind="cost",source="two items",
                                    inputs=[40,0,2,20])])

    def test_deadline_tools_and_recovery(self):
        tools=serve.TOOLS+serve.V4_TOOLS
        for step in (1,18,36,37,60,87):
            self.assertIn("bash",[t["function"]["name"] for t in self.c.choose(step,tools)])
        for step in (88,89,90):
            enabled=[t["function"]["name"] for t in self.c.choose(step,tools)]
            self.assertIn("build_delivery",enabled)
            self.assertIn("bash",enabled)
            self.assertTrue(self.c.allows("bash",{}))
        self.c.choose(91,tools)
        self.assertEqual("recover",self.c.phase)
        self.r.tokens=215000
        self.c.choose(92,tools)
        self.assertEqual("deliver",self.c.phase)

    def test_task_scope_and_names(self):
        self.session.instruction="Write to "+chr(96)+"out/next.zip"+chr(96)+".\n**1. "+chr(96)+"x.txt"+chr(96)+"**\n**2. "+chr(96)+"y.json"+chr(96)+"**"
        ctrl=Controller(Review(self.session,100,1000))
        self.assertEqual(next(iter(ctrl.review.targets.values())),["x.txt","y.json"])
        with self.assertRaises(ValueError):
            self.c.select_target("out/final.zip",["../bad.py"])

    async def test_missing_members_reported_before_packaging(self):
        self.target.parent.mkdir()
        path=self.target.as_posix()
        self.r.targets[path]=["notes.md","data.json"]
        await self.c.before_turn(55)
        self.c.choose(55,serve.TOOLS+serve.V4_TOOLS)
        self.assertIn("notes.md, data.json",self.c.guidance())
        self.assertFalse(list(self.path.rglob("*.zip")))
        (self.target.parent/"notes.md").write_text("Calculated values from the worksheet")
        (self.target.parent/"data.json").write_text('{"value":3}')
        await self.c.adopt()
        self.assertTrue(self.c.ready)
        self.assertFalse(self.c.package_gap)

    def test_solver_diagnostics(self):
        self.c.round=57
        msg=self.c.observe("bash",{},"exit_code=1\nAttributeError: 'A' object has no attribute 'b'")
        self.assertIn("signatures",msg)
        self.assertEqual(self.c.repair_until,60)
        self.assertEqual(classify_output("exit_code=2"),"execution")
        self.assertEqual(classify_output("exit_code=0"),"")
        self.assertIn("global component",self.c.observe("bash",{},"max shear 0.0\nsumFy 0.0"))
        self.assertEqual(self.c.observe("bash",{},"max shear 1.0\nsumFy 0.0"),"")

    async def test_automatic_packaging(self):
        self.target.parent.mkdir()
        self.r.targets[self.target.as_posix()]=["notes.md","data.json"]
        (self.target.parent/"notes.md").write_text("Computed quantities for request A")
        await self.c.before_turn(55)
        self.assertFalse(self.target.exists())
        (self.target.parent/"data.json").write_text('{"value":55}')
        await self.c.recover()
        self.assertTrue(self.c.ready)
        with zipfile.ZipFile(self.target) as archive:
            self.assertEqual(sorted(archive.namelist()),["data.json","notes.md"])
        self.assertFalse((self.target.parent/"bundle.zip").exists())

    async def test_rollback_and_dominance(self):
        await self.c.build(**self.args)
        baseline=self.target.read_bytes()
        for rejected in [
                dict(value=12,checks=[dict(self.args["checks"][0],inputs=[7,0,2,4])]),
                dict(value=1,checks=[]),dict(value=80),dict(metric="other")]:
            await self.c.build(**{**self.args,**rejected})
            self.assertEqual(self.target.read_bytes(),baseline)
        self.target.write_bytes(b"broken")
        await self.c.protect()
        self.assertEqual(self.target.read_bytes(),baseline)
        better=dict(self.args,value=36,
                    program=self.args["program"].replace("40","36"),
                    checks=[dict(self.args["checks"][0],inputs=[36,0,2,18])])
        await self.c.build(**better)
        with zipfile.ZipFile(self.target) as z:
            self.assertEqual(json.loads(z.read("amount.json"))["amount"],36)
        self.assertNotEqual(self.target.read_bytes(),baseline)

    async def test_reject_missing_member(self):
        self.args["members"].append("also-required.csv")
        with self.assertRaisesRegex(ValueError,"member"):
            await self.c.build(**self.args)
        self.assertFalse(self.target.exists())

    async def test_full_agent_can_repair_then_build_late(self):
        a=serve.Agent(self.session)
        a.control.scratch=self.c.scratch
        # Reproduce the local 120-turn profile, independently of submission defaults.
        a.review.steps=120
        a.step=87
        available=[]
        (self.path/"input.txt").write_text("supplied measurements")
        sequence=[reply("read_file",path="input.txt"),
                  reply("build_delivery",**self.args),reply()]
        async def complete(**kw):
            available.append([t["function"]["name"] for t in a.visible_tools()])
            return sequence.pop(0)
        a.complete=complete
        self.assertEqual(await a.run(),"done")
        self.assertTrue(all({"bash","build_delivery"}<=set(names) for names in available[:2]))
        self.assertEqual(a.control.published_at,89)
        self.assertTrue(self.target.exists())
        self.assertIn("bash",available[2])
        self.assertEqual(len(available),3)
        self.assertFalse(a.control.needs_audit)
        self.assertEqual(a.control.phase,"audit")

    async def test_singular_result_recovery(self):
        for _ in range(2):
            self.c.observe("bash", {"command":"model"},"MatrixRankWarning: Matrix is exactly singular")
        self.assertFalse(self.c.allows("bash",{"command":"model"}))
        self.assertTrue(self.c.allows("bash",{"command":"check mesh"}))
        self.c.choose(19,serve.V4_TOOLS)
        self.assertEqual(self.c.phase,"deliver")
        self.assertEqual(classify_output("exit code 0\nTraceback (most recent call last):"),"exception")
        self.assertEqual(classify_output("dx nan dy inf"),"nonfinite")

    async def test_premature_finish_is_recoverable(self):
        a=serve.Agent(self.session)
        a.review.steps=120
        a.control.scratch=self.c.scratch
        phases=[]
        sequence=[reply(),reply(),reply(),reply(),reply("build_delivery",**self.args),
                  reply("engineering_review",files=[]),reply()]
        async def complete(**kwargs):
            phases.append(a.control.phase)
            return sequence.pop(0)
        a.complete=complete
        self.assertEqual(await a.run(),"done")
        self.assertTrue(self.target.is_file())
        self.assertIn("deliver",phases)
        self.assertIn("recover",phases)
        self.assertEqual(phases[-2:],["audit","improve"])
        self.assertEqual(a.step,7)

    async def test_same_turn_audit_insufficient(self):
        self.c.round=37
        await self.c.build(**self.args)
        self.c.acknowledge_audit()
        self.assertTrue(self.c.needs_audit)
        self.c.round=38
        await self.r.audit(files=[])
        self.c.acknowledge_audit()
        self.assertFalse(self.c.needs_audit)

    async def test_direct_archive_needs_separate_review(self):
        a=serve.Agent(self.session)
        a.control.scratch=self.c.scratch
        a.review.targets[self.target.as_posix()]=["quantity.json"]
        self.target.parent.mkdir()
        with zipfile.ZipFile(self.target,"w") as z:
            z.writestr("quantity.json",'{"total":40}')
        a.complete=AsyncMock(side_effect=[reply(),reply("engineering_review",files=[]),reply()])
        self.assertEqual(await a.run(),"done")
        self.assertEqual(a.complete.await_count,3)
        self.assertTrue(a.control.ready)
        self.assertFalse(a.control.needs_audit)

    async def test_simple_single_file_finishes_without_extra_files(self):
        self.session.instruction="Write the answer to "+chr(96)+"result.txt"+chr(96)
        (self.path/"result.txt").write_text("test")
        a=serve.Agent(self.session)
        a.complete=AsyncMock(return_value=reply())
        self.assertEqual(await a.run(),"done")
        a.complete.assert_awaited_once()
        self.assertEqual([x.name for x in self.path.iterdir()],["result.txt"])

    async def test_bad_backup_can_be_repaired(self):
        self.c.round=37
        await self.c.build(**self.args)
        self.target.write_bytes(b"broken")
        Path(next(iter(self.c.best.values()))["backup"]).unlink()
        await self.c.protect()
        self.assertTrue(self.c.restore_failed)
        self.assertTrue(self.c.stop_gate("missing").startswith("Finish declined"))
        self.c.choose(38,serve.TOOLS+serve.V4_TOOLS)
        self.assertEqual(self.c.phase,"recover")

    async def test_deadline_after_checkpoint(self):
        a=serve.Agent(self.session)
        a.control.scratch=self.c.scratch
        await a.control.build(**self.args)
        a.step=a.review.steps
        a.complete=AsyncMock()
        self.assertIn("UNVERIFIED",await a.run())
        self.assertTrue(self.target.is_file())
        a.complete.assert_not_awaited()

    async def test_pending_restores_tools(self):
        self.r.pending.add("probe:flow")
        names=[item["function"]["name"] for item in self.c.choose(110,serve.TOOLS+serve.V4_TOOLS)]
        self.assertIn("verify_engineering",names)
        self.assertIn("build_delivery",names)

    async def test_use_time_or_tokens_even_with_turns_remaining(self):
        self.session.remaining=1300
        self.c.choose(2,serve.TOOLS+serve.V4_TOOLS)
        self.assertEqual(self.c.phase,"deliver")
        self.assertEqual(self.c.stop_gate("missing").startswith("UNVERIFIED"),False)
        self.r.tokens=self.r.token_cap
        self.assertTrue(self.c.stop_gate("missing").startswith("UNVERIFIED"))

    @unittest.skipIf(os.name=="nt","requires task bash")
    async def test_pipeline_exit_status(self):
        a=serve.Agent(self.session)
        self.assertIn("exit code 1", await a.bash("false | tail -1"))

    async def test_text_tasks_stay_interactive(self):
        self.session.instruction="Return only a textual response"
        a=serve.Agent(self.session)
        a.control.choose(110,serve.TOOLS)
        self.assertNotEqual(a.control.phase,"deliver")
        a.complete=AsyncMock(return_value=reply())
        self.assertEqual(await a.run(),"done")

    async def test_ledger_and_late_registration(self):
        a=serve.Agent(self.session)
        self.assertIn("Unit load",await a.run_tool("record_evidence",
            dict(facts=[dict(name="Unit load",value="4",unit="kN",source="table 1")])))
        result=await a.run_tool("engineering_review",dict(files=[dict(path="out/next.py")]))
        self.assertIn("next.py",result)
        self.assertEqual(len(a.review.targets),2)
        self.assertNotIn("Unit load",self.c.context())

    async def test_cancellation_propagates(self):
        self.session.exec=AsyncMock(side_effect=taskbridge.Cancelled())
        with self.assertRaises(taskbridge.Cancelled):
            await self.c.build(**self.args)

    async def test_bad_image_crop(self):
        with self.assertRaises(ValueError):
            await view(self.session,"x.png",self.c.scratch,crop=[.9,0,.2,1])

    def test_probes(self):
        for kind,args in [("balance",[.1,1,2,-3]), ("cost",[20,0,2,10]),
                          ("limit",[5,3,7]),("voltage_drop",[2,.05,.15]),
                          ("clearance",[.2,0,0,0,1,1,1,1.3,0,0,2,1,1])]:
            self.assertTrue(evaluate(kind,args)["passed"])
        for kind,args in [("clearance",[0,0,0,0,1,1,1,.5,.5,.5,2,2,2]),
                          ("balance",[.1,1,2]),("voltage_drop",[20,.2,1])]:
            self.assertFalse(evaluate(kind,args)["passed"])
        with self.assertRaises(ValueError):
            evaluate("balance",[.1,float("nan"),2])

    def test_route_geometry_and_contacts(self):
        # Straight section then a turn. The box is one unit from the outer surface.
        path=[1,1,1,1,0,0,0,3,0,0,0,10,0,0,10,10,0]
        finish=[10,10,0]
        clear=[2,2,-1,4,3,1]
        clash=[9,4,0,11,5,1]
        x=evaluate("route",path+finish+clear)
        self.assertTrue(x["passed"])
        self.assertEqual((x["length"],x["residual"]),(20,0))
        x=evaluate("route",path+finish+clear+clash)
        self.assertFalse(x["passed"])
        self.assertEqual((x["nearest_segment"],x["nearest_obstacle"]),(2,2))
        self.assertIsNone(evaluate("route",path+finish)["residual"])
        for bad in (path+[0,10,0],path+finish+[1],path[:11]+[9,1,0]+path[14:]+finish,
                    path[:11]+[0,0,0]+path[14:]+finish):
            with self.assertRaises(ValueError):
                evaluate("route",bad)

    async def test_bad_geometry_requires_correction(self):
        a=serve.Agent(self.session)
        check=dict(name="tray",kind="route",source="drawing crop A",
                   inputs=[1,1,1,1,0,0,0,2,0,0,0,10,0,0,10,0,0,2,1,0,3,4,1])
        result=await a.run_tool("verify_engineering",dict(checks=[check]))
        self.assertFalse(json.loads(result)["tray"]["passed"])
        self.assertIn("probe:tray",a.review.pending)
        check["inputs"][-5]=2
        await a.run_tool("verify_engineering",dict(checks=[check]))
        self.assertFalse(a.review.pending)

    async def test_more_checks_do_not_mask_regression(self):
        await self.c.build(**self.args)
        old=self.target.read_bytes()
        more=self.args["checks"]+[dict(name="extra",kind="limit",inputs=[4,0,5],source="brief")]
        for kw in (dict(value=41),dict(metric="other"),dict(metric="")):
            args={**self.args,**kw,"checks":more,"program":self.args["program"].replace("40","41")}
            self.assertIn("Retained",await self.c.build(**args))
            self.assertEqual(self.target.read_bytes(),old)

    async def test_fenced_generator_and_unfinished_code(self):
        fence=chr(96)*3
        body=fence+"python\n"+self.args["program"]
        with self.assertRaisesRegex(ValueError,"unfinished"):
            await self.c.build(**dict(self.args,program=body))
        self.assertFalse(self.target.exists())
        await self.c.build(**dict(self.args,program=body+"\n"+fence))
        self.assertTrue(self.target.is_file())

    def test_reject_truncated_python_even_in_archive(self):
        from harness import check_file
        f=self.path/"candidate.py"
        f.write_text("a=1\nb=2\nc=3\nd=4\n"*54)
        with self.assertRaisesRegex(ValueError,"repeated constant"):
            check_file(f)
        archive=self.path/"candidate.zip"
        with zipfile.ZipFile(archive,"w") as z:
            z.write(f,"script.py")
        with self.assertRaisesRegex(ValueError,"repeated constant"):
            check_file(archive)
        f.write_text("return 42")
        with self.assertRaises(SyntaxError):
            check_file(f)
        f.write_text("v=[]\n"+"v.append(1)\n"*60)
        self.assertGreater(check_file(f),0)

    async def test_cutoff_repair_and_separate_readback(self):
        a=serve.Agent(self.session)
        a.control.scratch=self.c.scratch
        first=reply()
        first.text="long incomplete response"*200
        first.finish="length"
        second=reply("build_delivery",**self.args)
        second.calls[0]["arguments"]='{"program":"truncated'
        second.finish="length"
        a.complete=AsyncMock(side_effect=[first,second,reply("build_delivery",**self.args),
                                         reply("engineering_review",files=[]),reply()])
        self.assertEqual(await a.run(),"done")
        self.assertEqual(a.control.published_at,3)
        self.assertNotIn("long incomplete",json.dumps(a.messages))
        self.assertFalse(a.control.needs_audit)

    async def test_missing_usage_and_cap(self):
        a=serve.Agent(self.session)
        truncated=reply()
        truncated.finish="length"
        a.max_output=4000
        await a.record(truncated)
        self.assertEqual(a.review.tokens,4000)
        a.review.token_cap=4000
        with self.assertRaises(serve.OutOfTime):
            await a.stream([],"auto",0)

    async def test_four_models_sdk_without_network(self):
        # Use the production OpenAI SDK and its SSE parser with an in-memory transport.
        import openai
        if int(openai.__version__.split('.')[0]) >= 3:
            import httpx2 as httpx
        else:
            import httpx
        from unittest.mock import patch
        for model in ("gemini-4-neon","gemini-4-hydrogen","gemini-4-carbon","claude-opus-5-5"):
            with self.subTest(model=model), patch.object(serve,"MODEL",model), \
                    patch.object(serve,"CACHE_MARK",model.startswith("claude")):
                a=serve.Agent(self.session)
                a.control.scratch=self.c.scratch+"/"+model
                self.session.usage=AsyncMock()
                seen=[]
                def handle(request):
                    req=json.loads(request.content)
                    self.assertEqual(req["model"],model)
                    names=[t["function"]["name"] for t in req["tools"]]
                    self.assertIn("skill",names)
                    self.assertIn("view_region",a.menu.specialists)
                    self.assertNotIn("view_region",names)
                    syscontent=req["messages"][0]["content"]
                    if model.startswith("claude"):
                        self.assertEqual(syscontent[0]["cache_control"]["type"],"ephemeral")
                    else:
                        self.assertIsInstance(syscontent,str)
                    self.assertLessEqual(req["max_completion_tokens"],8000-len(seen)*100)
                    seen.append(req["model"])
                    def event(delta,finish=None):
                        return "data: "+json.dumps(dict(id="offline",object="chat.completion.chunk",
                            created=0,model=model,choices=[dict(index=0,delta=delta,finish_reason=finish)],
                            usage=dict(prompt_tokens=200,completion_tokens=100,total_tokens=300)))+"\n\n"
                    if len(seen)<=3:
                        name,params=[("skill",dict(enable="build_delivery")),
                                     ("build_delivery",self.args),
                                     ("engineering_review",dict(files=[]))][len(seen)-1]
                        self.assertIn(name,names)
                        raw=json.dumps(params)
                        chunks=event(dict(tool_calls=[dict(index=0,id="fn"+str(len(seen)),
                            type="function",function=dict(name=name,arguments=raw[:8]))]))
                        chunks+=event(dict(tool_calls=[dict(index=0,
                            function=dict(arguments=raw[8:]))]),"tool_calls")
                    else:
                        chunks=event(dict(content="done"),"stop")
                    return httpx.Response(200,headers={"content-type":"text/event-stream"},
                                          text=chunks+"data: [DONE]\n\n")
                a.review.token_cap=8000
                async with openai.AsyncOpenAI(base_url="https://offline.invalid/v1",
                        api_key="offline",max_retries=0,
                        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle))) as sdk:
                    with patch.object(serve,"client",sdk):
                        self.assertEqual(await a.run(),"done")
                self.assertEqual(seen,[model]*4)
                self.assertEqual(self.session.usage.await_count,4)
                self.assertEqual(a.review.tokens,400)
                self.assertFalse(a.control.needs_audit)
                self.assertEqual(a.control.published_at,2)
                self.assertTrue(self.target.is_file())
                self.target.unlink()
