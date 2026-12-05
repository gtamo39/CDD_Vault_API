#!/usr/bin/env python3
"""
convert_upload.py — Turn a raw WuXi ".xlsx" workbook into CDD-ready CSV rows.

Consolidates the previously ad-hoc raw->processed conversion (documented in
data/uploads/20260707/report.md) into one reusable module, plus an in-memory
version of the species split (cf. split_species.py, which operates on already
written `_upl.csv` files). Used by the import webapp and re-usable from the CLI.

HARD RULE (same as import_to_protocol): cell VALUES are never printed. Callers
get rows back in memory / written to disk; stdout stays metadata-only.

What it does to the workbook's "Upload" tab (found case/space-insensitively):
  * reconstruct '<x' / '>x' qualifiers stored as a number + Excel display
    format (openpyxl number_format) — pd.read_excel / SheetJS silently drop them
  * normalise real date cells to YYYY-MM-DD text (ints/strings pass through)
  * drop stray empty-header columns
  * drop wholly-blank rows and (given a protocol block) rows whose identifier
    column(s) are all blank — CDD rejects those
  * reconcile the identifier column name to what the CDD template expects
    (MDR1's template wants 'Batch Molecule-Batch ID' while WuXi ships
    'Molecule-Batch ID'); config-driven, not hard-coded to a PID
  * normalise Species cells through a config alias map (FBS -> 10%FBS)
  * apply the protocol's config `corrections:` (NA fills, decimal rounding)\n  * split by a 'Species' column into one unit per species (microsomal)
"""

import csv
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

# The WuXi un-prefixed identifier and the prefixed name MDR1's template expects.
_ID_UNPREFIXED = "Molecule-Batch ID"
_ID_PREFIXED = "Batch Molecule-Batch ID"
SPECIES_HEADER = "species"


class UploadSheetError(Exception):
    """Raised when a workbook has no sheet named (case/space-insensitively) 'Upload'."""


def _norm(s):
    """Collapse whitespace runs (mirror of import_to_protocol._norm) so multi-line
    CRO headers match clean single-line config keys."""
    return " ".join(str(s).split()) if s is not None else ""


def _unescape_ooxml(s):
    """Decode OOXML `_xHHHH_` escapes openpyxl leaves literal in some cells (e.g.
    `_x000D_` = CR in multi-line headers) back to the real char, so `_norm`'s
    whitespace-collapse then matches clean config keys."""
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), str(s))


def _blank(v):
    """True if a cell is empty / None / whitespace-only."""
    return v is None or str(v).strip() == ""


def _cell_value(cell):
    """One openpyxl cell -> a CDD-ready scalar.

    Rebuilds a `<`/`>` qualifier from the cell's display format, renders real
    dates as ISO text, and passes everything else through unchanged.
    """
    val = cell.value
    fmt = cell.number_format or ""
    if isinstance(val, (int, float)) and not isinstance(val, bool) and isinstance(fmt, str):
        m = re.match(r"^\\([<>])", fmt)
        if m:
            dm = re.search(r"\.(0+)", fmt)
            decimals = len(dm.group(1)) if dm else 0
            return f"{m.group(1)} {val:.{decimals}f}"
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, str):
        return _unescape_ooxml(val)
    return "" if val is None else val


def read_upload_sheet(path, read_only=False):
    """Read a workbook's 'Upload' tab into (header, rows).

    Header/rows are cleaned: stray empty-header columns dropped, qualifiers
    reconstructed, dates ISO-formatted, wholly-blank rows removed. Raises
    UploadSheetError if there is no 'Upload' sheet.

    read_only=True streams the Upload tab alone (seconds for a ChromLogD report);
    the default parses every sheet (25-50 s for the same report). Same result.
    """
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=read_only)
    name = next((s for s in wb.sheetnames if s.strip().lower() == "upload"), None)
    if name is None:
        wb.close()
        raise UploadSheetError(
            f"no 'Upload' sheet in {Path(path).name}; found: {wb.sheetnames}"
        )
    grid = list(wb[name].iter_rows(values_only=False))
    wb.close()
    if not grid:
        return [], []
    keep = [i for i, c in enumerate(grid[0]) if not _blank(c.value)]
    header = [_norm(_unescape_ooxml(grid[0][i].value).lstrip("﻿")) for i in keep]
    rows = []
    for r in grid[1:]:
        row = [_cell_value(r[i]) if i < len(r) else "" for i in keep]
        if all(_blank(v) for v in row):
            continue
        rows.append(row)
    return header, rows


def reconcile_identifier(header, block):
    """Rename the file's identifier column to the name the config block expects.

    WuXi ships 'Molecule-Batch ID'; MDR1's CDD template maps 'Batch
    Molecule-Batch ID'. When the block asks for the prefixed name and the file
    only has the un-prefixed one, rename it. Returns (new_header, renames).
    """
    idents = list((block.get("identifiers") or {}).values())
    hdr_norm = {_norm(h): i for i, h in enumerate(header)}
    header = list(header)
    renames = {}
    for want in idents:
        if _norm(want) in hdr_norm:
            continue
        if want == _ID_PREFIXED and _norm(_ID_UNPREFIXED) in hdr_norm:
            i = hdr_norm[_norm(_ID_UNPREFIXED)]
            renames[header[i]] = want
            header[i] = want
    return header, renames


def drop_blank_identifier_rows(header, rows, block):
    """Drop rows whose identifier column(s) are all blank. Returns (kept, dropped)."""
    idents = list((block.get("identifiers") or {}).values())
    hdr_norm = [_norm(h) for h in header]
    idx = [hdr_norm.index(_norm(n)) for n in idents if _norm(n) in hdr_norm]
    if not idx:
        return rows, 0
    kept, dropped = [], 0
    for r in rows:
        if all(i >= len(r) or _blank(r[i]) for i in idx):
            dropped += 1
        else:
            kept.append(r)
    return kept, dropped


def species_key(s):
    """Lookup key for a Species cell: case-folded and free of ALL spaces.

    Dropping inner spaces makes '10% FBS' match '10%FBS' — the CDD protocol is
    named with a space, so that spelling turns up in CRO files.
    """
    return _norm(s).lower().replace(" ", "")


def split_key(v):
    """Lookup key for a split value (route, cell line): Unicode NFKC, then species_key.

    NFKC folds compatibility characters, so 'MDR1-MDCKⅡ' (one Roman-numeral
    character, an older WuXi spelling) keys the same as 'MDR1-MDCK II'.
    """
    return species_key(unicodedata.normalize("NFKC", str(v)))


def species_alias_map(config):
    """Build {species_key(raw cell value): canonical species} from the config.

    Every protocol block's `species:` value maps to itself, so a file that writes
    'mouse' routes exactly like 'Mouse'. The `species_aliases:` entries layer on
    top for the short forms the CRO uses (e.g. 'FBS' -> '10%FBS').
    """
    out = {}
    for block in (config.get("protocols") or {}).values():
        species = (block or {}).get("species")
        if species:
            out[species_key(species)] = species
    for raw, want in (config.get("species_aliases") or {}).items():
        out[species_key(raw)] = want
    return out


def apply_global_ignores(config):
    """Fold the top-level `ignore_columns:` into every protocol block's `ignore:`.

    A column the CRO adds to EVERY report (e.g. a redundant 'Compound ID' beside
    the batch id) belongs in one top-level list, not copied into each block. Call
    this once at config load; everything downstream then reads a block whose
    `ignore:` is already complete, so no call site needs the global list.

    Mutates and returns the config. Entries already in a block are not repeated.
    """
    extra = config.get("ignore_columns") or []
    if not extra:
        return config
    for block in (config.get("protocols") or {}).values():
        if not isinstance(block, dict):
            continue
        have = list(block.get("ignore") or [])
        seen = {_norm(x) for x in have}
        block["ignore"] = have + [c for c in extra if _norm(c) not in seen]
    return config


def normalize_species(header, rows, aliases):
    """Rewrite Species cells through an alias map (WuXi ships 'FBS' for '10%FBS').

    `aliases` maps a raw cell value to the `species:` value the protocol blocks
    route on; the match ignores case and outer spaces. Returns new rows, so the
    caller's list stays untouched. Rows pass through unchanged when the file has
    no Species column or the map is empty.
    """
    hdr_norm = [_norm(h).lower() for h in header]
    if not aliases or SPECIES_HEADER not in hdr_norm:
        return rows
    sc = hdr_norm.index(SPECIES_HEADER)
    amap = {species_key(k): v for k, v in aliases.items()}
    out = []
    for r in rows:
        want = amap.get(species_key(r[sc])) if sc < len(r) else None
        if want is not None and r[sc] != want:
            r = list(r)
            r[sc] = want
        out.append(r)
    return out


def split_species(header, rows, column=SPECIES_HEADER):
    """Split rows by a column ('Species' by default) into [(value, rows), ...], first-seen order.

    `column` matches the header case-insensitively, so 'route' splits on 'Route'.
    Returns None if the file has no such column. Rows with a blank value match
    nothing and are dropped.
    """
    hdr_norm = [_norm(h).lower() for h in header]
    if column not in hdr_norm:
        return None
    sc = hdr_norm.index(column)
    species_of = lambda r: str(r[sc]).strip() if sc < len(r) and r[sc] is not None else ""
    order, seen = [], set()
    for r in rows:
        sp = species_of(r)
        if sp and sp not in seen:
            seen.add(sp)
            order.append(sp)
    return [(sp, [r for r in rows if species_of(r) == sp]) for sp in order]


def split_rows(header, rows, columns):
    """Split rows on one or more columns into [(tuple of values, rows), ...].

    Nests split_species, so ['species', 'route'] gives one unit per species and route,
    first-seen order within each level. Returns None if the file lacks one of the columns.
    """
    units = [((), rows)]
    for col in columns:
        if split_species(header, [], col) is None:
            return None
        units = [(vals + (v,), sub) for vals, part in units for v, sub in split_species(header, part, col)]
    return units


def _is_na(v):
    """True for a cell the CRO left empty or marked as not-available."""
    return v is None or str(v).strip().lower() in ("", "na", "n/a", "nan", "none", "nd", "n.d.")


# a value a CDD Number readout stores: a number, optionally qualified (< > <= >= ≤ ≥)
_CDD_NUMBER = re.compile(r"^\s*(?:[<>]=?|[≤≥])?\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?\s*$")


def _is_number(v):
    """True for a cell a CDD Number readout accepts: a number, or a qualified one ('< 0.5')."""
    return (isinstance(v, (int, float)) and not isinstance(v, bool)) or bool(_CDD_NUMBER.match(str(v)))


def invalid_cells(header, rows, block, definitions):
    """Cells CDD would reject, per mapped readout column.

    Two problems make CDD reject a row (and, with autoreject, the whole import):
    an empty cell in a `required` readout, and text such as 'NA' in a `Number`
    readout. `definitions` is {readout_id: {"name", "type", "required"}} from the
    live protocol; a readout it lacks, or a column the file lacks, is skipped.
    Returns [{"column", "problem": "required-empty" | "text-in-number", "rows",
    "required", "examples"}], in config order; [] when every cell passes.
    """
    hdr = {_norm(h): i for i, h in enumerate(header)}
    out = []
    for col, rid in (block.get("readouts") or {}).items():
        i, d = hdr.get(_norm(col)), definitions.get(rid)
        if i is None or d is None:
            continue
        vals = [r[i] if i < len(r) else "" for r in rows]
        empty = sum(_blank(v) for v in vals)
        if d["required"] and empty:
            out.append({"column": col, "problem": "required-empty", "rows": empty,
                        "required": True, "examples": []})
        text = [str(v).strip() for v in vals if not _blank(v) and not _is_number(v)]
        if d["type"] == "Number" and text:
            out.append({"column": col, "problem": "text-in-number", "rows": len(text),
                        "required": d["required"], "examples": sorted(set(text))[:3]})
    return out


def count_titles(path, sheet, title):
    """Number of column-B cells in `sheet` that start with `title`, read by streaming.

    On a WuXi PK Report it counts the 'Pharmacokinetics of' blocks, one per compound.
    Returns None if the workbook has no such sheet.
    """
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            return None
        return sum(_norm(v).startswith(title) for (v,) in wb[sheet].iter_rows(min_col=2, max_col=2, values_only=True))
    finally:
        wb.close()


def dosing_problem(block, file_name, header, report_blocks):
    """Why a PK file is not clearly cassette or single for `block`, or None when it is.

    These must agree: the file name (cassette when it holds `report.cassette_name`, case
    ignored), the PK Report (cassette with more than one compound block; `report_blocks` None
    or 0 gives no signal), the Upload tab (cassette when `header` has the analyte column) and
    the block's `dosing:`. The last check stops a manual pick of the other layout, because
    evaluate_mapping accepts missing columns. A block without `dosing:` or `report:` always
    passes. A cassette report with a single-layout Upload tab went into Mouse PK Single (2026-12-05).
    """
    spec, dosing = block.get("report") or {}, block.get("dosing")
    if not (spec and dosing):
        return None
    word, analyte = spec.get("cassette_name", "cassette"), spec.get("fields", {}).get("analyte", "Analyte")
    name = "cassette" if word.lower() in file_name.lower() else "single"
    report = None if not report_blocks else "cassette" if report_blocks > 1 else "single"
    tab = "cassette" if _norm(analyte) in {_norm(h) for h in header} else "single"
    if name == tab == dosing and report in (None, dosing):
        return None
    parts = [f"file name: {name} ({'has' if name == 'cassette' else 'no'} '{word}')"]
    if report:
        parts.append(f"PK Report: {report} ({report_blocks} compound{'s' if report_blocks > 1 else ''})")
    parts.append(f"Upload tab: {tab} ({'has' if tab == 'cassette' else 'no'} '{analyte}' column)")
    if dosing != tab:
        parts.append(f"protocol: {dosing} ({block.get('name')})")
    return (f"cassette or single? {'; '.join(parts)}. They must agree: a cassette file has '{word}' "
            f"in its name and an '{analyte}' column; a single-compound file has neither")


def _round_to(v, decimals):
    """Round a number, or a '<'/'>'-qualified number, keeping the qualifier. Text passes through."""
    if _is_na(v):
        return v
    m = re.fullmatch(r"\s*([<>]=?)?\s*(-?\d+(?:\.\d+)?)\s*", str(v))
    if not m:
        return v
    num = round(float(m.group(2)), decimals)
    text = f"{num:.{decimals}f}" if decimals > 0 else f"{int(num)}"
    return f"{m.group(1)} {text}" if m.group(1) else float(text) if decimals else int(text)


def apply_corrections(header, rows, block):
    """Apply a protocol block's `corrections:` rules to a unit's rows.

    Config shape (per protocol, all keys optional):
        corrections:
          fill_na:  {"%Unbound": 0, "%Bound": 100}    # empty/NA cell -> this value
          round_to: {1: ["%Unbound", "%Bound"]}       # decimals -> columns

    This is what makes a RAW CRO file import the same as a hand-corrected one, so
    the rules live in config and never in a one-off script. Returns (new_rows,
    summary) where summary counts what changed per column; the caller's rows are
    left untouched. A column missing from the header is skipped silently.
    """
    rules = block.get("corrections") or {}
    if not rules or not rows:
        return rows, {}
    hdr = {_norm(h): i for i, h in enumerate(header)}
    idx = lambda col: hdr.get(_norm(col))
    summary = {}
    out = [list(r) for r in rows]
    for col, fill in (rules.get("fill_na") or {}).items():
        i = idx(col)
        if i is None:
            continue
        n = 0
        for r in out:
            if i < len(r) and _is_na(r[i]):
                r[i] = fill
                n += 1
        if n:
            summary[f"{col}: NA->{fill}"] = n
    for decimals, cols in (rules.get("round_to") or {}).items():
        for col in cols or []:
            i = idx(col)
            if i is None:
                continue
            n = 0
            for r in out:
                if i < len(r):
                    before = r[i]
                    r[i] = _round_to(before, int(decimals))
                    n += str(r[i]) != str(before)
            if n:
                summary[f"{col}: rounded to {decimals}dp"] = n
    return out, summary


def write_csv(path, header, rows):
    """Write header + rows as UTF-8-BOM CSV (the format CDD/Excel expect)."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


def main():
    """Smoke-test: report structure of a workbook's Upload tab (no cell values)."""
    import argparse

    ap = argparse.ArgumentParser(description="Inspect a WuXi .xlsx Upload tab (metadata only).")
    ap.add_argument("file", help="Raw .xlsx workbook with an 'Upload' tab.")
    args = ap.parse_args()

    header, rows = read_upload_sheet(args.file)
    print(f"file={Path(args.file).name}  columns={len(header)}  data_rows={len(rows)}")
    units = split_species(header, rows)
    if units is None:
        print("species_column=no")
    else:
        print(f"species_column=yes  species={[sp for sp, _ in units]}  "
              f"rows_per_species={[len(rs) for _, rs in units]}")


if __name__ == "__main__":
    main()
