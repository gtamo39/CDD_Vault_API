#!/usr/bin/env python3
"""
app.py — Local-only FastAPI server for drag-drop WuXi -> CDD Vault imports.

LOCALHOST ONLY. This app handles SMILES / compound IDs / assay values, so it
MUST NOT be exposed off this machine — it binds to 127.0.0.1 and the CDD token
is read server-side (from ~/.cdd_token) and never sent to the browser.

Pipeline (reusing the tested CLI modules):
  upload  -> read Upload tab (convert_upload) -> detect protocol (detect_protocol)
          -> per submission unit: reconcile identifier + drop blank-id rows +
             stage a CSV in a temp dir + evaluate mapping (import_to_protocol)
  submit  -> build payload + submit_slurp per unit (raises SlurpError on 422)
  status  -> slurp_status per slurp id (frontend polls)

Only column NAMES and counts cross to the browser — never cell values. Staged
CSVs live in a temp dir (nothing written into the repo) and are cleared on exit.
"""

import atexit
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

# The CLI modules live in <repo>/python/; this file is <repo>/webapp/app.py,
# so the repo root is one level up.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import yaml
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import check_cdd_commit as ccc
import convert_upload as cu
import detect_protocol as dp
import get_protocol_data as gpd
import import_to_protocol as itp
import notify
from get_library import API_BASE, make_session  # noqa: F401  (API_BASE via itp)

VERIFY_TOL, VERIFY_REL = 0.01, 0.01  # value tolerances for the commit check

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / "config" / "config.yaml"
TOKEN_FILE = Path("~/.cdd_token").expanduser()
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Temp staging for converted CSVs — cleared on process exit; never in the repo.
STAGE_DIR = Path(tempfile.mkdtemp(prefix="cdd_webapp_"))
atexit.register(lambda: shutil.rmtree(STAGE_DIR, ignore_errors=True))

CONFIG = cu.apply_global_ignores(yaml.safe_load(CONFIG_PATH.read_text()))
VAULT = CONFIG.get("vault", 7108)
# (sheet, block title) of each PK report that a `dosing:` block reads
PK_REPORTS = {(b["report"]["sheet"], b["report"]["block_title"])
              for b in CONFIG["protocols"].values() if b.get("dosing") and b.get("report")}

# file_id -> staged unit (raw header/rows kept so a protocol change can re-convert).
STAGE = {}
_SESSION = None  # lazily built read/write CDD session


# ---------- helpers ----------

def _block(pid):
    protos = CONFIG.get("protocols") or {}
    return protos.get(pid) or protos.get(str(pid))


def _importable_protocols():
    """Config blocks that can actually be imported to (have a mapping template)."""
    out = []
    for pid, b in (CONFIG.get("protocols") or {}).items():
        if b.get("mapping_template") and (b.get("readouts") or b.get("species")):
            out.append({"pid": int(pid), "name": b.get("name"), "alias": b.get("alias")})
    return sorted(out, key=lambda x: x["name"] or "")


def _session():
    global _SESSION
    if _SESSION is None:
        if not TOKEN_FILE.exists():
            raise HTTPException(400, f"CDD token file not found: {TOKEN_FILE} "
                                     "(a read/write token is required to submit)")
        tok = TOKEN_FILE.read_text().strip()
        if not tok:
            raise HTTPException(400, f"CDD token file is empty: {TOKEN_FILE}")
        _SESSION = make_session(tok)
    return _SESSION


def _unit_view(fid):
    """The browser-safe view of a staged unit — names + counts only, no values."""
    e = STAGE[fid]
    return {
        "file_id": fid,
        "parent": e["parent"],
        "species": e.get("species"),
        "split": e.get("split"),   # e.g. 'route: PO', 'cell line: MDCK II'
        "protocol_pid": e.get("pid"),
        "protocol_name": e.get("name"),
        "rows": e.get("kept", len(e.get("raw_rows", []))),
        "dropped_blank_id": e.get("dropped", 0),
        "renamed_identifier": bool(e.get("renames")),
        "mapping_ok": e.get("mapping_ok", False),
        "unmapped": e.get("unmapped", []),   # column names — schema, safe
        "missing": e.get("missing", []),     # column names — schema, safe
        "unknown_batches": e.get("unknown_batches", []),   # batch ids absent from CDD
        "invalid": e.get("invalid", []),   # column + row count (+ the offending text, e.g. NA)
        "problem": e.get("problem"),       # why a PK file is not clearly cassette or single — kinds and counts only
        "status": e.get("status", "needs-selection"),
        "candidates": e.get("candidates", []),
    }


def _already_uploaded(header, rows, pid, lookups):
    """Best-effort duplicate check: True if EVERY compound in this unit already
    exists in CDD with matching numeric values. Returns False if it can't check
    (no token / network error / no rows) so staging never breaks on it."""
    if not rows or not TOKEN_FILE.exists():
        return False
    try:
        if pid not in lookups:
            lookups[pid] = ccc.cdd_lookup(_session(), VAULT, pid)
        res = ccc.check_unit({"header": header, "rows": rows}, lookups[pid],
                             _block(pid), VERIFY_TOL, VERIFY_REL)
        return res["checked"] > 0 and not res["missing"] and not res["mismatch"]
    except Exception as ex:  # no token / network / etc. — fall back to normal ready
        print(f"WARN: duplicate check skipped (pid {pid}): {ex}")
        return False


def _unregistered_batches(header, rows, block, cache):
    """Identifiers in this unit that are not registered as batches in CDD.

    CDD rejects the whole file when a batch id is unknown (the usual cause is a
    CRO sending the MOLECULE id without its '-NNN' batch suffix). Returns [] if
    the check cannot run, so a token/network problem never blocks an upload.
    """
    if not rows or not TOKEN_FILE.exists():
        return []
    hdr_norm = [cu._norm(h) for h in header]
    idents = list((block.get("identifiers") or {}).values())
    i = next((hdr_norm.index(cu._norm(n)) for n in idents if cu._norm(n) in hdr_norm), None)
    if i is None:
        return []
    try:
        return ccc.missing_batches(_session(), VAULT,
                                   {r[i] for r in rows if i < len(r)}, cache)
    except Exception as ex:
        print(f"WARN: batch-id check skipped: {ex}")
        return []


def _invalid_cells(header, rows, pid, block, cache):
    """Cells CDD would reject: empty in a required readout, or text in a Number
    readout. The readout flags are read live (once per pid per request), so a flag
    changed in CDD applies at once. Returns [] if the check cannot run, so a
    token/network problem never blocks an upload."""
    if not rows or not TOKEN_FILE.exists():
        return []
    try:
        if pid not in cache:
            cache[pid] = gpd.readout_definitions(_session(), VAULT, pid)
        return cu.invalid_cells(header, rows, block, cache[pid])
    except Exception as ex:
        print(f"WARN: value check skipped (pid {pid}): {ex}")
        return []


def _stage_unit(fid, parent, species, header, rows, pid, candidates=None, lookups=None, batch_cache=None,
                split=None, defs=None, report_blocks=None):
    """Convert (if a pid is known) + evaluate + store a submission unit. Before
    flagging a unit `ready`, check CDD for an existing identical upload and flag
    it `already-uploaded` instead (to avoid submitting the same data twice), then
    flag it `invalid-values` if CDD would reject a cell (blank required, text in a number).

    A PK block first gets the cassette check: the file name `parent`, its PK Report count in
    `report_blocks` {(sheet, title): count}, the Upload tab layout and the block's `dosing:`
    must agree, else the unit is `dosing-mismatch` and nothing else runs."""
    e = STAGE.setdefault(fid, {})
    e.update(parent=parent, species=species, split=split, raw_header=header, raw_rows=rows,
             pid=pid, candidates=candidates or [], report_blocks=report_blocks or {}, problem=None)
    if pid is None:
        e.update(csv_path=None, name=None, mapping_ok=False, unmapped=[], missing=[],
                 kept=len(rows), dropped=0, renames={}, status="needs-selection")
        return _unit_view(fid)

    block = _block(pid)
    if block is None:
        e.update(status="error", name=f"pid {pid} not in config", mapping_ok=False)
        return _unit_view(fid)
    spec = block.get("report") or {}
    problem = cu.dosing_problem(block, parent, header,
                                e["report_blocks"].get((spec.get("sheet"), spec.get("block_title"))))
    if problem:
        e.update(csv_path=None, header=None, conv_rows=None, name=block.get("name"), mapping_ok=False,
                 unmapped=[], missing=[], kept=len(rows), dropped=0, renames={}, unknown_batches=[],
                 invalid=[], problem=problem, status="dosing-mismatch")
        return _unit_view(fid)
    h2, renames = cu.reconcile_identifier(header, block)
    r2, dropped = cu.drop_blank_identifier_rows(h2, rows, block)
    r2, corrections = cu.apply_corrections(h2, r2, block)
    csv_path = STAGE_DIR / f"{fid}.csv"
    cu.write_csv(csv_path, h2, r2)
    res = itp.evaluate_mapping(h2, block, missing_id_rows=0)
    unknown = _unregistered_batches(h2, r2, block, batch_cache if batch_cache is not None else {})
    ready = res["ok"] and bool(block.get("mapping_template")) and len(r2) > 0 and not unknown
    status = "ready" if ready else ("unknown-batches" if unknown else "needs-selection")
    invalid = []
    if ready and _already_uploaded(h2, r2, pid, lookups if lookups is not None else {}):
        status = "already-uploaded"
    elif ready:
        invalid = _invalid_cells(h2, r2, pid, block, defs if defs is not None else {})
        status = "invalid-values" if invalid else "ready"
    e.update(csv_path=str(csv_path), header=h2, conv_rows=r2, name=block.get("name"),
             project=block.get("project"), mapping_template=block.get("mapping_template"),
             mapping_ok=res["ok"], unmapped=res["unmapped"], missing=res["missing"],
             kept=len(r2), dropped=dropped, renames=renames, corrections=corrections,
             unknown_batches=unknown, invalid=invalid, status=status)
    return _unit_view(fid)


def _summary_rows():
    """Per-compound rollup across staged units, first-seen order. Each row:
      batch_id, run_date, study_number, assays[list]

    Metadata only — no measured values (the email renderers use batch_id/run_date/
    assays; study_number is browser-only). The CDD-vs-file value comparison lives
    in /api/compare, not here.
    """
    order, per = [], {}
    for e in STAGE.values():
        pid, header, rows = e.get("pid"), e.get("header"), e.get("conv_rows")
        if not (pid and header and rows):
            continue
        block = _block(pid) or {}
        label = block.get("label") or block.get("name") or f"PID {pid}"
        hdr_norm = [cu._norm(h) for h in header]
        idents = list((block.get("identifiers") or {}).values())
        idx = next((hdr_norm.index(cu._norm(n)) for n in idents if cu._norm(n) in hdr_norm), None)
        if idx is None:
            continue
        date_idx = next((i for i, h in enumerate(hdr_norm) if h.lower() in ("date", "run date")), None)
        study_idx = next((i for i, h in enumerate(hdr_norm) if h.lower() == "study number"), None)
        for r in rows:
            bid = str(r[idx]).strip() if idx < len(r) and r[idx] is not None else ""
            if not bid:
                continue
            d = per.get(bid)
            if d is None:
                d = per[bid] = {"assays": [], "dates": [], "studies": []}
                order.append(bid)
            if label not in d["assays"]:
                d["assays"].append(label)
            if date_idx is not None and date_idx < len(r):
                dv = str(r[date_idx]).strip()
                if dv and dv not in d["dates"]:
                    d["dates"].append(dv)
            if study_idx is not None and study_idx < len(r):
                sv = str(r[study_idx]).strip()
                if sv and sv not in d["studies"]:
                    d["studies"].append(sv)
    return [{"batch_id": b, "run_date": ", ".join(per[b]["dates"]),
             "study_number": ", ".join(per[b]["studies"]), "assays": per[b]["assays"]}
            for b in order]


# ---------- app ----------

app = FastAPI(title="WuXi → CDD import")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/protocols")
def protocols():
    return {"protocols": _importable_protocols()}


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    """Accept one or more .xlsx; return a flat list of submission units."""
    units = []
    lookups = {}   # pid -> CDD data, fetched once per request for the dup check
    batch_cache = {}   # molecule-batch id -> registered? reused across units
    defs = {}          # pid -> live readout flags (type, required), read once per request
    for uf in files:
        raw = STAGE_DIR / f"raw_{uuid.uuid4().hex}.xlsx"
        raw.write_bytes(await uf.read())
        try:
            header, rows = cu.read_upload_sheet(raw)
            rows = cu.normalize_species(header, rows, cu.species_alias_map(CONFIG))
            blocks = {s: cu.count_titles(raw, *s) for s in PK_REPORTS}
        except cu.UploadSheetError as ex:
            fid = uuid.uuid4().hex
            STAGE[fid] = {"parent": uf.filename, "species": None, "pid": None,
                          "name": str(ex), "status": "error", "raw_rows": [],
                          "kept": 0, "mapping_ok": False}
            units.append(_unit_view(fid))
            continue
        finally:
            raw.unlink(missing_ok=True)

        det = dp.detect(header, CONFIG)
        cands = det.get("candidates", [])
        if det["status"] == "species_group":
            for species, srows in (cu.split_species(header, rows) or []):
                pid = det["species_pids"].get(species) or det["species_pids"].get(
                    species.title()) or det["species_pids"].get(species.capitalize())
                units.append(_stage_unit(uuid.uuid4().hex, uf.filename, species,
                                         header, srows, pid, cands, lookups=lookups, batch_cache=batch_cache,
                                         defs=defs, report_blocks=blocks))
        elif det["status"].endswith("_group"):   # route, cell line, species + route: split on those values
            cols = [k.replace("_", " ") for k in det["split_keys"]]
            pids = {tuple(map(cu.split_key, v)): p for v, p in det["split_pids"].items()}
            for values, vrows in (cu.split_rows(header, rows, cols) or []):
                units.append(_stage_unit(uuid.uuid4().hex, uf.filename, None, header, vrows,
                                         pids.get(tuple(map(cu.split_key, values))), cands, lookups=lookups,
                                         batch_cache=batch_cache, defs=defs, report_blocks=blocks,
                                         split=", ".join(f"{c}: {v}" for c, v in zip(cols, values))))
        elif det["status"] == "single":
            units.append(_stage_unit(uuid.uuid4().hex, uf.filename, None,
                                     header, rows, det["pid"], cands, lookups=lookups, batch_cache=batch_cache,
                                     defs=defs, report_blocks=blocks))
        else:  # unknown / ambiguous — user must pick from the dropdown
            units.append(_stage_unit(uuid.uuid4().hex, uf.filename, None,
                                     header, rows, None, cands, lookups=lookups, report_blocks=blocks))
    return {"units": units}


@app.post("/api/recheck")
def recheck(payload: dict = Body(...)):
    """Re-stage a unit against a user-chosen protocol; returns the updated view."""
    fid, pid = payload.get("file_id"), payload.get("pid")
    e = STAGE.get(fid)
    if e is None:
        raise HTTPException(404, "unknown file_id")
    return _stage_unit(fid, e["parent"], e.get("species"),
                       e["raw_header"], e["raw_rows"], int(pid) if pid else None,
                       e.get("candidates"), lookups={}, split=e.get("split"),
                       report_blocks=e.get("report_blocks"))


@app.post("/api/submit")
def submit(payload: dict = Body(...)):
    """Submit every listed ready unit to CDD. Returns per-unit slurp id or error."""
    session = _session()
    out = []
    for item in payload.get("units", []):
        fid = item.get("file_id")
        e = STAGE.get(fid)
        if e is None or not e.get("csv_path") or e.get("status") != "ready":
            out.append({"file_id": fid, "error": "not ready to submit"})
            continue
        slurp_payload = itp.build_payload(
            project=e["project"], mapping_template=e["mapping_template"], autoreject=True)
        try:
            sid = itp.submit_slurp(session, VAULT, e["csv_path"], slurp_payload, verbose=False)
            out.append({"file_id": fid, "slurp_id": sid})
        except itp.SlurpError as ex:
            out.append({"file_id": fid, "error": str(ex), "status": ex.status,
                        "web_url": ex.web_url})
    return {"results": out}


@app.get("/api/status")
def status(ids: str = ""):
    """Poll one or more slurp ids; return state + committed/total counts."""
    session = _session()
    out = []
    for sid in [int(s) for s in ids.split(",") if s.strip()]:
        obj = itp.slurp_status(session, VAULT, sid)
        out.append({
            "slurp_id": sid,
            "state": obj.get("state", "unknown"),
            "records_committed": obj.get("records_committed"),
            "total_records": obj.get("total_records"),
        })
    return {"statuses": out}


@app.get("/api/summary")
def summary():
    """Per-compound → assays rollup for the staged batch. NOTE: unlike the other
    endpoints, this intentionally returns compound batch ids to the LOCAL browser
    (localhost) — the per-compound view the operator asked for."""
    return {"compounds": _summary_rows()}


@app.get("/api/compare")
def compare():
    """CDD-vs-file value comparison for staged compounds already in CDD. Returns
    long-format rows (batch_id, cdd_compound_name, experiment, cdd_value,
    wuxi_value, match) — the same data as `check_cdd_commit --compare`, for the
    LOCAL browser only (carries CDD + file values; never emailed). Best-effort:
    empty list if no token / nothing overlaps."""
    if not TOKEN_FILE.exists():
        return {"rows": [], "note": "no CDD token — comparison unavailable"}
    session, detail, out = _session(), {}, []
    for e in STAGE.values():
        pid = e.get("pid")
        if not pid or not e.get("conv_rows"):
            continue
        try:
            if pid not in detail:
                detail[pid] = ccc.build_comparison(session, VAULT, pid)
            runs_by, name_by, rnames = detail[pid]
            rows = ccc.comparison_rows({"header": e["header"], "rows": e["conv_rows"]},
                                       runs_by, name_by, rnames, _block(pid),
                                       VERIFY_TOL, VERIFY_REL)
        except Exception as ex:
            print(f"WARN: comparison skipped (pid {pid}): {ex}")
            continue
        for batch_id, cdd_name, experiment, cdd_v, wuxi_v, match in rows:
            out.append({"batch_id": batch_id, "cdd_compound_name": cdd_name,
                        "experiment": experiment, "cdd_value": cdd_v,
                        "wuxi_value": wuxi_v, "match": match})
    return {"rows": out}


@app.post("/api/clear")
def clear():
    """Drop all staged units server-side. Called on page load and on Clear so the
    summary/compare/verify reflect only the current batch (STAGE is a global dict;
    a browser refresh alone doesn't reset it)."""
    STAGE.clear()
    return {"cleared": True}


@app.post("/api/verify")
def verify(payload: dict = Body(...)):
    """Verify committed units against CDD (existence + numeric values). Returns
    per-unit ok + counts and an overall `success` (drives the azure SUCCESS
    button). Counts only — no compound ids/values cross to the browser."""
    session = _session()
    lookups, results = {}, []
    for fid, e in STAGE.items():
        pid = e.get("pid")
        if not pid or not e.get("conv_rows"):
            continue
        if pid not in lookups:
            lookups[pid] = ccc.cdd_lookup(session, VAULT, pid)
        res = ccc.check_unit({"header": e["header"], "rows": e["conv_rows"]},
                             lookups[pid], _block(pid), VERIFY_TOL, VERIFY_REL)
        results.append({"file_id": fid, "ok": not res["missing"] and not res["mismatch"],
                        "checked": res["checked"], "matched": res["matched"],
                        "missing": len(res["missing"]), "mismatch": len(res["mismatch"])})
    return {"results": results, "success": bool(results) and all(r["ok"] for r in results)}


@app.post("/api/email-summary")
def email_summary(payload: dict = Body(...)):
    """Email the per-compound summary table to the configured recipient. The body
    carries compound batch ids by explicit owner authorization (see wiki)."""
    rows = _summary_rows()
    sent = notify.notify_compound_summary(
        CONFIG, rows, subject=payload.get("subject") or "[CDD] upload summary")
    return {"sent": bool(sent), "compounds": len(rows)}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    # 127.0.0.1 ONLY — see module docstring (chemistry data must not leave the box).
    uvicorn.run(app, host="127.0.0.1", port=8000)
