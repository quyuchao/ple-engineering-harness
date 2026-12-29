# SPDX-License-Identifier: Apache-2.0
"""Read-only task-side helper. Executed with python3 -I -B, outside the server."""
import ast
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zlib
import zipfile

LIMIT = 32 * 1024 * 1024
CHUNK = 4200
TEXT = {".md", ".txt", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".py", ".ifc"}
OFFICE = {".xlsx", ".docx", ".pdf", ".dxf"}
SUPPORTED = TEXT | OFFICE | {".zip"}
SKIP = {"tests", "verifier", "grader", "grading", "node_modules", "venv", "secrets", "logs", "private_env"}


def locate(path):
    root = Path.cwd().resolve()
    p = Path(path)
    if p.is_absolute():
        p = p.relative_to(root)
    if root == Path(root.anchor) or not p.parts or any(
            s.startswith((".", "__")) or s.lower() in SKIP for s in p.parts):
        raise ValueError("not a project file")
    full = root / p
    if (full.resolve() != full or not full.is_file() or full.stat().st_size > LIMIT
            or full.stat().st_nlink != 1 or full.suffix.lower() not in SUPPORTED):
        raise ValueError("unsupported file")
    return full


def digest(data):
    return hashlib.sha256(data).hexdigest()


def members(data, *, office=False):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if len(names) > (1024 if office else 256):
            raise Unverified("archive member limit")
        if len(names) != len(set(names)):
            raise ValueError("unsupported archive")
        if sum(i.file_size for i in z.infolist()) > LIMIT:
            raise Unverified("expanded archive exceeds inspection limit")
        for i in z.infolist():
            p = PurePosixPath(i.filename)
            if (not p.parts or p.is_absolute() or ".." in p.parts or "\\" in i.filename
                    or stat.S_ISLNK(i.external_attr >> 16) or i.flag_bits & 1):
                raise ValueError("unsafe member")
        return names


def excerpt(name, data, page):
    ext = Path(name).suffix.lower()
    if ext in TEXT:
        text = data.decode("utf-8-sig", "replace")
        return text[page*CHUNK:(page+1)*CHUNK]
    if ext == ".pdf":
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(stream=data, filetype="pdf") as doc:
            return doc[page].get_text()[:CHUNK]
    if ext == ".docx":
        from xml.etree import ElementTree
        members(data, office=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            raw = z.read("word/document.xml")
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            raise ValueError("unsupported document")
        document = ElementTree.fromstring(raw)
        text = "\n".join("".join(e.itertext()) for e in document.findall(".//{*}p"))
        return text[page*CHUNK:(page+1)*CHUNK]
    if ext == ".xlsx":
        import openpyxl
        members(data, office=True)
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        try:
            sheet = wb.worksheets[page]
            return json.dumps([wb.sheetnames, sheet.title,
                               list(sheet.iter_rows(max_row=24, max_col=12, values_only=True))],
                              default=str, ensure_ascii=False)[:CHUNK]
        finally:
            wb.close()
    if ext == ".dxf":
        import ezdxf
        from collections import Counter
        doc = ezdxf.read(io.TextIOWrapper(io.BytesIO(data), encoding="cp1252", newline=None))
        return json.dumps(Counter(e.dxf.layer for e in doc.modelspace()).most_common(80))[:CHUNK]
    raise ValueError("unsupported format")


class Unverified(ValueError):
    """The sandbox cannot establish validity. Never report this as corrupt."""


def office_check(ext, data):
    from xml.etree import ElementTree as ET
    members(data, office=True)
    key = "xl/workbook.xml" if ext == ".xlsx" else "word/document.xml"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if key not in z.namelist() or not z.getinfo(key).file_size:
            return "missing office document root"
        if z.testzip() is not None:
            return "office archive CRC mismatch"
        content = z.read(key)
        if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
            raise Unverified("unsupported XML")
        try:
            tree = ET.fromstring(content)
        except ET.ParseError:
            return "broken office XML"
        if ext == ".xlsx" and not tree.findall(".//{*}sheet"):
            return "workbook without sheets"
    if ext == ".xlsx":
        try:
            import openpyxl
        except ImportError:
            return ""  # ZIP integrity and XML were checked
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
        try:
            if not wb.sheetnames:
                return "no readable worksheets"
            for sheet in wb.worksheets[:24]:
                next(sheet.iter_rows(max_row=1, max_col=32, values_only=True), None)
        finally:
            wb.close()
    return ""


def inspect_bytes(name, data):
    ext = Path(name).suffix.lower()
    if not data or (ext in TEXT and not data.strip()):
        return "empty file"
    if ext in {".csv", ".tsv"}:
        rows = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace"), newline=""),
                          delimiter="\t" if ext == ".tsv" else ",", strict=True)
        width = count = 0
        try:
            for row in rows:
                if not any(v.strip() for v in row):
                    continue
                if not count:
                    width = len(row)
                elif len(row) != width:
                    return f"line {rows.line_num}: {len(row)} fields vs {width} in header"
                count += 1
        except csv.Error as exc:
            if "field larger" in str(exc):
                raise Unverified("oversized field") from exc
            return f"malformed delimited text near line {rows.line_num}"
        if count <= 1:
            return f"only {count} nonempty row(s), check whether data were required"
    if ext == ".py":
        try:
            ast.parse(data)
        except SyntaxError as exc:
            return f"Python syntax error at line {exc.lineno}"
    if ext == ".json":
        try:
            json.loads(data)
        except (ValueError, UnicodeError):
            return "not readable as JSON"
    if ext == ".ifc":
        if b"ISO-10303-21;" not in data[:4096].upper() or b"END-ISO-10303-21;" not in data[-4096:].upper():
            return "missing IFC STEP opening or closing marker"
    if ext == ".dxf" and not data.startswith(b"AutoCAD Binary DXF"):
        try:
            if not json.loads(excerpt(name, data, 0)):
                return "no entities found in model space; check layouts"
        except ImportError:
            raise Unverified("DXF reader unavailable")
    if ext in {".xlsx", ".docx"}:
        return office_check(ext, data)
    if ext == ".pdf":
        if b"%PDF-" not in data[:1024] or not re.search(rb"startxref\s+[0-9]+\s+%%EOF", data[-4096:]):
            return "invalid PDF header or missing cross-reference trailer"
        try:
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
        except ImportError:
            return ""
        with fitz.open(stream=data, filetype="pdf") as doc:
            if not doc.page_count or doc.needs_pass:
                return "no accessible PDF pages"
            doc.load_page(0)
            doc.load_page(doc.page_count - 1)
    return ""


def schema(name, body):
    """Read the declared names, not the reference geometry or design values."""
    ext = Path(name).suffix.lower()
    if ext == ".dxf":
        import ezdxf
        doc = ezdxf.read(io.TextIOWrapper(io.BytesIO(body), encoding="cp1252", newline=None))
        names = {layer.dxf.name.casefold() for layer in doc.layers}
        if "template" not in Path(name).stem.casefold():
            names.update(e.dxf.layer.casefold() for e in doc.modelspace())
        return {"layers": names - {"0", "defpoints"}}
    if ext == ".xlsx":
        import openpyxl
        members(body, office=True)
        wb = openpyxl.load_workbook(io.BytesIO(body), data_only=False, read_only=True)
        try:
            result = {"worksheets": set(wb.sheetnames)}
            for sheet in wb.worksheets[:24]:
                row = next(sheet.iter_rows(max_row=1, max_col=64, values_only=True), ())
                header = {v.strip() for v in row if isinstance(v, str) and v.strip()}
                if len(header) >= 2:
                    result["headers " + sheet.title] = header
            return result
        finally:
            wb.close()
    if ext in {".csv", ".tsv"}:
        line = next(csv.reader(io.StringIO(body.decode("utf-8-sig")), delimiter="\t" if ext==".tsv" else ","), [])
        return {"headers": {v.strip() for v in line if v.strip()}}
    return {}


def template_observations(name, body, templates):
    item = Path(name)
    if item.suffix.lower() not in {".dxf", ".xlsx", ".csv", ".tsv"}:
        return []
    stem = item.stem.casefold()
    candidates = [p for p in templates if Path(p).suffix.lower() == item.suffix.lower()
                  and Path(p).stem.casefold() in (stem + "_template", "template_" + stem)]
    if len(candidates) != 1:
        return []
    path = candidates[0]
    try:
        data = locate(path).read_bytes()
        if digest(data) != templates[path]:
            return []
        expected, actual = schema(path, data), schema(name, body)
    except (ImportError, OSError, RuntimeError, ValueError, zipfile.BadZipFile, KeyError):
        return []
    notices = []
    for group, wanted in expected.items():
        if group.startswith("headers ") and group[8:] not in actual.get("worksheets", []):
            continue
        missing = sorted(wanted - actual.get(group, set()))
        if missing:
            notices.append(f"{item.name}: compare {Path(path).name}, absent {group}: "
                           + ", ".join(missing[:10])[:230])
    return notices[:4]


def describe(path, templates=None):
    """Keep confirmed structural defects separate from skipped/bounded checks."""
    templates = templates or {}
    observations, names, unchecked = [], [], []
    summary = dict(observations=observations, members=names, unchecked=unchecked)
    try:
        data = locate(path).read_bytes()
    except (OSError, ValueError):
        unchecked.append("file unavailable or exceeds inspection limits")
        return summary
    summary["sha"] = digest(data)

    def check(name, body):
        try:
            issue = inspect_bytes(name, body)
            if issue:
                observations.append(name[:120] + ": " + issue)
            elif templates and len(observations) < 6:
                observations.extend(template_observations(name, body, templates))
        except (Unverified, ImportError, NotImplementedError) as exc:
            unchecked.append(name[:120] + ": " + type(exc).__name__)
        except Exception as exc:
            observations.append(name[:120] + ": unreadable document (" + type(exc).__name__ + ")")

    if path.lower().endswith(".zip"):
        try:
            names.extend(members(data))
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if not any(not i.is_dir() for i in z.infolist()):
                    observations.append("empty archive")
                for info in z.infolist():
                    if not info.is_dir():
                        check(info.filename, z.read(info))  # validates each member's CRC
        except (Unverified, NotImplementedError, ImportError) as exc:
            unchecked.append("archive: " + str(exc)[:90])
        except (zipfile.BadZipFile, EOFError, RuntimeError, ValueError, OSError, zlib.error) as exc:
            why = "CRC mismatch" if "CRC" in str(exc).upper() else "malformed or unreadable ZIP"
            observations.insert(0, why)
    else:
        check(path, data)
    observations[6:] = []
    unchecked[4:] = []
    return summary


def matches(path, target):
    return path == target or path.endswith("/" + target)


def output_paths(roots, targets):
    """Collect paths before limiting previews. Named files always get priority."""
    base = Path.cwd().resolve()
    ranked, skipped = [], []
    incomplete = False
    seen = 0
    for index, (folder, dirs, names) in enumerate(os.walk(base)):
        if index > 4096 or seen > 12000:
            incomplete = True
            break
        dirs[:] = sorted((d for d in dirs if not d.startswith((".", "__")) and d.lower() not in SKIP),
                         key=lambda d: (d.lower() not in roots, d))
        rel = Path(folder).relative_to(base)
        if not any(d.lower() in roots for d in rel.parts):
            continue
        seen += len(names)
        for name in names:
            path = (rel/name).as_posix()
            if name.startswith(".") or len(path) > 360:
                continue
            rank = next((i for i,t in enumerate(targets) if matches(path,t)), len(targets))
            if Path(name).suffix.lower() in SUPPORTED:
                ranked.append((rank, not name.lower().endswith(".zip"), path))
            else:
                skipped.append(path)
    return [p for _,_,p in sorted(ranked)], incomplete, skipped


def handoff(roots, targets, templates, required, manifest=None):
    paths, incomplete, skipped = output_paths(roots, targets)
    issues, unchecked = [], []
    if incomplete:
        unchecked.append("scan limit reached")
    if not incomplete:
        for target in required:
            if not any(matches(path, target) for path in paths + skipped):
                issues.append([target, "required deliverable missing"])
        if not (paths or skipped or required):
            issues.append(["/".join(roots), "empty output directory; verify the required handoff"])
    if skipped:
        unchecked.append("unsupported types present")
    selected = [p for p in paths if any(matches(p, t) for t in targets)] or paths
    if len(selected) > 12:
        unchecked.append("only the first 12 prioritized outputs checked")
    for path in selected[:12]:
        info = describe(path, templates)
        issues.extend([path, message] for message in info["observations"])
        unchecked.extend(info["unchecked"])
        if info["members"]:
            actual = {PurePosixPath(n).name for n in info["members"]}
            for target, names in (manifest or {}).items():
                if matches(path, target):
                    absent = [n for n in names if n not in actual]
                    if absent:
                        issues.append([path, "check listed ZIP members not found: " + ", ".join(absent[:8])])
        if len(issues) >= 6:
            break
    return {"issues": issues[:6], "unchecked": unchecked[:4], "seen": len(paths)}


def inventory(roots, outputs=False, targets=()):
    # Index original files once. Later checks read only candidate locations.
    base = Path.cwd().resolve()
    if base == Path(base.anchor):
        return {}
    roots = set(roots)
    if outputs:
        paths, _, _ = output_paths(roots, targets)
        found = {}
        for p in paths[:12]:
            try:
                found[p] = "candidate:" + digest(locate(p).read_bytes())
            except (OSError, ValueError):
                continue
        return found
    files, total, seen, chars = {}, 0, 0, 0
    for index, (folder, dirs, names) in enumerate(os.walk(base)):
        if index > 4096:
            break
        dirs[:] = sorted((d for d in dirs if not d.startswith((".", "__")) and d.lower() not in SKIP),
                         key=lambda d: (d.lower() not in roots, d))
        rel = Path(folder).relative_to(base)
        inside = any(d.lower() in roots for d in rel.parts)
        for name in sorted(names):
            seen += 1
            if seen > 6000 or len(files) >= 220 or chars > 11200:
                return files
            path = (rel/name).as_posix()
            if len(path) > 360 or Path(path).suffix.lower() not in SUPPORTED:
                continue
            try:
                p = locate(path)
                if inside:
                    files[path] = "candidate:" + digest(p.read_bytes())
                elif total + p.stat().st_size <= 128 * 1024 * 1024:
                    total += p.stat().st_size
                    files[path] = digest(p.read_bytes())
                chars += len(path)
            except (OSError, ValueError):
                continue
    return files


def probe(path, member="", page=0):
    if type(page) is not int or not 0 <= page < 1000:
        raise ValueError("invalid page")
    full = locate(path)
    data = full.read_bytes()
    report = {"sha": digest(data)}
    if full.suffix.lower() == ".zip":
        names = members(data)
        if not member:
            return dict(report, members=names[:64])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            data = z.read(member)
    elif member:
        raise ValueError("not an archive")
    return dict(report, text=excerpt(member or full.name, data, page))


if __name__ == "__main__":
    import sys
    import contextlib
    op, params = json.loads(sys.argv[1])
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = {"inventory": inventory, "describe": describe, "probe": probe, "handoff": handoff}[op](**params)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"skipped": type(exc).__name__}))
