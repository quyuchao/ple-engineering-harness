import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock
import zipfile

import harness
import serve


class LocalSession:
    mcp_servers = []
    instruction = "Write the result to `output/final.zip`."
    final_message = ""

    def time_left(self):
        return 7200

    async def exec(self, cmd, timeout):
        # Only runs the reviewer's fixed Python audit program in a test directory.
        import shlex
        import sys
        args = shlex.split(cmd)
        assert args[:2] == ["python3", "-c"]
        proc = subprocess.run([sys.executable, *args[1:]], cwd=self.workdir,
                              timeout=timeout, capture_output=True, text=True)
        return {"exit_code": proc.returncode, "output": proc.stdout}


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session = LocalSession()
        self.session.workdir = Path(tmp.name).as_posix()
        self.review = harness.Review(self.session, 100, 1000)
        self.target = Path(tmp.name)/"output"/"final.zip"
        self.target.parent.mkdir()
        self.row = dict(name="A", value=2, unit="m", independent=2000,
                        check_unit="mm", abs_tol=0.001)

    async def test_early_exit(self):
        a = serve.Agent(self.session)
        reply = serve.Reply()
        reply.text = "done"
        a.complete = AsyncMock(return_value=reply)
        result = await a.run()
        self.assertIn("UNVERIFIED", result)
        self.assertEqual(a.complete.await_count, 6)

    async def test_missing_and_wrong_path(self):
        (self.target.parent/"other.zip").write_bytes(b"not it")
        self.assertIn("Repair", await self.review.message(3, True))

    async def test_broken_zip(self):
        for data in [b"", b"PK"]:
            self.target.write_bytes(data)
            self.assertTrue(await self.review.files())

    async def test_content(self):
        with zipfile.ZipFile(self.target, "w") as z:
            z.writestr("sheet.xlsx", b"not a workbook")
        self.assertTrue(await self.review.files())

    async def test_publish(self):
        t = self.target.as_posix()
        with zipfile.ZipFile(t, "w") as z:
            z.writestr("data.json", "{}")
        old = self.target.read_bytes()
        candidate = self.target.parent/"candidate '1.zip"
        candidate.write_bytes(b"PK")
        args = dict(files=[dict(path=t, members=["data.json"])],
                    candidate=candidate.as_posix(), target=t)
        self.assertTrue(json.loads(await self.review.audit(**args))["file_errors"])
        self.assertEqual(old, self.target.read_bytes())
        with zipfile.ZipFile(candidate, "w") as z:
            z.writestr("data.json", '{"x": 2}')
        await self.review.audit(**args, checks=[dict(self.row, value=3)])
        self.assertEqual(old, self.target.read_bytes())
        self.assertEqual([],json.loads(await self.review.audit(**args, checks=[self.row]))["file_errors"])
        self.assertEqual(candidate.read_bytes(), self.target.read_bytes())
        self.assertEqual("", await self.review.message(50, True))

    async def test_missing_member(self):
        with zipfile.ZipFile(self.target, "w") as z:
            z.writestr("data.json", "{}")
        msg = await self.review.audit(files=[dict(path=self.target.as_posix(), members=["report.pdf"])])
        self.assertIn("missing members", msg)

    def test_units(self):
        self.assertTrue(harness.compare_values([self.row])[0]["pass"])
        for changes in [{"unit":"A"}, {"value":float("nan")}, {"abs_tol":-1}]:
            with self.assertRaises(ValueError):
                harness.compare_values([dict(self.row, **changes)])

    def test_budget(self):
        self.assertEqual(self.review.fraction(35), .35)
        self.review.tokens = 810
        self.assertEqual(self.review.fraction(35), .81)
        self.session.time_left = lambda: 36
        self.assertGreater(self.review.fraction(35), .99)

    async def test_text_only(self):
        self.session.instruction = "Give a short answer"
        self.assertEqual("",await harness.Review(self.session, 50, 100).message(1, True))

    @staticmethod
    def xlsx(rows):
        import io
        from xml.sax.saxutils import escape
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,"w") as z:
            z.writestr("[Content_Types].xml","<Types/>")
            z.writestr("xl/workbook.xml",'<workbook xmlns:r="urn:r"><sheets><sheet name="Data" r:id="s1"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="s1" Target="worksheets/sheet1.xml"/></Relationships>')
            xml=[]
            for num, row in enumerate(rows,1):
                items = "".join(f'<c r="{chr(65+idx)}{num}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>'
                                for idx,v in enumerate(row))
                xml.append(f'<row r="{num}">{items}</row>')
            z.writestr("xl/worksheets/sheet1.xml","<worksheet><sheetData>"+"".join(xml)+"</sheetData></worksheet>")
        return stream.getvalue()

    def pack(self, rows, path=None):
        with zipfile.ZipFile(path or self.target,"w") as z:
            z.writestr("schedule.xlsx",self.xlsx(rows))

    def template(self, header):
        folder=self.target.parent.parent/"templates"
        folder.mkdir()
        (folder/"schedule_template.xlsx").write_bytes(self.xlsx([header]))

    async def test_packed_template_header(self):
        self.template(["unit","value"])
        self.pack([[],["m",1]])
        self.assertIn("header mismatch", str(await self.review.files()))
        self.pack([["unit","value"],["m",1]])
        self.assertEqual([],await self.review.files())

    def test_header_failure_preserves_prior(self):
        self.template(["unit","value"])
        self.pack([["unit","value"],["m",1]])
        before=self.target.read_bytes()
        candidate=self.target.with_name("new.zip")
        self.pack([["value","unit"],[1,"m"]],candidate)
        with self.assertRaisesRegex(ValueError,"header mismatch"):
            harness.check_file(self.target,candidate=candidate)
        self.assertEqual(before,self.target.read_bytes())

    def test_real_source_and_locator(self):
        hdr=["document","clause","requirement"]
        self.template(hdr)
        source=self.target.parent.parent/"project"
        source.mkdir()
        (source/"Design_Criteria_Rev2.txt").write_text("4.21 Flow: 30 L/s\n4.31 Capacity: 35 L/s")
        self.pack([hdr,["wrong.txt","4.21","Flow"],["Design Criteria Rev 2","4.2","Flow"]])
        issues=str(harness.audit_workbooks(self.target,source.parent))
        self.assertIn("source unresolved",issues)
        self.assertIn("clause unresolved",issues)
        self.pack([hdr,["Design Criteria Rev 2","4.21","Flow"]])
        self.assertEqual([],harness.audit_workbooks(self.target,source.parent))

    def test_totals_and_invalid_numbers(self):
        self.pack([["item","quantity","unit_price","total"],["X",2,10,40],["Total","","",7],["Y","inf","",""]])
        for group in ("line arithmetic","total arithmetic","invalid number"):
            self.assertIn(group,str(harness.audit_workbooks(self.target,self.target.parent.parent)))

    async def test_deadline_does_not_claim_success(self):
        agent=serve.Agent(self.session)
        agent.step=serve.MAX_STEPS
        agent.complete=AsyncMock()
        message=await agent.finish("No turns left")
        self.assertIn("UNVERIFIED",message)
        agent.complete.assert_not_awaited()

    async def test_absolute_and_relative_equivalent(self):
        self.session.workdir="/workspace"
        self.session.instruction="Write to "+chr(96)+"/workspace/job/output/final.zip"+chr(96)+". Save "+chr(96)+"output/final.zip"+chr(96)
        review=harness.Review(self.session,100,100)
        self.assertEqual(list(review.targets),["/workspace/job/output/final.zip"])
        self.assertEqual(review.resolve("output/final.zip"),"/workspace/job/output/final.zip")

    async def test_early_delivery_nudge(self):
        self.assertEqual("",await self.review.message(15))
        self.assertEqual("",await self.review.message(31))
        self.assertIn("Output still missing",await self.review.message(85))
        self.assertTrue(await self.review.message(87,final=True))

    async def test_uncertain_citations_do_not_erase_valid_file(self):
        folder=self.target.parent.parent/"project"
        folder.mkdir()
        (folder/"Document_Rev1.txt").write_text("A reference document")
        self.pack([["document","clause","requirement"],["Document Rev 1","Clause 1","Height"]])
        response=await self.review.message(40,True)
        self.assertIn("advisory",response)
        self.assertEqual("",await self.review.message(42,True))
        self.assertTrue(self.target.exists())
