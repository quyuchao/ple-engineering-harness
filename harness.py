# SPDX-License-Identifier: Apache-2.0
"""Optional structural calculation aid for the task-side Python environment."""
import asyncio
import re
import secrets
from pathlib import Path

import taskbridge


STRUCTURAL_TASK = re.compile(
    r"\b(?:finite[ -]element|diaphragm|wall loads?|wind (?:pressure|loads?)|"
    r"distributed loads?|support reactions?|structural analysis|lateral loads?)\b", re.I
)


async def structural_checks(session):
  """Offer a small independent reference calculation to relevant file tasks."""
  if (session.mcp_servers or not STRUCTURAL_TASK.search(session.instruction)
      or (session.time_left() or 0) < 120):
    return ""
  guidance = (
      "\n- For structural loads, trace cases by ID from the issued table to actual solver inputs. "
      "Check directional conventions against geometry and source data. Resolve conflicting signs "
      "explicitly and test both if ambiguous. Preserve spatial variation unless averaging is required. "
      "Compare signed nodal forces and first moments per loaded edge before assembly. "
      "Reconcile active supports with the final schedule and recompute governing cases."
  )
  name = "load_audit_" + secrets.token_hex(8)
  try:
    source = (Path(__file__).parent / "src" / "load_audit.py").read_text(encoding="utf-8")
    await asyncio.wait_for(session.write_file(f"/tmp/{name}.py", source), 5)
  except taskbridge.Cancelled:
    raise
  except (OSError, TimeoutError, taskbridge.TaskError, ValueError, RuntimeError):
    return guidance
  return guidance + (
      f" Optional reference in /tmp/{name}.py (Python). "
      "inward(start, end, inside) uses a local interior point. "
      "case_errors(expected, used) compares ID to (degrees, signed eccentricity). "
      "audit(stations, patches, normal, applied, atol=...) checks (start,end,intensity) "
      "patches against per-node (Fx,Fy). Use independent source inputs."
  )
