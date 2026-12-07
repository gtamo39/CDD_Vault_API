# CDD Vault API extraction

Export CDD Vault collections to a CSV locally. Two ways to drive it:
the Python CLI ([python/get_library.py](python/get_library.py)) or the
Jupyter walkthrough ([vignettes/Sample_library_download.ipynb](vignettes/Sample_library_download.ipynb)).

Chemistry data (SMILES, InChI, structures, compound names) stays on this
machine — see [CLAUDE.md](CLAUDE.md) for the policy.

## Setup

```bash
# Environment (named "cdd" by convention) — venv:
python3 -m venv cdd
source cdd/bin/activate

# ...or conda:
conda create -n cdd python=3.12
conda activate cdd

# Dependencies
pip install -r requirements.txt

# (Optional, for the notebook) register the venv as a Jupyter kernel
python -m ipykernel install --user --name cdd --display-name "Python (CDD)"

# CDD Vault API token — one line, never commit
# Must have READ/WRITE access (read-only tokens can export but NOT import —
# the Slurps import returns 401 "Token has insufficient access to modify data").
echo 'YOUR_TOKEN_HERE' > ~/.cdd_token
chmod 600 ~/.cdd_token

# (Optional) email-on-successful-import — SMTP app password, one line, never commit
# (path is the `password_file` in the config `notifications:` block)
echo 'YOUR_APP_PASSWORD' > ~/.MS_pwd.txt
chmod 600 ~/.MS_pwd.txt
```

### Email notification on a successful import (optional)

Set a metadata-only email to fire whenever an import reaches `committed`. Enable
it in the `notifications:` block of [config/config.yaml](config/config.yaml).

**Use `transport: graph`.** Microsoft disables SMTP basic auth by default on M365
tenants, so the older `transport: smtp` path no longer works on this tenant. Graph
uses OAuth2 **app-only** auth (no user sign-in, no MFA prompt) and needs an Azure AD
app registration with the **`Mail.Send` application permission and admin consent**.
Put `tenant_id` and `client_id` in the config block, and the **client secret** in the
chmod-600 file named by `client_secret_file` — never in config. Ask IT to scope the
permission to the sender mailbox with an Application Access Policy, or the app can
send as any mailbox in the tenant. Then verify before trusting it on a real run:

```bash
python3 python/import_to_protocol.py --test-notification   # sends one test email, no upload
```

The body carries metadata only — protocol name/PID, slurp id, file basename,
record counts — never SMILES/compound ids/row values. It fires from both the CLI
(`import_to_protocol.py`) and the drag-drop webapp. A mail failure only logs a
warning; it never breaks or rolls back the import.

Get the token from CDD Vault → your name (top-right) → **My Account** →
**API Tokens** → **Generate New Token**. For importing data
([import_to_protocol.py](python/import_to_protocol.py)), the token's account
needs **Read & Write** permission in the vault — a read-only token can export
collections but will be rejected on import.

## Quick start

Three equivalent entry points — pick whichever fits your workflow.

**CLI** — writes a CSV:

```bash
python3 python/get_library.py \
  --vault 7108 \
  --collections AJ,AK \
  --output ./library.csv
```

**Python** — returns a `pandas.DataFrame`:

```python
import sys; sys.path.insert(0, 'python')
from get_library import get_df

df = get_df(
    vault=7108,
    collections=['AJ', 'AK'],
    columns=['collection', 'name', 'smiles', 'Subseries', 'Lib ID'],
)
```

**Notebook** — open [vignettes/Sample_library_download.ipynb](vignettes/Sample_library_download.ipynb)
and pick the **Python (CDD)** kernel.

See **[docs/documentation.md](docs/documentation.md)** for the full reference
— every CLI flag, the `get_df` signature, the column-resolution chain, the
UDF field catalog, and end-to-end examples.

## Import protocol (assay) data into CDD Vault

Bulk-import a data file into a CDD **protocol** via the Slurps API, using
[python/import_to_protocol.py](python/import_to_protocol.py). The file is
streamed to CDD as a binary upload — the script never reads or prints your row
values; stdout is metadata only. Full reference:
**[docs/import_to_protocol.md](docs/import_to_protocol.md)**.

Step-by-step:

**1. Find the protocol id (PID).** Lists every protocol; writes nothing:

```bash
python3 python/import_to_protocol.py --vault 7108 --list-protocols
```

**2. Inspect its readouts.** Prints each readout's id, name, and type — these
are what your columns map to:

```bash
python3 python/import_to_protocol.py --vault 7108 --describe-protocol <PID>
```

**3. Record the mapping in config.** Add a block under the PID in
[config/config.yaml](config/config.yaml) — `identifiers` (the batch key),
`ignore` (columns present but not imported), and `readouts` (file column →
readout id). The MDR1 protocol (PID 131399) is already filled in as a template.

**4. Validate offline.** Checks your file's header against the config — no
token, no network, header column names only (never data). Flags `UNMAPPED`
columns (typos/strays) and `MISSING` readouts:

```bash
python3 python/import_to_protocol.py \
  --file data/uploads/<your_file>.csv --protocol <PID> --check-mapping
```

**5. Create a mapping template in the web UI** (one time). CDD's *Import Data*
wizard → map columns → **save as a named template**. This is the committed
import path (the inline-from-config route isn't publicly documented yet).

**6. Dry-run.** Builds and prints the exact payload; posts nothing. Optionally
attach run metadata with `--run-date` / `--run-place` / `--run-person` /
`--run-conditions`:

```bash
python3 python/import_to_protocol.py --vault 7108 \
  --file data/uploads/<your_file>.csv --protocol <PID> \
  --project "<PROJECT>" --mapping-template "<TEMPLATE>" \
  --run-date 2026-06-09 --dry-run
```

**7. Import.** Drop `--dry-run` to submit + poll until `committed`. The header
pre-flight (step 4) runs automatically and aborts before upload if anything is
unmapped. `autoreject` is ON by default — a file with errors is rejected
wholesale rather than partly committed.

```bash
python3 python/import_to_protocol.py --vault 7108 \
  --file data/uploads/<your_file>.csv --protocol <PID> \
  --project "<PROJECT>" --mapping-template "<TEMPLATE>" \
  --run-date 2026-06-09
```

**Undo an import.** To remove a run created by an import, delete it from the
protocol's **Runs** tab in the web UI — see CDD's guide:
[How do I delete a run of a protocol?](https://support.collaborativedrug.com/hc/en-us/articles/214358663-How-do-I-delete-a-run-of-a-protocol)

### Drag-drop import web app (local only)

Prefer a UI over the CLI? [webapp/](webapp/) is a local FastAPI app that wraps
the same pipeline: drop WuXi `.xlsx` workbooks, it reads each **Upload** tab,
auto-detects the protocol from the columns (change it via a dropdown), splits
microsomal / hepatocyte / PPB files by **species**, PK files by **species + route**
(Mouse IV → `Mouse PK Cassette IV`, Mouse PO → `Mouse PK Cassette PO`; a single-compound file, which has no
`Analyte` column, → `Mouse PK Single IV` / `PO` or `Rat PK Single IV` / `PO`) and MDCK permeability files by **cell line**
(`MDR1-MDCK II` → `MDR1-MDCK II (inh)`, `MDCK II` → `MDCK II (inh)`). Protocols that share a column layout
declare their split value in config (`species:` / `route:` / `cell_line:`), and must otherwise be identical.
Blocks that carry two keys split on both together, so a rat row finds no mouse protocol.
Two protocols with the same columns must never share all their split values: a protocol duplicated in CDD needs a
column change (as `Analyte` for MPK single) or a new value (as `species: Rat` for Rat PK), or detection cannot tell them apart.
Once every row is confirmed (the **Submit**
button turns from grey to green) — submits the batch to CDD and tracks each run's
progress. When every run commits, it **verifies the committed data against the
source files** (see below): each row flips to **SUCCESS** and the button turns
**azure** if CDD's values match, or shows a mismatch otherwise.

At staging (before the ready flag), every identifier is checked against CDD. If a
batch id isn't registered there, the row turns red — **unknown batch id** — and
**Submit stays disabled**. CDD rejects an entire file over one unknown id, so this
catches it before the upload. The usual cause is a CRO sending the *molecule* id
(`SRB-0013325`) without its batch suffix (`SRB-0013325-001`). Fail-safe: if the
token or network is unavailable the check is skipped rather than blocking.

Each unit is also checked for **cells CDD would reject**: an empty cell in a
readout that CDD marks *required* (e.g. `Provider Name`), or text such as `NA` in a
number readout. The row turns red — **invalid values** — lists each column with its
row count, and **Submit stays disabled**: with `autoreject` on, one such cell rejects
the whole import. The readout flags are read live from CDD, so un-requiring a readout
there takes effect on the next drop. Fail-safe like the batch check.

**Cassette or single.** Each PK unit must be clearly cassette or single-compound. These
four signals must agree:

| Signal | Cassette when |
|---|---|
| File name | it contains `cassette`, case ignored (config `report.cassette_name`). A single-compound file name must not contain it. |
| PK Report sheet | it has more than one `Pharmacokinetics of` block (one block for each compound). A file with no PK Report gives no signal. |
| Upload tab | it has the `Analyte` column. |
| Protocol | its `dosing:` is `cassette`. A manual pick in the dropdown gets the same check. |

If one signal disagrees, the row turns red (**cassette mismatch**) and shows each signal with
its evidence. The dropdown locks and **Submit stays disabled**. Correct the file (add the
`Analyte` column, or correct the file name), then drop it again. Before this check, two cassette
reports with no `Analyte` column went into `Mouse PK Single` (2026-12-05).

Each unit is also checked against CDD for a
**duplicate**: if every compound already exists there with matching values, the
row shows an orange **already uploaded** flag instead of green **ready**, and is
skipped on submit — so you can't upload the same data twice. (Best-effort: needs
a token; if CDD can't be reached the row just shows **ready** as before.)

```bash
cdd/bin/python webapp/app.py     # from the repo root; then open http://127.0.0.1:8000
```

Localhost only by design — it handles SMILES/compound data, so it never binds off
this machine and the CDD token stays server-side (needs a **read/write**
`~/.cdd_token` to submit). Staged files live in a temp dir, never in the repo.

Below the file table it shows a **per-compound summary** — one row per compound
batch id listing every assay it appears in across the dropped files (labels from
each protocol's `label:` in the config). When the batch finishes committing, that
same table is emailed as the team notification (compound batch ids included — a
deliberate, owner-authorized exception to the local-only policy; ids + assay
names only, never the measured values). Requires the `notifications:` transport
(see above) to actually send.

## Verify a committed import matches the source files

After uploading, confirm CDD actually holds what you sent — no manual spot-checking.
[python/check_cdd_commit.py](python/check_cdd_commit.py) reads each source workbook,
figures out its protocol (same detection + species split as the webapp), fetches
that protocol's data back from CDD, and checks — per compound — that a committed
row exists **and** its numeric readout values match (existence + values).

```bash
python3 python/check_cdd_commit.py data/uploads/20260716/*.xlsx
```

Exits `0` = SUCCESS (every compound and value matched), `1` = failure. Stdout is
metadata only — per-unit `checked / matched / missing / mismatch` counts; any
per-compound mismatch detail is written to a local `<file>.verify.txt` next to the
input (never printed). Value matching tolerates rounding (`--tol` absolute, `--rel`
relative), reconstructs CDD's `<`/`>` qualifiers, and matches against **any** run
for a compound (so prior runs don't cause false mismatches). The webapp calls the
same logic automatically after commit (the azure **SUCCESS** state).

Add `--compare` to also write a local `<file>.compare.csv` for a **side-by-side**
of the overlap — for every compound already in CDD, one row per field
(`batch_id, cdd_compound_name, experiment, cdd_value, wuxi_value, match`) with
CDD's value next to the WuXi file's, covering the compound name, study number,
study date, and each experiment (e.g. `LogD7.4`):

```bash
python3 python/check_cdd_commit.py --compare data/uploads/20260811/*.xlsx
```

The tool streams only the **Upload** tab, so a large report (ChromLogD, EPSA: report tabs of ~85 MB XML)
reads in seconds instead of 25-50 s. A protocol block's `check_sample: N` in config checks **N random rows**
per unit instead of all of them — set to 10 for EPSA and CHROMLOGD. `--sample N` overrides it (`--sample 0`
= every row). The webapp's own post-commit check always covers every row.

```bash
python3 python/check_cdd_commit.py --sample 0 data/uploads/20261126_ePSA_ChromLogD/corrected_xlxs/*.xlsx
```

## Give WuXi a format checker

[static/verify_file.html](static/verify_file.html) is a **standalone page you
send to the CRO** (email the single file, or put it on a shared drive). They open it in any
recent browser, drop a report on it, and it checks the workbook against our upload
convention *before* they send it to us. It needs no install, no server, and no network — all
checks run inside their browser, so no file or value ever leaves their machine.

It reports, per file:

| Check | Why it matters |
|---|---|
| A sheet named `Upload` exists | Without it the import app cannot read the report at all |
| The identifier column is present | Must be one `Molecule-Batch ID` (`SRB-XXXXXXX-NNN`), never split `Compound ID` + `Batch No` |
| Every identifier is a **full batch id** | `SRB-0013325` is a *molecule* id and is rejected — it needs the batch suffix, `SRB-0013325-001`. One bad id rejects the whole file |
| Every endpoint column is present and spelled exactly right | The CDD mapping template matches on the literal column name |
| Numeric result columns hold numbers only | CDD rejects a row with text (`NA`, `ND`) in a numeric field — the cell must be left empty |
| Required columns are filled on every row | CDD rejects a row with an empty cell in a `required` readout (e.g. `Provider Name`). The lists mirror CDD's `required` flags: hepatocyte 7, microsomal 8, Mouse PK 6; the other assays have none. A required numeric column cannot take `NA` **or** an empty cell |
| Mouse / rat PK: `Formulation` holds the vehicle only; `Species` = `Mouse` (cassette) or `Mouse`/`Rat` (single compound), `Gender` = `Male`/`Female` | A leading `0.20 mg/mL in` belongs in `Concentration (mg/mL)`; the full species text (`Male BALB/c Mouse, Fed`) must be split. Cassette and single-compound tabs are two entries — the single tab has no `Analyte` column |
| Mouse / rat PK: the file name and the Upload tab agree on cassette; a single-compound tab holds one compound | A cassette file name contains `cassette` and its tab has the `Analyte` column; a single-compound file has neither. The import app blocks any other PK file (see **Cassette or single** above). Without these checks, two cassette reports with no `Analyte` column passed as single compound (2026-12-05) |
| No unexpected extra columns; key fields filled on every row | Warnings — these do not block, but usually signal a wrong template |

With `autoreject` on, **one rejected row rejects the whole import** for that protocol, so each red
item above costs the full file. The page also lists the full expected column set per assay, so WuXi
can self-serve the spec; required columns carry a `*`.
The conventions are copied from [config/config.yaml](config/config.yaml) — if you change a
protocol's columns there, update the `PROTOCOLS` block in the HTML and re-send it.

## Extract protocol (assay) data

Pull each protocol's readout data back out of CDD, joined with molecule SMILES,
into one wide table (one row per compound, latest run per compound). Assays are
picked by the short `alias` set in [config/config.yaml](config/config.yaml)
(`mdck`, `logd`, `hlm`, `mlm`, `rlm`, `solubility`, `ppb`, `caco2`, `epsa`, `chromlogd`). Full
reference: **[docs/get_protocol_data.md](docs/get_protocol_data.md)**.

**CLI** — writes a wide CSV:

```bash
python3 python/get_protocol_data.py --experiments solubility,logd --output ./assays.csv
python3 python/get_protocol_data.py --list      # show the alias -> protocol map
python3 python/get_protocol_data.py             # all aliased protocols
```

**Python** — returns a `pandas.DataFrame`:

```python
import sys; sys.path.insert(0, 'python')
from get_protocol_data import get_data

df = get_data(experiments=['solubility', 'logd', 'ppb'])   # omit for all
```

**Notebook** — [vignettes/sample_protocol_download.ipynb](vignettes/sample_protocol_download.ipynb)
walks through it step by step.

## Repository layout

| Path | Purpose |
|---|---|
| [python/get_library.py](python/get_library.py) | Export CDD collections to CSV / SDF / `pandas.DataFrame` |
| [python/download_cdd_structures.py](python/download_cdd_structures.py) | Fetch compound structure PNGs for a saved search — see [docs/download_cdd_structures.md](docs/download_cdd_structures.md) |
| [python/import_to_protocol.py](python/import_to_protocol.py) | Bulk-import a data file into a CDD protocol (Slurps API); `--list-protocols` finds the PID — see [docs/import_to_protocol.md](docs/import_to_protocol.md) |
| [python/get_protocol_data.py](python/get_protocol_data.py) | Extract protocol assay data + SMILES into one wide table (latest per compound); pick assays by alias (`--experiments logd,ppb`) — see [docs/get_protocol_data.md](docs/get_protocol_data.md) |
| [python/check_cdd_commit.py](python/check_cdd_commit.py) | Verify committed CDD data matches the source WuXi files (existence + numeric values); SUCCESS/failure exit code, per-compound detail to a local `.verify.txt` |
| [python/split_species.py](python/split_species.py) | Split an `_upl.csv` into one CSV per species (e.g. MMS → `_Human_upl.csv` / `_Mouse_upl.csv`); Python port of the ADME HTML tool's species split |
| [python/convert_upload.py](python/convert_upload.py) | Turn a raw WuXi `.xlsx` **Upload** tab into CDD-ready rows (qualifiers, ISO dates, blank-id drop, MDR1 identifier rename, species split) |
| [python/detect_protocol.py](python/detect_protocol.py) | Guess a file's CDD protocol from its column signature (config-driven) |
| [python/mpk_to_upload.py](python/mpk_to_upload.py) | Build a CDD upload CSV from a WuXi mouse-PK report that has **no Upload tab** — reads the `PK Report` + `Dose` tabs, one row per (analyte, route), **one CSV per route** — IV → 137872 `Mouse PK Cassette IV`, PO → 138367 `Mouse PK Cassette PO` (each block's `route:` field; all MPK blocks share one `report:` label map via a YAML anchor). A **single-compound** report (one compound per dosing group) fills the `dosing: single` blocks instead — 138986 `Mouse PK Single IV` / 138987 `Mouse PK Single PO`, no `Analyte` column; `report_kind` decides, so one command handles both kinds (`--protocol` forces one block). The report's species text picks the `species:` blocks: a rat report (`Male SD Rat`) fills 139056 `Rat PK Single IV` / 139057 `Rat PK Single PO`. `Formulation` holds the vehicle only: `formulation_pattern` cuts a leading `<conc> mg/mL in`, `Concentration` comes from the Dose tab, and a WARN names any row where the two disagree. `python python/mpk_to_upload.py <report.xlsx>...` writes `<report>_IV_bolus_upl.csv` + `<report>_PO_upl.csv` beside each; `--upload-tab DIR` also writes a **copy of each report with an `Upload` tab** (both routes) into DIR, ready to drag into the webapp — added at the zip level, so the report's charts and images are kept |
| [webapp/](webapp/) | Local-only FastAPI drag-drop import app (`cdd/bin/python webapp/app.py`) — reuses the modules above |
| [static/verify_file.html](static/verify_file.html) | **Send this to WuXi.** Standalone offline page: they drop a report and it checks the Upload tab against our convention before they send it |
| [python/convert_dataset.py](python/convert_dataset.py) | `convert_to_target_format` — long→wide pivot for MDR1-style data |
| [vignettes/](vignettes/) | Jupyter walkthroughs — `Sample_library_download.ipynb`, `convert_dataset.ipynb`, `sample_protocol_download.ipynb` |
| [tests/](tests/) | `unittest` suite (run with `python -m unittest discover tests`) |
| [docs/documentation.md](docs/documentation.md) | Full CLI + field reference |
| [CLAUDE.md](CLAUDE.md) | Collaboration rules + local-only data policy |
| `data/`, `output/` | Local-only (gitignored) — never commit |

## Tests

Hermetic `unittest` suite — synthetic `TEST-XXXX` compound IDs only, no real
chemistry, no network calls. Run from the repo root with the project venv
activated:

```bash
# All tests
python -m unittest discover tests -v

# Just one file
python -m unittest tests.test_convert_dataset -v
```

Current coverage:

| Module under test | Test file |
|---|---|
| [python/convert_dataset.py](python/convert_dataset.py) | [tests/test_convert_dataset.py](tests/test_convert_dataset.py) — 13 tests covering the long→wide pivot, unit-suffix handling, base/inhibitor splits, outer-merge behavior, type coercion, and input-validation guards |
