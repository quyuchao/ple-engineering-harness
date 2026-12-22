"""Model-facing menu, selective feedback and protected readback, without inference."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from pathlib import Path
from test_v4 import Session, reply
from src.interface import CORE
import serve

class LeanInterface(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.session=Session()
        self.session.workdir=self.root.as_posix()
        with patch.dict(os.environ,{"ENABLE_SKILLS":"1"}):
            self.a=serve.Agent(self.session)
        self.c=self.a.control
        self.c.scratch=(self.root/"scratch").as_posix()

    def names(self):
        return {x["function"]["name"] for x in self.a.visible_tools()}

    def test_brief_opening_and_app_tools(self):
        self.assertEqual(self.names(),CORE)
        self.assertLessEqual(len(serve.SYSTEM.split()),350)
        self.a.tools.append(serve.tool("project__inspect","Check project",[]))
        self.a.tools.extend(serve.MCP_TOOLS)
        self.assertTrue({"mcp_call","mcp_find","project__inspect"}<=self.names())

    async def test_temporary_access_and_task_isolation(self):
        self.a.step=3
        msg=await self.a.run_tool("skill",dict(enable="requirements_board"))
        self.assertIn("available",msg)
        for self.a.step in (4,5,6):
            self.assertIn("requirements_board",self.names())
        other=serve.Agent(self.session)
        self.assertNotIn("requirements_board",{x["function"]["name"] for x in other.visible_tools()})
        self.a.step=7
        self.assertEqual(self.names(),CORE)
        self.assertIn("error:",await self.a.run_tool("skill",dict(enable="unregistered")))

    async def test_optional_detail_not_repeated(self):
        await self.a.run_tool("skill",{"enable":"build_delivery"})
        self.assertNotIn("MODEL.shortlist",json.dumps(self.a.visible_tools()))
        self.assertIn("MODEL.shortlist",await self.a.run_tool("skill",{"topic":"delivery"}))
        self.assertIn("density",await self.a.run_tool("skill",{"topic":"wind_q"}))

    async def test_guides_off_preserves_delivery(self):
        with patch.dict(os.environ,{"ENABLE_SKILLS":"0"}):
            a=serve.Agent(self.session)
        self.assertIn("error:",await a.run_tool("skill",{"enable":"physics_case"}))
        self.assertIn("available",await a.run_tool("skill",{"enable":"build_delivery"}))
        self.assertIn("MODEL.plan",await a.run_tool("skill",{"topic":"delivery"}))

    def test_late_repair_tools_not_locked(self):
        self.a.review.pending.add("probe:axial")
        self.c.choose(self.a.review.steps,self.a.tools)
        self.assertTrue(CORE|{"verify_engineering"}<=self.names())
        self.assertTrue(self.c.allows("bash",{"command":"echo repair"}))

    async def test_repeated_notice_still_blocks_final(self):
        self.a.review.files=AsyncMock(return_value=["bad header"])
        self.assertIn("bad header",await self.a.review.message(45))
        self.assertEqual("",await self.a.review.message(80))
        self.assertIn("bad header",await self.a.review.message(81,final=True))

    async def test_no_unrequested_work_for_long_text(self):
        self.session.instruction="Explain the following argument in words. "+"Reasoning example. "*100
        a=serve.Agent(self.session)
        a.complete=AsyncMock(return_value=reply())
        self.assertEqual(await a.run(),"done")
        a.complete.assert_awaited_once()

    async def test_new_turn_readback_does_not_hide_pending_limit(self):
        self.c.round=5
        await self.c.build(members=["quantity.json"],program="(OUT/'quantity.json').write_text('{}')")
        self.c.round=6
        self.a.review.pending.add("probe:force")
        warning=await self.a.review.message(6,final=True)
        self.assertIn("force",warning)
        self.c.acknowledge_audit()
        self.assertTrue(self.c.needs_audit)
