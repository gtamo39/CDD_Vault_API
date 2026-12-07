# CDD_Vault_API — project wiki
_Updated: 2026-12-07. Durable, aggregate memory of this repo — read at session start. Aggregate only: no SMILES / compound IDs / per-compound values._

## Where we are now
- **Purpose:** local-only tooling around the CDD Vault REST API (vault **7108**) — export collections, download structure PNGs, bulk-import assay data into protocols, and reshape CRO data for upload.
- **Current state (2026-11-30):** **29 protocol blocks in config, all with a mapping template** (microsomal x5, hepatocyte x5, PPB x6, MDCK x2, LogD, TSY, Caco-2, EPSA, CHROMLOGD, Mouse PK cassette IV/PO, Mouse PK single IV/PO, **Rat PK single IV/PO, new 2026-11-30**). The drag-drop webapp is the primary import path; WuXi checks its files with `static/verify_file.html` before sending. Detection splits tied protocols on the config keys `species:` / `route:` / `cell_line:`, and on **Species + Route together** for PK (2026-11-30). Email transport is Microsoft Graph, still **inactive** (config `tenant_id` / `client_id` are TODO from IT). Env is conda `cdd` (Py 3.12). **Open items and the handover list: see `## Handover — open items (2026-11-30)` just below.**
- **MDR1 protocol import works end-to-end (2026-06-26):** slurp 3460913 → `committed`, 2/2 records. Full Slurps flow proven (POST→`id`, poll→`state`, `committed`).
- **Scripts** (those that hit CDD share auth: `X-CDD-Token` header, token from `~/.cdd_token`, base `https://app.collaborativedrug.com/api/v1`):
  - `python/get_library.py` — export collections → CSV / SDF / `pandas.DataFrame` (`get_df`).
  - `python/download_cdd_structures.py` — fetch compound structure PNGs for a saved search (async export-job flow).
  - `python/import_to_protocol.py` — bulk-import a data file into a protocol via the **Slurps API**. Library-safe core (`submit_slurp`→`SlurpError`, `slurp_status`, `evaluate_mapping`) reused by the webapp; CLI is a thin wrapper.
  - `python/get_protocol_data.py` — extract protocol assay data + SMILES into one wide table (`get_data(experiments=[...])` / CLI `--experiments`); the read counterpart to import.
  - `python/convert_dataset.py` — long→wide pivot for MDR1-style CRO data.
  - `python/split_species.py` — split an `_upl.csv` into one CSV per species (offline; port of the ADME HTML tool's species split).
  - `python/convert_upload.py` — raw WuXi `.xlsx` Upload tab → CDD-ready rows (qualifiers, ISO dates, blank-id drop, MDR1-only identifier rename, in-memory species split). Offline, values never printed.
  - `python/detect_protocol.py` — column-signature protocol detection from `config.yaml` (offline; single / `<key>_group` incl. `species+route_group` / ambiguous / unknown).
  - `python/notify.py` — optional email (stdlib SMTP): `notify_committed` (metadata-only, CLI) + `notify_compound_summary` (per-compound rollup table, includes batch ids by authorized override; webapp). Sending never raises.
  - `python/check_cdd_commit.py` — post-commit audit: fetch each protocol's data back from CDD and verify every source-file compound exists + its numeric readout values match. Reuses convert_upload/detect_protocol/get_protocol_data. SUCCESS/fail exit code; stdout metadata-only; per-compound detail → local `<file>.verify.txt`. `--compare` also writes `<file>.compare.csv` (per-field CDD-vs-WuXi side-by-side for compounds already in CDD).
  - `python/delete_protocol_rows.py` — delete protocol readout rows selected by Species value. DRY-RUN by default (`--execute` required), backs up every selected row to CSV first, `--exclude-run` protects a run from selection, stdout metadata-only.
  - `static/verify_file.html` — standalone offline format checker **we send to WuXi** (no server/CDN; parses xlsx in-browser). See its section below.
  - `webapp/` — local-only FastAPI drag-drop import UI reusing the modules above. Run: `conda activate cdd && python webapp/app.py` → http://127.0.0.1:8000. Shows the file table + a per-compound summary (Compound | Run date | Assays), submits the batch, then emails the summary to the team.
- **Open threads:**
  - MDR1 import config (PID 131399) is **fully populated** — project `FBXO31`, template `MDCK-MDR1`, identifier, ignores, 26 readouts. **Pipeline validated end-to-end (2026-06-26):** with a Read/Write token the POST succeeded (returned `slurp_id`), polling returned `state` (saw `queued_for_processing` → `rejected`) — both previously-unconfirmed Slurps bits now confirmed. **A read-only token gives `401 "Token has insufficient access to modify data"`** — import needs a Read & Write account token in vault 7108.
  - **First import rejected → fixed → committed (2026-06-26):** the upload had 3 trailing junk rows (all data cols blank, only `External - WuXi,WuXi`). CDD rejected exactly those 3 ("Molecule Names Required"); good rows link the molecule via Batch ID (Molecule Name mapping not required, CDD derives it). Removing the junk rows (1569→1416 B) → re-import → `committed`, 2/2. **Guard added:** `--check-mapping` counts EMPTY-IDENTIFIER rows (identifier cols all blank) and fails the pre-flight before upload. `Molecule Name` kept under `ignore` (user preference; identifier = batch id only).
  - **Slurp response fields confirmed:** `report_outcome` now reads the real keys — `records_committed`, `records_processed`, `total_records`, `import_errors`, `import_warnings` (earlier `errors`/`warnings`/`*_processed` guesses never matched).
  - **`--drop-empty-rows` added (2026-06-26):** the WuXi prep tool stamps `Run Lab`/`Provider Name` onto blank rows, so most ADME files carry junk rows (LogD had 959/960!). The flag drops rows whose identifier cols are all blank into a cleaned temp copy (original untouched), then validates + uploads that. CSV only, needs `--protocol`.
  - Inline-mapping JSON schema is still undocumented, so `config/config.yaml` validates but the **commit relies on the web-UI template** (`mapping_template`), not config-fed inline mapping.
  - Notebook outputs in `vignettes/convert_dataset.ipynb` should be cleared before any push (they can hold structure thumbnails / per-compound values).
  - **WuXi upload-format migration (2026-07-07):** new WuXi reports ship a single `Upload` tab keyed by **`Molecule-Batch ID`** (combined `SRB-XXXXXXX-NNN`) for ALL protocols — readout names already match our CDD convention. **Identifier match verified against the live templates:** ADME templates (LogD/PPB/Thermosl upload) map on `Molecule-Batch ID` as-is; **only MDR1's template wants `Batch Molecule-Batch ID`.** So the raw→processed step renames the identifier for MDR1 only; ADME files keep `Molecule-Batch ID` (I briefly renamed ADME too — wrong, reverted 2026-07-07). Remaining format gap is just the inconsistent tab name (`Upload`/`upload`/`Upload ` trailing space). Converted `data/uploads/20260707/raw/*.xlsx` → `processed/*.csv` (drop blank-id rows incl. 988 in LogD, preserve `<`/`>` qualifiers, ISO dates, drop stray empty-header col); see `data/uploads/20260707/report.md`. All 5 processed CSVs validate `mapping_ok=True`. A stale/mismatched CDD template surfaces as HTTP 422 `"Provided mapping template does not match file."` (import_to_protocol.py now writes 400/422 bodies to a local `<file>.slurp_error.txt`; the error JSON includes a `web_url` to the mapping editor). **DONE:** all 5 WuXi files committed — MDR1, plus the 3 ADME via rebuilt `*_GT` templates.
  - **Drag-drop import web UI — BUILT & TESTED (2026-07-08):** FastAPI local webapp (`webapp/`), localhost-only, reskin of the `From XLS to CDD upload (ADME).html` tool (same palette/fonts, drag-drop + dynamic list). Flow: drop WuXi `.xlsx` → backend extracts the `Upload` tab, converts (blank-id drop, ISO dates, `<`/`>` qualifier reconstruction via openpyxl number_format, MDR1-only identifier rename), auto-splits microsomal by `Species` → per-species submission units → **column-signature protocol detection** → `check_mapping` per unit. Table shows one row per submission unit (an MMS file → 2 rows) with an editable protocol dropdown; **Submit button grey→green once every row's match is confirmed** (`mapping_ok` + non-unknown pid). One batch Submit for all confirmed rows → `submit_slurp` each → progress div polls `state` (surfaces the 422 template-mismatch + `web_url` as a "fix mapping" link). **Decisions:** detection = column signature (not filename); microsomal split in-app; staging CSVs in scratch only (nothing written to the repo); token stays server-side; localhost bind only. A pure `file://` HTML→CDD `fetch()` was ruled out earlier (CORS: null origin + `X-CDD-Token` preflight CDD won't approve) — hence the local server. **New modules:** `python/convert_upload.py` (reusable converter, consolidates the ad-hoc raw→processed logic + `split_species`), `python/detect_protocol.py` (signature scoring), `webapp/app.py` (endpoints: `/api/protocols`, `/api/upload`, `/api/recheck`, `/api/submit`, `/api/status`); `import_to_protocol.py` core funcs refactored to raise/return instead of `sys.exit` (`SlurpError`, `slurp_status`, `evaluate_mapping`; CLI stays a thin wrapper). **Caveats:** microsomal templates (`Microsomal stability - human/mouse`) + identifier (`Compound ID`+`Batch No`) *were* the OLD format — RESOLVED, see next. **New-format microsomal migration DONE (2026-07-09):** a new WuXi MMS report (Human/Mouse, `Molecule-Batch ID`) had three repo-side blockers, all now fixed and the file imported to CDD end-to-end via the webapp. The blockers were: (a) **mis-detected as LogD** — 88861/88862 scored top recall (0.70) but `id_ok=False` because config identifier was still `Compound ID`+`Batch No` while the file ships `Molecule-Batch ID`; fixed by setting both blocks' `identifiers` → `{'batch_id': 'Molecule-Batch ID'}` (detection now `species_group`, conf 1.0). (b) **`_x000D_` header escaping** — new microsomal multi-line headers arrived as `CLint (raw)_x000D_\n(μL/min/mg)` / `Remaining_x000D_\n(...)`; openpyxl leaves the OOXML `_xHHHH_` escape literal and `_norm` only collapses real whitespace, so those 3 readouts missed. Fixed in `convert_upload.py`: new `_unescape_ooxml()` (regex `_x([0-9A-Fa-f]{4})_`→`chr`) applied to the header **and** string cell values; the header build now also `_norm`-collapses so processed CSVs get clean single-line headers (no embedded CR/LF; RFC-4180 valid but visually confusing before). Recall 0.70→1.0, `mapping_ok=True`. (c) **stale templates 422'd** — rebuilt by hand in the CDD UI → saved `HLM_GT` (88861) / `MLM_GT` (88862) → updated `mapping_template` in config (same one-time dance as the ADME three). Mappings verified column-for-column incl. `species`→Species, `Comment`→Serac Comment. **All 35 tests still pass.** Split CSVs live at `data/uploads/20260709/processed/*_Human.csv` / `*_Mouse.csv` (4 rows each). Webapp verified end-to-end: dropping the single MMS `.xlsx` splits into 2 ready units (Human→88861, Mouse→88862) and submits each as a separate slurp — both **committed 2026-07-09**. NOTE: the webapp loads config + modules once at startup — restart it after any config/code change. hlm/mlm can't be told apart by columns (identical readouts) — resolved by the `Species` value at split time. New deps: `fastapi`, `uvicorn[standard]`, `python-multipart` (into the `cdd` venv + requirements.txt, never base). **Run:** `cdd/bin/python webapp/app.py` (from repo root) → http://127.0.0.1:8000 (needs a read/write `~/.cdd_token` for submit). **Tested (2026-07-08):** page + all endpoints; LogD/MDR1 upload → correct detection (MDR1 `renamed_identifier`), recheck→wrong pid flips to not-ready, submit-guard blocks not-ready with no CDD call, synthetic microsomal xlsx splits Human→88861 / Mouse→88862 both ready. Live submit NOT re-fired at the already-committed 5 files (would create duplicate runs); the submit path reuses the same `submit_slurp` that committed them via CLI.

## Handover — open items (2026-11-30)

**Read first:** CLAUDE.md (privacy rules) and this list. Report FILE NAMES carry compound ids: print them
through `sed -E 's/[A-Z]{2,4}-[0-9]{6,8}(-[0-9]{1,3})?/<CID>/g'`. Never use `\b` in that pattern: `_` is a word
character, so `RPK_SRB-…` passed through unredacted once (2026-11-30). Never name a compound id in a reply.
**ChromLogD / EPSA checks use a random sample of 10 rows (operator, 2026-11-30):** run
`python python/check_cdd_commit.py <files>` — config `check_sample: 10` on 138427 / 138435 does the sampling, and
the tool streams the Upload tab. Ad-hoc scripts: `read_upload_sheet(p, read_only=True)` + 10 random rows. Never
parse a whole ChromLogD / EPSA workbook in a check (see Decisions: checks of big reports).

**Committed by the operator: `334716d` "added RPK Single"** (Rat PK 139056 / 139057 + templates, `species: Mouse`
on the 4 Mouse PK blocks, the Species + Route split in `detect_protocol` / `convert_upload` / `webapp/app.py` /
`mpk_to_upload`, verify page, README, wiki). **Uncommitted since 334716d:** `read_upload_sheet(read_only=)`,
`check_cdd_commit` sample + streaming read, config `check_sample`; the **cassette guard** (config
`report.cassette_name`, `convert_upload.count_titles` / `dosing_problem`, webapp status `dosing-mismatch`, 2026-12-05);
tests (134 pass); the **verify page cassette checks** (2026-12-07); README, this wiki. Commit only when the
operator asks.
**Restart the webapp** after this change: it loads config and code once at start.

**Open items (CDD state checked 2026-11-30; Mouse PK rechecked 2026-12-05; counts only):**
1. **Cassette files misfiled to Mouse PK Single (2026-12-05):** delete runs 2304126 / 2304128 (138986) and
   2304127 / 2304129 (138987), then drop `data/uploads/20261204/corrected_xlxs/` (2 copies, `Analyte` added) in the
   webapp, then verify. The webapp cassette guard is in place since 2026-12-05 (see that section): the originals
   now block as `dosing-mismatch`, the copies stage `ready`.
2. **RPK 2026111602** (`data/uploads/20261130_RPK`): IV `ready`, PO blocked by `ND` in the .xlsx. The operator
   blanks it, then drops the report (or imports its 2 CSVs with the RPK templates). Expected then: 139056 = 2 rows,
   139057 = 2 rows. Verify cell by cell (see Reusable functions: post-import cell check).
3. **Send WuXi the current `static/verify_file.html`.** Their copy predates 2026-11-26 (no single-compound entry,
   no Rat) and the cassette checks of 2026-12-07.
4. **Mouse PK legacy batch `20261126_MPKS/corrected_xlxs` (4 copies, 5 IV / 8 PO rows) is NOT in CDD (0 rows, rechecked
   2026-12-05); the 20261125 batch is complete (9 / 13). After the run deletion in item 1 and this upload,
   expect 138986 = 15, 138987 = 22; then verify.
5. **CHROMLOGD 138435 = 397 rows in 2 runs:** v2 377/377 and "20 cpds" 20/20 match the corrected copies; the Nov-12
   run is gone (0 matches). **Still missing: the 2 shake-flask rows** (`corrected_xlxs/…Nov-25-2026.xlsx`). `R2` is
   still required (S is not), so the operator must un-require R2 first, then upload that copy. EPSA 138427: 397 rows,
   complete (the 2 NA rows are not uploadable).
6. Mouse PK cassette 2026110901: still waits on WuXi (the known formulation WARN).
7. **Decided (operator, 2026-11-30): leave as is** — `check_sample` stays 10, and the webapp keeps the full-workbook
   read at staging. Do not offer these again.
8. Offered, not taken: Mouse PK `Species` -> PickList `Mouse` (convert IN PLACE so the readout ids stay); verify-page
   entries for EPSA / ChromLogD; a `Method` readout for the shake-flask ChromLogD rows; `check_cdd_commit.load_units`
   handles only species groups and single files (no route / species+route groups); a webapp verify-retry button;
   the HMS/MMS required-NA decision.
9. **Tell WuXi the cassette rules (2026-12-05):** a cassette file name holds `cassette`, a single one does not, and a
   cassette Upload tab keeps the `Analyte` column. The webapp now blocks any other PK file.
10. **Verify page cassette checks — DONE 2026-12-07 (operator asked):** see the CRO-facing checker section, check (8).

**Scratchpad scripts are session-only** (cleared on reboot): `stage_files.py` (dry staging through
`webapp.upload`, prints status per unit), `rpk_route_csvs.py`, `rpk_template_audit.py`, `chrom_state.py` (superseded
by `check_cdd_commit.py`), `ro_equal.py` (full vs streaming read on all workbooks),
`verify_core.mjs` (the page `<script>` cut at "Browser glue" + an export line; `build_core.sh <page> <out>` builds
it) with `test_verify.mjs` (9-file page regression), `page_old_vs_new.mjs` (old vs new page on every upload) and
`test_cassette_page.mjs` (synthetic cassette cases). Each method is described in its wiki section; re-create the script when needed.

## CRO-facing format checker (static/verify_file.html, 2026-09-14)
- **Purpose:** stop bad WuXi reports at the source. A **standalone single-file HTML** we email to WuXi; they drop a report on it and it validates the workbook against our upload convention BEFORE sending. Shifts the format fight left — we stop discovering breakage at import time.
- **Standalone by design:** no server, no CDN, no Google Fonts, no external request of any kind. The xlsx is parsed **in the browser** with a hand-rolled minimal ZIP reader (central-directory walk + `DecompressionStream('deflate-raw')`) plus regex OOXML parsing (workbook.xml → rels → sharedStrings → sheet). This lets us promise WuXi "nothing leaves your machine", and it works offline. Needs a browser with `DecompressionStream` (Chrome/Edge/Firefox/Safari ≥ 2023); the page says so if absent.
- **Checks (blockers → red):** (1) a sheet named `Upload` exists (case/space-insensitive); (2) the columns match a known assay (recall ≥ 0.6, mirrors `detect_protocol`); (3) the identifier column is present — one `Molecule-Batch ID` (MDR1: `Batch Molecule-Batch ID`); (4) every expected endpoint column is present; (5) **numeric result columns contain numbers only**; (6) **required columns filled on every row** (added 2026-11-16; per-entry `required:` lists mirror CDD's `required` flags, see that section); (7) **Mouse PK `Formulation` holds the vehicle only** — fails on a leading `<n> mg/mL in`, the converter's `formulation_pattern` (added 2026-11-26, per-entry `vehicle:` key), plus `values:` Species = `Mouse`, Gender = `Male`/`Female`. **Mouse PK is TWO entries since 2026-11-26** — cassette (24 columns, with `Analyte`) and single compound (23, without), built from one shared `MPK` object so they cannot drift; detection picks single on recall and cassette on precision, as the webapp does. Verified: 19/19 real copies pass under the right entry, 6 in-memory negatives fail on the right check, regression 9/9, 0 "CDD" / 0 network primitives. The rule list now spells out the MPK convention for WuXi (rows per dosing group, species split, in-life date ISO, nominal dose + conc, Mean values, ND -> empty). **Warnings (amber):** unexpected extra columns; `Study number`/`Date`/identifier blank on some rows (only where the column is not in `required:`). Header normalisation mirrors `convert_upload` exactly (`_unescape_ooxml` `_xHHHH_` decode + whitespace collapse + BOM strip), so WuXi's multi-line `CLint (raw)\r\n(μL/min/mg)` headers match.
- **(8) Cassette checks, Mouse / rat PK (added 2026-12-07, operator):** both MPK entries carry `dosing:` (as in the
  config). *File name and Upload tab agree on cassette:* the name holds `cassette` (case ignored, `CASSETTE_WORD` =
  config `report.cassette_name`) exactly when the tab matched the cassette entry (`Analyte` column). *A single-compound
  Upload tab holds one compound:* distinct molecules in `Molecule-Batch ID` (batch suffix cut, so 2 batches of 1
  molecule pass) must be 1. Both details give counts only, never ids. The rule text tells WuXi the same. Mirrors the
  webapp guard, which also counts the PK Report blocks; the page reads only the Upload tab. **Verified:** old vs new page
  on all 109 uploads — every old check identical (109/109); verdict changes only on the 2 `20261204` originals (both
  checks fail, 4 compounds) and the 2 `20261109` copies named `4 compounds` (name fails); all 15 single reports pass both
  checks, and the 10 cassette copies with `cassette` in the name pass the name check; 6 synthetic cases + a non-PK file named `cassette` (no check) OK; 9-file
  regression OK; 0 network primitives.
- **The conventions are duplicated from config, on purpose** — the page must run with no repo access. `PROTOCOLS` in the HTML carries 5 entries (MDR1, LogD, TSY, PPB, and microsomal **collapsed to one** entry since HLM/MLM share an identical column set and the file carries both in its `species` column). **If a protocol's columns change in `config/config.yaml`, update the HTML's `PROTOCOLS` block and re-send the file.** No readout ids are embedded (internal, and not needed).
- **Validated 2026-09-14 against the 9 real failures in `data/uploads/20260914/` + 9 synthetic workbooks** (TEST-xxxx ids only). The real files split into exactly 3 failure modes: **5 files have no `Upload` tab at all** (WuXi shipped only Signature/Summary/Materials/Initial Report/BA Data — the TSY and HMS ones too); **3 MMS files use the OLD identifier** `Compound ID` + `Batch No` instead of `Molecule-Batch ID` (their endpoint columns score recall 1.0, so the checker names the assay and tells them to merge the two columns); **1 MDR1 file is structurally perfect but carries a literal `NA`** in `Efflux ratio - PgP inhibitor`. Synthetic cases cover the pass path for all 5 assays, a misspelled column, a lowercase `upload` sheet, blank key fields, and `<`/`>` qualifiers.
- **`NA` in a numeric field is a real CDD reject (2026-09-14):** CDD's rejected-row export (`data/uploads/CDD - Ignore text value in numeric fields - *.csv`, `Event Description` column) says `REJECTED: Value 'NA' not a valid number: treating it as blank.` **Convention: leave the cell EMPTY, never write `NA`/`ND`.** A `<`/`>` qualifier (`<0.5`) is legitimate and is NOT flagged. This is why the MDR1 file passed every structural check yet still failed the import.
- **Parser gotcha found + fixed:** the cell regex `<c\b([^>]*)(?:\/>|>...)` was GREEDY, so on a self-closing empty cell (`<c r="B3" t="inlineStr" />` — openpyxl's form for a blank) the `[^>]*` swallowed the `/` and the body match then ate the FOLLOWING cell's value, silently shifting/blanking data. Blank cells are everywhere in real reports (comment columns), so this mattered. Fix: lazy `[^>]*?`. Caught by a synthetic row with one blank field showing a false "blank" on the neighbouring column.
- **De-branded before sending (2026-09-14):** on review, all "CDD" and "Serac" wording was stripped from the page — title/eyebrow/lede are now generic, and rejection messages say "the import rejects…" instead of naming CDD. The CRO does not need to know which vault product we use. **The two exceptions are `Serac Comment` and `Serac Comment - PgP inhibitor`, which are literal MDR1 COLUMN NAMES in the workbook** — renaming them would break validation, so they stay. Audit confirmed the file carries no token, vault id, PID/readout id, project, template name, email, host, path, or any chemistry, and has **zero network primitives** (no fetch/XHR/beacon/WebSocket/Worker/dynamic-import/img/iframe/form/src) and no storage — it only reads the file dropped on it and renders locally, with filenames + cell tokens HTML-escaped. Practical note: email gateways often strip `.html` attachments — zip it or share via a drive link. No telemetry by design, so we cannot tell whether WuXi actually runs it.
- **Not wired into the webapp** — it is a deliverable we hand out, not part of the import flow. The server-side webapp keeps its own (authoritative) detection via `detect_protocol`.

## A mapping template is BOUND TO ONE PROTOCOL — never reuse one (2026-09-17)

**Question that prompted this:** "would `PPB_GT` work for 135303 `ppb UC (10% FBS)`?" **Answer: NO, and
trying it is a silent data-integrity risk, not a clean failure.**

**Evidence (from the API, `GET /vaults/7108/mapping_templates/<id>`):** a template stores
`header_mappings`, and each maps a file column to a specific **ReadoutDefinition id**, which belongs to
exactly one protocol. `PPB_GT` (id 59178) maps `Study number`->1773615, `Date`->1773616, ... all tagged
`protocol_name: "Ppp UC (mouse)"` — i.e. **125963's** readouts (1773615-1773623). Protocol 135303 owns a
disjoint set (1964917-1964925). Identical column NAMES are a coincidence of naming; the binding is by id.

**Why it is dangerous, not just wrong:** `build_payload` sends `{project, mapping_template, autoreject,
runs}` — it **never sends a protocol id**. The template alone decides the destination. So
`--protocol 135303 --mapping-template PPB_GT` would NOT import into 135303; `--protocol` only selects the
config block for the offline header check. The rows would land in **125963 (mouse)**, with no error,
because the columns match perfectly.

**Consequence:** one template per protocol, always. This is also why `HLM_GT` and `MLM_GT` exist
separately despite human/mouse microsomal sharing an identical column set — same root cause, and it was
never written down until now. The five new PPB protocols each need their own template.

**Useful endpoints (read-only, metadata only):** `GET /vaults/<v>/mapping_templates` lists all (67 in this
vault; summary fields only), and `GET /vaults/<v>/mapping_templates/<id>` returns the full
`header_mappings` — the fastest way to check what an existing template actually targets.

## Recipe — build a CDD mapping template with a one-row CSV (2026-09-17)

**Why:** a protocol cannot be imported to until a saved mapping template exists, and the template can
only be built by hand in the CDD web UI. The webapp hides a protocol with an empty `mapping_template`
(`_importable_protocols()`, app.py:73) and refuses READY (app.py:149). A **one-row CSV** is the fastest
way through the wizard: it carries the real header, so every column can be mapped, and it commits one
record instead of hundreds.

**Steps:**

1. Cut one row out of a real report, through the SAME conversion path the webapp uses, so the CSV is
   genuinely import-ready:
   - `read_upload_sheet` -> `normalize_species` (canonical species) -> `split_species` -> pick the unit
   - `reconcile_identifier` + `drop_blank_identifier_rows` -> `write_csv` (UTF-8-BOM)
   - Pick the **most complete row** (fewest blank cells) so every column shows a value in the wizard.
2. Pre-flight it offline: `itp.evaluate_mapping(header, block)` must return `ok=True`, `unmapped=[]`,
   `missing=[]`. This proves the header matches the config block BEFORE touching CDD.
3. In the CDD UI: *Import Data* -> upload the CSV -> pick the protocol -> map each column -> **save as a
   named template** (convention `*_GT`).
4. Put the template name in `config/config.yaml` under that PID, then restart the webapp.

**First use (2026-09-17):** `data/uploads/20260917/2026_09_17_PPBUC_10pctFBS_template_1row.csv` — one
`10%FBS` row (10 of the 114 source rows were 10%FBS after normalisation) cut from
`data/uploads/20260831/2026_08_31_PPBUC_433706_all_corrected.xlsx`, for PID **135303** `ppb UC (10% FBS)`.
Validates `mapping_ok=True`, 10 columns, 8 of 10 populated (the two blanks are free-text comment columns).

**Screenshots of the wizard live in `wiki/img/` and MUST be redacted first.** `wiki/` is NOT gitignored
(only `data/` is), so an unredacted screenshot commits a compound id + its values into the repo, which the
aggregate-only wiki rule forbids. Workflow:

1. Save the raw screenshot under `data/uploads/<date>/` — gitignored, so the original never leaves the machine.
2. Black out the data row with ImageMagick (installed; no Pillow in the env):
   `convert raw.png -fill black -draw "rectangle <x1>,<y1> <x2>,<y2>" wiki/img/<name>.png`
   Keep the green header row, the mapping arrows and the blue panel — those carry no compound data and are
   the whole point of the picture.
3. Check the output by eye, then embed with a path relative to `wiki.md`: `![alt](img/<name>.png)`.

**CAUTION — the row commits as real data.** It is a genuine 10%FBS measurement, so it belongs in 135303,
but it will also appear in the full upload later. Either delete that run afterwards (protocol -> Runs tab)
or let the duplicate guard skip it. Check whether the wizard can save a template WITHOUT completing the
commit — if it can, abort after saving and nothing is written at all (unverified).

**Do NOT fabricate rows for the other species.** The 2026-08-31 file holds only Mouse and 10%FBS, so
Human/Monkey/Dog/Rat have no real data yet. Repeat this recipe per protocol when WuXi first sends that
species. Never invent a compound to make a template, and never feed a 10%FBS row to the Human protocol
just to map columns — it would commit wrong data. All six PPB protocols share ONE column set, so each
template is the same mapping, only built per protocol.

## PPB audit — 10%FBS data is MISFILED inside the mouse protocol (2026-09-17)

**Question:** is all of CDD's ppb-mouse data inside `data/uploads/20260831/2026_08_31_PPBUC_433706_all_corrected.xlsx`,
or is there newer data? **Answer: the file is complete and current — but CDD 125963 is holding data that
does not belong to it.**

- CDD **125963** holds **114 distinct compounds** across **27 runs** (142 protocol-data rows).
- The 2026-08-31 file holds **114** too: **104 `Mouse` + 10 `10%FBS`**.
- Set comparison: **in both 104 / only-in-CDD 10 / only-in-file 0**, and the 10 "only in CDD" are EXACTLY
  the file's 10 `10%FBS` compounds. `cdd_ids <= (mouse | fbs)` is **True** — the file covers CDD 100%.
- **Nothing is missing, and there is no new data:** the newest run carrying rows is **2026-08-28**, before
  the file was built. (Counts only; no compound ids left the machine.)

**The real finding: the 10 `10%FBS` compounds sit in protocol 125963 (mouse).** They were uploaded there
because 135303 did not exist yet. They should move to 135303 now that it has a template.

**CORRECTION (2026-09-17) — an earlier version of this entry was WRONG.** It claimed "26 FBS rows across 10
runs, 4 of them MIXED with mouse data". That came from selecting rows by **compound identity** (every row of
any compound in the FBS set), which over-counts: a compound can hold rows for several species. The correct
selector is the stored **Species readout value** (`1773617`). Redone properly:

**Rows in 125963 by stored Species value (142 total):** `Mouse` 117 + `mouse` 3 = **120 Mouse**;
`10%FBS` 10 + `FBS` 6 = **16 FBS**; **`Human` 1, `Monkey` 1, `Rat` 1, `Dog` 1**; 2 rows with a BLANK species.

**So 125963 is holding SIX species, not two.** And every FBS row sits in a run with **zero** Mouse rows:

| Run | Date | Non-mouse rows | Mouse rows |
|---|---|---|---|
| 2108013 | 2026-06-17 | 2 blank-species | 3 (mixed) |
| 2210918 | 2026-08-28 | 1 FBS + 1 Human + 1 Monkey + 1 Rat + 1 Dog | 0 |
| 2210919 / 2210923 / 2210924 / 2210929 | 2026-08-28 | 2 / 6 / 1 / 6 FBS | 0 |

**Deleting the 16 FBS rows touches NO mouse data** — the earlier "4 mixed runs, do not delete" warning was an
artefact of the bad selector. The only genuinely mixed run is 2108013, and it holds blank-species rows, not FBS.

**Human/Monkey/Rat/Dog DATA EXISTS after all (1 row each, run 2210918).** This corrects the earlier claim that
"no data exists for those species" — that was true of the FILES on disk, but CDD itself has one row per species.
**These rows can seed the four remaining mapping templates** via the one-row-CSV recipe, without waiting for WuXi.

**Species matching is now WHITESPACE-INSENSITIVE (2026-09-17).** New `convert_upload.species_key()` folds a
Species cell to lowercase with ALL spaces removed, and both `species_alias_map()` and `normalize_species()` use
it. This matters because the CDD protocol is named `ppb UC (10% FBS)` **with a space**, so `10% FBS` is a very
likely CRO spelling — and it previously did NOT route. Now `FBS`, `fbs`, ` FBS `, `10%FBS`, `10% FBS`,
`10 % FBS` and `10%  fbs` all canonicalise to `10%FBS`; `Mouse`/`mouse`/`MOUSE` all give `Mouse`. An unknown
species (e.g. `hamster`) still passes through untouched so it surfaces for manual review rather than being
mis-routed. This runs on EVERY uploaded file in `webapp/app.py` right after `read_upload_sheet`, so raw WuXi
files are covered, and the corrected value is what gets written to the CSV and stored in CDD.

**Extracted the misfiled non-mouse species back out of CDD (2026-09-17):**
`data/uploads/20260917/2026_09_17_PPBUC_other_species_all_corrected.xlsx` — an `Upload`-tab workbook holding
the **4 rows** for `Human`/`Monkey`/`Rat`/`Dog` pulled from 125963, with the standard PPB corrections applied
(`%Unbound` NA->0, `%Bound` NA->100, 1-decimal rounding; 0 NA fills were actually needed). Verified through the
real pipeline: detects `species_group` conf 1.0 and splits into 4 units, each routing to its own protocol with
`mapping_ok=True` — the only blocker is the missing template. Per-species one-row CSVs are in
`data/uploads/20260917/processed/`, so **each of the 4 remaining templates can be built right now** with the
one-row recipe; no need to wait for WuXi. **Still unresolved: the 2 blank-Species rows** (run 2108013,
2026-06-17) — `split_species` drops blank-species rows, so they route nowhere and need a manual decision.

**Backups taken before any delete (2026-09-17)** — `data/uploads/20260917/backup_125963_nonmouse_*.csv`, one file
per species (10%FBS 16, Human/Monkey/Rat/Dog 1 each, unknown 2 = 22 rows). Gitignored; written straight to disk,
contents never printed.

**Programmatic deletion is supported** (the web UI was failing for this): `DELETE /vaults/<v>/readout_rows/<id>`
removes ONE readout row, and `DELETE /vaults/<v>/runs/<id>` removes a whole run. Each protocol-data row's `id`
IS the readout-row id, so `protocol_rows()` already gives the handles. New tool **`python/delete_protocol_rows.py`**
selects by Species value, is **DRY-RUN by default** (`--execute` required), writes a backup CSV before the first
delete, and keeps stdout metadata-only.

**Also: run 2228508 (2026-09-17) has ZERO data rows** — an empty run, almost certainly created by the
mapping-template wizard ("Create a new run") while building `PPB_10%FBS_GT`. Harmless, but worth deleting.
Watch for this after every template build.

**Split CSVs produced (2026-09-17)** in `data/uploads/20260831/processed/` — the same pattern as the MMS
Human/Mouse split: `..._all_corrected_Mouse.csv` (104 rows -> 125963, `PPB_GT`) and
`..._all_corrected_10pctFBS.csv` (10 rows -> 135303, `PPB_10%FBS_GT`). Both `mapping_ok=True`, 0 dropped.
The webapp does this split in memory automatically; these files are for the CLI path.

## 132956 `Reworked - PPB (UC)` is WIDE per-species — it cannot be the all-species protocol (2026-09-17)

The plan was to point a species-agnostic "holds all PPB data" protocol at **132956**. Its actual shape
blocks that. `--describe-protocol 132956` returns **12 readouts in a WIDE, per-species layout**:

- `%Unbound - Mouse`, `%Bound - Mouse`, `%Remaining - Mouse`
- `%Unbound - Human`, `%Bound - Human`, `%Remaining - Human`
- `Study number`, `Date`, `Species`, `Provider Comment`, `Provider Name`, `Serac Comment`

**Three blockers:**

1. **It only knows Mouse and Human.** `Species` is a **required PickList** whose only values are `Human`
   and `Mouse`. There are no columns for Monkey, Dog, Rat or 10%FBS, so it structurally cannot hold "all
   PPB data irrespective of species", and a `10%FBS` value would be rejected by the picklist.
2. **A raw WuXi PPB file cannot map to it.** The file is LONG (one `%Unbound` column + a `Species` column);
   132956 is WIDE (one column per species). One file column cannot map to two readouts, so a
   **long->wide pivot** is required first (the `convert_dataset.convert_to_target_format` pattern used for
   MDR1) — new conversion code, not just a template.
3. **Its numeric readouts are `data_type: Number`** (2 decimal places), unlike 125963/135303 where every
   readout is `Text`. A Number field REJECTS text, so any `NA` triggers the
   "Ignore text value in numeric fields" rejection we already hit on MDR1.

**Conclusion:** a species-agnostic catch-all wants a LONG-format protocol with the SAME 9 readouts as the
per-species ones. Then the identical CSV uploads to it unchanged (no pivot), and it accepts any species
because `Species` is just a cell value. 132956 is a different thing — a Mouse-vs-Human comparison table.

**DECISION (2026-09-17): PARKED.** The all-species/catch-all idea is dropped for now — we stay with the
per-species protocols only (125963 mouse + 135303 10%FBS). **Config was NOT changed**, and 132956 is not
referenced by config. If it is revived, note the catch-all mechanism is sound but is NOT config-only: the
webapp emits exactly one unit per species today, so an extra all-rows unit needs a code change in
`webapp/app.py` and `check_cdd_commit.load_units` plus a flag on the catch-all block — and the target should
be a NEW long-format protocol (same 9 readouts), not 132956.

## Duplicate handling on re-upload — what actually happens (2026-09-17)

**CDD never overwrites.** A slurp always creates a **NEW RUN**; there is no upsert or merge. Uploading the same
compound twice leaves it with two runs, and the older one has to be deleted by hand.

**The webapp's guard is PER UNIT and ALL-OR-NOTHING.** `_already_uploaded()` (app.py) returns True only when
`checked > 0 and not missing and not mismatch` — i.e. EVERY compound in the unit is already in CDD **and**
every compared value matches. Then the row shows orange `already uploaded` and is skipped on submit.

**If even ONE row is new, or ONE value differs, the WHOLE unit uploads** — including the rows that were already
there, which then duplicate. It does **not** filter row-by-row. That is the main trap: a mostly-duplicate unit
with one changed value re-uploads everything.

**Observed live (2026-09-17)** on `2026_09_17_PPBUC_other_species_all_corrected.xlsx`, after the 4 templates
were built (building a template COMMITS its one-row CSV — expected, and that row is genuine data):

| Species | In target protocol | Status | Why |
|---|---|---|---|
| Human | 1 | ALREADY UPLOADED (skipped) | all values match |
| Monkey | 1 | ALREADY UPLOADED (skipped) | all values match |
| Rat | 0 | READY | compound absent — the Rat template build did not commit |
| Dog | 1 | **READY (will duplicate)** | `%Unbound` differs by a **rounding-level** gap (<0.05) |

**The Dog case is a lesson:** `data/uploads/20260917/` holds BOTH `backup_125963_nonmouse_*.csv` (raw,
full-precision, straight from CDD) and `processed/*_template_1row.csv` (corrected, rounded to 1 dp). The Dog row
in CDD appears to have come from the RAW backup, so it disagrees with the corrected file at the 2nd decimal and
the guard correctly refuses to call it a duplicate. **Always upload the `processed/` files, never the `backup_`
ones** — the backups exist only as a safety copy before deletion.

**THE 1% TOLERANCE MASKS ROUNDING — this defeats a "re-upload to round the values" plan (2026-09-17).**
The guard compares with `VERIFY_TOL = VERIFY_REL = 0.01`, so a RAW value and its 1-decimal rounding usually
count as EQUAL. Checked the 4 template rows both ways: at 1% tolerance Human/Monkey/Rat show **no** mismatch,
but at EXACT tolerance all four mismatch on `%Unbound`, `%Bound` and `%Remaining` — i.e. **CDD is holding the
RAW values for all four**, and only Dog's `%Unbound` gap is wide enough to exceed 1%.

Consequence: submitting the corrected file **cannot** convert those rows to 1-decimal. Human/Monkey/Rat are
skipped as "already uploaded" and KEEP their raw values; only Dog uploads, and it ADDS a 2nd run rather than
replacing the first. **To actually enforce the rounded values you must DELETE the existing rows first, then
upload** — `delete_protocol_rows.py --protocol <pid> --species <sp> --execute`, then submit the corrected file
so each species lands as a single clean run. (Building the 4 templates committed one row each into
135299-135302, runs 2228599/2228603/2228607/2228610, all dated 2026-09-17.)

**Diagnostic gotcha:** `check_unit()` mismatch entries use the key **`column`** (plus `batch_id`, `file`, `cdd`),
NOT `field`. Filtering on `field` silently yields an empty list and makes a real mismatch look clean.

## BUG in the 2026-08-31 extraction: "latest run per compound" dropped whole species (2026-09-17)

**Prompted by "can we also have latest-run-per-compound for the other species?"** For the other species it was
already effectively satisfied (10%FBS: 16 rows -> 10 distinct compounds, already deduped; Human/Monkey/Rat/Dog
hold 1 row each). But the question exposed a real defect in the original workflow.

**The defect:** the 2026-08-31 extraction keyed "latest run" on the **COMPOUND alone**. A compound measured in
several species therefore kept only its single most-recent run, and every other species' row for that compound
was silently discarded. **7 compounds are measured in more than one species** in 125963 — 6 as
`10%FBS`+`Mouse`, and 1 as `10%FBS`+`Dog`+`Human`+`Monkey`+`Rat`.

**Consequence:** the 2026-08-31 file was missing 10 (compound, species) pairs — the 6 MOUSE rows whose compound's
latest run happened to be an FBS run, plus 4 rows from the multi-species compound. This is the real explanation
for the earlier observation "6 mouse compounds in CDD are absent from the file's Mouse rows".

**The fix: key on `(compound, species)`, not `compound`.** Regenerated as
`data/uploads/20260917/2026_09_17_PPBUC_all_species_latest_corrected.xlsx` — latest run per (compound, species)
across the WHOLE of 125963, with the standard corrections (`%Unbound` NA->0 x11, `%Bound` NA->100 x11, 1-decimal
rounding).

| | old (2026-08-31) | new (2026-09-17) |
|---|---|---|
| (compound, species) pairs | 114 | **124** |
| recovered by the fix | — | **10** (nothing lost: old-minus-new = 0) |

142 CDD rows collapse to 124. Per species: Mouse 110, 10%FBS 10, Human/Monkey/Rat/Dog 1 each. Verified through
the real pipeline: `species_group` conf 1.0, all six units `mapping_ok=True` with a template each.

**The corrected xlsx is NOT a backup — do not treat it as one.** It differs from CDD 125963 two ways:
it is **deduped** (142 CDD rows -> 124: drops 10 Mouse + 6 10%FBS repeat measurements, and the 2 blank-species
rows route nowhere so they vanish) and it is **corrected** (NA fills + 1-decimal rounding), so even the 124 rows
it keeps no longer hold CDD's values.

**Cross-checked against a CDD-UI export (2026-09-17):** the user exported `20260917_PPB_backup.csv` from the
vault UI. Verified EQUIVALENT to our API backup **without either file's values being displayed** — compare by
canonicalising each cell (trim, collapse spaces so `< 0.5`==`<0.5`, numeric re-format so `37.90`==`37.9`,
NA/blank unified), hashing each row with SHA-256, and comparing the multisets. Result: **142 rows each, 111
distinct molecules each, and the full (molecule name + 9 readouts) multisets are IDENTICAL.** This hashing
recipe is the way to diff two chemistry files while honouring the local-only rule.

**Their UI export has two gaps — keep the API backup as the authoritative one for restore:** (1) `CDD Number` is
**blank on all 142 rows**, so it cannot be used as a join key (we matched on `Molecule Name` instead); (2) it
carries **no batch column**, only `Molecule Name`, while 3 molecules here hold more than one batch — those rows
are ambiguous in the UI export. Our API backup keeps `Molecule-Batch ID`, `batch`, `run`, `run_date` and
`readout_row_id`, so it alone supports a row-level restore. Column naming also differs: the UI prefixes each
readout with `Ppp UC (mouse): `, and its `Serac Comment` is our `Comment` (readout 1773622).

**True backup: `data/uploads/20260917/backup_125963_FULL_raw_20260917.csv`** — all **142** rows, RAW values, no
dedup, no corrections, blank-species rows included, and carrying `readout_row_id` + `run` + `run_date` +
`molecule`/`batch` so any row can be traced or restored. **Take a fresh one of these before any deletion.**

**Rule for any future PPB extraction: the dedup key is (compound, species).** Keying on compound alone loses data
whenever a compound is assayed in more than one matrix.

## Corrections are now AUTOMATIC and config-driven (2026-09-17)

**The gap:** the `%Unbound` NA->0 / `%Bound` NA->100 / 1-decimal rules existed only inside one-off scripts (the
2026-08-31 notebook cells and an ad-hoc extraction). The webapp pipeline applied NO value corrections at all, so
a RAW WuXi file would have imported `NA` as literal text with full decimals — silently, because the PPB readouts
are `Text` type and CDD accepts `NA` without an error.

**The fix:** new **`convert_upload.apply_corrections(header, rows, block)`**, driven by a per-protocol
`corrections:` block in config (config over code — add a rule there, never in Python):

```yaml
corrections:
  fill_na:  {"%Unbound": 0, "%Bound": 100}   # empty/NA cell -> this value
  round_to: {1: ["%Unbound", "%Bound", "%Remaining"]}
```

Behaviour: NA means empty/`NA`/`N/A`/`nan`/`none`/`ND`/`N.D.`; fills run BEFORE rounding; a `<`/`>` qualifier is
preserved (`<0.567` -> `< 0.6`); columns absent from the header are skipped silently; the caller's rows are never
mutated; it returns a `(rows, summary)` pair whose summary counts changes per column (counts only, no values).
**`%Remaining` deliberately has no fill rule** — an NA there stays NA, only rounding applies, matching the
2026-08-31 decision.

**Wired into BOTH paths, per unit (after the pid is known, since rules are per protocol):** `_stage_unit` in
`webapp/app.py` (before the CSV is written, and the counts are stored on the unit record) and `_unit` in
`check_cdd_commit.py` — the second is essential, or verification would compare a RAW file against corrected CDD
values and report false mismatches.

**Scope:** the `corrections:` block is on the 6 PPB protocols only. LogD / TSY / MDR1 / microsomal have none and
are provably untouched (a no-op returns the same list object).

**Verified end-to-end** on a synthetic raw file (`TEST-` ids): `NA`->0/100, `95.4321`->`95.4`, `<0.567`->`< 0.6`,
`%Remaining` NA left as NA, and species spellings (`mouse`, `FBS`) still canonicalised first. 10 new unit tests,
59 total, all pass.

## Upload the 5-SPECIES file, not the all-species one (2026-09-17)

**Deletions completed by the user:** 125963 is down to **122 rows (120 Mouse + 2 blank-species)** — the 20
non-mouse rows are gone — and 135299/135300/135301/135302/135303 are all at **0 rows**.

**Trap found in pre-flight:** the all-species file was expected to have its Mouse unit skipped as a duplicate.
It is NOT. `check_unit` on its 110 Mouse rows gives **matched 81, missing 0, and 29 mismatches on `%Unbound`**,
so the unit is READY and would push 110 rows into 125963 — duplicating data we deliberately agreed to preserve.

**Why:** the guard's tolerance is 1% RELATIVE. `%Unbound` values are frequently small (well under 1%), and
rounding a small number to 1 decimal moves it by far more than 1% of itself (0.567 -> 0.6 is ~6%). So the
rounding correction itself pushes ~29 of 110 mouse rows outside the duplicate tolerance. The NA->0 fills add to
this: CDD holds blank where the corrected file holds 0. Re-applying corrections changes nothing here — the
mismatch count is identical with and without them (the 24 "changed" rows are cosmetic, e.g. `0` -> `0.0`).

**Lesson: a relative tolerance is the wrong guard for a near-zero readout.** The duplicate check is reliable for
mid-range values and unreliable for small ones. Do not rely on it alone to protect a protocol from a re-upload.

**Fix: `data/uploads/20260917/2026_09_17_PPBUC_5species_latest_corrected.xlsx`** — the same corrected extract with
the Mouse rows removed: **14 rows** (10%FBS 10, Human/Monkey/Rat/Dog 1 each). Pre-flight confirms all 5 units
READY, `mapping_ok=True`, each target protocol empty, 14 rows sent, and **125963 untouched**. Use this file.
The all-species file stays as the complete corrected record, but must NOT be dropped into the webapp as-is.

## Upload done + what DIFF means in the comparison table (2026-09-17)

**The all-species file was uploaded as-is (user experiment).** Result matches the prediction exactly:

| protocol | rows before | rows after | new run |
|---|---|---|---|
| 125963 mouse | 122 | **232** | 2228663 |
| 135299 Human / 135300 Monkey / 135301 Dog / 135302 Rat | 0 | 1 each | 2228661 / 2228662 / 2228660 / 2228664 |
| 135303 10%FBS | 0 | 10 | 2228658 |

125963 now holds **230 Mouse rows but still only 110 distinct compounds** — so the UI grid is unchanged at 110
rows and now displays the NEW (corrected) values, because it shows one row per compound and the new run is the
latest. **The 120 original rows are still there, just invisible in that view.** To undo only this upload, delete
run **2228663** (the snapshot `runs_before_upload_*.json` is what identified it).

**CDD-UI vs API row counts:** the protocol-data grid collapses to one row per compound; the API returns every
readout row. That is why the UI showed 110 while the API reported 120.

**What DIFF means (`compare_value` in check_cdd_commit):**

| CDD cell | verdict | shown |
|---|---|---|
| **empty / missing** | `False` | **DIFF** |
| non-numeric text (`NA`, `N/A`) | `None` | blank — not comparable |
| numeric | `True`/`False` | `ok` / `DIFF` |

So a DIFF next to a numeric file value means CDD's cell is **EMPTY**, not that it holds `NA`. A literal `NA` in
CDD is skipped, because text cannot be compared with a number. In 125963 there are **2 empty** `%Unbound` cells
and **11 holding the text `NA`** — only the 2 empty ones can produce a DIFF. This matters because the PPB
readouts are `Text` type, so a raw import stores `NA` as text rather than leaving the cell blank.

## PPB migration COMPLETE — final state and how the mouse cleanup was done (2026-09-17)

**Final state of the PPB family:**

| PID | protocol | rows | compounds | template |
|---|---|---|---|---|
| 125963 | ppp UC (mouse) | 112 (110 Mouse + 2 blank-species) | 110 | `PPB_GT` |
| 135299 | ppb UC (Human) | 1 | 1 | `PPB_HUMAN_GT` |
| 135300 | ppb UC (Monkey) | 1 | 1 | `PPB_MONKEY_GT` |
| 135301 | ppb UC (Dog) | 1 | 1 | `PPB_DOG_GT` |
| 135302 | ppb UC (Rat) | 1 | 1 | `PPB_RAT_GT` |
| 135303 | ppb UC (10% FBS) | 10 | 10 | `PPB_10%FBS_GT` |

**How the mouse duplication was resolved — keep the new run, delete the old rows.** After the all-species upload
left 125963 at 232 rows (120 old + 110 new), the user verified all 110 new rows against the old ones. Rather than
wiping and re-uploading, we deleted only the OLD rows and KEPT the freshly uploaded run 2228663, using a new
**`--exclude-run`** flag on `delete_protocol_rows.py`. 120 rows across 21 runs went; 112 remain. **This pattern is
strictly better than delete-then-reupload:** one step, no window with no data, no second import to re-verify, and
the surviving rows are the exact ones already checked.

**What the repeat measurements actually were (corrects an earlier overstatement).** The 10 mouse compounds with
2 rows each were NOT 10 genuine repeats: **9 were two rows in the SAME run holding IDENTICAL values** (an import
that double-entered), and only **1** was a genuine re-measurement (2026-03-25 -> 2026-08-28). So the real cost of
the wipe was 1 historical data point plus the run structure, not 10 measurements. Each row keeps its experimental
date in the `Date` readout, so the dating survives as data even though the 21 runs do not.

**Leftover: 25 EMPTY runs in 125963** (and 1 in 135299) — run records whose rows were all deleted. Harmless, but
they clutter the Runs tab; delete them in the CDD UI if you want it tidy. Watch for these after any row-level
deletion, and after each template build (the wizard creates a run even when nothing commits).

**Still open: the 2 blank-Species rows in 125963** (run 2108013, 2026-06-17). They cannot be selected by species,
`split_species` drops them on upload, and they route nowhere. They need a human decision.

**Backups taken through the day, all in `data/uploads/20260917/` (gitignored):**
`backup_125963_FULL_raw_*.csv` (142 rows, pre-cleanup), `backup_125963_PREUPLOAD_*.csv` (122 rows),
`backup_125963_PREDELETE_*.csv` (232 rows, both old and new), `backup_125963_nonmouse_*.csv` (per species), plus
`runs_before_upload_*.json` — the run-id snapshot that let us identify exactly which run an upload had created.
**Taking a run-id snapshot before an upload is the reliable way to make that upload undoable.**

## Pre-flight of `reports_with_no_issues` — no duplication risk, one file unroutable (2026-09-17)

Checked the 9 corrected WuXi reports in `data/uploads/20260917/reports_with_no_issues/` (the fixed versions of
the 20260914 failures) for duplication risk. Method: full pipeline per unit — read -> normalise species ->
detect -> split -> reconcile identifier -> drop blank ids -> apply corrections -> `check_unit` against live CDD,
counting matched / missing / mismatched compounds.

**Result: NO duplication risk in any file.** Every unit is cleanly all-new or fully-already-present; **not one is
PARTIAL**, which is the only dangerous shape (the guard is all-or-nothing, so a partial unit re-uploads its
already-present rows).

| outcome | units |
|---|---|
| all new -> clean upload | 8 microsomal units (88861 Human / 88862 Mouse) + 1 MDR1 file |
| already uploaded -> skipped | 2 MDR1 files (4 and 2 compounds, all matching) |
| **no route** | 1 unit — see below |

**The exception: `2026_08_26_MMS_433706-2026080702-MMS_v1_Report_0 update.xlsx` is a RAT file.** Its single row
has `species = Rat`, and detection returns `species_pids = {Human: 88861, Mouse: 88862}` only, because those are
the only microsomal blocks carrying a `species:` field. So the row routes NOWHERE and is silently dropped — it
cannot duplicate anything, but it also cannot import.

**To enable RLM (PID 111161) the config block must be filled in** — today it is extraction-only (`name`, `alias:
rlm`, `project`). CDD already defines its 10 readouts, and the protocol already holds **39 rows / 39 compounds
across 5 runs, last touched 2025-11-14** (dormant since). The file's compound is **new** to it, so importing
would not duplicate. Needed: `species: Rat`, `identifiers: {batch_id: "Molecule-Batch ID"}`, `label`, the readout
map, and a `mapping_template` built with the one-row recipe.

**Name mismatches to handle in that mapping (file column -> CDD readout):** `T½ (min)` -> `T½` (1476624),
`CLint (raw) (μL/min/mg)` -> `CLint (raw)` (1476625), `species` -> `Species` (1476623), `Comment` ->
`Serac Comment` (1476629). **CAUTION: `T½`, `CLint (raw)` and both `Remaining` readouts are `data_type: Number`**
on 111161 (unlike the Text-typed PPB readouts), so any `NA` would be REJECTED rather than stored as text — a
`corrections:` block is advisable there. Its `Species` PickList is `required` and allows only `Rat`.

## 9 slurps AUTO-REJECTED on 2026-09-17 — one cause found, microsomal still open

**Symptom:** all 9 submitted units showed `VERIFY FAILED (0 MISMATCH - N MISSING)` in the webapp. CDD had created
a run for each (3 in 88861, 5 in 88862, 1 in 131399) but **every run holds 0 rows**. CDD emailed:
*"The import ... contains at least one error or suspicious event and was rejected automatically"*, linking
slurp 3651748 (`state=rejected`, `records_processed=2`, `records_committed=0`, `import_errors=2`).

**`autoreject=true` is why one bad row kills the whole file** — `build_payload` sets it, so a single error rejects
every record. CDD's email suggests `autoreject=false` to leave the slurp in accept/reject state for inspection.
Worth adding as an option when diagnosing.

**CONFIRMED cause (1 of 9): `433706-2026090401-MDR1_v3_report_1.xlsx` has `NA` in `Efflux ratio - PgP inhibitor`.**
131399's readouts are `Number`, so text is rejected — the identical failure as the 2026-09-14 MDR1 file. The
`static/verify_file.html` checker already flags exactly this, and WuXi shipped the file anyway.

**ROOT CAUSE FOUND (user spotted it): WuXi wrote the MOLECULE id, not the MOLECULE-BATCH id.** Every MMS
identifier is shaped `SRB-NNNNNNN` — **the trailing `-NNN` batch suffix is missing** (29/29 values). The MDR1
files are correct: `SRB-NNNNNNN-NNN` (10/10). CDD therefore reports *"Record rejected because your database does
not contain a molecule corresponding to SRB-XXXXXXX"*. Confirmed from both ends: **all 15 referenced molecules
EXIST in the vault, but 0 of 15 match an actual batch identifier.**

**METHOD WARNING — `GET /batches?molecule_batch_identifier=` is a PREFIX match, not exact.** An earlier check
here used `count > 0` and wrongly concluded "all ids registered". `?molecule_batch_identifier=SRB` returns 16760
rows. **Always compare the returned `molecule_batch_identifier` for equality**, never trust the count.

**Fixing it locally is only partly safe:** of the 15 molecules, **12 have exactly ONE registered batch**
(appending that suffix is unambiguous) but **2 have 2 batches and 1 has 3** — for those, guessing which batch was
assayed could attach data to the wrong batch. **Preferred fix: WuXi resends with correct Molecule-Batch IDs**,
since they hold the source of truth.

**This is exactly what `static/verify_file.html` should have caught.** The checker currently verifies the
identifier COLUMN exists but not the VALUE FORMAT. Adding an `SRB-XXXXXXX-NNN` shape check would have stopped
this file at WuXi's desk.

**Cleanup pending: 9 EMPTY runs** created by the rejected slurps (88861: 2228698/2228700/2228704, 88862:
2228699/2228701/2228702/2228705/2228706, 131399: 2228703).

## Two guards added against the truncated-batch-id failure (2026-09-17)

**1. CRO-side — `static/verify_file.html` now validates the identifier VALUE, not just the column.**
`BATCH_ID_RE` (`^[A-Za-z]+-\d+-\d+$`) must match every identifier; `MOLECULE_ONLY_RE` (`^[A-Za-z]+-\d+$`)
detects the specific mistake and names the fix per value ("SRB-XXXXXXX" should be "SRB-XXXXXXX-001"). It is a
BLOCKING check, and it reports up to 3 offending values. Verified: all 6 truncated MMS files now FAIL, both
correct MDR1 files PASS, and the `NA` MDR1 file still fails on its numeric check. Regression suites unchanged
(9 real 20260914 files + 9 synthetic). Send WuXi the updated file.

**2. Serac-side — the webapp refuses to submit a unit whose batch ids are not in CDD.**
New `check_cdd_commit.missing_batches(session, vault, mbids, cache)` compares the returned
`molecule_batch_identifier` for EQUALITY (the endpoint is a prefix match — see the warning above) and returns
the unregistered ids. `webapp/app.py` calls it via `_unregistered_batches()` in `_stage_unit`; any unknown id
forces `status="unknown-batches"`, which `updateGate()` treats as unresolved, so **Submit stays disabled**. The
row shows a red `unknown batch id` tag naming up to 3 offenders and the `-001` hint. A per-request `batch_cache`
means each id is looked up once. **Fail-safe: a missing token or network error returns [] and never blocks** —
the guard only blocks on a definite negative. app.js cache-buster bumped to `?v=2026-09-17-1`.

Verified on the real files through the actual staging path: the truncated MMS unit -> `unknown-batches` (2 ids,
submit blocked); the good MDR1 file -> `already-uploaded` (0 unknown). Together these two guards stop this class
of failure at the CRO's desk AND at ours, instead of at CDD after 9 wasted slurps.

## Email UNBLOCKED — Microsoft Graph OAuth2 transport built (2026-09-18)

**IT confirmed the diagnosis we reached on 2026-07-20:** *"Your python script is using SMTP ... Microsoft has
deactivated it per default on all M365 tenants. Microsoft does support modern authentication methods like OAuth2
... Microsoft Graph (mail.send) and App registration."* That is exactly option (1) recorded back then, so the
SMTP path is a dead end by tenant policy, not a bug.

**Built: `transport: graph` in `notify.py`.** `_send()` now dispatches — `graph` -> `_send_graph()`, anything
else -> the original SMTP path (kept, unchanged). New helpers: `_graph_token()` (OAuth2 **client-credentials**,
app-only, so no user sign-in and no MFA prompt) and `_secret()` (one-line chmod-600 file). **No new dependency** —
`requests` was already required.

- token: `POST https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token`, `grant_type=client_credentials`,
  `scope=https://graph.microsoft.com/.default`
- send: `POST https://graph.microsoft.com/v1.0/users/<sender>/sendMail`, `Authorization: Bearer <token>`;
  **success is HTTP 202** with no body
- **Graph carries ONE body part**, so the HTML rendering is sent when present, else plain text (SMTP still sends
  true multipart/alternative). Comma-separated recipients are split into several `toRecipients`.
- Same hard contract as before: **never raises**. A missing/blank credential, a rejected token, or a non-202
  response logs a WARN and returns False, so a mail problem can never break or roll back an import.

**Config (`notifications:`):** `transport: graph`, `tenant_id`, `client_id`, `client_secret_file:
~/.auto_graph`. **The secret lives in a chmod-600 file, never in config** — same rule as `~/.cdd_token`. The
legacy `smtp_host`/`smtp_port`/`password_file` keys stay for reference.

**Still TODO — waiting on IT for three values** (`tenant_id`, `client_id`, and the **client secret**, which IT's
email did not mention but the app-only flow requires), plus **admin consent** on the `Mail.Send` APPLICATION
permission. **Security note to pass to IT: `Mail.Send` application permission grants send-as for EVERY mailbox in
the tenant unless scoped.** Ask them to restrict it to `auto@seracbio.com` with an Application Access Policy
(`New-ApplicationAccessPolicy`). Until the values land, `--test-notification` exits 1 with a precise WARN naming
which of the three is missing.

**Tested with a fully stubbed `requests`** (9 tests, no network, no secrets): 202 -> True, correct sendMail URL
for the sender mailbox, client-credentials grant + `.default` scope, Bearer header, HTML preferred over text,
text fallback, multi-recipient split, and soft-fail on both a 403 send and a 401 token. 69 tests total.

## Rat microsomal stability (RLM, PID 111161) configured for import (2026-10-29)

**Trigger:** WuXi sent `data/uploads/20261029/2026_08_26_MMS_433706-2026080702-MMS_v1_Report_0 update.xlsx`
— 1 Upload row, `species` = **Rat**. 111161 was an **extraction-only** block (alias + PID only), so the
file had nowhere to go.

**Finding — rat and mouse are STRUCTURALLY IDENTICAL.** `--describe-protocol` on 111161 vs 88862 returns
the same 10 readouts, same names, same data types, in the same order. Only the readout **ids** differ:

| Readout (CDD name) | Type | mouse 88862 | rat 111161 |
|---|---|---|---|
| Study number | Text | 1113188 | 1476621 |
| Date | Text | 1113189 | 1476622 |
| Species | PickList | 1113190 | 1476623 |
| T½ | Number | 1113191 | 1476624 |
| CLint (raw) | Number | 1113192 | 1476625 |
| Remaining (T=60min) | Number | 1113193 | 1476626 |
| Remaining (No co factor=60min) | Number | 1113194 | 1476627 |
| Provider Comment | Text | 1113195 | 1476628 |
| Serac Comment | Text | 1113196 | 1476629 |
| Provider Name | Text | 1113197 | 1476630 |

The config block is therefore a straight copy of the mouse block with the rat ids, `alias: rlm`,
`label: RLM`, `species: Rat`. Config keys stay the **file's** column spellings (`species`, `T½ (min)`,
`CLint (raw) (μL/min/mg)`, `Comment`), exactly as in the mouse block — CDD's own names differ and that is
fine, the id is what binds. The file column set matches too: 11 columns, same names, no `Run Lab`.

**Species picklist on 111161 holds exactly one value, `Rat`** — so a mouse or human row sent there would
be rejected. The file's only species value is `Rat`. Good.

**Detection now returns a 3-WAY species group.** `detect_protocol.py` scores 88861 / 88862 / 111161 all at
recall 1.00 / precision 1.00 — identical readouts cannot be told apart by columns. The tie resolves on the
`species:` field exactly as the 2-way human/mouse case already did, with no code change:
`species_pids={'Human': 88861, 'Mouse': 88862, 'Rat': 111161}`.

**Pre-flight, all green (metadata only):** 4 Number columns carry 0 non-numeric tokens (no literal `NA`, so
**no `corrections:` block is needed** — unlike PPB); batch-id format `1/1`; `missing_batches` → `0` missing
in CDD; the real import path (`read_upload_sheet` → `normalize_species` → `split_species` →
`reconcile_identifier` → `drop_blank_identifier_rows` → `apply_corrections`) maps **11/11 columns**,
nothing unmapped, nothing missing.

**`RLM_GT` BUILT AND LIVE (2026-10-29).** The template did not exist (none of the vault's 75 was a rat
one), so `mapping_template:` was held commented out on purpose — naming a template that does not exist
makes the webapp show the unit READY and then fail at CDD with HTTP 422. The one-row-CSV recipe above was
used: `data/uploads/20261029/2026_10_29_MMS_Rat_template_1row.csv` (UTF-8-BOM, 11 columns, 9 of 11
populated — the 2 blanks are `Provider Comment` and `Comment`, free text, same as PPB). The operator
uploaded it and saved `RLM_GT`; config now carries `mapping_template: "RLM_GT"`. **111161 is fully
importable.** All 12 importable protocols now have a template. Restart the webapp to pick it up.

**No duplicate-commit CAUTION this time.** The source report holds exactly ONE row, so the template row
*is* the whole dataset — building the template commits the only measurement we want anyway. Nothing to
delete afterwards. **CORRECTED 2026-10-29:** this section first said 111161 held "5 runs, all with 0 rows"
and that "no rat data has ever been committed". **Both were wrong** — an artifact of reading `readout_rows`
off the runs endpoint, which never expands it (see the method CAUTION below). 111161 actually held **39
rows** already and has **no empty runs**. Re-checked after the upload: **40 rows across 40 distinct
batches — one row per compound, no duplicate.** The compound we uploaded was genuinely new to the
protocol, so the wrong claim caused no harm, but the method was unsound.

**The same filename already sits in `data/uploads/20260917/reports_with_no_issues/` — it is NOT the same
file.** Different md5. Diffed column-by-column: the ONLY difference is `Molecule-Batch ID`. The old copy
has the **truncated** id (format check 0/1, missing in CDD 1/1); the new copy is correct (1/1, 0 missing).
So the 2026-10-29 file is **WuXi's fix of the truncated-batch-id defect** from 2026-09-17, and it
supersedes the older copy. **Use the 20261029 copy; never upload the 20260917 one.**

**Bug fixed in `--check-mapping` (xlsx path).** `read_header()` read the workbook's **active sheet** and
skipped the OOXML unescape, so the diagnostic disagreed with the importer: it reported 3 false UNMAPPED
columns (`CLint (raw)_x000D_\n(μL/min/mg)` etc.) for the rat file, and read a 1-column `Summary Report`
tab for an older mouse file. It now calls `convert_upload.read_upload_sheet` — the same reader the import
uses — and falls back to the active sheet only when the workbook has no `Upload` tab. CSV path unchanged.
`--check-mapping --protocol 111161` now returns `mapped=11, mapping_ok=True`. All **69 tests still pass**.

## CRO checker needed NO logic change for rat — only a label (2026-10-29)

**Question asked:** does `static/verify_file.html` need updating now that rat MMS is importable?

**Answer: no logic change.** The checker validates **column names**, not species, and human / mouse / rat
MMS ship an identical column set. Run against the real rat report the unchanged checker already returned
**7/7 pass**: Upload sheet, assay detected at 100% of columns, identifier present, full batch ids,
all endpoint columns present, no extra columns, numeric columns numeric.

**Independent confirmation of the batch-id guard.** Run against the SUPERSEDED 2026-09-17 copy of the same
report, the checker **failed it** with the right message — "1 value(s) are a MOLECULE id with no batch
suffix — add the trailing -001". So the guard added on 2026-09-17 would have caught the defect at WuXi's
desk before the file was ever sent. First real-world confirmation that the guard works on a true positive.

**One cosmetic fix made.** The MMS entry read `name:"Microsomal stability (Human + Mouse)"`, so a rat file
passed but displayed as "Human + Mouse" — WuXi could read that as a mis-detection and report a false
problem. Renamed to **"Microsomal stability (Human / Mouse / Rat)"**. The in-page spec list renders from
`PROTOCOLS`, so it picked the new name up automatically. Nothing else changed; re-audited after the edit:
still **zero** "CDD", the only two "Serac" strings are the literal MDR1 column names `Serac Comment` /
`Serac Comment - PgP inhibitor` (renaming them would break validation), **zero** network primitives,
no storage, 23,779 bytes. Still safe to share. **Re-send this build to WuXi.**

**CAUTION — the scratch test harness goes stale silently.** `verify_core.mjs` is a COPY of the HTML's
script block (lines 115-329, the pure-logic part; 330+ is DOM). The copy on disk predated the numeric-column
and batch-id guards, so it would have "passed" a test of code that is not what we ship. **Always regenerate
it from the HTML before trusting a run:**
`{ sed -n '115,329p' static/verify_file.html; echo 'export { readXlsx, analyze, norm, scoreAll, PROTOCOLS };'; } > verify_core.mjs`
Then `node test_verify.mjs` (9 real files in `data/uploads/20260914`). **A stale EXPECT entry was also
found and corrected:** the MDR1 file was recorded as `verdict:"pass"` from before the numeric check
existed, but it carries the literal `NA` in `Efflux ratio - PgP inhibitor` that the check was added for —
the correct expectation is `fail`. After both fixes: **ALL 9 FILES MATCH EXPECTATIONS.**

## CANONICAL microsomal-stability readout spec — use it to create Monkey + Dog (2026-10-29)

**Trigger:** `data/uploads/20261029/2026_10_25_MMS_433706-2026100701-MMS_2_report_0.xlsx` — 11 columns,
2 rows, species **Dog** and **Monkey**. Neither protocol existed in the vault (searched the protocol
list — see the pagination CAUTION below, that search saw only the first 50 of 72; the conclusion held,
the method did not: only
`ppb UC (Monkey)` 135300 and `ppb UC (Dog)` 135301, which are PPB, not microsomal). They must be created.

**Verified: human 88861, mouse 88862 and rat 111161 are IDENTICAL** — not just the names and types, but
`unit_label`, `precision_type`, `precision_number` and `required` as well. Compared field-by-field via the
API. Only the readout **ids** and the **Species picklist** differ per protocol. **One cosmetic nuance:**
human lists the two `Remaining …` readouts at positions 9-10 instead of 6-7. Display order only — a
mapping template binds column → readout **id**, never position — so it does not affect import.

**The canonical spec (copy it exactly for Monkey and Dog):**

| # | Readout name | Type | Unit | Precision | Required |
|---|---|---|---|---|---|
| 1 | Study number | Text | — | — | yes |
| 2 | Date | Text | — | — | yes |
| 3 | Species | PickList | — | — | yes |
| 4 | T½ | Number | `min` | 3 | yes |
| 5 | CLint (raw) | Number | `μL/min/mg` | 3 | yes |
| 6 | Remaining (T=60min) | Number | `%` | 3 significant figures | yes |
| 7 | Remaining (No co factor=60min) | Number | `%` | 3 significant figures | yes |
| 8 | Provider Comment | Text | — | — | no |
| 9 | Serac Comment | Text | — | — | no |
| 10 | Provider Name | Text | — | — | yes |

**CAUTION — the Species picklist holds ONE value per protocol.** Rat's holds only `Rat`, mouse's only
`Mouse`. Give the Monkey protocol only `Monkey` and the Dog protocol only `Dog`. A row of the wrong
species sent there is rejected, which is the safety property that makes the species split trustworthy.

**CDD readout names are NOT the file's column names, and that is correct.** The file ships `T½ (min)` and
`CLint (raw) (μL/min/mg)` (unit in the header); CDD carries the unit in `unit_label`, so the readout is
just `T½`. The file's `Comment` maps to CDD's `Serac Comment`, and the file's `species` is lowercase.
Config keys are always the **file's** spelling; the readout **id** is what binds. Same pattern as the
other three.

**Pre-flight of the Dog/Monkey file, all green:** column names **byte-identical** to the rat file and to
all three config blocks; 4 Number columns hold 0 non-numeric tokens (no `corrections:` block needed);
batch-id format 2/2; `missing_batches` → 0; the only blank cells are `Provider Comment` and `Comment`,
both optional. The CRO checker passes it 7/7.

**Until the protocols exist the webapp is SAFE but cannot route them.** `detect_protocol` returns
`species_group` with `species_pids={'Human','Mouse','Rat'}`; Dog and Monkey find no pid (app.py:272), so
those units fall through to the dropdown as `needs-selection` and Submit stays disabled. No mis-routing is
possible — nothing to guard against, just nothing to pick yet.

**Split per species, ready to upload (2026-10-29):** the source report was split in memory through the
same path the webapp uses (`read_upload_sheet` -> `normalize_species` -> `reconcile_identifier` ->
`split_species` -> `drop_blank_identifier_rows` -> `write_csv`), giving
`..._MMS_2_report_0_Dog_upl.csv` and `..._MMS_2_report_0_Monkey_upl.csv` in `data/uploads/20261029/`
(`<base>_<species>_upl.csv`, the `split_species.py` convention). Each is UTF-8-BOM, 11 columns, 1 row,
9 of 11 populated, header identical to the source; 2 split rows account for 2 source rows with no loss.
No identifier rename was needed (MMS keeps `Molecule-Batch ID`; only MDR1 renames). The rat block stood in
for the conversion because the Dog/Monkey blocks do not exist yet — the script **asserts** all three MMS
blocks share one identifier, one column set and no `corrections:` before relying on that.
**Because each species has exactly 1 row, each CSV is both the template seed and the full dataset** — build
the template from it and nothing needs deleting afterwards, same as rat.

**Remaining steps once the two protocols exist:** read back their readout ids
(`--describe-protocol <pid>`), add two config blocks modelled on 111161 (`alias`/`label`, `species: Monkey`
/ `species: Dog`), build one mapping template **per protocol** (never reuse — a template is bound to one
protocol), then uncomment `mapping_template:` and restart the webapp. Suggested names `MKLM_GT` / `DLM_GT`,
following `HLM_GT` / `MLM_GT` / `RLM_GT`.

## GOTCHA — a COPIED protocol keeps the source's Species picklist (2026-10-29)

**Symptom:** the first import into the new dog protocol **137630** `Microsomal stability species dog` was
rejected with `Readout "Dog" rejected. Value must match readout definition pick list.`

**Cause:** 137630 was created by copying the rat protocol, and the copy **carried rat's picklist value
across**. Its `Species` readout held `['Rat']`, so the file's `Dog` matched nothing. Everything else was a
perfect copy — names, types, `unit_label`, `precision_type`, `precision_number`, `required` and even the
readout ORDER all match the canonical spec exactly. The picklist was the single defect.

**Fix:** in the CDD UI, edit the `Species` readout definition on the new protocol and replace `Rat` with
the right species. **This is safe** — picklist values are per-readout objects, not shared: rat's `Rat` is
value id 306208 on readout 1476623, dog's `Rat` was id **401123** on readout 2015336. Editing one cannot
reach the other. Verified via the API before recommending the edit.

**EXPECT THE SAME ON MONKEY.** If the monkey protocol is also created by copying an existing one, its
picklist will hold the source's species too. Set it to `Monkey` BEFORE the first import. Generally: after
copying any protocol, check the picklist first — `--describe-protocol <pid>` does not print picklist
values, so read it from the API (`GET /vaults/7108/protocols/<pid>` → `readout_definitions[].pick_list_values`).

**No cleanup needed from the rejection.** The reject was clean — no partial data landed. (The "1 run with
0 rows" reading came from the unreliable `readout_rows` field; after the picklist fix the SAME run 2268661
holds the 1 expected row, so CDD populated the existing run rather than making a second one.)

**Config block added for 137630** (`alias: dlm`, `label: DLM`, `species: Dog`, readout ids 2015334-2015343).
`mapping_template:` stays **commented out** until `DLM_GT` is built — no microsomal dog template exists
(the only dog/monkey templates in the vault are `PPB_DOG_GT` / `PPB_MONKEY_GT`, which are PPB). Detection
now returns a **4-way** species group `{'Human': 88861, 'Mouse': 88862, 'Rat': 111161, 'Dog': 137630}`;
`--check-mapping --protocol 137630` against the Dog CSV gives `mapped=11, mapping_ok=True`. 69 tests pass.

## Microsomal stability is now a FIVE-species split — all live (2026-10-29)

**Two new protocols, both importable:**

| PID | Protocol | alias | label | species | template |
|---|---|---|---|---|---|
| 88861 | Microsomal stability species human | hlm | HLM | Human | `HLM_GT` |
| 88862 | Microsomal stability species mouse | mlm | MLM | Mouse | `MLM_GT` |
| 111161 | Microsomal stability species rat | rlm | RLM | Rat | `RLM_GT` |
| **137630** | Microsomal stability species dog | **dlm** | DLM | Dog | **`DLM_GT`** (62108) |
| **137631** | Microsomal stability species Monkey | **clm** | CLM | Monkey | **`CLM_GT`** (62110) |

`clm` = cynomolgus, matching the operator's template name. Note 137631's CDD name capitalises
**M**onkey where the other four are lowercase — cosmetic only, `name:` carries the exact CDD string.
Detection now returns a **5-way** species group; 14 importable protocols, every one with a template,
no duplicate aliases. 69 tests pass.

**The Monkey picklist was correct on creation** (`[(401128, 'Monkey')]`) — the copied-picklist gotcha
above was avoided. 137631 also matches the canonical spec exactly (names, types, units, precision, required).

**VERIFIED: each template binds to its OWN protocol.** This is the check that matters most, because a
template is bound to one protocol and `build_payload` never sends a protocol id — a mis-bound template
silently writes to the wrong place. For all five: every readout id in the template belongs to that
protocol, and every `protocol_name` in `header_mappings` is that protocol's name. **No cross-binding.**

**Method note — `header_mappings` entries key on `definition`, not `object`.** A parser looking for
`object` returns 0 mappings for every template, which reads as "unbound" when the template is in fact
fine. The real shape is
`{"header": {"id","name","position"}, "definition": {"id","name","data_type_name","protocol_name","type"}, "run_grouping": <run id>}`.
Identifier columns carry `type: "InternalFieldDefinition::MoleculeBatchIdentifier"`; readouts carry
`type: "ReadoutDefinition"` plus `protocol_name`.

**Harmless difference found between templates:** `RLM_GT` stores the ORIGINAL multi-line header spellings
(`CLint (raw)\r\n(μL/min/mg)`), while `DLM_GT` stores the collapsed single-line ones — i.e. RLM_GT was
built from the raw xlsx and DLM_GT from the `_upl.csv`. The **readout id sets are identical**, and the rat
import succeeded, so CDD matches these whitespace-insensitively. Either source works for template-building.

**CRO checker label made species-agnostic.** `static/verify_file.html` now reads
`"Microsomal stability (any species)"` instead of naming the species, so adding a sixth species never needs
another edit to the file we ship to WuXi. Regression re-run after the change: **ALL 9 FILES MATCH
EXPECTATIONS**, and the Dog/Monkey report passes 7/7.

## Caco-2 (85977) configured — the LAST extraction-only block is gone (2026-10-29)

**File:** `data/uploads/20261029/2026_10_27_Caco2_433706-2026092501-Caco2_v2_report.xlsx` — 13 columns,
**24 rows**, no species column (single protocol, no split). 13 file columns = 12 readouts + 1 identifier.

**CACO2_GT VERIFIED (template id 62111):** 13 header mappings, all 12 readout mappings target
`Caco-2 permeability`, identifier on `Molecule-Batch ID`
(`InternalFieldDefinition::MoleculeBatchIdentifier`), and the template's readout id set is **identical to
the config block's**. Detection returns `single` pid=85977 at recall 1.00 / precision 1.00;
`--check-mapping` gives `mapped=13, mapping_ok=True`. 15 importable protocols, **every one templated**,
and `protocols:` now has **no extraction-only entries left**.

**CAUTION — three config keys reproduce the CRO file's spelling, not CDD's.** Config keys always match the
FILE; the readout **id** is what binds:

| config key (= file column) | CDD readout name | id |
|---|---|---|
| `Mean %Soulution Recovery A to B` | Mean %Solution Recovery A to B | 1073987 |
| `Efflux Ratio` | Efflux ratio | 1073986 |
| `Comment` | Serac Comment | 1073990 |

The first is a genuine **misspelling in WuXi's file** ("Soulution"). `CACO2_GT` carries the same
misspelling, so if WuXi ever corrects it, **the config key AND the template must change together** — fixing
one alone breaks the import. The old `Caco-2 template` (34168) has it too, so the typo is long-standing.
Noted in a comment above the block. The template also stores `Mean  Papp` with a double space where the
file has one; CDD matches whitespace-insensitively, so that one is harmless.

**Pre-flight, all green:** 5 Number columns hold 0 non-numeric tokens (**no `corrections:` block needed**);
batch-id format 24/24, all 24 unique, 0 missing in CDD; no readout is `required`, so the 24 blank
`Provider Comment` / `Comment` cells are fine.

**Upload CONFIRMED landed:** the 2026-10-29 run holds all **24 rows**; the protocol went 95 → 119 rows.
**Run id corrected 2026-11-04 — the data is in run 2268713, not 2268684.** 2268684 was the
template-wizard run (0 rows, `source_files: []`) and no longer exists; CDD made a separate run for the
real import. The count and the conclusion were right, the id was not. See the timing CAUTION below.

## CAUTION — two ways to misread CDD state as "empty" (2026-10-29)

Both of these produced WRONG conclusions in this session. Fixed claims are corrected in place above.

**1. `readout_rows` is NEVER expanded on the runs endpoints.** `GET /runs?protocols=<pid>` and
`GET /runs/<id>` both return `readout_rows: []` whether or not the run holds data, so
`len(o["readout_rows"])` reads 0 for every run and makes a populated protocol look empty. **It made rat
111161 (39 rows) look like "5 empty runs, no data ever committed".** The reliable count is
`get_protocol_data.protocol_rows(session, vault, pid)` (`GET /protocols/<pid>/data`), grouped by each row's
`run` key — note the key is **`run`** (an int), not `run_id`. The row shape is
`{'id','run','batch','molecule','readouts'}`, where `batch` and `molecule` are **ints**, not objects. True
empty runs = run ids with no row pointing at them.

**2. An import is NOT instant — do not conclude "it did not land" from one read.** Caco-2 read 95 rows
with its new run at 0 rows and `source_files: []`, then 119 rows with that same run holding 24 a short
while later. A run created by the template wizard and a run whose import is still processing look
identical on a single read. **Re-query before reporting a failure**, and compare against a protocol known
to have committed.

**Helper for both (`make_session` takes the TOKEN STRING, not a path):**
`from get_library import make_session, load_token; s = make_session(load_token('~/.cdd_token'))`

## CRO checker gained a Caco-2 entry — 6 assays now (2026-10-29)

`static/verify_file.html` had no Caco-2 entry, so a Caco-2 report dropped on it detected nothing. Added
`key:"Caco2"`, `name:"Caco-2 permeability"`, identifier `Molecule-Batch ID`, 12 readouts and the 5 numeric
columns. `PROTOCOLS` is now MDR1, **Caco2**, LogD, TSY, PPB, MMS. The in-page spec list renders from
`PROTOCOLS` generically, so the new assay and its 12 column chips appear with no further edit.

**The checker reproduces WuXi's `Soulution` misspelling on purpose.** The checker states the contract the
import actually enforces, and both `CACO2_GT` and the config key carry that spelling. Spelling it
correctly here would tell WuXi to "fix" a column that our template would then reject. If the typo is ever
cleaned up it must change in **three** places together: WuXi's report, `CACO2_GT`, and `config.yaml`.

**Detection margins verified — MDR1 is NOT affected.** MDR1 and Caco-2 share 6 column names, so the risk
was a Caco-2 entry stealing MDR1 files. Measured on the real reports:

| file | winner | runner-up | margin |
|---|---|---|---|
| MDR1 report | **MDR1 1.00** | Caco2 0.50 | 0.50 |
| Caco-2 report | **Caco2 1.00** | LogD 0.67 | 0.33 |

`norm()` collapses whitespace but does **not** lowercase, so `Efflux Ratio` (Caco-2's file) and
`Efflux ratio` (MDR1's) count as different columns — part of why the two separate cleanly. Both winners
sit at recall 1.00 with the runner-up below the 0.6 `MIN_RECALL` floor or well clear of it.

**Verified after the edit:** the Caco-2 report passes **7/7**; the 9-file regression still reports
**ALL 9 FILES MATCH EXPECTATIONS** (MDR1 still detected correctly); still zero "CDD", the only two "Serac"
strings are the literal MDR1 column names, zero network primitives, 24,323 bytes. **Re-send to WuXi** —
this build now covers all six assays.

**Regenerating the scratch core: the line range MOVED.** The pure-logic block is now lines **115-335**
(`<script>` at 114, `async function inflate` at 336 starts the DOM half). Do not reuse the old
`115,329` — it truncates mid-function and the import fails with `Invalid or unexpected token`. Find the
bounds each time rather than hard-coding them: `grep -n "<script>\|^async function inflate" static/verify_file.html`.

## HMS = HEPATOCYTE stability — diagnosed 2026-10-29, RESOLVED 2026-11-04

**Symptom:** `data/uploads/20261029/2026_10_25_HMS_433706-2026100701-HMS_v4_report_0_corrected.xlsx`
errors in the webapp, complaining about **PPB** readouts.

**Root cause: HMS is hepatocyte stability, NOT microsomal stability**, and **no hepatocyte protocol exists
in vault 7108** (`MAO stability` and `HepG2 …` are different assays). **NOTE: that search read only the
first 50 of 72 protocols — see the pagination CAUTION below. The conclusion was right, the method was
not.** There is no config
block either, so the detector has nothing correct to match.

**Why it lands on PPB.** 6 of PPB's 9 readouts are generic admin columns this file also carries —
`Study number`, `Date`, `Species`, `Provider Comment`, `Provider Name`, `Comment` — giving recall
**0.67**, above the `MIN_RECALL` floor of **0.6**. PPB blocks carry `species:`, so the tie becomes a
species group and routes Dog → 135301 `ppb UC (Dog)`, Monkey → 135300 `ppb UC (Monkey)`. **Wrong assay
entirely.** The reported errors per unit are:
* UNMAPPED (would not import): `T½ (min)`, `Clint_hep (uL/min/10^6)`, `Clint_liver (mL/min/kg)`
* MISSING (left blank): `%Unbound`, `%Bound`, `%Remaining`

**The guard held — nothing could go wrong.** `mapping_ok=False` → status `needs-selection` → Submit stays
disabled. The failure mode is a *confusing message*, not a bad upload. The CRO checker shows the same
false match (`Detected assay — Plasma protein binding (UC) — 67%`), so WuXi would be misled the same way.

**CAUTION — this is the generic-column trap.** Any CRO file for an unconfigured assay will match whatever
protocol shares the most admin columns, because `Study number` / `Date` / `Species` / the three
comment-and-name columns are common to EVERY WuXi layout. A 0.67 "match" with 3 unmapped columns means
"no protocol for this assay", not "nearly right". When a file errors against a protocol that is obviously
the wrong assay, check whether the assay exists at all **before** touching the mapping.

**The file itself is clean** and ready once a protocol exists: 2 rows (1 Dog, 1 Monkey), 3 numeric columns
with 0 non-numeric tokens, batch-id format 2/2, 0 missing in CDD, only the optional
`Provider Comment` / `Comment` blank.

**Spec to create the hepatocyte protocol** (10 file columns = 9 readouts + identifier, from the file):

| # | Readout | Type | Unit |
|---|---|---|---|
| 1 | Study number | Text | — |
| 2 | Date | Text | — |
| 3 | Species | PickList | — |
| 4 | T½ | Number | `min` |
| 5 | Clint_hep | Number | `uL/min/10^6` |
| 6 | Clint_liver | Number | `mL/min/kg` |
| 7 | Provider Comment | Text | — |
| 8 | Serac Comment | Text | — |
| 9 | Provider Name | Text | — |

**NOTE — `Species` is capital-S in the HMS file**, where the MMS files ship lowercase `species`. Config
keys copy the FILE, so the hepatocyte block must use `"Species"`. (`split_species` lowercases the header
for its own lookup, so the split itself works either way.)

**RESOLVED 2026-11-04 — per-species, as the convention predicted.** The operator created
**137788 `Hepatocyte stability species dog`** and **137942 `Hepatocyte stability species monkey`**, each
with the 9 readouts above and a single-value picklist. See the next section.

## TSY gained a redundant `Compound ID` column — fixed via `ignore:` (2026-10-29)

**Symptom:** `data/uploads/20261029/2026_10_09_433706-2026092501-TSY_Report_Oct-08-2026.xlsx` errors in
the webapp. **Operator's diagnosis was correct:** `Compound ID` is the single UNMAPPED column.

Detection was never wrong (`single` pid=86015, recall 1.00) and all 8 readouts + the identifier matched.
Only the extra column blocked the gate. **This is a WuXi format change** — all four earlier TSY reports
on disk are 9 columns starting at `Molecule-Batch ID`, with no `Compound ID`.

**Fix (generalised 2026-10-29): a top-level `ignore_columns:` list, folded into EVERY block.** First
done as a TSY-only `ignore:` entry, then lifted to the top level because WuXi adds this column across
reports, not just TSY → `mapped=9, ignored=['Compound ID'], mapping_ok=True`. Detection precision also
rose to 0.90. This is the SAME shape as MDR1, which has ignored a redundant `Molecule Name` beside its
batch id since the beginning — that one stays block-level, because only MDR1 ships it.

**CAUTION — `ignore:` is VALIDATION-ONLY. It does not drop the column.** Nothing in `convert_upload.py`
or `webapp/app.py` removes ignored columns; the staged CSV still carries `Compound ID`, and that file is
what goes to CDD. `ignore:` only moves a column from "unmapped" to "ignored" so `evaluate_mapping`
returns ok.

**Does CDD accept the extra column? The MDR1 precedent says a template CAN skip one.** `MDCK-MDR1`'s
header mappings run positions **1..27** — position 0 is absent, and position 0 in the MDR1 file is the
ignored `Molecule Name`. That file imports successfully, so an unmapped extra column is not fatal in
itself.

**But `TSY_GT` was built from a 9-column file**, so its positions run 0..8 with `Molecule-Batch ID` at 0,
while the new file has `Compound ID` at 0 and the identifier at 1. Whether CDD re-matches on header NAME
(works) or validates the stored layout (422) is **not established** — no TSY file with this column has
ever been imported. **If the upload returns HTTP 422 `"Provided mapping template does not match file."`,
rebuild `TSY_GT` from this 10-column file leaving `Compound ID` unmapped** — which is exactly how
`MDCK-MDR1` is built. The config change is needed either way.

**The file is otherwise clean:** 2 rows, both solubility columns 0 non-numeric, batch-id format 2/2,
0 missing in CDD, only the optional `Comment` blank.

**The CRO checker already handles it correctly — left unchanged.** It returns `warn` (not `fail`) and
names the column: *"Not recognised (will be ignored or rejected): Compound ID"*. That is the right signal:
we would rather WuXi drop the redundant column than have the checker bless it. Adding `Compound ID` to the
checker's TSY `ignore` would silence a warning we actually want.

## Global `ignore_columns:` — one list for columns no protocol imports (2026-10-29)

A column the CRO adds to every report should be declared once, not copied into 15 blocks. New top-level
key in `config.yaml`, beside `species_aliases:`:

```yaml
ignore_columns:
  - "Compound ID"     # redundant molecule id beside Molecule-Batch ID (2026-10-09)
```

**How it reaches everything: folded at CONFIG LOAD, not at each call site.** New
`convert_upload.apply_global_ignores(config)` appends the global entries to every protocol's own
`ignore:` (whitespace-insensitive, never duplicating one a block already lists) and is called at the
**two** load points — `import_to_protocol.load_config` (CLI) and `webapp/app.py`'s module-level `CONFIG`.
Everything downstream then reads a block whose `ignore:` is already complete, so **no function signature
changed** and `detect_protocol`, `evaluate_mapping`, `check_mapping` and the webapp all pick it up for
free. Block-level `ignore:` still works and is still right for a column only one assay ships — MDR1 keeps
`Molecule Name` that way.

**Detection is provably unaffected.** `_score_block` computes recall/precision from `readouts` and
`identifiers` only — it never reads `ignore` — so folding columns in cannot move a detection score.
Verified across all 15 real reports: every verdict unchanged.

**CRO checker given the matching rule.** `static/verify_file.html` gained
`const IGNORE_ALL = ["Run Lab", "Compound ID"];`, merged into the `allowed` set in `analyze`, and the
rule text now reads "`Run Lab`, `Compound ID` and `Molecule Name` are allowed but ignored". The TSY
report went `warn` → **pass**. This REVERSES the 2026-10-29 note above that argued for keeping the
warning so WuXi would drop the column — the operator decided the column should not block, and the
checker must state the same contract the import enforces.

**CAUTION unchanged: this does NOT drop the column from the file.** `ignore:` is still validation-only.
The staged CSV keeps `Compound ID` and CDD still receives it. **Do not "fix" that by dropping ignored
columns at conversion time — it would break MDR1**, whose `MDCK-MDR1` template is built from a file that
HAS the ignored `Molecule Name` at position 0 (its mappings run positions 1..27). Removing the column
would change the layout the template was built against.

**Verified:** 74 tests pass (5 new `ApplyGlobalIgnoresTests`); CLI `--check-mapping` and the webapp's own
`CONFIG` both report `ok=True ignored=['Compound ID']`; all 15 real reports re-swept with no regression
(only the HMS file still fails, for the unrelated missing-protocol reason); checker regression still
**ALL 9 FILES MATCH EXPECTATIONS**; HTML re-audited — zero "CDD", two "Serac" (the MDR1 column names),
zero network primitives, 24,509 bytes.

## Hepatocyte stability configured — dog 137788 + monkey 137942 (2026-11-04)

Both protocols exist and carry the 9-readout spec exactly: `Study number`, `Date`, `Species` (PickList),
`T½` (min), `Clint_hep` (uL/min/10^6), `Clint_liver` (mL/min/kg), `Provider Comment`, `Serac Comment`,
`Provider Name`. **Picklists correct on creation** — dog `[(401464,'Dog')]`, monkey `[(402008,'Monkey')]`
— so the copied-picklist gotcha was avoided. All but the two comment readouts are `required`, and the
file's only blanks are those two. Config blocks added: `dhep`/`DHEP` and `chep`/`CHEP` (mirroring
`dlm`/`clm`), `species: Dog` / `Monkey`, readout ids 2018953-2018962 and 2022664-2022672.

**Config keys copy the FILE, as always:** the file ships `T½ (min)` / `Clint_hep (uL/min/10^6)` /
`Clint_liver (mL/min/kg)` with units in the header, while CDD keeps units in `unit_label` and names the
readouts `T½` / `Clint_hep` / `Clint_liver`. The file's `Comment` maps to CDD's `Serac Comment`.

**The capital-S `Species` is what keeps HMS and MMS apart.** `_norm` collapses whitespace but does NOT
lowercase, so the HMS file's `Species` never matches the MMS blocks' lowercase `species` key, and vice
versa. Measured both directions: an HMS file scores the hepatocyte blocks 1.00/1.00 with MMS at 0.67;
an MMS file scores the microsomal blocks 1.00 with HMS at 0.67. **Do not "tidy" either spelling.**

**BUG FIXED — the species-group label was hard-coded.** `detect_protocol` returned the literal
`"Microsomal stability (species split)"` for EVERY species group, so hepatocyte files (and PPB files
before them) were labelled as microsomal in the webapp. New `_group_name(tied)` derives it from the
prefix the tied protocol names share, cut back to a whole word, with the trailing `species` stripped:
HMS → `Hepatocyte stability (species split)`, MMS → `Microsomal stability (species split)`,
PPB → `Species split` (its names genuinely diverge, so no honest common prefix exists — the generic
label is correct, not a regression). 4 new `GroupNameTests`.

**Config `name:` values synced to CDD (3 were stale)** — `MDR1-MDCK II Inhibitor` → `MDR1-MDCK` (renamed again 2026-11-10 to `MDR1-MDCK II (inh)`),
`Thermodynamic Solubility` → `ThermoSol (blank FaSSIF)`, `ppp UC (mouse)` → `Ppb UC (mouse)`. `name:` was
display-only before, but `_group_name` now reads it, so accuracy matters. All 17 blocks now match the live
CDD name.

**DONE 2026-11-04 — templates built and first data committed.** The operator named them **`DHMS_GT`**
(62261, dog 137788) and **`CHMS_GT`** (62259, monkey 137942), after the HMS file prefix rather than the
`*HEP_GT` I had suggested; config aliases/labels were renamed to match (`dhms`/`DHMS`, `chms`/`CHMS`).
Both verified: 10 header mappings each, all 9 readout ids belong to their own protocol, identifier on
`Molecule-Batch ID`, and **template ids == config ids** for both. Data landed — **1 row in each
protocol, 0 empty runs**, from the split CSVs in `data/uploads/20261104/`.

**Checker gained an HMS entry.** It previously mis-detected HMS reports as PPB at 67%, which would mislead
WuXi. `PROTOCOLS` is now MDR1, Caco2, **HMS**, LogD, TSY, PPB, MMS. Margins re-measured on the real
reports — HMS, MMS, TSY and Caco2 each win at recall 1.00 with the runner-up at 0.67. HMS report passes
7/7; 9-file regression still **ALL 9 FILES MATCH EXPECTATIONS**; re-audited: zero "CDD", two "Serac" (the
MDR1 column names), zero network primitives, 24,866 bytes. **Re-send to WuXi.**

**Pre-flight of the report, all green:** 2 rows (1 Dog, 1 Monkey), 3 numeric columns with 0 non-numeric
tokens (no `corrections:` needed), batch-id format 2/2, 0 missing in CDD. The 20261104 copy differs from
the 20261029 one by md5 but the Upload tab data is **identical** — same header, same values.

**78 tests pass.** All 15 real reports re-swept: every one routes and maps `ok=True`, including HMS which
previously failed.

## State of play — 17 importable protocols, all templated (2026-11-04)

**Every configured protocol can now be imported to.** 17 blocks carry readouts + a mapping template, and
`protocols:` has no extraction-only stubs left. **Full binding audit run across all 17: every template
targets its own protocol, no cross-binding.** That is the check worth repeating after any template work,
because `build_payload` never sends a protocol id — the template alone decides the destination.

Config `name:` for all 17 matches the live CDD name. The only TODOs left in `config.yaml` are
`notifications.tenant_id` and `.client_id`, both waiting on IT.

**Empty runs, re-measured with the RELIABLE method** (`/protocols/<pid>/data` grouped by each row's `run`
key — NOT `readout_rows`, which is never expanded). Earlier counts in this wiki came from the broken
method and were wrong. Current totals, **46 across 8 protocols**:

| pid | alias | rows | runs | empty |
|---|---|---|---|---|
| 125963 | ppb | 140 | 33 | **25** |
| 88862 | mlm | 387 | 66 | 7 |
| 88861 | hlm | 385 | 62 | 5 |
| 131399 | mdck | 186 | 27 | 3 |
| 85979 | logd | 382 | 62 | 3 |
| 86015 | solubility | 186 | 39 | 1 |
| 135299 | ppb_human | 2 | 3 | 1 |
| 85977 | caco2 | 119 | 23 | 1 |

An empty run is cosmetic — it holds no data and cannot duplicate anything. Most come from the
mapping-template wizard, which creates a run while building a template. Cleanup is optional tidying,
not a correctness fix.

**The TSY `Compound ID` question is still formally open.** TSY imports have continued to land since the
global `ignore_columns:` change (runs on 2026-10-15, 2026-10-27 and 2026-11-02), so nothing is blocked,
but no read proves which file carried the extra column. If a TSY upload ever returns HTTP 422
`"Provided mapping template does not match file."`, rebuild `TSY_GT` from a 10-column file leaving
`Compound ID` unmapped — the way `MDCK-MDR1` is built.

## Hepatocyte panel extends to Mouse / Rat / Human — 3 protocols NEEDED (2026-11-06)

`data/uploads/20261106/2026_11_06_HMS_433706-2026080702-HMS_v1_report_0.xlsx` — 10 columns, **header
byte-identical** to the 2026-11-04 HMS file, 3 rows, species **Mouse, Rat, Human**. All three rows are
the SAME compound batch (`unique=1`), i.e. one compound run across a 3-species hepatocyte panel.

**Only dog 137788 and monkey 137942 exist**, so Mouse / Rat / Human hepatocyte protocols must be created
before anything can import. Detection behaves correctly and safely: it labels the file
`Hepatocyte stability (species split)` (the 2026-11-04 label fix working on a real file) but
`species_pids` holds only `{'Dog','Monkey'}`, so the three units fall to the dropdown as
`needs-selection` and Submit stays disabled. No mis-routing is possible.

**Split CSVs ready in `data/uploads/20261106/`** — `..._Mouse_upl.csv`, `..._Rat_upl.csv`,
`..._Human_upl.csv`. Each UTF-8-BOM, 10 columns, 1 row, 8 of 10 populated (the 2 blanks are the optional
comment columns), header identical to the source. Verified: 3 split rows account for 3 source rows, each
file holds only its own species. **One row per species means each CSV is both the template seed and the
full dataset** — nothing to delete after building the template.

The existing dog block stood in for the conversion (identifier + corrections); the script **asserts** the
two HMS blocks share one identifier, one column set and no `corrections:` before relying on that.

**Create each protocol from the canonical 9-readout hepatocyte spec** (same as 137788/137942):
`Study number` Text, `Date` Text, `Species` PickList, `T½` Number `min`, `Clint_hep` Number
`uL/min/10^6`, `Clint_liver` Number `mL/min/kg`, `Provider Comment` Text, `Serac Comment` Text,
`Provider Name` Text. **Give each Species picklist ONE value** — `Mouse`, `Rat`, `Human` respectively.
Then one template per protocol (never reuse), following `DHMS_GT` / `CHMS_GT` → `MHMS_GT` / `RHMS_GT` /
`HHMS_GT`.

**Pre-flight all green:** 3 numeric columns with 0 non-numeric tokens (no `corrections:` needed),
batch-id format 3/3, 0 missing in CDD. The CRO checker passes it **7/7** at recall 1.00 (runner-up PPB
0.67) — first real file to exercise the HMS entry added on 2026-11-04.

## CAUTION — `/protocols` PAGINATES and silently truncates (2026-11-06)

**`GET /vaults/7108/protocols` answers `{'count': 72, 'page_size': 50, 'objects': [...]}`** — one GET
returns **50 of 72**. A protocol past the first page is invisible and reads as "not in the vault".

**Found the hard way:** the three hepatocyte protocols created on 2026-11-06 did not appear in a plain
listing; the list still said "50". Every earlier "checked all 50 protocols" claim in this wiki rested on
a truncated read and has been corrected in place. Those conclusions happened to be right — the assays
really were absent — but the method could not have proved it. **22 protocols were invisible**, mostly
UBR/FP/competition assays plus the three new ones.

**Fixed in code:** new `import_to_protocol._all_objects(session, url, page_size=100)` walks pages until
`count` is reached; `list_protocols` uses it. `--list-protocols` now reports **72**, not 50.

**Which endpoints paginate (measured, not assumed):**

| endpoint | shape | pages? |
|---|---|---|
| `/protocols` | `count`/`page_size`/`objects` | **YES — 72 with page_size 50** |
| `/runs?protocols=<pid>` | `count`/`page_size`/`objects` | yes (page_size 50) |
| `/batches` | `count`/`page_size`/`objects` | yes (19796 total) |
| `/mapping_templates` | **bare list** | no — the 81 seen is the whole set |

Existing callers were already safe: `get_protocol_data.run_dates` / `protocol_rows` use `_paginate`, and
`missing_batches` queries one identifier at a time. **A bare-list endpoint today may gain paging later —
check for a `count` key rather than trusting a returned length.**

## Hepatocyte panel complete — 5 species configured (2026-11-06)

Mouse **138102**, rat **138103**, human **138104** created, each with the canonical 9 readouts, correct
units and ids verified live. Config blocks added: `mhms`/`MHMS`, `rhms`/`RHMS`, `hhms`/`HHMS`. Detection
now returns a **5-way** hepatocyte species group
`{'Dog': 137788, 'Monkey': 137942, 'Mouse': 138102, 'Rat': 138103, 'Human': 138104}`, and all three split
CSVs map `mapped=10, mapping_ok=True`. 20 aliases, no duplicates, no readout-id overlap. 78 tests pass.

**138104 (human) shipped with an EMPTY Species picklist — caught before the first import and FIXED
2026-11-06.** Its `Species` readout (2025941) carried no `pick_list_values` key at all, while mouse had
`['Mouse']` and rat `['Rat']`; the readout is `required`, so every Human row would have been rejected with
`Readout "Human" rejected. Value must match readout definition pick list.` The operator added `Human`
before building the template, so no import ever failed. This is the second picklist defect in three weeks
(cf. the dog microsomal protocol on 2026-10-29) — the API picklist read is what caught it both times.

**Templates built and wired 2026-11-06:** `MHMS_GT` (62347 → 138102), `RHMS_GT` (62345 → 138103),
`HHMS_GT` (62348 → 138104). All three verified — 10 header mappings each, identifier on
`Molecule-Batch ID`, every readout id belongs to its own protocol, and **template ids == config ids**.

**The picklist is now a standing check on any new protocol.** Twice in three weeks a freshly created
protocol has shipped with the wrong or missing Species value, and `--describe-protocol` does NOT print
picklist values — read `readout_definitions[].pick_list_values` from the API before the first import.

## 20 importable protocols, all templated and audited (2026-11-06)

Hepatocyte stability is complete across **5 species** (dog 137788, monkey 137942, mouse 138102,
rat 138103, human 138104), each with its own `*HMS_GT` template. `config.yaml` now holds **20 importable
protocols, every one templated**, 20 unique aliases, no readout-id overlap, and the only remaining TODOs
are `notifications.tenant_id` / `.client_id`, both waiting on IT.

**Two audits run across the whole config, both clean:**
* **Template binding (20 protocols)** — every template targets its own protocol and every readout id in it
  belongs to that protocol. This is the audit that matters most: `build_payload` never sends a protocol
  id, so a mis-bound template writes to the wrong place silently.
* **Species picklist (10 PickList protocols)** — each accepts exactly its own species value.

**CAUTION — the species picklist is NOT a safety net on PPB.** The 6 PPB protocols type `Species` as
**Text**, not PickList, and the readout is not `required`. A Text field accepts ANY string, so a
wrong-species row sent to a PPB protocol is **stored, not rejected**. The microsomal (5) and hepatocyte
(5) protocols are PickList + required and do reject. A first pass of the audit flagged the 6 PPB
protocols as "EMPTY picklist" — that was the audit's fault for not checking `data_type` first, not a
defect. **Check `data_type` before reading `pick_list_values`; an absent picklist on a Text readout means
nothing.**

Full sweep of the current reports — HMS (both), MMS (both), TSY, Caco-2 — every species routes to a
configured protocol and every unit maps `ok=True`. 78 tests pass.

## Mouse PK Cassette (137872) — reports have NO Upload tab; source traced (2026-11-09)

**Protocol 137872 `Mouse PK Cassette`** (category DMPK), 24 readouts. Config block added: alias `mpk`,
label `MPK`, identifier `Molecule-Batch ID`, keys = the 24 names in `data/uploads/20261109_MPK4/MPK_fields.txt`
(verified identical), every id live. `mapping_template:` commented out — no template yet. **No `species:`
field**: MPK is one protocol, not a species split.

**Source of every upload value — traced on `older_MPK_with_upload.xlsx`** by matching its Upload values to
the report LOCALLY and printing only labels and booleans, never values. Its Upload tab is mostly pasted
values, but 4 cells are formulas (`='PK Report'!$F$68` etc.) that pointed at the source tab.

| upload field | source in the `PK Report` tab |
|---|---|
| Molecule-Batch ID | r20 `Batch No.` (full `SRB-XXXXXXX-NNN`) — NOT r10/r19, which are molecule ids |
| Study number | r8 `Study No.` |
| Date | r15 **`In-life start date`** — NOT r16 `Report date` |
| Species / Strain / Gender | r9 `Species`, ONE composite string, e.g. `Male BALB/c Mouse, Fed` |
| Route | r11 `Study Group` with the group number stripped (`IV bolus1` -> `IV bolus`, `PO2` -> `PO`) |
| Dose | r12 `Nominal dose` or r13 `Administered dose` (the old Upload carried both) |
| Formulation | r14, one per group |
| all PK parameters | the **Mean** column of each group's `PK Parameters` table, matched by LABEL |

**`PK Report` layout:** a study header in rows 5-27 (labels col B, values from col C), then one block per
analyte titled `Pharmacokinetics of <id>`. Each block has two side-by-side groups: IV on the left
(labels col B, **Mean col F**) and PO on the right (labels col J, **Mean col N**). Each group has a
time-concentration table, then a `PK Parameters` table. Label map: `C0 (ng/mL)`, `Cl(mL/min/kg)`,
`Vdss (L/kg)`, `Cmax (ng/mL)`, `Tmax (h)`, `T1/2 (h)`, `Tlast (h)`, `AUC0-last`, `AUC0-inf`,
`MRT0-last (h)`, `AUCExtra (%)`, `Bioavailability (%)a` (PO only). Lookup must be BY LABEL — IV and PO
list their parameters in different orders. Mean cells can hold `ND` or `--`, which a numeric readout
rejects; they must become blank.

**The older reference file is NOT a cassette.** It is one compound in a dose escalation (3 IV + 3 PO
groups, 1 distinct compound). **All 6 newer reports ARE 4-in-1 cassettes** with an identical layout:
groups `IV bolus1` + `PO2`, 4 analytes listed in r19/r20 (cols C-F), r10-r13 with 8 columns (4 compounds x
2 groups), 4 PK blocks. **4 analytes x 2 routes = 8 upload rows per file, 48 in total.**

**Other sources:** the `Dose` tab carries `Nominal Conc. (mg/mL)` per test article and route, a clean
source for `Concentration (mg/mL)`. **No tab in any report carries a dosing volume**, so
`Dosing Volume (mL)` cannot be filled from these reports. Strain, gender and fed state exist ONLY inside
the composite r9 string.

**Required flags — FIXED by the operator 2026-11-09, one still open.** 14 of 24 readouts were `required`,
including IV-only C0 / Clearance / Vdss and PO-only Cmax / Tmax / Bioavailability, so every row of a
one-row-per-route upload left 3 required readouts blank; T1/2 can be `ND`. CDD's docs do not say whether a
blank required readout is rejected (text in a numeric readout IS) — **SETTLED 2026-11-16: it IS rejected**,
see the HMS `Provider Name` section — and slurps run `autoreject=true`. The
operator un-required those 7 (verified via the API). **Still required (7):** Study number, Date, Species,
Strain, Route, Formulation, **AUC(last)** — and AUC(last) is `ND` in 3 generated rows, see below.

**Decisions (operator, 2026-11-09):** Dose = **nominal** (WuXi computes PK with it: *"Dose used (WNL
calculation): Nominal Dose"*); the fed state from the species string goes to **Comment**; `Analyte` = the
r19 analyte molecule id; the older dose-escalation report is **NOT uploaded** — it is not cassette PK and
does not belong in 137872 (it is also another sponsor, 426354). Defaults accepted without objection:
`Concentration` from the Dose tab's nominal conc., Route `IV bolus` / `PO`, `ND`/`--` written blank, Date
as ISO `YYYY-MM-DD`, `AUC (%)` = WuXi's `AUCExtra (%)` (percent of AUC extrapolated).

**Privacy slip (2026-11-09):** one listing printed raw sheet names, and three newer reports embed a
molecule id in a tab name (`Raw Data_SRB-...`). That sent 3 molecule ids off the machine — no values, no
structures. **Tab names must be redacted like cell text** — a CID regex on `ws.title` before printing.

## `mpk_to_upload.py` — MPK report -> upload CSV, validated 90/90 (2026-11-09)

**New module `python/mpk_to_upload.py`.** `report_rows(path, block)` reads the `PK Report` + `Dose` tabs and
returns `(header, rows, blanked)`: one row per (analyte, dosing group), columns = identifier + the block's
readouts in config order. Every label lives in the `report:` section of protocol 137872 in `config.yaml`
(sheet names, header labels, the `species_pattern` regex, the 12-entry PK label map, Dose-tab columns), so
a changed WuXi layout is a config edit. CLI: `python python/mpk_to_upload.py <report.xlsx>... [--dry-run]`
writes `<report>_upl.csv` beside each; stdout = row counts and blanked tokens only.

**How it finds things, by label not by fixed row:** study header = col-B labels above the first block;
group columns run right from col C while the nominal-dose cell is a number (this stops at the
PK-settings labels beside them, which a "first blank" rule does NOT — in the cassettes there is no blank
column between the groups and `Program`); a merged formulation cell is forward-filled within its group;
each `PK Parameters` table takes its group from the nearest group name above it IN ITS OWN COLUMN and its
analyte from the nearest block title above. So it does **not** assume "left = IV, right = PO" — the older
report pairs groups as IV|IV, IV|PO and PO|PO, and it reads those correctly.

**Validation against WuXi's hand-made Upload tab (older report, in memory, never written):** rows paired on
(batch id, route, nominal dose) because that study has one compound at 3 doses per route; only the fields
BOTH formats carry were compared, old column names renamed to new; Species compared as the re-joined
Gender + Strain + Species + Comment; numbers compared numerically; old `ND` vs new blank counted as a match.
**Result: 6/6 rows paired, 90/90 fields matched, 0 mismatches** (2 of the matches were ND-vs-blank). NOT
covered: Concentration, Dosing Volume, Tlast, MRTlast, AUC (%), Analyte (no column in the old Upload),
and the multi-analyte joins — the older report has one analyte.

**The 6 cassette CSVs** (`data/uploads/20261109_MPK4/*_upl.csv`, 8 rows each, 48 total). Checks that cover what
the validation could not: 4 analytes x {IV bolus, PO} per file, (batch, route) unique, each batch id's
molecule part equals its `Analyte` (r19 <-> r20 aligned), detection `single:137872`, `mapping_ok=True`,
**0 batch ids missing in CDD**, 0 text tokens in numeric columns, UTF-8-BOM, and the `mg/mL` in every
formulation string **equals the Dose-tab concentration in 48/48 rows** (cross-checks the concentration
source; **79/80 over the 10 reports on 2026-11-25** — see the Formulation section). `Tlast` is blank on
every IV row — WuXi reports the IV Tlast Mean as `ND`.

**RESOLVED 2026-11-10 — the operator un-required AUC(last) too** (verified via the API). It was blank in
3 rows (2026092103: 1, 2026092801: 2). They are PO arms where
Cmax, Tmax, T1/2, AUC and F are ALL `ND` — no measurable oral exposure. With `autoreject=true` a rejected
row fails its whole slurp. Options: un-require AUC(last) like the other 7, or leave those 2 files out.
**Note on meaning:** a blank cannot tell "not detected" from "not measured", so writing ND as blank loses
the "no oral exposure" result — recording it in `Comment` would keep it. Not done — the operator decides.

**Template:** build `MPK_GT` from `..._2026100802-MPK_4 compounds_20261029_upl.csv` — one of the two newest
files, no required blanks, and the fewest blanked cells (only the 4 IV Tlast).

**Tests:** 8 new `MpkToUploadTests` on a synthetic 2-analyte cassette workbook (fake `TEST-` ids) driven by
the REAL `report:` map — rows per (analyte, route), header order, Mean-by-label, ND blanked and counted,
unmapped `Rsq_adj` ignored, species split, merged formulation, ISO date, Dose-tab concentration, and an
unparseable species string raising instead of guessing. **86 tests pass.**

## Renaming a protocol in CDD does NOT break uploads — verified on MDR1 (2026-11-10)

The operator renamed 131399 to **`MDR1-MDCK II (inh)`** in CDD and set the same `name:` in config. Checked
end to end, short of committing data:

* **Templates bind by readout ID, not by name.** `MDCK-MDR1` (58547) now REPORTS
  `protocol_name: 'MDR1-MDCK II (inh)'` — CDD resolves the name live, so a rename flows through by itself.
  All 26 template readout ids still belong to 131399 and equal the config ids.
* **No code in this repo selects or routes by protocol name.** Every use of `name` is display text (the
  webapp dropdown and labels, the email body, detection output, `_group_name` for species groups). Routing
  uses the PID and readout ids, and `build_payload` sends `{project, mapping_template, autoreject, runs}` —
  **no name and no PID at all.**
* **Webapp, real code path:** the `/api/upload` endpoint was called directly with real MDR1 reports (an
  async function given a starlette `UploadFile`; `httpx`, which FastAPI's TestClient needs, is not
  installed). Both came back `protocol_name='MDR1-MDCK II (inh)'`, `mapping_ok=True`, 0 unknown batches, and
  **`already-uploaded`** — the duplicate guard fetched 131399's data under the new name and matched the
  September rows. The dropdown lists the new name.
* **CLI:** `--dry-run` on the webapp's converted CSV → mapping check under the new name, `mapped=27`,
  `Molecule Name` ignored, `mapping_ok=True`; payload `{project: FBXO31, autoreject: true,
  mapping_template: MDCK-MDR1}`.
* **Whole config:** binding audit over all **21** templated protocols ALL CORRECT; config `name:` matches
  CDD for all 21. 86 tests pass.

**What a rename CAN break:** only the config `name:` going stale (display, and the `_group_name` label of a
species group). So after renaming in CDD, update `name:` — exactly what the operator did — and re-run the
name check. A renamed **mapping template** is different: config references templates BY NAME
(`mapping_template:`), so renaming a template in CDD breaks the upload until config follows.

## MPK template built — `MPK_Cassette_GT` (2026-11-10)

`MPK_Cassette_GT` (62418): 25 header mappings = 24 readouts + `Molecule-Batch ID`, template ids == config
ids. Built from `2026100802` as recommended — identified by comparing batch sets locally (4/4 overlap with
the committed rows; the other 5 CSVs 0/4). **137872 holds 8 rows in 1 run, 0 empty runs.** The other 5 CSVs
share no batch with the committed file, so the CLI loop that skips `2026100802` cannot duplicate it.

## Mouse PK split by ROUTE into two protocols (2026-11-12)

**Why:** one protocol held 2 rows per compound (IV + PO). The operator split it: **137872 renamed
`Mouse PK Cassette IV`** (same id, same readout ids, so `MPK_Cassette_GT` still binds it) and **138367
`Mouse PK Cassette PO`** created as a full copy — 24 readouts, identical names / types / units / required
flags, new ids 2031815-2031838. Both were **empty** at the split (137872's 8 rows and their run had been
removed), so nothing was misfiled.

**`Route` was Text at the split — CHANGED to a required PickList 2026-11-12** (IV `['IV bolus']`, PO
`['PO']`), see the 2026-11-12 PickList section below. Before that change CDD would NOT reject a PO row sent
to the IV protocol; now it does.

**Config:** each block carries `route:` (`"IV bolus"` / `"PO"`), the same idea as `species:`. The two blocks
share ONE `report:` label map through a YAML anchor (`report: &mpk_report` on IV, `report: *mpk_report`
on PO) — PyYAML resolves both to the same object, so a label fix applies to both routes. Aliases
`mpk_iv` / `mpk_po`, labels `MPK IV` / `MPK PO`. The PO readout ids were checked against the API: every
config key maps to the same CDD readout NAME in IV and PO.

**Converter:** `report_rows` keeps only the groups whose route equals the block's `route:` (no `route:` =
all groups, which is what the validation uses). The CLI now writes one `<report>_<route>_upl.csv` per
block that has a `report:` map (`_IV_bolus` / `_PO`, via `split_species._safe`) and **warns when a row's
route matches no block**, so a new route such as `SC` cannot vanish silently. `--protocol` still forces one
block.

**Verified:** the 90/90 validation against WuXi's hand-made Upload tab still passes after the change. The
12 route CSVs: every row on its own route, **0 values from the other route** (IV files carry no
Cmax/Tmax/F, PO files no C0/CL/Vdss), IV + PO == the combined file row for row, `mapping_ok` against the
right block, 0 batch ids missing in CDD, 0 bad numerics, 0 required blanks. **Across all 6 reports: 24 IV
rows = 24 distinct batches, 24 PO rows = 24 distinct batches — one row per compound per protocol.** IV CLI
`--dry-run` passes. 89 tests pass (3 new: route filter, no loss/no duplication, shared map).

**Folder renamed** `data/uploads/20261109/` -> `data/uploads/20261109_MPK4/` by the operator; paths in this
wiki updated. The 6 combined `<report>_upl.csv` files from 2026-11-10 mixed both routes; **deleted 2026-11-12 with the
operator's OK**. The folder now holds only the 12 route CSVs, the 6 reports, `MPK_fields.txt` and the
older reference report. Still use the explicit route globs, never a bare `*_upl.csv`. The operator chose
to KEEP all 24 readouts on both protocols (IV always has empty Cmax/Tmax/F, PO empty C0/CL/Vdss).

**Templates:** IV = `MPK_Cassette_GT` (ready). PO = `MPK_Cassette_PO_GT` still to build from one `_PO_upl.csv`;
`mapping_template:` is commented out on 138367 until it exists.

## The webapp could not take MPK files — SUPERSEDED the same day, see the Upload-tab section below (2026-11-12)

Tested by calling the real `/api/upload` endpoint function (read-only, nothing submitted):

* **An MPK report (.xlsx)** → a clean `error` unit: *"no 'Upload' sheet in raw_<hex>.xlsx; found: …"*.
  Harmless, but nothing imports. (The message names the TEMP file, not the user's file — a small wart.)
* **A route CSV** → **uncaught `zipfile.BadZipFile` → HTTP 500.** The endpoint writes every dropped file
  to `raw_<hex>.xlsx` and calls `read_upload_sheet`, catching only `UploadSheetError`. openpyxl cannot open
  a CSV, so the whole request fails — **including every other file in the same drop.** Pre-existing bug,
  not MPK-specific: any non-xlsx file triggers it. The click-to-choose picker filters to `.xlsx`/`.xlsm`,
  but `accept=` does NOT filter drag-and-drop and `app.js` has no extension check.

**Even with CSV support, MPK would be awkward in the webapp:** the IV and PO blocks have identical
columns, so `detect_protocol` ties them with no `species:` field → `ambiguous` → a manual protocol pick
per unit, and `Route` was Text then, so CDD would not have caught a wrong pick (it is a PickList now).

**Two options offered, neither built yet:** (a) catch non-xlsx files in `/api/upload` and return an error
unit instead of a 500; (b) let the webapp take the RAW MPK report — when a workbook has no `Upload` tab
but matches a block's `report:` map, run `mpk_to_upload.report_rows` once per route block and stage one
unit per route (IV → 137872, PO → 138367) behind the existing guards (mapping check, batch registration,
duplicate guard). (b) removes the CSV step entirely and makes (a)'s crash unreachable for MPK.

## MPK reports get an Upload tab -> drag-and-drop works, split by ROUTE (2026-11-12)

**Request:** add an `Upload` tab with the 24 fields to the MPK reports so they can be dragged into the
webapp, and make that tab the format WuXi produces from now on. **7 reports** (the 6 plus
`2026102903`, added mid-task) -> copies in **`data/uploads/20261109_MPK4/corrected_xlxs/`** (the
operator's folder name, spelled as given). The originals are untouched.

**Why copies, and why ZIP-level injection:** every report carries **14 charts, 5 drawings, 2 images and
1 embedded object**, and an openpyxl load+save DROPS charts. So `mpk_to_upload.add_upload_sheet(src, dst,
header, rows)` edits the xlsx zip directly: it adds one `xl/worksheets/sheetN.xml` and patches only
`xl/workbook.xml`, `xl/_rels/workbook.xml.rels` and `[Content_Types].xml`; every other part is copied
byte-for-byte. **The tab is appended LAST on purpose:** each workbook has 2-3 defined names (print areas)
addressed by sheet POSITION (`localSheetId`), and inserting first would shift them onto the wrong tabs.
Nothing reads the tab by position — the webapp and the checker find it by name. It refuses to add a
second `Upload` tab. The values are written as numbers, or as inline text (no sharedStrings edit needed).
CLI: `mpk_to_upload.py --upload-tab DIR <reports>` (also writes the route CSVs as before).

**Verified on all 7 copies:** zip integrity OK, exactly 1 part added, 0 parts lost, every other part
byte-identical, chart/drawing/image/embedding counts unchanged, sheets = original + `Upload`, and the
Upload tab reads back EXACTLY what the converter produced (8 rows x 25 cols). **Independent check:**
LibreOffice (installed at `/usr/bin/soffice`) opened and re-saved all 7 headless — using a throwaway
`-env:UserInstallation` profile in the scratchpad, so the operator's LibreOffice settings are untouched —
kept every sheet, and read Upload back as 8 x 25. The re-run left the 12 existing route CSVs
byte-identical and added the 2 for `2026102903`.

**Webapp + detection — a ROUTE group, the twin of the species group:** `_score_block` carries the block's
`route:`; when tied blocks all carry one, `detect` returns `route_group` with `route_pids`
(`{'IV bolus': 137872, 'PO': 138367}`) instead of `ambiguous`. `split_species(header, rows, column)` now
splits on any column (default `species`). `/api/upload` stages one unit per route, and `app.js` shows
`route: PO` beside the file name. (Later the same day the per-unit `route` field became a generic
`split` label — e.g. `route: PO`, `cell line: MDCK II` — see the MDCK section.) `_group_name(tied, by=...)` labels it `Mouse PK Cassette (route split)`.

**End-to-end on the real endpoint:** a dropped corrected copy -> `route_group` -> IV unit (137872, 4 rows,
`mapping_ok`, 0 unknown batches, **ready**) + PO unit (138367, same, **needs-selection** — no PO template
yet).

**CAUTION — the Submit gate needs EVERY unit resolved** (`ready` or `already-uploaded`). While the PO units
lack a template they block Submit for the whole drop, IV included. **Build `MPK_Cassette_PO_GT` first.**
After that, one drop of all 7 copies submits both routes; the PO rows the template wizard already
committed show `already-uploaded` and are skipped by the duplicate guard — no skip-by-name needed.

**Checker:** new `MPK` entry, `Mouse PK (IV + PO)` — 24 columns, 15 numeric, with its column lists
GENERATED FROM CONFIG so the two cannot drift. New generic `values:` check: `Route` must be exactly
`IV bolus` or `PO` on every row, because routing is an exact string match. (Since 2026-11-12 CDD's
Route picklist also rejects other spellings — the checker catches them at WuXi's desk, BEFORE upload.) A rule line for WuXi says the same, and to leave a cell empty rather than writing
`ND`. Verified: all 7 copies pass 8/8 at recall 1.00 (runner-up 0.44); originals fail (no Upload tab); a
row mutated to `IV` FAILS with a clear message; HMS / MMS / TSY / Caco2 / MDR1 reports still detect
correctly (MPK scores <= 0.17 on them). Re-audited: 0 "CDD", 2 "Serac" (the MDR1 column names), 0
network primitives, 26,347 bytes.

**97 tests pass** (8 new: route group + split + real-config route_pids; sheet injection with a REAL
chart surviving byte-for-byte, tab appended last and read back, refusal of a second tab, numeric text).

**Two method lessons:**
* **The scratch regression harness vanished between sessions** (the scratchpad is cleared). Its run then
  printed only `Node.js v18...` — a crash — which a `tail -1` made look like output. Recreated from the
  last-known-good expectations, and it now FAILS when fewer than 9 reference files are found. Read the
  full output of a test run, not its last line.
* **A shell `join` on `md5sum` output broke on the spaces in the MPK filenames** (`cassette 4 in 1`) and
  reported "0/12 unchanged". Re-done in Python with `split(maxsplit=1)`: 12/12 byte-identical. Never
  field-split filenames that contain spaces.

## MPK `Route` is now a required PickList; 8th report added (2026-11-12)

**Operator change:** `Route` on both MPK protocols went from Text to a **required PickList with ONE value
each** — 137872 IV `['IV bolus']`, 138367 PO `['PO']`. **Changed in place: the readout ids did NOT move**
(2020823 / 2031818), so config is still valid (0 stale ids) and `MPK_Cassette_GT` still binds 137872 with
identical ids — the template now reports Route as `PickList ['IV bolus']` by itself. Both protocols were
still EMPTY (0 rows, 0 runs), so no stored data had to be converted.

**What it buys:** the species-picklist safety property, now for route — **CDD REJECTS a PO row sent to the
IV protocol, and vice versa.** The picklist values are exactly the strings the converter writes, so no
code or config change was needed. Before converting a readout's type, still check the id afterwards: a
delete-and-recreate would have changed it and silently broken both config and the template.

**8th report** `2026_11_12_…2026110201-MPK_cassette 4 in 1_20261112.xlsx`: same layout, 4 IV + 4 PO,
every row routed (1 `ND` blanked, PO Tlast). Corrected copy written to `corrected_xlxs/` (now **8**), plus
its 2 route CSVs (now **16**). Same proofs as the first seven: 1 part added, 0 lost, every other part
byte-identical, 14/5/2/1 charts/drawings/images/embeddings kept, Upload reads back exactly, and LibreOffice
opens it (7 sheets, Upload 8 x 25). Pre-flight against the NEW picklists: IV rows all `IV bolus`, PO rows
all `PO`, mapping ok, 0 batches missing in CDD. **Its 4 compounds appear in none of the earlier 7 reports
— across all 8 reports (32 compounds) there is still one row per compound per protocol.** Checker: pass
8/8; webapp drop: IV `ready`, PO `needs-selection` until the PO template exists.

**PO template DONE 2026-11-12 — `MPK_Cassette_PO_GT` (62523):** 25 header mappings = 24 readouts +
`Molecule-Batch ID`, targets only `Mouse PK Cassette PO`, template ids == PO config ids, Route mapped as
`PickList ['PO']`. Built from `2026092101`'s PO rows (138367: 4 rows, 1 run). Config line set by the
operator; stale TODO comment cleared.

**Full drop simulated on the real endpoint — all 8 corrected copies in ONE call:** 8 files -> 16 units;
IV 8x `ready`; PO 7x `ready` + **1x `already-uploaded` (`2026092101`)** — the duplicate guard recognised
the template wizard's committed rows on its own, from CDD's data, so no skip-by-name is needed. Every unit
on its own protocol, all `mapping_ok`, 0 unknown batches. Submit gate (same rule as `app.js`): all
resolved, 15 ready -> **ENABLED**.

**Whole config:** binding audit over all **22** templated protocols ALL CORRECT; config names match CDD for
all 22; **no protocol is left without a template.** The only TODOs in `config.yaml` are the two IT ones.
97 tests pass.

## MDCK II (138368) vs MDR1-MDCK II (131399) — routed by the Cell line VALUE (2026-11-12)

**New protocol 138368 `MDCK II (inh)`** (wild-type MDCK II, no MDR1 transfection). It is **structurally
identical to 131399** — same 26 readouts, types, units, required flags (none required) — so columns alone
can never tell them apart. `Cell line` / `Cell line - PgP inhibitor` are **Text, no picklist** on both.

**The discriminator, measured on real reports:** all 7 MDR1 reports on disk say `Cell line` =
`MDR1-MDCK II` (inhibitor arm `MDR1-MDCK II+ PgP inhibitor`); the first MDCK II report
(`data/uploads/20261112_MDCK/…MDCK_v1_report_4 cpds.xlsx`) says `MDCK II`, and its 13 inhibitor-arm
columns are ALL blank — the inhibitor arm was not run.

**HAZARD FOUND (fixed): before this change the webapp sent the MDCK II report to MDR1 and marked it
`ready`.** Only 131399 had that column layout, so detection said `single` -> 131399; one Submit would have
filed wild-type MDCK II data as MDR1 data, and CDD would have accepted it (Text cell line).

**How it routes now — the third split key, and detection is table-driven:** `SPLIT_KEYS = ("species",
"route", "cell_line")` in `detect_protocol.py`. `_score_block` carries every key; `detect` loops over them
and returns `<key>_group` + `<key>_pids` for the first key all tied blocks declare (statuses
`species_group` / `route_group` keep their names). Config: `cell_line: "MDR1-MDCK II"` on 131399,
`cell_line: "MDCK II"` on 138368. The webapp has ONE branch for every non-species split: it splits on the
column named by the key (`cell_line` -> `Cell line`) and looks the value up with
**`convert_upload.split_key`** = Unicode NFKC + case/space-insensitive, so the older spelling
`MDR1-MDCKⅡ` (a single Roman-numeral character) still routes to MDR1. An unknown value (e.g. `MDR2-MDCK
II`) gets no pid and falls to manual selection, never silent routing. The per-unit label is now a
generic `split` (`route: PO`, `cell line: MDCK II`); `/api/recheck` passes it through. **Cache-buster
`?v=2026-11-12-2`.**

**BUG FOUND AND FIXED — precision can pick a winner before the value split runs.** 138368 was first
given the un-prefixed identifier `Molecule-Batch ID`. Detection scores precision on readouts +
identifiers, so on any report using that spelling 138368 explained one more column (27/27 vs 26/27) and
won as `single` — the MDCK report landed right BY ACCIDENT, and **two older MDR1 reports
(`426354-…`, un-prefixed) were sent to MDCK II.** Fix: 138368 now has 131399's identifier exactly
(`Batch Molecule-Batch ID`; the webapp's `reconcile_identifier` renames the un-prefixed spelling). Since
then all 8 MDCK/MDR1 reports go through `cell_line_group`: MDCK -> 138368, all 7 MDR1 -> 131399
(`already-uploaded`), for BOTH identifier spellings. **Rule, now a test:** blocks that split one column
layout must be identical except for their split value —
`test_split_groups_differ_only_in_the_split_value` checks it across the real config (5 groups: PPB 6,
microsomal 5, hepatocyte 5, MPK 2, MDCK 2).

**The picklist question.** A CDD picklist does NOT do the recognition — routing happens in our code
before anything reaches CDD; the picklist is the safety net behind it (as with Species and Route).
* **138368: recommended** — `Cell line` PickList `['MDCK II']`, and make it required (a picklist on a
  non-required readout lets a blank through). It is empty, so this is as safe as the Route change.
* **131399: NOT yet.** Its 182 stored rows hold 5 `Cell line` values: `MDR1-MDCKⅡ` x108 (Roman numeral,
  older reports; their inhibitor-arm value also reads `…PgP inhinitor`, a WuXi typo), `MDR1-MDCK II` x71,
  `MDR2-MDCK II` x1, `MDR3-MDCK II` x1, blank x1. What CDD does to non-matching stored values on a
  Text -> PickList conversion is unknown (refuse? add them all to the list? blank them?). Decide on the 110
  legacy rows first, and back the protocol up before converting.

**Checker:** the MDR1 entry now reads `MDCK II / MDR1-MDCK II permeability (± PgP inhibitor)` and gained
`values: {"Cell line": ["MDR1-MDCK II", "MDCK II"]}` plus a rule line for WuXi. The MDCK report passes; the
old `MDR1-MDCKⅡ` spelling and a blank cell line FAIL. Regression still ALL 9; MPK unaffected.

**DONE 2026-11-12 — template `MDCK_GT` (62524) built and the first report uploaded.** Built from
`data/uploads/20261112_MDCK/…MDCK_v1_report_4 cpds_upl.csv`: 27 header mappings = 26 readouts + `Batch
Molecule-Batch ID`, targets only `MDCK II (inh)`, template ids == config ids. 138368 holds the whole
report: **4 rows, 1 run, 0 empty runs.** Re-dropping the report on the real endpoint gives `cell line:
MDCK II -> 138368 already-uploaded` — the duplicate guard reads the new protocol.

**The operator added the picklist on 138368: `Cell line` = `PickList ['MDCK II']`, readout id UNCHANGED
(2031882)**, so config and template stay valid. It was left NOT required, so CDD would still accept a
BLANK cell line there. In practice a blank never reaches CDD through the webapp: the checker fails it at
WuXi's desk, and `split_species` drops a row whose split value is blank. CAUTION — that drop is SILENT
(pre-existing behaviour since the species split), so "required" is the only CDD-side guard against it.

**Whole config:** binding audit over all **23** templated protocols ALL CORRECT; config names match CDD
for all 23; no protocol is left without a template; the only TODOs are the two IT ones. 101 tests pass.

**Checker, final MDCK touch:** a passing `values:` check now reports where the rows will be filed — e.g.
`Rows: MDCK II ×4`, `Rows: MDR1-MDCK II ×4`, `Rows: IV bolus ×4 · PO ×4` — so WuXi sees the split, not
just a tick. Verified: whole-page `node --check` OK, regression ALL 9, the three negatives still FAIL,
re-audited (0 "CDD", 2 "Serac", 0 network primitives, 26,732 bytes).

**Not configured, worth knowing:** 134460 `MDR1-MDCK (PROTACs)` has the SAME 26-column layout and would
carry the SAME cell line value (`MDR1-MDCK II`) — the cell line cannot separate it from 131399. If it is
ever configured, it needs a different discriminator.

**Method lesson — syntax-check the WHOLE page after an HTML edit.** An edit left a doubled `]]` in the
checker's protocol list, which would have broken the page for WuXi. The test core only covers the logic
half (up to `async function inflate`), so it could miss an error in the display half. Now run on every
edit: extract the `<script>` body and `node --check` it.

**101 tests pass** (4 new: NFKC split key, synthetic cell-line group, real config ties for BOTH identifier
spellings, and the split-group invariant).

## Library export: the collection-molecules endpoint now 404s — switched to the plain listing (2026-11-16)

`get_df` and the CLI stopped with `ERR: status=404` on `GET /vaults/7108/collections/<cid>/molecules`.
MS_ML found it, because its library pull calls `get_df`. That endpoint always ignored `{cid}` (see
Findings below), so the fix keeps the behaviour: `paginate_molecules` and `discover` now call the plain
`GET /vaults/{v}/molecules` listing with the same `offset` / `page_size` paging, and `_in_collection`
still keeps the members of each collection. `download_cdd_structures.py` already used this listing.

Checked on vault 7108 (counts only):
- The plain listing answers 200 with `count` 19,970 molecules. Each molecule has `collections` and
  `batches[].batch_fields`.
- A full `get_df` pull of AK + AJ with the 14 MS_ML `CHEMLIB_COLUMNS` took 305 s: AJ 14,210 + AK 25
  rows, and every field resolves.
- The batch id is the batch top-level key `molecule_batch_identifier` (on every batch, starts with the
  molecule name). The batch list of a molecule is oldest first: in 138 of 138 multi-batch AK / AJ
  compounds, the list order equals the identifier order.

_[python/get_library.py paginate_molecules / discover / _in_collection; docs/documentation.md "Known CDD API quirks"]_

## HMS import: blank `Provider Name` + one `NA` row — checker AND webapp now block both (2026-11-16)

**File:** `data/uploads/20261116_HMS_errors/2026_11_13_HMS_..._v2_report_1.xlsx` (Upload tab, 30 rows:
Mouse / Monkey / Human x10). CDD's rejected-row export (`CDD - Invalid Readout - *.csv`, 10 rows) gives one
message for all 10: `Readout "" rejected. Readout definition "Provider Name" requires text data.`

**Findings (counts from CDD, 2026-11-16 runs):**
- **Human 138104: 0 of 10 rows.** `Provider Name` is empty on all 10 Human rows (filled on Mouse and Monkey).
  The operator's corrected re-upload the same day landed **10 of 10** (a second run).
- **Monkey 137942: 0 of 10 rows, although `Provider Name` is filled.** One Monkey row has `NA` in
  `T½`, `Clint_hep` and `Clint_liver`. With `autoreject=true` that one row rejects the whole slurp.
  It is the only defect in the Monkey rows. The same-day re-upload failed again (a second empty run).
- **Mouse 138102: 10 of 10 rows landed.** Today's attempts left 3 empty runs (1 Human, 2 Monkey).
- **CONFIRMED: CDD rejects an empty cell in a `required` readout** (Text or Number). Empty cells in the
  non-required `Provider Comment` / `Comment` passed. This settles the open question in the MPK section.
- Second CDD export (`CDD - Invalid Readout - f7297…csv`, 1 row) = the Monkey `NA` row:
  `Readout "NA" rejected. Readout definition "T½ (min)" is invalid (NA).` (same for Clint_hep, Clint_liver).
- The duplicate guard is row-based: empty runs never make a unit `already-uploaded`.

**Webapp now blocks both errors before Submit (2026-11-16).** At staging, a unit that would be `ready`
gets `invalid-values` (red tag, Submit disabled) when `convert_upload.invalid_cells` finds an empty
`required` cell or text in a `Number` readout. The flags come live from CDD
(`get_protocol_data.readout_definitions`, read once per pid per request), so a flag changed in CDD
applies at once — no copy in config. It runs on the rows AFTER `corrections:` (so a PPB `fill_na` still
works), only for units that are not `already-uploaded`, and it is skipped (never blocks) without a token
or network. **Verified:** the HMS file → Monkey `invalid-values` (T½ / Clint_hep / Clint_liver `NA` x1,
required); the Human rows of the original file show `Provider Name` empty x10 (that unit reads
`already-uploaded` because the corrected rows are in CDD). Over every workbook in `data/uploads` (96 units),
the only flags are true CDD rejects: those two, plus the 2 Sept. MDR1 files with `NA` in
`Efflux ratio - PgP inhibitor` (rejected then, corrected copies uploaded later). 108 tests pass (7 new).

**Checker wording:** the numbers-only check no longer advises an empty cell for a required column; it says
the column needs a number (an empty cell is rejected too).

**Required flags in CDD (live API, 2026-11-16) — identical inside each checker entry:**
- Hepatocyte, all 5 species (7/9): Study number, Date, Species, T½ (min), Clint_hep, Clint_liver, Provider Name.
- Microsomal, all 5 species (8/10): Study number, Date, species, T½ (min), CLint (raw), Remaining (T=60min),
  Remaining (No co factor=60min), Provider Name.
- Mouse PK IV + PO (6/24): Study number, Date, Species, Strain, Route, Formulation.
- None: MDR1-MDCK II, MDCK II, Caco-2, LogD, TSY, all 6 PPB.
- No required readout is unmapped in config; every config readout id exists in CDD.

**Checker change:** `PROTOCOLS` entries HMS / MMS / MPK gained `required:`. A new check
`Required columns filled on every row` FAILS with `<column> (N of M rows)`; on a pass it lists the columns
it checked. The old amber blank warning skips required columns (no double report). The spec list marks
required columns with `*`, and a rule bullet explains it. **When a `required` flag changes in CDD, update
the entry's `required:` list and re-send the page.**

**Verified:** the HMS file FAILS with `Provider Name (10 of 30 rows)` = the CDD export; the same file with
the blanks filled in memory PASSES that check. Over all real workbooks in `data/uploads`: 3 other HMS,
13 MMS and 8 corrected MPK files PASS (no false alarm). 67/67 synthetic cases (each required column
blank or spaces-only -> fail, each optional column blank -> pass). Whole-page `node --check` OK,
regression ALL 9.

**OPEN — operator decision: required numeric results vs. a value WuXi cannot measure.** For a column
that is both numeric and required (HMS T½ / Clint_hep / Clint_liver; MMS T½ / CLint / both Remaining),
`NA` is rejected AND an empty cell is rejected — such a row cannot be imported. Options: un-require
those readouts in CDD (the MPK precedent, 2026-11-09/10) and have WuXi explain the gap in
`Provider Comment`; or keep them required and have WuXi leave the row out. Then align the checker.

_[static/verify_file.html PROTOCOLS required: + analyze(); README "Give WuXi a format checker"]_

## MPK `Formulation` = the vehicle only; all corrected copies rebuilt (2026-11-25)

**Decision (operator, 2026-11-25):** the MPK `Formulation` readout holds the vehicle only, e.g.
`5%DMSO/5% solutol in water, clear solution` — not `0.20 mg/mL in 5%DMSO/...`. The concentration lives in
`Concentration (mg/mL)` only. **Mechanism:** `report.formulation_pattern` (shared IV/PO map) cuts an optional
leading `<conc> mg/mL in`; a text without that prefix passes through whole. `Concentration` KEEPS its
Dose-tab source (`Nominal Conc.`); when the text names another value, `report_rows` returns the row
position in a 4th value `conflicts` and the CLI prints a WARN — it never switches source silently.

**Data (10 reports in `data/uploads/20261109_MPK4`, 80 rows):** every formulation had the prefix, and after
the cut all 80 carry ONE vehicle. Dose tab filled in 80/80. Text conc == Dose-tab conc in **79/80**. The
exception: report **2026110901** (new today), IV group — the text gives one conc for all 4 compounds, the
Dose tab gives the same for 3 but another for the compound in Upload-tab row 6, in all 4 of its animal rows
(Dose rows 30-33), with the same nominal dose. **RESOLVED (2026-11-25): the Dose-tab `Nominal Conc.`
(J30:J33) is the wrong value.** For that compound, WuXi's measured `Mean Conc.` is within 20% of the text value
in 4/4 samples and of the Dose-tab nominal in 0/4, and WuXi's own `Accuracy (%)` is outside 80-120% in 4/4;
the other 3 IV compounds pass every one of these checks. So the rebuilt copy carries a WRONG
`Concentration (mg/mL)` in that one cell (Upload tab row 6, col I = IV CSV line 4, col I). PK parameters are
not affected (WuXi computes them with the nominal dose in mg/kg, equal for all 4). Fix before upload: WuXi
corrects the Dose tab and reissues, or the operator sets that cell to the text value. The Dose tabs of all
10 reports agree within each (group, compound).

**Rebuilt (operator request):** all 10 copies in `corrected_xlxs/` (8 replaced + 2 new: 2026102703,
2026110901) and all 20 route CSVs. Verified: vs the old copies only the Upload-sheet part changed, header and
row count equal, every non-Formulation cell identical, old value == `<conc> mg/mL in ` + new value;
LibreOffice reads the Upload tab == the webapp reader (10/10); the verify page passes 10/10; 111 tests pass.

**CDD before the re-upload:** 137872 and 138367 each held 8 runs x 4 rows (the 8 Nov-12 reports, nothing
else, no empty runs), all with the old formulation text. `Formulation` is Text + required. **The webapp's
duplicate guard does NOT compare text readouts**, so re-dropping the rebuilt copies shows the 8 old reports
`already-uploaded` (16 units) and the 2 new ones `ready` (4) — the old runs must be deleted FIRST, or the
fix never reaches CDD (but no duplicate can form either). CDD API: `DELETE /api/v1/vaults/{v}/runs/{id}`
deletes one run (CDD support article "Run(s) GET DELETE"); `DELETE .../runs?slurp=<slurp_id>` deletes every
run of one import, all-or-nothing on permissions. Web UI: Explore Data -> Protocols -> protocol -> run date ->
"Delete this run" at the bottom of the side panel. The webapp submits one slurp per unit, so the slurp form
saves nothing here: 16 runs = 16 deletes.

**Done 2026-11-25:** the operator deleted all 16 runs (API: 0 runs / 0 rows in both protocols). A dry staging
of the 9 copies without 2026110901 gives 18 units, all `ready` (none `invalid-values`). 2026110901 is HELD
until WuXi corrects its Dose tab (request drafted: Dose J30:J33 / K30:K33 vs PK Report C14:F14, row 12).

**Re-upload VERIFIED 2026-11-25:** both protocols hold 9 runs x 4 rows = 36 rows; vs the 9 copies, 36/36 rows
match and 792/792 cells per protocol are equal, text readouts included; 0 `Formulation` cells hold "mg/mL".
The page stopped at `committed 4/4` (no azure SUCCESS), yet a direct POST to the running webapp's
`/api/verify` afterwards gave success 18/18 units (72/72 matched). The page runs that check ONCE, only after
it sees every slurp terminal, and does not retry if the call fails ("verify failed to run" in the footer) —
cause of this miss not confirmed.

_[config `report.formulation_pattern`; python/mpk_to_upload.py report_rows / main; MpkToUploadTests (3 new)]_

## Mouse PK SINGLE compound — 138986 IV / 138987 PO configured, templates done (2026-11-26)

**Reports:** 9 WuXi single-compound MPK reports in `data/uploads/20261125_MPKS` (file names carry the
compound id — redact them in any output). **Same layout as the cassette reports:** identical PK Report
header labels, identical PK parameter labels (all 12 mapped present, no new ones), species text and
`<conc> mg/mL in <vehicle>` formulation both match the shared `report:` map, Dose tab has the mapped labels.
Differences: 1 compound per dosing group, analyte == dosed compound (9/9), other vehicles in 3 reports.
22 rows (9 IV + 13 PO): **2 reports (2026102904, 2026102905) carry 3 PO groups** that differ in dose and
concentration (same vehicle) -> 3 PO rows per compound. 0 formulation-vs-Dose conflicts; ND blanked as usual.

**Protocols (operator, 2026-11-26):** copies of the cassette pair, renamed, **`Analyte` deleted**, project
FBXO31, Route pick lists `IV bolus` / `PO`, same 6 required flags. Config ids generated from the API by
readout NAME (23/23 per protocol), audited.

**Why `Analyte` had to go (tested with the real `detect`):** exact copies share the column set AND the
route values, so `route_pids` collides and a CASSETTE file was routed to the SINGLE pair, silently. Without
`Analyte`, a 24-column cassette header -> 137872/138367 and a 23-readout single header -> 138986/138987.
New config-wide test `test_split_values_are_unique_within_a_column_set` fails on that mistake (mutation-checked).

**Converter:** blocks carry `dosing: cassette | single`; `mpk_to_upload.report_kind` (>1 compound in a
dosing group = cassette) picks them, so one command serves both kinds. Before this, 4 report blocks would
have collided: both IV blocks write `_IV_bolus_upl.csv`, and the Upload tab took `blocks[0]`'s layout.
Built: 18 route CSVs (24 columns) + 9 copies with an Upload tab in `20261125_MPKS/corrected_xlxs/`. The
cassette path is unchanged (dry run: 10 cassette, 80 rows, 25 columns, only the known 2026110901 WARN).
Webapp dry staging: single copies -> 138986 (9 rows) / 138987 (13 rows) `needs-selection` until the
templates exist; the cassette copy -> 137872 / 138367 `already-uploaded`. 114 tests pass (3 new).

**Templates DONE (2026-11-26):** `MPK_Single_IV_GT` (62934) binds only 138986, `MPK_Single_PO_GT` (62935)
only 138987; 23/23 readout ids == config each, `Molecule-Batch ID` -> batch identifier. First imports:
2026102901 IV and 2026102902 PO, 1 row each, 23/23 cells equal to the files. Dry staging of all 9 copies
with the new config: 16 `ready` + 2 `already-uploaded` (exactly those two), every unit on 138986/138987,
none `invalid-values`. Remaining push: 8 IV + 12 PO rows -> expected totals 9 IV / 13 PO.

_[config 138986 / 138987 + `dosing:`; python/mpk_to_upload.py report_kind / main; RouteSplitTests,
CellLineSplitTests, MpkToUploadTests]_

**Legacy batch `20261126_MPKS` (2026-11-26):** 4 older single-compound reports (Jul–Sep 2026). 1 is standard
(433706-2026081401) -> the converter as usual. 3 need a **one-off script** (operator chose it over a converter
change; the converter is unchanged; the script `mpks_legacy_build.py` stays in the session scratchpad, not in
the repo). It calls the converter functions on a scratch copy. What is different:
- **Elacridar arm (3 reports):** group 3 pre-doses Elacridar 100 mg/kg PO (P-gp/BCRP inhibitor) before the test
  compound (header `PO3 (-2h)`, or `Phase` 1 -> 2). Elacridar has no PK block, but it puts 2 compounds in one
  group, so `report_kind` says *cassette* (wrong). **Decision (operator):** a normal Mouse PK Single PO row with
  Comment `Fed; Elacridar 100 mg/kg PO pre-dose (-2h)`; the timing shows only where the header gives it.
- **Group-name suffixes (433706-2026071701):** header `IV bolus1 (0h)` / `PO3 (-2h)`, PK tables `PO3 (male)` /
  `IV bolus4 (female)` -> `pk_tables` StopIteration. Male and female groups: Gender per group from the table
  label. Species text `Male and Female BABL/c Mouse, Fed` -> Strain written `BALB/c` (WuXi typo).
- **Combined Dose-tab keys:** groups that share one solution carry one key (`02&03`, `01&04`, `02&03&05`), so
  `dose_concentrations` misses group `2` -> Concentration blank + formulation WARN. Split on `&` -> 0 conflicts.
- **Old WuXi `Upload` tab (426354-2026062401, old 23-column format):** renamed `Upload (WuXi)` in the copy (no
  formula or defined name points to it). Cross-check: our 3 rows == WuXi's tab, 30/30 values, vehicles equal.
- Strain `B-Mdr1 KO` (P-gp KO mice, 433706-2026080701): Strain is a Text readout, so CDD accepts it.

Result: 4 copies in `20261126_MPKS/corrected_xlxs/` + 8 route CSVs, 13 rows (5 IV / 8 PO). Verify page 4/4
pass (single entry); dry staging 8/8 units `ready` on 138986/138987; rows vs the plain converter differ only in
Concentration (now filled) and the Elacridar Comment. CDD has only the 4 Mouse PK protocols (no older home).
**If more legacy reports come:** `report_kind` by PK-block count (>1 `Pharmacokinetics of` block = cassette)
gives the old answer on all 20 earlier reports and the right one on these 4 — the base for a converter change.

## EPSA 138427 + CHROMLOGD 138435 — configured from CDD (2026-11-26)

**CDD (operator-built 2026-11-13, project FBXO31):** EPSA readouts `Retention Time` (min), `EPSA Result` (Å²),
`Date` (Text); CHROMLOGD readouts `Date` (Text), `Chromatographic LogDpH 7.4`, `R2`, `S`. **Every readout is
required.** Templates `EPSA_GT` (62582) and `CHROMLOGD_GT` (62589) map the file column **`Batch`** (it holds the
full SRB-XXXXXXX-NNN batch id) to Molecule-Batch ID; EPSA's `Compound ID` is not mapped (ignored globally).
**Upload-tab convention (operator):** EPSA from `Summary Report`, ChromLogD from `Results `; reference compounds
(Batch `NA`) left out; raw full-precision values; `Date` = Study Completion Date (Signature tab) as YYYYMMDD int;
column order `Batch, Date, Chromatographic LogDpH 7.4, R2, S`. Config keys follow the file (`EPSA Result (Å2)`,
Å = U+00C5). `read_upload_sheet` strips `Batch ` to `Batch`, so the CSV header equals the template header.
First manual uploads: ChromLogD Nov-12 377/377 rows equal in CDD; EPSA 397/399 — the 2 others carry `N/A`/`NA` in
both required numbers, so CDD rejected them (correct: no value).

**ChromLogD report family (study 433706-20261028, `20261126_ePSA_ChromLogD`):**
_Story from WuXi's emails (`20261126_ePSA_ChromLogD/email_trace.txt`), confirmed by the batch sets on 2026-11-27._
399 compounds requested (= the EPSA set). 20 had MS problems (no/low signal, poor peaks) -> repeat.
- Nov-11 "379 cpds": no S. Nov-12 = the same 377 compounds with identical ChromLogD/R2, + S; the 2 removed compounds
  exceeded the Chrom range (−1 to 7). Serac asked WuXi to re-measure all 22 (20 MS + 2 range). Superseded -> skip.
- A Nov-12 re-send named `updated-433706-20261028-…Nov-12-2026` (uploaded 11-20): identical (all values incl. S).
  WuXi uploaded it by mistake and asked us to ignore it (email 11-25) -> skip.
- **Nov-20 "v2":** same 377, re-processed (other gradient points): ChromLogD median |Δ| 0.82 log units, 106 > 1.0;
  R2 higher for 348/377 (median 0.997 vs 0.951). **Decision (operator): replace** — delete the Nov-12 run, upload v2.
  WuXi's reason (email 11-20): new data-inclusion standard for the Snyder LSS fit (logk' = logkw' − Sφ): keep the
  low-organic points first, at least 3 points, R2 > 0.95. The old fits kept high-organic points near the dead time,
  which lowered S and under-estimated hydrophobic compounds. WuXi calls v2 "the correct, latest report" (email 11-25).
- **Nov-24 "20 cpds":** the 2 removed compounds + 18 new; older isocratic layout (3 MeOH-ratio points per compound,
  `Summary Report` holds `Batch No.` + `ChromLog D7.4 Result`). WuXi's ChromLogD = intercept and R2 = r² of a
  straight-line fit of LogK' vs MeOH ratio (20/20), so S = −slope (median 4.6, same scale as v2's 3.96) but not
  reported. **Decision (operator): upload without S** — S set to not required in CDD first.
- Nov-25: a shake-flask LogD 7.4 report (2 compounds) with WuXi's own `upload` tab (LogD 85979 format).
  These are the last 2 MS-problem compounds: MS failed again and UV gave double peaks, so WuXi used shake flask.
  **Decision (operator, 2026-11-27): load it into CHROMLOGD, not LogD** (it belongs to the ChromLogD request). The
  copy carries the shake-flask value in `Chromatographic LogDpH 7.4`, Date 20261125 (completion), R2 and S empty;
  WuXi's tab is renamed `Upload (WuXi LogD)` (readers take the FIRST sheet named 'upload', any case). Caveat: the
  2 rows hold an octanol/buffer LogD on another scale than ChromLogD, and CHROMLOGD has no column to mark the method.

**Decision (operator, 2026-11-27, from the email trace): upload 3 files, skip the other 4 reports.** v2 (377) +
20 cpds (20: the 2 out-of-range + 18 MS) + shake-flask (2) = 399 compounds, no overlap, equal to the EPSA set.
Skip Nov-11, Nov-12 (its run is in CDD: delete it), the 11-20 `updated-…Nov-12` re-send, and EPSA (397/399 already in
CDD; the 2 others have no value). `corrected_xlxs/` holds exactly the 3 copies to upload, all CHROMLOGD. Steps
(the CDD changes BEFORE the webapp; the 3 files can go in one batch):
1. CDD: delete the only CHROMLOGD run (it came from `2026_11_13_…Nov-12-2026.xlsx`). Keep the EPSA run.
2. CDD: set the CHROMLOGD readouts `S` AND `R2` to not required (S was done by 2026-11-27, seen in the live check).
   Must come before staging: the webapp computes the status at staging, and ONE `invalid-values` unit disables
   Submit for the whole batch (`app.js` gate: all units resolved).
3. Webapp, one batch from `corrected_xlxs/` (staging ~5 min, v2 is large):
   - `2026_11_25_ChromLogDY_updated-433706-20261028-ChromLogDY_Report_Nov-20-2026-v2.xlsx` -> 377 rows
   - `2026_11_25_ChromLogDY_433706-20261028-ChromLogDY_Report_Nov-24-2026 20 cpds.xlsx` -> 20 rows, S empty
   - `2026_11_26_ChromLogDY_433706-20261028-ChromLogDY_Report_Nov-25-2026.xlsx` -> 2 rows, R2 + S empty (shake flask)
Open: cell-by-cell check of CDD against the 3 files after the upload.

Built (`chrom_build.py`, session scratchpad): `corrected_xlxs/` v2 (377 rows, Date 20261120, == Results raw 377/377)
and 20 cpds (20 rows, Date 20261124, S empty; live check `S required-empty` until S is un-required). Both detect
138435 alone; original parts byte-identical. Config + 2 tests (`EpsaChromLogdConfigTests`); aliases `epsa`, `chromlogd`.
Dry staging (real webapp code): Nov-12 `already-uploaded` 377; v2 `ready` 377; 20 cpds `invalid-values` (S
required-empty, 20) until S is un-required; Nov-25 original -> LogD 85979 `ready` 2 (superseded by the CHROMLOGD
copy: detects 138435, live check `R2 required-empty` 2 until R2 is un-required); EPSA `invalid-values` (only the 2 NA
rows; 397 already in CDD -> nothing to upload). **The big ChromLogD reports stage slowly: ~4.5 min, 2–3.5 GB RAM**
(report tabs formatted to ~1M rows, ~85 MB XML each, plus one CDD batch lookup per row).

**State on 2026-11-30 (checked against CDD):** Nov-12 run deleted; v2 (377) and 20 cpds (20) uploaded, every cell
matches; the 2 shake-flask rows are still missing because `R2` is still required. See the handover list.

## Rat PK Single — 139056 IV / 139057 PO; detection splits on Species + Route (2026-11-30)

**Trigger:** WuXi's first RPK report failed the verify page. They used an OLD page copy ("Mouse PK (IV + PO)",
cassette only, requires `Analyte`). The current page also accepted only `Species` = `Mouse`, and the file had
`ND` in `Tlast` (correct fail; the operator told WuXi to leave the cell empty, and blanks it in these 2 files).

**Decision (operator):** separate Rat PK protocols (option A), not one shared mouse+rat pair. Operator created
`Rat PK Single IV` 139056 / `Rat PK Single PO` 139057 as copies of Mouse PK Single (23 readouts, FBXO31, DMPK),
with **`Species` a required PickList holding `Rat` only** (Route pick lists `IV bolus` / `PO`). Mouse PK
`Species` stays Text. Config ids generated by CDD readout NAME from the mouse blocks: 23/23 per protocol.
Templates `RPK_Single_IV_GT` / `RPK_Single_PO_GT` built from the first upload (see below).

**Why a code change:** the rat copies share every column AND the Route values with Mouse PK Single, and detection
split on ONE key only, so rat and mouse files would collide. Now `detect` splits a tied group on **all** split keys
its blocks carry: `species+route_group`, with `split_keys` / `split_pids` (`{(species, route): pid}`); one-key groups
keep `<key>_pids` as before. The 4 Mouse PK blocks got `species: Mouse`, so Mouse PK files split on (Mouse, route)
too. **Safety gain:** a rat row matches no mouse block -> `needs-selection`, never a silent mouse import (before
the rat blocks existed, the real RPK file went to the Mouse PK Single pair — checked). Colliding split values ->
`ambiguous`, not the last block read. `convert_upload.split_rows(header, rows, columns)` nests `split_species`;
the webapp's generic `_group` branch uses it (unit label `species: Rat, route: PO`). `check_cdd_commit.load_units`
still handles only species groups and single (unchanged gap, also for route groups before).
`mpk_to_upload`: new `report_species` (from `species_pattern`); the CLI fills the blocks of the report's `dosing:`
AND `species:`, so a rat report never overwrites the mouse `_IV_bolus_upl.csv`.

**The 2 RPK reports (`data/uploads/20261130_RPK`):** WuXi's own Upload tab, single-compound layout (24 columns),
2 rows each (IV + PO), Species `Rat`, Strain `SD`, Gender `Male`; 1 `ND` (PO Tlast) per file. Versus our converter:
equal except `Dosing Volume` (WuXi fills it, the converter cannot) and the vehicle (WuXi drops `, clear solution`).
**Template CSVs (2026-11-30):** 4 route CSVs beside the reports (`<report>_IV_bolus_upl.csv` / `_PO_upl.csv`), built
from WuXi's tab with the webapp's own staging steps; == the tab cell for cell except PO `Tlast` `ND` -> blank;
`invalid_cells` against the live 139056 / 139057 definitions = none. Script: scratchpad `rpk_route_csvs.py`.

**Templates DONE (operator, 2026-11-30):** `RPK_Single_IV_GT` (62969) binds only 139056, `RPK_Single_PO_GT` (62970)
only 139057; 24 header mappings each = 23 readout ids == config + `Molecule-Batch ID` -> batch identifier. First
imports: 2026111601 IV and PO, 1 row / 1 run each, 23/23 cells equal to the CSV. Dry staging: 2026111601 units
`already-uploaded`; **2026111602 IV `ready`, PO `invalid-values` (the `ND` still in the .xlsx)** — that one unit
disables Submit for the whole drop until the operator blanks it (or imports the 2026111602 CSVs with the templates).

**Verified:** 122 tests (6 new; the uniqueness test now checks all split values together, mutation-checked); dry
staging on the real endpoint — mouse single + cassette `already-uploaded` as before, RPK -> 139056 / 139057
`needs-selection` (no template); converter dry run picks Rat / Mouse / cassette blocks correctly; verify page:
single-compound entry renamed `Mouse or rat PK single compound`, Species `Mouse`/`Rat` (cassette stays `Mouse`);
RPK files fail only on `ND`; 24 mouse copies pass; regression harness 9/9.

_[config 139056 / 139057 + `species:` on MPK blocks; detect_protocol.detect; convert_upload.split_rows;
webapp/app.py upload; mpk_to_upload.report_species; SpeciesRouteSplitTests; static/verify_file.html]_

## Cassette reports with a single-layout Upload tab -> misfiled to Mouse PK Single (2026-12-05)

**Files:** `data/uploads/20261204`, 2 WuXi cassette reports (2026111801, 2026111802, "4 in 1"), each 4 compounds x
(IV, PO) = 8 rows. **WuXi's own Upload tab has the SINGLE layout: 24 columns, no `Analyte`.** The PK Report is a
cassette: 4 compounds per dosing group, 4 "Pharmacokinetics of" blocks, `report_kind` = cassette.

**Effect:** `Analyte` is the only column that tells the two layouts apart, so detection scored Mouse PK Single
1.00 / 1.00 and the operator's webapp drop SUBMITTED both files there on 2026-12-04: 138986 runs 2304126 / 2304128,
138987 runs 2304127 / 2304129, 4 rows each, holding only these files' rows, values equal. 0 rows in the cassette
protocols. **The verify page passes both originals as "single compound"** — nothing in a 24-column tab marks a cassette.

**Fix prepared:** `20261204/corrected_xlxs/` (2 copies). WuXi's tab renamed `Upload (WuXi)` (no formula or defined
name points to it); a new `Upload` tab holds WuXi's rows in the cassette layout (25 columns) + `Analyte` from the
converter, joined on (batch id, route) 8/8; Analyte == the batch's molecule id 8/8. Only change to WuXi's values: file
1 `Dose (mg/kg)` text ("1.00") -> number. WuXi vs converter: only `Formulation` differs (WuXi drops ", clear
solution"); WuXi already left ND cells empty. Checks: 1 part added, 0 lost, every other part byte-identical; dry
staging 4 units `ready` on 137872 / 138367; verify page -> cassette, pass. Script: scratchpad `mpk_cassette_fix.py`.

**Operator steps:** delete the 4 runs in CDD, drop the 2 copies in the webapp, then verify. Expected after both:
138986 = 10 rows, 138987 = 14 (each = the 20261125 batch + runs 2304130 / 2304131, 1 row each, from a third report in
the same 2026-12-04 drop — not part of this problem); 137872 / 138367 = 48 rows each.

**Signals tested on all 54 PK report files in `data/uploads` (originals + copies, 2026-12-05, operator's idea):**
* **File name** — the text after the second `MPK`/`RPK`: `cassette 4 in 1` (also `Cassette`, `4 in1`) or `4 compounds`
  = cassette (24 files), a compound id = single (28 files): **52/52 right**. 2 files have no second `MPK` (an old test
  file `older_MPK_with_upload.xlsx`, legacy 426354-2026062401): the rule must say *unknown*, never *single*.
* **PK Report block count** (`Pharmacokinetics of` blocks = compounds measured; >1 = cassette): **54/54 right**.
* **`report_kind`** (compounds per dosing group, the converter's rule): 50/54 — wrong on the 4 Elacridar files.
* **`Analyte` column** (detection today): the signal that failed on 2026-12-04.
Names are typed by hand, and filename detection was rejected on 2026-07-08 (column signature instead), so the name
CHECKS and never decides: the guard below blocks a unit, it never re-routes one. Script: scratchpad `pk_name_rule.py`.

**Decided and built (operator, 2026-12-05) — the webapp cassette guard.** A PK unit stages only if four signals agree:
* the **file name** holds `cassette`, case ignored (config `report.cassette_name`). **Strict, the operator's rule: a
  cassette name has the word, a single name does not.** `4 compounds` / `4 in1` without the word now count as single;
* the **PK Report** block count (>1 = cassette; no PK Report sheet = no signal);
* the **Upload tab**: the `Analyte` column = cassette;
* the **protocol's `dosing:`**. This one also covers a manual pick: `evaluate_mapping` accepts MISSING columns, so a
  cassette protocol picked for a tab without `Analyte` would otherwise stage `ready`.

Else the status is **`dosing-mismatch`** (tag "cassette mismatch"): the message names each signal with its evidence
(kinds and counts, no ids), the dropdown locks and Submit stays off. No auto-added `Analyte`, no converter change
(operator). Code: `convert_upload.count_titles` (streams column B of one sheet) + `convert_upload.dosing_problem`;
`webapp/app.py` counts the blocks before it deletes the raw file and keeps the count for `/api/recheck`.
Tests: 9 `DosingProblemTests`, 134 pass.
**Checked on every real upload:** streamed block count == full-read count on all 31 PK Report workbooks. 4 files block:
the 2 `20261204` originals, and the 2 `20261109_MPK4/corrected_xlxs` copies named `4 compounds`. Those 2 are already in
CDD (renamed copies stage `already-uploaded`), so rename them only if they are dropped again. 27 PK files pass (the 2
`20261204` copies `ready`, the rest unchanged); the 47 non-PK files get no check. Recheck: a cassette protocol picked
for a single file blocks. Scripts: scratchpad `pk_guard_check.py`, `guard_e2e.py`, `guard_recheck.py`, `guard_rename.py`.
**(b) the verify page — DONE 2026-12-07:** the same rules for WuXi (CRO-facing checker section, check 8).
**Still open:** (c) tell WuXi the two rules (a cassette Upload tab keeps `Analyte`; a cassette file name holds
`cassette`), and send them the new page.

## Post-commit verification (check_cdd_commit.py, 2026-07-16)
- **Purpose:** automate the manual "did it really upload?" check. For each committed workbook: detect protocol (+ species split) → fetch CDD protocol data → per compound, confirm a committed row EXISTS and numeric readout VALUES match. Webapp runs it automatically after commit (`POST /api/verify`) and flips rows + the Submit button to **azure "SUCCESS"** (`--azure #2f7bb5`); CLI returns SUCCESS/fail exit code.
- **Match key (verified 2026-07-16):** file `Molecule-Batch ID` == CDD batch `molecule_batch_identifier`. Protocol-data rows carry `batch` as a **numeric id**, not the SRB string — map via `GET /vaults/{v}/batches?batches=id1,id2` → `molecule_batch_identifier`. (`molecule` and `run` are also numeric ids.)
- **CDD qualifier storage (verified):** a readout cell is `{value, outlier?, modifier?}`. The `<`/`>` qualifier lives in a separate **`modifier`** field with a numeric `value` (sometimes instead embedded in a string `value` like "< 1"). `check_cdd_commit.cell_value` reconstructs `modifier + value` — else every qualified cell false-mismatches.
- **Multiple runs per batch exist** → matching the "latest run" picks the wrong one. Fix: keep ALL runs per batch and a compound passes if ANY run matches every compared readout.
- **Numeric-only value rule:** compare a readout only when the FILE value is numeric/qualified; a numeric file value with an empty CDD cell = mismatch; a value CDD stores non-numerically (dates) is skipped so metadata never false-fails. Tolerance `--tol` (abs, dflt 0.01) / `--rel` (rel, dflt 0.01) absorbs rounding.
- **Field-kind comparison — critical fix (2026-08-28):** the numeric-only rule alone caused a FALSE duplicate: a compound re-measured in a NEW study (different `Study number`/`Study Date`/value) matched an OLD CDD run, so the webapp flagged it "already uploaded" and would skip real new data. Root causes: (a) `Study number` is TEXT → skipped entirely, so different studies looked identical; (b) `Study Date` (YYYYMMDD int) compared with the RELATIVE tolerance — 1% of ~2e7 is ~2e5, so different dates fell within tol → false `ok`. Fix = `compare_field(col_norm_lower, ...)` classifies by column name: **`study number` → EXACT string (the run identity — a different study is NOT a duplicate); date columns (`study date`/`date`/`run date`) → EXACT digits-only (format-insensitive, never a tolerance); everything else → numeric `compare_value`.** `check_unit` + `comparison_rows` now use `compare_field`. Effect: a run counts as a duplicate only if its study number (and dates) match exactly AND measurements are within tolerance. Verified: synthetic new-study → NOT duplicate (DIFF on Study number+Date), same-study → duplicate; 20260716 files still verify (their study numbers match CDD). Pure `check_cdd_commit` change — webapp picks it up automatically (no frontend/cache change).
- **Validated on data/uploads/20260716 (2026-07-16):** all committed new-format files verify SUCCESS — LogD, MDR1, MMS (Human+Mouse), 2×PPBUC, TSY (`_GT_corrected`). An OLD-format file with `Compound ID`+`Batch No` (not `Molecule-Batch ID`) correctly returns "no protocol detected" (unverifiable, not a false pass).
- **Overlap comparison export (`--compare`, 2026-08-11):** for every source-file compound already in CDD, `check_cdd_commit --compare` writes a local `<file>.compare.csv` — long format, one row per field: `batch_id, cdd_compound_name, experiment, cdd_value, wuxi_value, match`. Covers CDD compound name (from `batch.molecule.name` = `SRB-XXXXXXX`), study number, study date, and each experiment readout (e.g. `LogD7.4`), CDD value beside the WuXi file value, `match` = ok/DIFF/'' (blank = non-numeric, not value-compared). `build_comparison()` reuses the protocol-data fetch (same run shape as `cdd_lookup`, so verify+compare share one fetch); picks the best-matching run per compound. NOTE: `batch.molecule` is the FULL molecule dict incl. `smiles`/`molfile`/`inchi` — code reads ONLY `.name`, never structures (assistant must never read/print structures either).
- **Duplicate-upload guard in the webapp (2026-08-11):** at staging (`/api/upload`, `/api/recheck`), before a unit is flagged `ready`, `_already_uploaded()` runs the SAME check against CDD — if every compound already exists with matching values, the unit's status becomes **`already-uploaded`** (orange tag `already uploaded`) instead of `ready`. Such units are excluded from submit (frontend sends only `ready`; the submit gate treats `already-uploaded` as resolved-but-not-submitted). Best-effort: needs a token, and any read/network error falls back to normal `ready` (never blocks staging). CDD lookups are memoized per request (pid→lookup) to avoid refetching for multi-unit files. Verified 2026-08-11: re-dragging the already-committed 20260811 LogD file → `already-uploaded`; a synthetic not-in-CDD batch → `ready`. NOTE: dup check now makes staging hit CDD (token needed at upload, not just submit). Frontend adds `--amber #c9791f` tag + gate text "N ready · M already uploaded (skipped)".

## Findings (CDD API behavior)
- **Collection filter is a lie, filter client-side:** `/vaults/{v}/collections/{cid}/molecules` ignored `{cid}` and returned the full vault listing, and **since 2026-11-16 it returns 404** — the code now walks the plain `/vaults/{v}/molecules` listing (see the 2026-11-16 section); `GET /vaults/{v}/molecules?collections={cid}` 404s under every param spelling. Real membership = the molecule's own `collections` field (`[{"id","name"}]`). So every export walks the whole vault once per requested collection, then filters in Python (`_in_collection`). _[get_library.py; memory cdd_api_collection_filter_quirk]_
- **Saved searches can't be created via API:** `POST /vaults/{v}/searches` and `/molecules/search` both 404. Use a search created in the web UI (its numeric id is the URL prefix).
- **Structure images are async:** `GET /molecules/{m}/image` returns a job; poll `GET /exports/{job}` until `Content-Type: image/png`. _[download_cdd_structures.py]_
- **Slurps (bulk import) is async + template-driven:** `POST /vaults/{v}/slurps` (multipart: `file` part + `json` part `{project, mapping_template, runs, autoreject}`) → poll `GET /vaults/{v}/slurps/{id}` until `state` ∈ {committed, rejected, invalid, canceled} (`started` = in-flight). `committed` = success. Endpoint shapes confirmed from the Workflow-Informatics CDD-Python-SDK source (KB is login-gated). _[import_to_protocol.py]_
- **`autoreject` defaults ON:** an import with Suspicious Events / Errors is rejected wholesale, not partly committed. Safer; override with `--no-autoreject`.
- **An empty cell in a `required` readout is rejected (2026-11-16):** `Readout "" rejected. Readout definition "<name>" requires text data.` Empty cells in non-required readouts pass. The flag is `readout_definitions[].required` on `GET /protocols/{id}`. _[HMS `Provider Name` section]_
- **Protocol data read path (2026-06-26):** `GET /vaults/{v}/protocols/{id}/data` → paginated rows `{id, molecule, batch, run, readouts:{<readout_id>:{value, outlier?}}}`; `GET /vaults/{v}/runs?protocols={id}` → `run_date` per run (for latest-per-compound); `GET /vaults/{v}/protocols/{id}` → readout_definitions (`id→name`). **Unlike the collection filter, `GET /vaults/{v}/molecules?molecules=id1,id2` IS honored** — returns exactly those molecules with `name`/`smiles`, so join SMILES by id (no full-vault walk needed).

## Decisions & conventions
- **Cassette file names (operator, 2026-12-05):** a cassette PK file name holds `cassette` (case ignored); a
  single-compound name does not. The webapp blocks a PK unit unless the name, the PK Report block count, the `Analyte`
  column and the protocol's `dosing:` agree. See the cassette misfile section.
- **Checks of big reports — ChromLogD / EPSA sample 10 rows (operator, 2026-11-30):** a full check of 4 ChromLogD
  reports took ~9 min. **The time was the READ, not the row count:** `read_upload_sheet` parsed every sheet (report
  tabs ~85 MB XML; 25-50 s and GBs of RAM per report), and comparing all rows after that is milliseconds.
  `read_upload_sheet(path, read_only=True)` streams the Upload tab alone: same result on **105/105** real workbooks
  (74 with an Upload tab), total read 176 s -> 17 s (`ro_equal.py`). `check_cdd_commit.read_file` now streams, and
  `check_sample: 10` on EPSA / CHROMLOGD samples 10 random rows per unit (`--sample` overrides, 0 = all). Measured:
  3 ChromLogD copies + the EPSA report = **9.4 s, 63 MB** sampled; **9.6 s** with every row. The webapp is unchanged:
  it still parses the whole workbook at staging, and its post-commit check (`cdd_lookup` + `check_unit`, not
  `verify`) covers every row. **EPSA caveat:** 2 of its 399 rows have NA results and were never uploaded, so a full
  check reports `missing=2` (FAIL) and a 10-row sample hits one about 1 time in 20.
- **PPB correction + re-upload workflow (2026-08-31, in `vignettes/convert_dataset.ipynb` last 6 cells):** re-extract the whole PPB (UC) protocol (PID **125963**) from CDD, correct, repackage for re-upload. Backup = documented `get_protocol_data.get_data(experiments=['ppb'])` (molecule-keyed, SMILES) → CSV. Upload frame = **batch-keyed** extraction (get_data lacks the Molecule-Batch ID needed as the upload identifier): `protocol_rows` + `run_dates` + `check_cdd_commit.fetch_batch_identifiers`/`cell_value`, latest run per batch, mapped back to the config `readouts` columns. **Corrections:** `%Unbound` NA→0, `%Bound` NA→100; round `%Unbound`/`%Bound`/`%Remaining` to 1 decimal (`%Remaining` NA left as-is). Output = `Upload`-tab xlsx in `data/uploads/20260831/`. **PPB upload columns / readout ids (125963, template PPB_GT):** `Molecule-Batch ID`(identifier) · `Study number`=1773615 · `Date`=1773616 · `Species`=1773617 · `%Unbound`=1773618 · `%Bound`=1773619 · `%Remaining`=1773623 · `Provider Comment`=1773620 · `Provider Name`=1773621 · `Comment`=1773622. NOTE: re-upload APPENDS new runs (doesn't overwrite) — old + corrected runs coexist per compound until old ones are deleted. Also note: `Reworked - Plasma protein binding (UC)` PID 132956 exists in CDD but is NOT what config targets (config = 125963).
- **PPB UC split into species protocols (2026-09-16):** CDD now has five new PPB protocols — `ppb UC (Human)` **135299**, `(Monkey)` **135300**, `(Dog)` **135301**, `(Rat)` **135302**, `(10% FBS)` **135303**. All five carry the SAME 9 readouts (Study number, Date, Species, %Unbound, %Bound, Provider Comment, Provider Name, **Serac Comment**, %Remaining) and are now in `config.yaml`. Every readout id was verified live against the API (45/45 match), not transcribed by hand. **The file's `Comment` column maps to CDD's `Serac Comment` readout** — in these protocols that readout exists by name, so the old 125963 `Comment`→Serac inference is now explicit. Aliases must be UNIQUE (`get_protocol_data.alias_map` is keyed by alias, so a duplicate silently overwrites): `ppb_human`/`ppb_monkey`/`ppb_dog`/`ppb_rat`/`ppb_fbs`; **125963 keeps alias `ppb`**, so existing calls like `get_data(experiments=['ppb'])` and the 2026-08-31 correction workflow keep working. **Detection consequence — `species: Mouse` ADDED to 125963:** the six PPB blocks share one column set, so a PPB file ties on columns alone. `detect_protocol` only returns a species group when >=2 tied blocks carry a `species:` field, and it routes by that value; without a species on 125963 the Mouse rows would have routed NOWHERE. With it, detection returns `species_group` conf 1.0 and `{Mouse:125963, Human:135299, Monkey:135300, Dog:135301, Rat:135302, '10%FBS':135303}`. Verified on both real PPB files: Mouse→125963 (unchanged), 10%FBS→135303. **`10%FBS` has NO SPACE** — that is what WuXi writes in the Species cell, and the routing key must match the cell exactly (the CDD protocol NAME says `10% FBS`, with a space; do not copy that). **CDD has no `ppb UC (Mouse)` protocol**, so mouse data stays on 125963. **PARTLY DONE (2026-09-17) — `mapping_template` was empty `""` on all five**: the templates do not exist yet and must be built by hand in the CDD web UI (the usual one-time dance), then written into config. An empty value makes `import_to_protocol.py` exit with a clear error BEFORE any upload, so this fails loudly, never silently. `project: FBXO31` assumed from the other blocks — confirm. **135303 is now LIVE:** template **`PPB_10%FBS_GT`** (id 61032) was built 2026-09-17 from the one-row CSV and is set in config. Verified via `GET /mapping_templates/61032`: all 10 columns bind to `ppb UC (10% FBS)` readouts and match the config ids exactly. The real 2026-08-31 file now yields TWO READY units (`10%FBS` 10 rows -> 135303, `Mouse` 104 rows -> 125963). **Still open: Human/Monkey/Dog/Rat (135299-135302)** have no template and stay hidden from the webapp dropdown until real data for those species arrives. The WuXi checker (`static/verify_file.html`) needs NO change: the PPB column set is unchanged. 35 unit tests still pass; LogD/MDR1/TSY still detect `single` and MMS still splits Human/Mouse.
- **125963 still exists — CDD RENAMED it (2026-09-17):** `Plasma protein binding (UC)` is now called **`Ppp UC (mouse)`** in CDD. It was NOT deleted: it keeps **26 runs** (all historical mouse data) and **all 9 readout ids are still valid** (verified against the API). `Comment`→**`Serac Comment`** (1773622) is now CONFIRMED by name, so the old 2026-06 "inference" note is settled fact. **Search trap:** a grep for `plasma|protein|ppb|binding` MISSES this protocol — the new name contains none of those strings (`Ppp`, not `ppb`). Search protocol lists for `UC (` instead. `name:` in config synced to the CDD name. **`Ppp` looks like CDD's typo for `ppb`** — renaming it to `ppb UC (Mouse)` in the CDD UI would make the family consistent (`name:` is display-only, so a rename needs only a cosmetic config edit). `Reworked - Plasma protein binding (UC)` **132956** (12 readouts, 1 run) remains a separate protocol we do NOT target.
- **Species alias normalisation (2026-09-17):** WuXi writes **`FBS`** in the Species cell, but the routing value is **`10%FBS`**. New top-level config key **`species_aliases:`** (`FBS: "10%FBS"`) maps a raw cell value onto the `species:` value the protocol blocks route on. New helper **`convert_upload.normalize_species(header, rows, aliases)`** rewrites the cells; the match ignores case and outer spaces (` fbs ` works), it is idempotent, it returns NEW rows (never mutates the caller's list), and it is a no-op when the file has no Species column or the map is empty. **Wired into BOTH paths, and both are needed:** `webapp/app.py` right after `read_upload_sheet` (so the split, the routing AND the Species value stored in CDD all agree), and `check_cdd_commit.load_units` after `read_file` — without the second one, post-commit verification would compare the file's `FBS` against CDD's `10%FBS` and report a false mismatch. Config over code: add a new CRO spelling to `species_aliases:`, never to the Python. Verified end-to-end on a synthetic 7-row PPB file: Mouse/Human/Monkey/Dog/Rat pass through untouched, and `FBS` + ` fbs ` collapse into ONE `10%FBS` unit routed to 135303. 8 new unit tests (43 total, all pass); real-file regression unchanged (PPB→Mouse, PPB→10%FBS, MMS→Human+Mouse, LogD→single).
- **Species matching made CANONICAL (2026-09-17, after a webapp screenshot):** a real PPB file produced FOUR units — `FBS`(6), `mouse`(2), `Mouse`(102), `10%FBS`(4) — because the CRO mixes spellings AND casing in one file. New **`convert_upload.species_alias_map(config)`** folds two sources into one lookup: every protocol block's own `species:` value (keyed lowercase, mapping to itself) PLUS the `species_aliases:` short forms. Both call sites now pass this map instead of the raw alias dict. Result on that file: 4 units → **2** (`Mouse` 104 rows → 125963, `10%FBS` 10 rows → 135303). So `species_aliases:` only needs the ODD spellings; case variants are handled for free. An unknown species (e.g. 'Hamster') is deliberately left untouched so it surfaces for manual review instead of being mis-routed. 6 more tests (49 total). **CAUTION — merging changes dup-guard granularity:** the 2 `mouse` rows were previously their own unit and were flagged `already-uploaded`; inside the merged 104-row unit they will re-upload, because the guard works per unit, not per row. **Two things block a green 10%FBS row, both outside the code:** (1) the webapp loads config + modules ONCE at startup, so it MUST be restarted after any of this; (2) `_importable_protocols()` (app.py:73) and `ready` (app.py:149) both require a non-empty `mapping_template`, so the five new PPB protocols are correctly hidden from the dropdown and cannot go READY until their CDD templates exist. That guard is right — do not weaken it to make the row green.
- **Local-only data policy (hard rule):** chemistry (SMILES/InChI/structures/compound names like `SRB-XXXXXXX`) never leaves the machine and never hits script stdout. Scripts print metadata only — counts, status codes, field names, numeric ids. Files on disk are the only place chemistry lands. See CLAUDE.md. Assistant must not `Read` structure files or echo notebook outputs.
- **`get_df(collections=[])` = fetch ALL collections** (empty list, not `None`). CLI equivalent `--all-collections`. `collections=None` still errors. _[2026-06-26]_
- **Import file is streamed, never read:** `import_to_protocol.py` hands CDD a binary file handle; the script (and assistant) never parse data rows. `--check-mapping` reads the **header row only** (column names = schema = allowed), never values.
- **Per-protocol import mappings live in `config/config.yaml`** (config-over-code). Keyed by PID. Three column groups: `identifiers` (the batch key CDD matches on), `ignore` (present-but-not-imported), `readouts` (column → readout id). `--check-mapping` is an offline pre-flight; it also auto-runs before a real import when `--protocol` is set and aborts on any UNMAPPED column.
- **MDR1 protocol "MDR1-MDCK II (inh)" = PID 131399** (renamed in CDD 2026-11-10; earlier "MDR1-MDCK II Inhibitor", then "MDR1-MDCK") (26 readouts, ids 1883900–1883930 non-contiguous). Identifier = **only** `Batch Molecule-Batch ID` (`SRB-XXXXXXX-NNN` embeds the molecule). Ignored columns: `Molecule Name`, `Run Lab`. Project = `FBXO31`, saved mapping template = `MDCK-MDR1`. With both in the config block, import is just `--protocol 131399 --file <path>`. _[2026-06-26; memory cdd_protocol_import_config]_
- **Three ADME protocols configured (2026-06-26):** `LogD` PID **85979** (template `LogD_GT`, rebuilt 2026-07-07 from the new WuXi layout — old `LogD` template was stale and 422'd), `Thermodynamic Solubility` PID **86015** (template `TSY_GT`, rebuilt 2026-07-07 from the new WuXi layout — old `Thermosl upload` was stale), `Plasma protein binding (UC)` PID **125963** (template `PPB_GT`, rebuilt 2026-07-07 from the new WuXi layout — old `PPB` was stale). All project `FBXO31`. **Identifier = `Molecule-Batch ID`** — verified against the live CDD templates 2026-07-07 (the raw WuXi name, unchanged; NOT `Batch Molecule-Batch ID`, which is MDR1-only — I briefly set the `Batch ` prefix here and reverted it same day); `Run Lab` ignored if present. (The not-yet-migrated microsomal split files — hlm/mlm/rlm/caco2 configs — still use `Compound ID`+`Batch No`.) Assumption to confirm vs each template: `Comment`→Serac comment. Kinetic Solubility (PID 124033) exists but is not one of ours. **Import status (2026-07-07): all three ADME protocols COMMITTED** — LogD (`LogD_GT`), Thermodynamic Solubility (`TSY_GT`), Plasma protein binding UC (`PPB_GT`). Each stale original template 422'd "does not match file"; fix each time was: open the 422 edit URL → re-map by hand → save as a new `*_GT` template → update `mapping_template` in config. MDR1 committed earlier. All five WuXi files now imported.
- **MMS (microsomal, human+mouse) split done (2026-06-26):** `python/split_species.py` (faithful port of the HTML tool's species split) — species col = header where trimmed.lower()=='species'; distinct species in first-seen order; per species = header + matching rows; junk/blank-species rows drop out; sanitised filename `<base>_<species>_upl.csv`; UTF-8 BOM. **Files created** in `data/uploads/`: `..._0+1+2_Human_upl.csv` + `..._0+1+2_Mouse_upl.csv` (5 rows each, species-pure). Standalone — no auth/network, reads header column names only, prints only species names + counts.
- **Two microsomal-stability protocols configured (2026-06-26; migrated 2026-07-09):** `Microsomal stability species human` PID **88861** (template **`HLM_GT`**), `...mouse` PID **88862** (template **`MLM_GT`**) — both templates rebuilt 2026-07-09 for the new WuXi layout (old `Microsomal stability - human/mouse` were stale). Both project `FBXO31`, identifier **`Molecule-Batch ID`** (was `Compound ID`+`Batch No` pre-migration), ignore `Run Lab`, 10 readouts each incl. `species`→Species (PickList), `T½ (min)`→T½, `CLint (raw) (μL/min/mg)`→CLint (raw), two `Remaining …` cols, `Comment`→Serac Comment. Feed the split files (Human→88861, Mouse→88862). Both validate `mapping_ok=True`; both **committed 2026-07-09** via the webapp. Also present but not ours: microsomal **rat** PID 111161, MAO stability 124489. `Comment`→Serac Comment assumption as usual.
- **Header matching is whitespace-insensitive** (`import_to_protocol._norm`): collapses whitespace runs incl. embedded CR/LF, so the MMS multi-line headers (`CLint (raw)\r\r\n(μL/min/mg)`, `Remaining\r\r\n(…)`) match clean single-line config keys. No-op for single-line headers (MDR1/LogD/etc. unaffected — regression-checked).
- **The `_upl.csv` files are produced by a local HTML tool** — `data/uploads/From XLS to CDD upload (ADME).html` ("Upload-Sheet → CSV"): reads each workbook's `Upload` sheet, rounds (LogD/Papp/Efflux/Solubility 2dp, CLint 1dp, keeps `<`/`>` modifiers), stamps `Run Lab=External - WuXi` + `Provider Name=WuXi` on **every** row (this creates the junk rows), and **splits by `Species`** into `_Human_upl.csv`/`_Mouse_upl.csv` (the MMS answer). Runs offline, no data leaves the machine.
- **MDR1 pivot quirks** (`convert_dataset.py`): output is schema-stable (always all target columns, NaN-filled). Suffix spellings are inconsistent on purpose (`- PgP inhibitor` / `- PgP Inhibitor` / `- Pgp inhibitor`). Excel encodes `<`/`>` qualifiers as cell *number formats*, not values — must read via openpyxl (`read_xlsx_preserving_qualifiers`). CRO typo `inhinitor` is handled (regex `inhi[bn]itor`). Round-trip test asserts wide→long is lossless.
- **Stdout success/exit codes:** `import_to_protocol.py` exits 1 on failed mapping check or non-`committed` slurp; 0 on success.
- **Email-on-commit notification (2026-07-09, opt-in):** `python/notify.py` sends a **metadata-only** email when a slurp reaches `committed` — body carries protocol name/PID, slurp id, file *basename*, record counts; NEVER SMILES/compound ids/row values (same hard rule). Config in the top-level `notifications:` block of `config.yaml` (`enabled`, `on_commit`, recipient/sender, `smtp_host`/`smtp_port`, `password_file`); the SMTP app password lives in `~/.cdd_smtp` (chmod 600, like `~/.cdd_token`), NOT in config. Stdlib `smtplib`+`ssl` (no new dep), STARTTLS to `smtp.office365.com:587`. Fires from both the CLI (after `report_outcome` when ok) and the webapp (`/api/status` on the committed transition, deduped via a `NOTIFIED` set; slurp→meta stored at submit in `SLURP_META`). **Sending never raises** — a bad mailbox/disabled SMTP logs a WARN and returns False, never breaks/rolls back the upload. Verify SMTP offline with `import_to_protocol.py --test-notification` (no token, no upload; ignores `on_commit`, still needs `enabled`+creds). Current settings: recipient=sender=`gtamo@seracbio.com`, commit-only (`on_failure` not implemented — only `on_commit`). **BLOCKED (2026-07-13):** `--test-notification` failed — `535 5.7.139 Authentication unsuccessful, SmtpClientAuthentication is disabled for the Tenant` (https://aka.ms/smtp_auth_disabled). seracbio's M365 tenant has SMTP AUTH (basic auth) disabled org-wide, so the app-password+SMTP path cannot work as-is. App password saved at `~/.MS_pwd.txt` (chmod 600, `password_file` points there). Unblock options: (a) IT enables SMTP AUTH for the one mailbox: `Set-CASMailbox -Identity gtamo@seracbio.com -SmtpClientAuthenticationDisabled $false` (per-mailbox override works even with org-level off) — zero code change; (b) IT provides an internal unauthenticated SMTP relay → point `smtp_host` at it, drop the login; (c) build the Microsoft Graph `sendMail` route (needs an Azure AD app registration + `Mail.Send` + admin consent — more setup). notify.py code + wiring are done and tested (graceful-fail confirmed); only the transport is blocked. **Update 2026-07-20:** IT created a dedicated service mailbox `auto@seracbio.com` (config now sends from it, recipient stays `gtamo@seracbio.com`, password in `~/.auto_smtp`). `--test-notification` STILL returns `535 5.7.139 … disabled for the Tenant` — because SMTP AUTH is off at the **org/tenant level**, so a new mailbox inherits "off". The missing step is the **per-mailbox override** on the service account: `Set-CASMailbox -Identity auto@seracbio.com -SmtpClientAuthenticationDisabled $false` (overrides the tenant default; allow up to ~60 min propagation). If Security Defaults/Conditional Access still block basic-auth SMTP after that, fall back to Graph. Error `5.7.139 disabled` = policy (not creds); `5.7.3 authentication failed` would = bad password/app-password needed. **Update 2 (2026-07-20):** after the per-mailbox override, the error MOVED to `535 5.7.139 … user is locked by your organization's security defaults policy` — i.e. SMTP AUTH is now enabled on `auto@` but **Security Defaults blocks all basic/legacy auth tenant-wide, and cannot exclude a single account**. So SMTP-with-password is a dead end on this tenant. Remaining paths: (1) **Microsoft Graph app-only** (OAuth2 client-credentials + `Mail.Send` application permission + admin consent; uses `requests`, no new dep; not blocked by Security Defaults — the recommended route, needs an Azure AD app registration: tenant id / client id / client secret from IT), or (2) an **internal unauthenticated SMTP relay** (point `smtp_host` at it, no login). **DECISION: waiting for IT to say which they can provide before building** (Graph sender not yet written).
- **Per-compound summary table + team email (2026-07-13):** the webapp now shows a **per-compound rollup** below the file table — one row per compound batch id listing every assay label it appears in across the dropped files (labels from each protocol's new `label:` field in config; `_summary_rows()` in `app.py` aggregates from staged units' `conv_rows`, extracting ONLY the identifier column + label, never readout values). New endpoints: `GET /api/summary` (returns the rollup to the LOCAL browser) and `POST /api/email-summary` (emails it). When the submitted batch finishes committing, the frontend auto-POSTs `/api/email-summary` once (`emailSummary()`, guarded by `summaryEmailed`) → `notify.notify_compound_summary()` sends a multipart plain+HTML table. **AUTHORIZED POLICY OVERRIDE (data owner, 2026-07-13):** this team email intentionally **includes compound batch ids** (`SRB-…`) — an explicit, informed exception to the local-only rule for internal team distribution; still limited to batch ids + assay names, never SMILES/structures/measured values. `notify_committed` stays metadata-only; the webapp now sends the summary email instead of the per-slurp commit email (CLI still uses `notify_committed`). Verified end-to-end with the MMS file (4 compounds, assays `('HLM','MLM')`) — display + endpoints work; email still `sent:false` pending SMTP transport. Logic unit-tested with synthetic `TEST-…` ids (no real compound ids to stdout). Config gained `label:` for the 6 importable protocols (MDR1=`MDCK-MDR1 II (with and without inh)`, 85979=`LogD`, 86015=`therm sol 6.4`, 125963=`mouse ppb`, 88861=`HLM`, 88862=`MLM`). **Run-date column added (2026-07-13):** `_summary_rows()` also pulls the file's `Date`/`Run date` column (distinct values per compound) into `run_date`; shown as a middle column in the webapp table + email (Compound | Run date | Assays). Displayed verbatim from the cell (WuXi stores it as an int `YYYYMMDD`, so it shows e.g. `20260703`, unformatted). **Study number in the BROWSER rollup + CDD-vs-file comparison table (2026-08-28):** `_summary_rows()` returns `study_number` (from the file's `Study number` col) alongside batch_id/run_date/assays — rollup columns: Compound | Run date | Study number | Assays. Measured values are NOT in the rollup and NOT emailed (email renderers use only batch_id/run_date/assays; verified with sentinels). **`GET /api/compare`** renders the real CDD-vs-file side-by-side (the operator's actual intent, not file-only values): reuses `ccc.build_comparison` + `ccc.comparison_rows` → long-format rows (batch_id, cdd_compound_name, experiment, cdd_value, wuxi_value, match) for compounds already in CDD; browser-only (carries CDD + file values), never emailed. A separate "CDD vs file comparison" table shows it, DIFF rows highlighted (red), `ok` colored green (`td.ok-val`), and a double rule (`tr.group`) between compounds. Free-text columns are hidden from the comparison (`_IGNORE_COMPARE_COLS` = provider comment/provider name/comment/serac comment) in `comparison_rows` (affects both the webapp table and the `--compare` CSV). app.js cache-buster `?v=2026-08-28-4`. **Stale-STAGE fix:** `STAGE` is a global server dict that a browser refresh doesn't reset, so summary/compare double-counted a re-staged file (symptom: endpoint string repeated ` | ` identically). Added `POST /api/clear` (empties STAGE), called by the frontend on page load AND on Clear, so views reflect only the current batch. app.js cache-buster now `?v=2026-08-28-2` (hard-refresh once).
- **Protocol data extraction (`get_protocol_data.py`, 2026-06-26):** selects assays by the config `alias:` field (mdck/logd/hlm/mlm/rlm/solubility/ppb/caco2); `--experiments` omitted → all aliased. Design (user-chosen): **one merged wide table**, one row per compound joined on molecule id, **latest run per compound** (max `run_date`, tie-break run id), readout columns prefixed by alias (`logd_LogD7.4`, `ppb_%Unbound`), molecule cols (`name`,`smiles`, configurable via `--mol-columns`) once. Aliases live in config; caco2 (85977) is the last **extraction-only block** (alias+PID+name, no import mapping); rlm (111161) became importable 2026-10-29. Chemistry only in the CSV/DataFrame; stdout = counts/columns.

## Where things live
- **Scripts:** `python/{get_library,download_cdd_structures,import_to_protocol,get_protocol_data,convert_dataset,split_species,convert_upload,detect_protocol,notify,mpk_to_upload}.py`. Shared auth primitives (`load_token`, `make_session`, `API_BASE`, `get_with_retry`) live in `get_library.py` and are imported by `import_to_protocol.py` + `get_protocol_data.py`. `split_species.py`, `convert_upload.py`, `detect_protocol.py`, `notify.py` are offline (no CDD auth/network; `notify.py` does hit SMTP when enabled).
- **Webapp:** `webapp/app.py` (FastAPI, localhost-only) + `webapp/static/{index.html,app.js}`. Adds `python/` to `sys.path` to reuse the CLI modules; run from repo root: `conda activate cdd && python webapp/app.py`. Endpoints: `/api/protocols`, `/api/upload`, `/api/recheck`, `/api/submit`, `/api/status`, `/api/summary` (per-compound rollup), `/api/email-summary`. Loads config + modules ONCE at startup — restart after any config/code change. Frontend `app.js` is included with a `?v=YYYY-MM-DD` cache-buster in index.html — **bump it whenever app.js changes**, else browsers serve a stale cached app.js (symptom: a new server status like `already-uploaded` renders as the fallback "needs protocol" because old JS lacks the branch). Users pick up a version bump after one hard-refresh. Staging in a temp dir, cleared on exit. Deps in `requirements.txt`: fastapi, uvicorn[standard], python-multipart.
- **Config:** `config/config.yaml` (vault id + per-protocol Slurps mappings; blocks that share a column set carry split values (`species:` / `route:` / `cell_line:`) for the webapp's value→PID split — PK blocks carry species AND route; each importable block has a `label:` for the summary table; top-level `notifications:` block for email). Protocol keys are **ints**.
- **Docs:** `docs/documentation.md` (get_library full reference), `docs/download_cdd_structures.md`, `docs/import_to_protocol.md`, `docs/get_protocol_data.md`. README links all.
- **Notebooks:** `vignettes/Sample_library_download.ipynb` (export walkthrough), `vignettes/convert_dataset.ipynb` (MDR1 pivot), `vignettes/sample_protocol_download.ipynb` (assay-data extraction walkthrough; kernel `cdd`, pass `config_path='../config/config.yaml'`).
- **Tests:** `tests/test_convert_dataset.py` (stdlib `unittest`, 125 tests on 2026-11-30, hermetic — synthetic `TEST-XXXX`, public SMILES only). Run `python -m unittest tests.test_convert_dataset` with the `cdd` env python (no pytest installed).
- **Deliverables for the CRO (Wuxi):** `output/Wuxi_mdr1_instructions.txt`, `output/Wuxi_mdr1_template.xlsx`.
- **Local-only (gitignored):** `data/`, `output/`.
- **Dependencies:** `requirements.txt` — pandas 3.0.3, requests, ipykernel, tqdm, openpyxl, PyYAML 6.0.3, fastapi, uvicorn[standard], python-multipart. Email uses only the stdlib (`smtplib`/`email`) — no new dep. **Environment (2026-07-13): now a conda env `cdd` (Python 3.12)**, not the old venv — `conda activate cdd` then `python …`. The stale `cdd/` venv dir may still sit in the repo root (unused; removal not yet authorized). A `cdd` env created via `conda create` must actually finish installing Python — a half-created (metadata-only) env silently falls back to system pip (PEP 668 externally-managed error); verify with `which python` → `.../envs/cdd/bin/python`.
- **Secrets (chmod 600, never committed):** `~/.cdd_token` (CDD API token, read/write needed for import), `~/.MS_pwd.txt` (Outlook SMTP app password; path set by `notifications.password_file`).

## Reusable functions (reach for these first)
- **Cassette check (2026-12-05):** `convert_upload.count_titles(path, sheet, title)` -> number of column-B cells that
  start with `title`, streamed (None = no such sheet); `convert_upload.dosing_problem(block, file_name, header,
  report_blocks)` -> the mismatch text, or None.
- **Split on several columns (2026-11-30):** `detect_protocol.detect(header, config)` gives `split_keys` + `split_pids`
  (`{(species, route): pid}`) for every group; `convert_upload.split_rows(header, rows, ["species", "route"])` ->
  `[((values), rows)]`. Match values with `convert_upload.split_key` (case, spaces, NFKC). `mpk_to_upload.report_species`
  reads the Species from a PK report's species text.
- **Template binding audit:** `GET /vaults/7108/mapping_templates` (bare list) -> find by name -> `GET .../<id>`;
  each `header_mappings` item is `{header, definition}`, a readout `definition` carries `id` + `protocol_name`, the
  identifier is `InternalFieldDefinition::MoleculeBatchIdentifier`. Check: every id == config, one protocol only.
- **Post-import cell check:** `python python/check_cdd_commit.py [--sample N] <files>` (stdout = counts + verdict).
  In code: `check_cdd_commit.cdd_lookup(session, 7108, pid)` + `check_unit(unit, lookup, block, tol, rel)` on a unit
  `{header, rows}` (e.g. a route CSV) -> matched / missing / mismatch columns. Print counts only.
- **Export:** `get_library.get_df(vault, collections, columns=…)` → DataFrame; `collections=[]` for all. `--list-fields` dumps every available column per namespace (top-level / molecule_fields / batch_fields) with coverage counts.
- **Discover protocols:** `import_to_protocol.py --list-protocols` (find a PID) / `--describe-protocol PID` (readout ids+names). `--check-mapping` validates a file against config offline.
- **Cells CDD would reject (2026-11-16):** `get_protocol_data.readout_definitions(session, vault, pid)` → `{rid: {name, type, required}}` live; `convert_upload.invalid_cells(header, rows, block, defs)` → `[{column, problem: required-empty | text-in-number, rows, required, examples}]`. The webapp runs both at staging (status `invalid-values`).
- **Extract assay data:** `get_protocol_data.get_data(experiments=['logd','ppb',...])` → wide DataFrame (latest per compound, SMILES joined); CLI `--experiments`/`--list`.
- **Pivot:** `convert_dataset.convert_to_target_format`, `validate_pivoted_output`, `read_xlsx_preserving_qualifiers`, `test_pivot_round_trip`.
- **Species split:** `split_species.split_species(file, output_dir=None, dry_run=False)` → one `_<species>_upl.csv` per species; `--dry-run` reports without writing.
- **Email:** `notify.notify_committed(config, …)` metadata-only commit notice (CLI); `notify.notify_compound_summary(config, rows, subject=…)` per-compound table (webapp). `import_to_protocol.py --test-notification` sends one test email offline. Transport currently BLOCKED (tenant SMTP AUTH off — see open threads).
- **Per-compound rollup:** `app._summary_rows()` (webapp) → `[{batch_id, run_date, assays:[label,…]}]` across staged units; labels from config `label:`. Ids + assay names + run date only, never readout values.
