"""Regression cases for final handoff, retained evidence and app receipts."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_review import Session, archive, message
import serve
from src import assurance as qa, evidence as ev, inspect_task as it


class Handoff(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.session = Session(self.base)
        self.out = self.base/"output"/"summary.zip"
        self.out.parent.mkdir()
        self.good = archive("load.csv", "zone,load\nA,1\n")
        self.empty = archive("load.csv", "zone,load\n")
        self.review = qa.Review(self.session)

    async def test_required_missing_even_when_other_outputs_present(self):
        (self.out.parent/"notes.md").write_text("draft")
        self.assertIn("required deliverable missing", await self.review.final_check())

    async def test_new_file_immediately_after_scan(self):
        await self.review.start()
        self.review.observe("bash",{"command":"ls output/"}, "exit code 0\n")
        self.assertFalse(await self.review.feedback(serve))
        self.out.write_bytes(self.empty)
        self.review.observe("bash",{"command":"zip output/summary.zip load.csv"}, "exit code 0\n")
        self.assertFalse(await self.review.feedback(serve))
        self.assertIn("nonempty row",await self.review.final_check())

    async def test_bad_overwrite_even_when_review_consumed(self):
        self.out.write_bytes(self.good)
        self.assertFalse(await self.review.final_check())
        self.review.done=True
        self.out.write_bytes(self.empty)
        self.assertIn("nonempty row",await self.review.final_check())
        self.assertEqual(self.out.read_bytes(),self.empty)

    async def test_one_reminder_recheck_after_fix(self):
        calls=[]
        async def stream(agent,messages,*a,**kw):
            calls.append(messages[-1]["content"])
            if len(calls)==2:
                return message("",[("bash",dict(command="generate"))])
            return message("finished")
        async def generate(agent,*args):
            self.out.write_bytes(self.good)
            return "generated"
        with patch.object(serve.Agent,"stream",stream), patch.object(serve.Agent,"run_tool",generate):
            self.assertEqual(await serve.solve(self.session),"finished")
        self.assertEqual(len(calls),3)
        self.assertIn("required deliverable missing",calls[1])
        self.assertEqual(self.session.operations.count("handoff"),2)
        self.assertFalse(any("unresolved" in line for line in self.session.logs))

    async def test_no_repeated_loop(self):
        async def stream(agent,*args,**kwargs):
            self.assertLess(self.session.operations.count("handoff"),2)
            return message("incomplete")
        with patch.object(serve.Agent,"stream",stream):
            self.assertEqual(await serve.solve(self.session),"incomplete")
        self.assertEqual(self.session.operations.count("handoff"),2)
        self.assertTrue(any("unresolved" in line for line in self.session.logs))

    async def test_nonzip_and_crc_are_not_silent(self):
        self.out.write_bytes(b"PK\x03\x04invalid")
        self.assertIn("ZIP",await self.review.final_check())
        data=bytearray(self.good)
        data[data.index(b"zone,load")] ^= 1
        self.out.write_bytes(data)
        self.assertIn("CRC",await self.review.final_check())

    async def test_zip_member_list_from_instruction(self):
        self.session.instruction="Deliver output/summary.zip containing\n- `load.csv`\n- `summary.md`\n- `notes.md` (optional)"
        self.out.write_bytes(self.good)
        text=await self.review.final_check()
        self.assertIn("summary.md",text)
        self.assertNotIn("notes.md",text)

    async def test_named_file_after_many_scratch_files(self):
        for n in range(30):
            (self.out.parent/f"000{n}.csv").write_text("a,b\n1,2\n")
        self.out.write_bytes(self.empty)
        index=await qa.sandbox(self.session,"inventory",roots=["output"],outputs=True,targets=self.review.targets)
        self.assertIn("output/summary.zip",index)
        self.assertIn("nonempty row",await self.review.final_check())

    async def test_late_handoff(self):
        self.session.left=320
        await self.review.start()
        self.assertTrue(self.review.done)
        self.out.write_bytes(b"bad")
        self.assertIn("ZIP",await self.review.final_check())
        self.session.left=10
        self.assertEqual(await self.review.final_check(),"")

    async def test_office_damage(self):
        self.out.write_bytes(archive("report.xlsx",b"not an xlsx file"))
        self.assertIn("unreadable document",await self.review.final_check())
        self.out.write_bytes(archive("report.xlsx",archive("xl/workbook.xml","<unclosed>")))
        self.assertIn("broken office XML",await self.review.final_check())

    async def test_too_large_is_unverified(self):
        with patch.object(it,"LIMIT",3):
            with self.assertRaises(it.Unverified):
                it.members(self.good)

    def test_optional_side_file(self):
        _, required=qa.destinations("Write output/main.py\nOptional side file\nWrite output/log.json")
        self.assertEqual(required,["output/main.py"])

    def test_delimited(self):
        self.assertIn("fields",it.inspect_bytes("file.csv",b'a,b,c\n1,2\n'))
        self.assertIn("fields",it.inspect_bytes("file.tsv",b"a\tb\n1\t2\t3\n"))
        self.assertIn("malformed",it.inspect_bytes("file.csv",b'a,b\n"xx\n'))
        self.assertFalse(it.inspect_bytes("file.csv",b'a,b\n"a,b","z\nz"\n'))
        self.assertTrue(it.inspect_bytes("empty.md",b' \n '))

    def test_truncated_pdf(self):
        self.assertIn("trailer",it.inspect_bytes("report.pdf",b"%PDF-1.7\n"))
        self.assertIn("header",it.inspect_bytes("report.pdf",b"not a PDF"))


class Evidence(unittest.TestCase):
    def test_mandatory_in_middle_of_text(self):
        m=ev.Trail()
        m.remember("read_file",{"path":"issued.txt"},
                   "Revision 1\nLoad must not exceed 54 kN\nRevision 2\nRevision 3\nRevision 4\nRevision 5")
        for i in range(80):
            m.remember("read_file",{"path":"other.txt"},f"Version {i}")
        self.assertIn("Load must not exceed 54 kN",m.snapshot())
        self.assertIn("issued.txt",m.snapshot())
        self.assertIn("Version 79",m.snapshot())
        self.assertLessEqual(len(m.notes),18)

    def test_grouped_numeric_literals(self):
        self.assertEqual(ev.comparable("Voltage 1,000 V"),("voltage","V",1000))
        self.assertFalse(ev.discrepancy("Voltage 1,000 V","Voltage 1 kV"))
        self.assertEqual(ev.comparable("Q=45 kW"),("q","W",45000))
        self.assertEqual(ev.comparable("Load 1,234,567.5 N")[2],1234567.5)
        for x in ("Voltage 1,00 V","Voltage 1,000,00 V","Voltage 1,0.5 V","Q=1..0 W"):
            self.assertIsNone(ev.comparable(x),x)

    def test_engineering_unit_equivalence(self):
        for a,b in [("Load 230 plf","Load 0.23 kip/ft"),("Force 1 kip","Force 1000 lbf"),
                    ("Flow 23 L/s","Flow 0.023 m3/s"),("Flow 1 CFM","Flow 1 ft³/min"),
                    ("Velocity 1 ft/s","Velocity 0.3048 m/s"),("Length 1 ft","Length 12 in"),
                    ("Air 1 psi","Air 144 psf"),("Water 1 GPM","Water 1 US gal/min"),
                    ("Area 1 ft²","Area 0.09290304 m2"),("S=1 kVA","S=1000 VA"),
                    ("Heat 1 BTU/h","Heat 0.29307107017 W")]:
            with self.subTest(a=a):
                self.assertIsNotNone(ev.comparable(a))
                self.assertIsNotNone(ev.comparable(b))
                self.assertFalse(ev.discrepancy(a,b))
        self.assertTrue(ev.discrepancy("Load 230 plf","Load 12 plf"))
        self.assertFalse(ev.discrepancy("Power 1 kVA","Power 2 kW"))
        self.assertFalse(ev.discrepancy("Load 12 kip","Load 12 plf"))

    def test_failed_or_ambiguous_write_not_a_receipt(self):
        for text in ('{"ok":false,"error":"write failed"}','{"success":false}', '{"status":500}',
                     '{"result":{"isError":true}}','{"data":{"error":"no"}}','unknown','error: name'):
            t=ev.Trail()
            t.remember("app__update",{"id":"A"},text)
            self.assertIsNone(t.action,text)
            self.assertFalse(t.observed)

    def test_identity_and_service_match(self):
        t=ev.Trail()
        t.remember("mcp_call",{"tool":"app__update","arguments":'{"documentId":"A"}'},'{"ok":true}')
        for tool,args,res in [("other__get",{"id":"A"},'{"id":"A"}'),("app__get",{"id":"B"},'{"id":"B"}'),
                              ("app__get",{"id":"A"},'{"id":"B"}'),("app__get",{"id":"B"},'{"id":"A"}'),
                              ("app__get",{"id":"A"},'{"id":"A","ok":false}'),("app__get",{},"unknown")]:
            t.remember(tool,args,res)
            self.assertFalse(t.observed,tool)
        t.remember("app__get",{"documentId":"A"},'{"data":{"documentId":"A"}}')
        self.assertTrue(t.observed)
        t.remember("app__update",{"id":"B"},'{"ok":false}')
        self.assertFalse(t.observed)
        self.assertIsNone(t.action)

    def test_unidentified_lookup_is_never_verified(self):
        t=ev.Trail()
        t.remember("app__create",{},"ok")
        t.remember("app__get",{},"Revision B")
        self.assertFalse(t.observed)
