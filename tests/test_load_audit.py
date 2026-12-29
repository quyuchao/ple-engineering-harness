"""Synthetic load cases only. Exercise the same task-side module the solver receives."""
import unittest
from pathlib import Path
import sys
import tempfile
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_review import Session
from src.load_audit import audit, case_errors, inward, project
import serve
import taskbridge


class LoadChecks(unittest.TestCase):
    def test_local_orientation_independent_of_traversal(self):
        for start, end in [((4,1),(4,7)), ((4,7),(4,1))]:
            self.assertEqual(inward(start,end,(3,5)), (-1,0))
            self.assertEqual(inward(start,end,(5,5)), (1,0))
            with self.assertRaises(ValueError):
                inward(start,end,(4,3))

    def test_integrates_partial_nonuniform_intervals(self):
        nodes = [-3, -1, 0, 2, 6]
        loads = [(-2, 1, 4), (0, 4, -2)]
        force = project(nodes, loads)
        self.assertAlmostEqual(sum(force), 4)
        self.assertAlmostEqual(sum(s*f for s,f in zip(nodes,force)), -22)
        self.assertEqual(project([0,2], [(0,1,4)]), [3,1])
        actual = [(0.6*f, -0.8*f) for f in force]
        self.assertEqual(audit(nodes, loads, (0.6,-0.8), actual, atol=1e-9)["mismatched_nodes"], [])

    def test_same_resultant_wrong_moment(self):
        result = audit([0,1,2], [(0,1,2)], (1,0), [(0.5,0),(1,0),(0.5,0)], atol=1e-8)
        self.assertEqual(result["normal_force_error"], 0)
        self.assertEqual(result["first_moment_error"], 1)
        self.assertEqual(result["mismatched_nodes"], [0,2])

    def test_same_resultant_and_moment_wrong_distribution(self):
        result = audit([0,1,2], [(0,2,1)], (0,1), [(0,1),(0,0),(0,1)], atol=1e-8)
        self.assertEqual(result["normal_force_error"], 0)
        self.assertEqual(result["first_moment_error"], 0)
        self.assertEqual(result["mismatched_nodes"], [0,1,2])

    def test_wrong_sign_and_transverse_component(self):
        r = audit([0,1], [(0,1,2)], (-1,0), [(1,0),(-1,1)], atol=1e-9)
        self.assertEqual(r["mismatched_nodes"], [0,1])

    def test_invalid_geometry_and_values(self):
        for nodes,loads in [([1,1], []), ([0,2], [(1,3,4)]), ([0,1], [(0,1,float("nan"))])]:
            with self.assertRaises(ValueError):
                project(nodes,loads)
        with self.assertRaises(ValueError):
            audit([0,1], [], (0,0), [(0,0)]*2, atol=0)

    def test_mapping_checks_direction_and_pair_sign(self):
        required = dict(a=(360,0), b=(20,-0.1), c=(45,0), d=(80,0))
        actual = dict(b=(20,0.1), a=(0,0), c=(90,0), e=(0,0))
        self.assertEqual(case_errors(required,actual), dict(b="eccentricity", c="direction",
                                                           d="missing", e="unexpected"))


class Delivery(unittest.IsolatedAsyncioTestCase):
    async def test_optional_install(self):
        with tempfile.TemporaryDirectory() as td:
            session = Session(Path(td))
            self.assertEqual(await serve.structural_checks(session), "")
            session.instruction = "Use a finite-element analysis for the retaining structure."
            hint = await serve.structural_checks(session)
            path, = session.notes
            self.assertIn(path, hint)
            self.assertIn("def project(", session.notes[path])
            session.mcp_servers = [object()]
            self.assertEqual(await serve.structural_checks(session), "")
            session.mcp_servers = []
            session.left = 15
            self.assertEqual(await serve.structural_checks(session), "")
            self.assertEqual(len(session.notes), 1)

    async def test_unavailable_and_cancel(self):
        session = Session(None)
        session.instruction = "Model the distributed load."
        session.write_file = AsyncMock(side_effect=OSError())
        self.assertNotIn("/tmp/", await serve.structural_checks(session))
        session.write_file = AsyncMock(side_effect=taskbridge.Cancelled())
        with self.assertRaises(taskbridge.Cancelled):
            await serve.structural_checks(session)
