"""Results from the author's own data files, computed by code.

A model never states a result. It writes analysis code; the code runs in a separate, locked-down Python
process on copies of the files, and only what the code reports is used:

  1. Each file is described by code (columns, types, ranges, a few rows): the model sees no more than that.
  2. The model writes pandas / numpy / scipy code that reports findings, tables and chart data through
     three helpers. It may not type a result into the code: a reported number that appears as a literal in
     the code and nowhere in the data is dropped.
  3. The code runs with no network, no API keys, no other programs and no writing outside its own folder,
     with a time limit. If it fails, the model sees the error and tries again (three attempts in all).
  4. The results are added to the author's notes under a heading that says they were computed from the data,
     so the writer and every number check in Prove treat them like the author's own numbers. The charts are
     drawn by the same code as every other chart, and the analysis code is kept for the author to read.
"""
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

from . import log, sandbox
from .llm import LLMBusy, LLMError, get_router

SUFFIXES = (".csv", ".tsv", ".xlsx", ".json", ".parquet")
MAX_FILES = 10
MAX_BYTES = 50 * 1024 * 1024
ATTEMPTS = 3
TIMEOUT = 180
MAX_CHARTS = 4
FOLDER = "data_analysis"
HEADING = "## Results computed by code from the author's data files"


class AnalysisError(RuntimeError):
    """The data could not be analysed."""


# ---------- reading and describing ----------

def data_files(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [p for p in sorted(folder.iterdir()) if p.is_file() and p.suffix.lower() in SUFFIXES]
    return [p for p in found if p.stat().st_size <= MAX_BYTES][:MAX_FILES]


def load(path):
    """{table name: DataFrame}. An Excel file gives one table per sheet."""
    import pandas as pd

    path, suffix = Path(path), Path(path).suffix.lower()
    if suffix == ".csv":
        return {path.name: pd.read_csv(path, sep=None, engine="python", encoding_errors="replace")}
    if suffix == ".tsv":
        return {path.name: pd.read_csv(path, sep="\t", encoding_errors="replace")}
    if suffix == ".xlsx":
        return {f"{path.name} [{sheet}]": frame for sheet, frame in pd.read_excel(path, sheet_name=None).items()}
    if suffix == ".json":
        try:
            return {path.name: pd.read_json(path)}
        except ValueError:
            return {path.name: pd.json_normalize(json.loads(path.read_text(encoding="utf-8")))}
    if suffix == ".parquet":
        return {path.name: pd.read_parquet(path)}
    raise AnalysisError(f"{path.name}: not a data file Prove can read")


def profile(path):
    """A short, factual description of one file, made by code."""
    import pandas as pd

    lines = []
    for name, frame in load(path).items():
        lines.append(f"### {name}: {len(frame):,} rows, {frame.shape[1]} columns")
        for column in list(frame.columns)[:40]:
            series = frame[column]
            missing = int(series.isna().sum())
            text = f"- `{column}` ({series.dtype})"
            if pd.api.types.is_numeric_dtype(series) and series.notna().any():
                text += f": min {series.min():.4g}, mean {series.mean():.4g}, max {series.max():.4g}"
            else:
                values = series.dropna().astype(str)
                distinct = values.nunique()
                text += f": {distinct} distinct value(s)"
                if distinct <= 12:
                    text += " (" + ", ".join(sorted(values.unique())[:12]) + ")"
            if missing:
                text += f", {missing} missing"
            lines.append(text)
        if frame.shape[1] > 40:
            lines.append(f"- … and {frame.shape[1] - 40} more columns")
        lines.append("First rows:\n```\n" + frame.head(5).to_string(max_cols=12, max_colwidth=24) + "\n```")
    return "\n".join(lines)


# ---------- running the code ----------

RUNNER = r'''
import atexit, json, math, os, sys
WORK = os.path.realpath(os.getcwd())
import numpy as np
import pandas as pd
try:
    import scipy.stats  # noqa: F401
except ImportError:
    pass

def _inside(path):
    try:
        return os.path.realpath(os.fsdecode(path)).startswith(WORK)
    except Exception:
        return False

BLOCKED = ("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.startfile",
           "ctypes.", "winreg.", "_winapi.CreateProcess", "webbrowser.", "urllib.Request", "http.client.")
CHANGES = ("os.remove", "os.unlink", "os.rmdir", "os.rename", "os.replace", "shutil.rmtree", "shutil.move", "os.mkdir",
           "os.chmod", "os.truncate", "os.symlink", "os.link")

def _hook(event, args):
    if event.startswith(BLOCKED):
        raise PermissionError(f"not allowed in the analysis: {event}")
    if event in CHANGES:
        for arg in args[:2]:
            if isinstance(arg, (str, bytes, os.PathLike)) and not _inside(arg):
                raise PermissionError(f"not allowed in the analysis: {event} outside its folder")
    if event == "open" and len(args) >= 2:
        path, mode = args[0], args[1]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
                  (isinstance(mode, int) and mode & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND))
        if writing and isinstance(path, (str, bytes, os.PathLike)) and not _inside(path):
            raise PermissionError("not allowed in the analysis: writing outside its folder")

_OUT = {"findings": [], "tables": [], "charts": []}

def _number(value):
    if isinstance(value, (bool, np.bool_)):
        raise TypeError("a result must be a number, not True/False")
    value = value.item() if hasattr(value, "item") else value
    if isinstance(value, int):
        return value
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("a result is NaN or infinite")
    if value.is_integer() and abs(value) < 1e15:
        return int(value)
    return float(f"{value:.4g}")

def finding(name, value, unit="", how=""):
    """One result: a name, the computed value, its unit, and how it was computed."""
    _OUT["findings"].append({"name": str(name)[:120], "value": _number(value), "unit": str(unit)[:30], "how": str(how)[:240]})

def table(name, data, caption=""):
    """A results table: a DataFrame (at most 20 rows and 8 columns are kept) or a list of dicts."""
    frame = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame = frame.iloc[:20, :8]
    rows = []
    for _, row in frame.iterrows():
        cells = []
        for cell in row.tolist():
            try:
                cells.append(_number(cell) if isinstance(cell, (int, float, np.number)) and not isinstance(cell, bool) else str(cell)[:40])
            except ValueError:
                cells.append("")
        rows.append(cells)
    _OUT["tables"].append({"name": str(name)[:80], "caption": str(caption)[:240], "columns": [str(c)[:30] for c in frame.columns], "rows": rows})

def chart(id, kind, title, caption, categories, series, x_label="", y_label="", log=False):
    """Chart data: kind bar / hbar / line, up to 8 categories and 4 series of computed values."""
    series = [{"name": str(s["name"])[:28], "values": [None if v is None else _number(v) for v in list(s["values"])[:8]]} for s in list(series)[:4]]
    _OUT["charts"].append({"id": str(id)[:40], "kind": str(kind), "title": str(title)[:80], "caption": str(caption)[:240],
                           "categories": [str(c)[:28] for c in list(categories)[:8]], "series": series,
                           "x_label": str(x_label)[:48], "y_label": str(y_label)[:48], "log": bool(log), "span": "column"})

@atexit.register
def _save():
    with open(os.path.join(WORK, "results.json"), "w", encoding="utf-8") as out:
        json.dump(_OUT, out)

sys.addaudithook(_hook)
code = open(os.path.join(WORK, "analysis.py"), encoding="utf-8").read()
exec(compile(code, "analysis.py", "exec"), {"__name__": "__main__", "pd": pd, "np": np,
                                           "finding": finding, "table": table, "chart": chart})
'''



def execute(code, files, timeout=TIMEOUT):
    """Run analysis code on copies of `files`. Returns (results, None) or (None, error text)."""
    with tempfile.TemporaryDirectory(prefix="prove_analysis_") as tmp:
        work = Path(tmp)
        (work / "data").mkdir()
        for path in files:
            (work / "data" / Path(path).name).write_bytes(Path(path).read_bytes())
        (work / "analysis.py").write_text(code, encoding="utf-8")
        (work / "runner.py").write_text(RUNNER, encoding="utf-8")
        # The sandbox: no network, no API keys, nothing readable but this copy of the data (the audit hook in the
        # runner is a second, softer line)
        env = {"MPLCONFIGDIR": str(work), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            done = sandbox.run([sys.executable, "-I", "runner.py"], work, read=sandbox.programs(), env=env,
                               timeout=timeout)
        except sandbox.SandboxError as error:
            return None, str(error)
        if done.timed_out:
            return None, f"the code ran longer than {timeout} seconds"
        if done.returncode != 0:
            return None, (done.stderr or done.stdout or "the code failed")[-2000:]
        try:
            return json.loads((work / "results.json").read_text(encoding="utf-8")), None
        except (OSError, ValueError):
            return None, "the code reported nothing"


# ---------- checking what the code reported ----------

def _norm(value):
    text = str(value).replace(",", "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.lstrip("+")


def code_literals(code):
    """Numbers typed into the code (comments removed)."""
    code = re.sub(r"#[^\n]*", "", code)
    return {_norm(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", code)}


def data_numbers(files):
    found = set()
    for path in files:
        try:
            for frame in load(path).values():
                for value in frame.select_dtypes("number").to_numpy().ravel()[:2_000_000]:
                    if value == value:
                        found.add(_norm(float(f"{float(value):.4g}")))
                        found.add(_norm(value))
        except Exception:  # noqa: BLE001 - a file that cannot be loaded here was already reported
            continue
    return found


def typed(value, literals, data):
    """A reported number the code may have typed instead of computing."""
    if value is None or value in (0, 1):
        return False
    key = _norm(value)
    return key in literals and key not in data


def _numbers_of(cell):
    if isinstance(cell, (int, float)):
        return [cell]
    return [float(n) for n in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", str(cell))]


def screen(results, code, files):
    """Drop every reported item that carries a number typed into the code. Returns (kept, dropped)."""
    literals, data = code_literals(code), data_numbers(files)
    kept, dropped = {"findings": [], "tables": [], "charts": []}, []
    for item in results.get("findings", []):
        if typed(item["value"], literals, data):
            dropped.append(f"finding '{item['name']}': {item['value']} is written in the code, not computed")
        else:
            kept["findings"].append(item)
    for item in results.get("tables", []):
        # text cells ("10.68 (3.67)") are screened too: a typed number must not hide in a string
        bad = [n for row in item["rows"] for c in row for n in _numbers_of(c) if typed(n, literals, data)]
        if bad:
            dropped.append(f"table '{item['name']}': {bad[0]} is written in the code, not computed")
        else:
            kept["tables"].append(item)
    for item in results.get("charts", [])[:MAX_CHARTS]:
        values = [v for s in item["series"] for v in s["values"]]
        bad = [v for v in values if typed(v, literals, data)]
        if bad:
            dropped.append(f"chart '{item['id']}': {bad[0]} is written in the code, not computed")
        elif len(item["categories"]) < 2 or not values:
            dropped.append(f"chart '{item['id']}': needs at least two categories and some values")
        else:
            kept["charts"].append(item)
    return kept, dropped


# ---------- notes ----------

def show(value):
    if isinstance(value, int):
        return str(value)
    return repr(value)


def summary(results, files):
    """The results as notes, under a heading that says where they come from."""
    names = ", ".join(Path(f).name for f in files)
    out = [HEADING, f"(Computed by analysis code that Prove ran on {names}. The code is in {FOLDER}/analysis.py.)", ""]
    for item in results["findings"]:
        line = f"- {item['name']}: {show(item['value'])}{(' ' + item['unit']) if item['unit'] else ''}"
        out.append(line + (f" ({item['how']})" if item["how"] else ""))
    for item in results["tables"]:
        out += ["", f"### Table: {item['caption'] or item['name']}", "| " + " | ".join(item["columns"]) + " |",
                "|" + "---|" * len(item["columns"])]
        out += ["| " + " | ".join(show(c) if isinstance(c, (int, float)) else str(c) for c in row) + " |" for row in item["rows"]]
    for item in results["charts"]:
        out += ["", f"### Chart data: {item['title']}"]
        for s in item["series"]:
            pairs = [f"{c} {show(v)}" for c, v in zip(item["categories"], s["values"]) if v is not None]
            out.append(f"- {s['name'] or item['y_label'] or 'value'}: " + "; ".join(pairs))
    return "\n".join(out) + "\n"


# ---------- the agent ----------

PROMPT = """You analyse an author's own data for their research paper. Write Python code that computes the results
the paper needs from the files below.

Rules:
- Read the files from the folder data/ by name, for example pd.read_csv("data/results.csv"). Excel: pd.read_excel.
- pandas (pd), numpy (np) and scipy.stats are available. No other libraries, no network, no plotting libraries.
- Report every result with these helpers, which are already defined:
    finding(name, value, unit="", how="")      one number; "how" says what was computed, e.g. "mean of accuracy over 5 seeds"
    table(name, dataframe_or_list_of_dicts, caption="")      a results table, at most 20 rows and 8 columns
    chart(id, kind, title, caption, categories, series, x_label="", y_label="", log=False)
        kind is "bar", "hbar" or "line"; at most 8 categories and 4 series; series = [{{"name": "...", "values": [...]}}]
        at most {charts} charts; the caption says what the chart shows, with no numbers in it
- Every reported value must be computed from the data. Never type a result into the code.
- Compute what the notes describe or the data plainly supports: the main comparisons between methods, groups or
  conditions, summary statistics, and trends. Run a statistical test only if the notes ask for one or the data has
  repeated runs or samples per group; then name the test in "how" and report its statistic and p-value.
- Keep column names exactly as in the data. Handle missing values explicitly (say so in "how").
- Report every mean with its standard deviation and n (as findings or in a table): a paper needs them and must
  not guess them.
- One unit per chart. Never rescale, normalise or divide values so that different measures share an axis; make
  separate charts instead. Chart values are exactly the values you report as findings or in tables.
- Do not print. Do not write files.

--- THE AUTHOR'S NOTES ---
{notes}

--- THE DATA FILES (described by code) ---
{profiles}
{feedback}
Answer with the code only, in one ```python block.
"""

FEEDBACK = """
--- YOUR PREVIOUS CODE FAILED ---
```python
{code}
```
Problem:
{error}
Fix it and answer with the whole corrected code.
"""


def _code(text):
    match = re.search(r"```(?:python)?\s*\n(.*?)```", text or "", re.S)
    code = (match.group(1) if match else text or "").strip()
    return code if "finding(" in code or "table(" in code or "chart(" in code else None


def fingerprint(files, notes):
    digest = hashlib.sha256(notes.encode())
    for path in files:
        digest.update(Path(path).name.encode())
        digest.update(Path(path).read_bytes())
    return digest.hexdigest()[:16]


def run(data_dir, notes, out_dir, router=None):
    """Analyse every data file in `data_dir`. Returns the analysis record (also saved in out_dir), or None
    when there are no data files. Raises AnalysisError when no attempt produced a result."""
    files = data_files(data_dir)
    if not files:
        return None
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key = fingerprint(files, notes)
    saved = out_dir / "analysis.json"
    if saved.exists():
        record = json.loads(saved.read_text(encoding="utf-8"))
        if record.get("fingerprint") == key:
            log("   using the earlier analysis of the same data")
            return record
    profiles = []
    for path in files:
        try:
            profiles.append(profile(path))
        except Exception as exc:  # noqa: BLE001
            profiles.append(f"### {path.name}: could not be read ({str(exc)[:160]})")
    described = "\n\n".join(profiles)
    (out_dir / "profiles.md").write_text(described, encoding="utf-8")
    router = router or get_router()
    feedback, code, problems = "", "", []
    for attempt in range(1, ATTEMPTS + 1):
        try:
            code = router.generate("writer", [PROMPT.format(notes=notes[:12000], profiles=described[:16000],
                                                            charts=MAX_CHARTS, feedback=feedback)],
                                   temperature=0, parse=_code)
        except LLMBusy:
            raise
        except LLMError as exc:
            raise AnalysisError(f"no model could write the analysis: {str(exc)[:160]}") from exc
        results, error = execute(code, files)
        if results is not None:
            kept, dropped = screen(results, code, files)
            if kept["findings"] or kept["tables"] or kept["charts"]:
                problems = dropped
                break
            error = "Nothing could be used. " + "; ".join(dropped) if dropped else "The code reported no results."
        log(f"   analysis attempt {attempt} failed: {error.strip().splitlines()[-1][:160]}")
        problems.append(f"attempt {attempt}: {error.strip().splitlines()[-1][:240]}")
        feedback = FEEDBACK.format(code=code, error=error[-1500:])
    else:
        (out_dir / "analysis.py").write_text(code, encoding="utf-8")
        raise AnalysisError("the analysis code did not produce usable results: " + "; ".join(problems[-2:]))
    (out_dir / "analysis.py").write_text(code, encoding="utf-8")
    record = {"fingerprint": key, "files": [p.name for p in files], "results": kept, "dropped": problems,
              "summary": summary(kept, files)}
    saved.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "summary.md").write_text(record["summary"], encoding="utf-8")
    log(f"   {len(kept['findings'])} finding(s), {len(kept['tables'])} table(s), {len(kept['charts'])} chart(s) from "
        f"{len(files)} file(s)" + (f"; {len(problems)} item(s) left out" if problems else ""))
    return record
