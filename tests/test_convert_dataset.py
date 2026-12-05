"""Unit tests for ``convert_to_target_format`` in ``python/convert_dataset.py``.

Mirrors the synthetic round-trip in
``vignettes/convert_dataset.ipynb`` (cells 12 / 14) but as ``unittest``
TestCases so they're runnable headlessly.

All compound IDs are synthetic (``TEST-XXXX`` — never the real
``SRB-XXXXXXX`` pattern) so no chemistry data crosses the wire. The
fake ``col_ori`` / ``col_target`` cover the four interesting cases:
- a column WITH a unit (``Mean Papp A to B``) — exercises the unit-rename step
- a Number column WITHOUT a unit (``Efflux ratio``)
- a Text column (``Permeability Class``)
- an identifier column (``Study number``)

Run from the repo root:

    python -m unittest tests.test_convert_dataset

or::

    python tests/test_convert_dataset.py
"""
import contextlib
import io
import sys
import unittest
from pathlib import Path

import pandas as pd

# python/convert_dataset.py lives next to vignettes/. Add ../python to the path.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

from convert_upload import (apply_corrections, apply_global_ignores, invalid_cells,
                            normalize_species, species_alias_map, split_species)
from import_to_protocol import evaluate_mapping
from detect_protocol import _group_name
import mpk_to_upload as mpk
from convert_dataset import (
    check_columns_match,
    convert_to_target_format,
    normalize_ori_columns,
    read_xlsx_preserving_qualifiers,
    validate_pivoted_output,
)


# ---------- synthetic fixtures (no real chemistry) ----------

def _make_fake_col_ori():
    """Minimal ``col_ori`` covering unit-bearing + unitless rows."""
    return pd.DataFrame({
        'Name':      ['Study number', 'Mean Papp A to B', 'Efflux ratio', 'Permeability Class'],
        'Data Type': ['Text',         'Number',           'Number',       'Text'],
        # Unit only set for Mean Papp A to B — drives the step 1b rename
        'Unit':      [None,           '(10-6 cm/s)',      None,           None],
        'Required':  [None,           None,               None,           None],
        'Condition': [None,           None,               None,           None],
    })


def _make_fake_col_target():
    """Minimal ``col_target`` — each base name paired with its ``- PgP inhibitor`` variant.

    Capitalization mirrors the real conversion xlsx: 'Mean Papp A to B - PgP Inhibitor'
    uses capital I, the others use lowercase 'inhibitor'. The regex in
    ``convert_to_target_format`` handles both spellings.
    """
    return pd.DataFrame({
        'Name': [
            'Study number',
            'Study number - PgP inhibitor',
            'Mean Papp A to B',
            'Mean Papp A to B - PgP Inhibitor',   # capital I — intentional
            'Efflux ratio',
            'Efflux ratio - PgP inhibitor',
            'Permeability Class',
            'Permeability Class - PgP inhibitor',
        ],
        'Data Type': ['Text', 'Text', 'Number', 'Number', 'Number', 'Number', 'Text', 'Text'],
        'Unit':      [None] * 8,
        'Required':  [None] * 8,
        'Condition': [None] * 8,
    })


def _make_fake_ori():
    """Build a 5-row synthetic long-form DataFrame across 3 test compounds.

    - TEST-0001 and TEST-0002: both no-inhibitor and with-inhibitor rows
      (distinct values so a value-swap bug is detectable).
    - TEST-0003: no-inhibitor only — exercises the outer-merge for a missing
      condition (inhibitor cells should come out NaN).

    The result column 'Mean Papp A to B (10-6 cm/s)' includes its unit suffix
    on purpose — that's how CDD's CSV export names it, and step 1b of the
    conversion has to recognize and rename it.
    """
    rows = []
    scenarios = [
        ('TEST-0001', [('no_inhibitor',   '10.5', '1.9', 'low'),
                       ('with_inhibitor', '25.0', '0.6', 'high')]),
        ('TEST-0002', [('no_inhibitor',   '5.2',  '5.8', 'low'),
                       ('with_inhibitor', '12.1', '1.7', 'medium')]),
        ('TEST-0003', [('no_inhibitor',   '8.0',  '3.1', 'medium')]),
    ]
    for compound, conds in scenarios:
        for cond, papp_ab, efflux, perm in conds:
            rows.append({
                'Molecule Name': compound,
                'Batch Molecule-Batch ID': f'{compound}-001',
                'MDR1-MDCK II: Run Conditions': cond,
                'MDR1-MDCK II: Study number': 'TEST-STUDY',
                # Unit baked into the name — exercises step 1b rename
                'MDR1-MDCK II: Mean Papp A to B (10-6 cm/s)': papp_ab,
                'MDR1-MDCK II: Efflux ratio': efflux,
                'MDR1-MDCK II: Permeability Class': perm,
            })
    return pd.DataFrame(rows)


# ---------- happy-path: full conversion ----------

class ConvertToTargetFormatTests(unittest.TestCase):
    """End-to-end pivot on synthetic long-form data."""

    def setUp(self):
        self.col_ori = _make_fake_col_ori()
        self.col_target = _make_fake_col_target()
        self.ori = _make_fake_ori()
        self.mask = self.ori['MDR1-MDCK II: Run Conditions'] == 'with_inhibitor'
        self.target = convert_to_target_format(
            self.ori, self.col_ori, self.col_target, self.mask,
        )

    def test_returns_dataframe(self):
        """
        Input    : synthetic ori + col_ori + col_target + mask.
        Expected : output is a pandas DataFrame.
        Rationale: surface-level contract.
        """
        # function must return a DataFrame, not a dict / records / Styler
        self.assertIsInstance(self.target, pd.DataFrame)

    def test_row_count_equals_unique_compounds(self):
        """
        Input    : 5 input rows across 3 unique compounds.
        Expected : output has 3 rows.
        Rationale: the long→wide pivot collapses one row per (compound, condition) to one per compound.
        """
        # 3 compounds → 3 rows
        self.assertEqual(len(self.target), 3)

    def test_column_order_matches_target_schema(self):
        """
        Input    : col_target with 8 names + 2 id columns.
        Expected : output columns = id_cols followed by col_target['Name'] in order.
        Rationale: downstream consumers depend on a stable canonical column order.
        """
        expected = ['Molecule Name', 'Batch Molecule-Batch ID'] + list(self.col_target['Name'])
        # full column order must match the target schema exactly
        self.assertEqual(list(self.target.columns), expected)

    def test_unit_bearing_column_survives_filter(self):
        """
        Input    : ori has 'MDR1-MDCK II: Mean Papp A to B (10-6 cm/s)'; col_ori has
                   Name='Mean Papp A to B' + Unit='(10-6 cm/s)'.
        Expected : output contains BOTH 'Mean Papp A to B' and 'Mean Papp A to B - PgP Inhibitor'.
        Rationale: regression test for step 1b — without the unit rename the col_ori
                   filter silently drops these 4 columns.
        """
        # base and inhibitor variants both present
        self.assertIn('Mean Papp A to B', self.target.columns)
        self.assertIn('Mean Papp A to B - PgP Inhibitor', self.target.columns)

    def test_number_columns_are_numeric_dtype(self):
        """
        Input    : col_target rows with Data Type 'Number' (Mean Papp A to B + variant, Efflux ratio + variant).
        Expected : those columns in the output are numeric dtype.
        Rationale: pd.to_numeric(errors='coerce') should fire on every Number column.
        """
        # base column coerced
        self.assertTrue(pd.api.types.is_numeric_dtype(self.target['Mean Papp A to B']))
        # inhibitor variant coerced
        self.assertTrue(pd.api.types.is_numeric_dtype(self.target['Mean Papp A to B - PgP Inhibitor']))

    def test_text_columns_stay_non_numeric(self):
        """
        Input    : Text-typed col_target row 'Permeability Class'.
        Expected : output column is non-numeric.
        Rationale: Text columns must not be silently coerced — would turn 'low' into NaN.
        """
        # Permeability Class is Text — must NOT have been coerced
        self.assertFalse(pd.api.types.is_numeric_dtype(self.target['Permeability Class']))

    def test_base_value_lands_in_base_column(self):
        """
        Input    : TEST-0001 no-inhibitor row has Mean Papp A to B = '10.5'.
        Expected : output row for TEST-0001 has 10.5 in 'Mean Papp A to B'.
        Rationale: locks the mask-direction (no-inhibitor rows → base columns).
        """
        t1 = self.target.loc[self.target['Molecule Name'] == 'TEST-0001'].iloc[0]
        # no-inhibitor value lands in base column after numeric coercion
        self.assertEqual(t1['Mean Papp A to B'], 10.5)

    def test_inhibitor_value_lands_in_inhibitor_column(self):
        """
        Input    : TEST-0001 with-inhibitor row has Mean Papp A to B = '25.0'.
        Expected : output row for TEST-0001 has 25.0 in 'Mean Papp A to B - PgP Inhibitor'.
        Rationale: locks the mask-direction (with-inhibitor rows → inhibitor columns).
        """
        t1 = self.target.loc[self.target['Molecule Name'] == 'TEST-0001'].iloc[0]
        # with-inhibitor value lands in inhibitor column
        self.assertEqual(t1['Mean Papp A to B - PgP Inhibitor'], 25.0)

    def test_values_not_swapped_between_compounds(self):
        """
        Input    : TEST-0002 has distinct values (5.2 base, 12.1 inhibitor).
        Expected : TEST-0002's values appear under TEST-0002, not TEST-0001.
        Rationale: catches merge-key bugs where rows get joined to the wrong compound.
        """
        t2 = self.target.loc[self.target['Molecule Name'] == 'TEST-0002'].iloc[0]
        # base value specifically for TEST-0002
        self.assertEqual(t2['Mean Papp A to B'], 5.2)
        # inhibitor value specifically for TEST-0002
        self.assertEqual(t2['Mean Papp A to B - PgP Inhibitor'], 12.1)

    def test_missing_inhibitor_row_yields_nan(self):
        """
        Input    : TEST-0003 has only a no-inhibitor row.
        Expected : base value populated, inhibitor cells NaN.
        Rationale: outer-merge must preserve compounds measured in only one condition.
        """
        t3 = self.target.loc[self.target['Molecule Name'] == 'TEST-0003'].iloc[0]
        # base value present
        self.assertEqual(t3['Mean Papp A to B'], 8.0)
        # missing inhibitor partner → NaN
        self.assertTrue(pd.isna(t3['Mean Papp A to B - PgP Inhibitor']))

    def test_text_values_flow_into_correct_cells(self):
        """
        Input    : TEST-0001 no-inh Permeability Class = 'low', with-inh = 'high'.
        Expected : 'low' in base column, 'high' in inhibitor column.
        Rationale: confirms Text columns honor the same base/inhibitor split as Number columns.
        """
        t1 = self.target.loc[self.target['Molecule Name'] == 'TEST-0001'].iloc[0]
        # base text value
        self.assertEqual(t1['Permeability Class'], 'low')
        # inhibitor text value (note lowercase 'inhibitor' suffix here)
        self.assertEqual(t1['Permeability Class - PgP inhibitor'], 'high')


# ---------- stable output schema (even when source columns are missing) ----------

class StableOutputSchemaTests(unittest.TestCase):
    """Output columns always equal id_cols + col_target['Name'], regardless of source."""

    def test_missing_source_columns_emit_nan(self):
        """
        Input    : col_ori is missing 'Permeability Class' entirely (source ori
                   doesn't carry that column).
        Expected : output still has 'Permeability Class' and 'Permeability Class - PgP inhibitor';
                   both are all-NaN.
        Rationale: stable schema — two runs with the same col_target always
                   produce CSVs with the same headers, so downstream code
                   can rely on column names existing.
        """
        col_target = _make_fake_col_target()
        # col_ori that intentionally omits 'Permeability Class'
        col_ori_partial = pd.DataFrame({
            'Name':      ['Study number', 'Mean Papp A to B', 'Efflux ratio'],
            'Data Type': ['Text',         'Number',           'Number'],
            'Unit':      [None,           '(10-6 cm/s)',      None],
            'Required':  [None] * 3,
            'Condition': [None] * 3,
        })
        ori = _make_fake_ori()
        mask = ori['MDR1-MDCK II: Run Conditions'] == 'with_inhibitor'

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            target = convert_to_target_format(ori, col_ori_partial, col_target, mask)

        # full col_target schema present (independent of what col_ori covered)
        expected = ['Molecule Name', 'Batch Molecule-Batch ID'] + list(col_target['Name'])
        self.assertEqual(list(target.columns), expected)

        # the dropped pair is all-NaN
        self.assertTrue(target['Permeability Class'].isna().all())
        self.assertTrue(target['Permeability Class - PgP inhibitor'].isna().all())


# ---------- input-validation guards ----------

class InputValidationTests(unittest.TestCase):
    """Errors raised on malformed input."""

    def test_mask_length_mismatch_raises_value_error(self):
        """
        Input    : inhibitor_mask shorter than ori_df.
        Expected : ValueError.
        Rationale: catches a class of caller bugs where the mask was built from a filtered subset.
        """
        ori = _make_fake_ori()
        # mask is one row short — silent truncation would be worse than a hard error
        bad_mask = pd.Series([False] * (len(ori) - 1))
        with self.assertRaises(ValueError):
            convert_to_target_format(
                ori, _make_fake_col_ori(), _make_fake_col_target(), bad_mask,
            )

    def test_missing_id_col_raises_value_error(self):
        """
        Input    : id_cols references a column that doesn't exist in ori (after prefix strip).
        Expected : ValueError naming the missing column.
        Rationale: fail fast rather than producing an empty wide DataFrame.
        """
        ori = _make_fake_ori()
        mask = ori['MDR1-MDCK II: Run Conditions'] == 'with_inhibitor'
        with self.assertRaises(ValueError):
            convert_to_target_format(
                ori, _make_fake_col_ori(), _make_fake_col_target(), mask,
                id_cols=('Molecule Name', 'Nonexistent ID'),
            )


# ---------- shared helper: normalize_ori_columns ----------

class NormalizeOriColumnsTests(unittest.TestCase):
    """Prefix strip + unit-suffix rename — shared by the CLI conversion and the notebook viz."""

    def test_prefix_is_stripped(self):
        """
        Input    : DataFrame with columns prefixed by 'MDR1-MDCK II: '.
        Expected : every column has the prefix removed.
        Rationale: identity-preserving rename — every consumer relies on it.
        """
        ori = pd.DataFrame({
            'Molecule Name': ['X'],
            'MDR1-MDCK II: Efflux ratio': ['1.0'],
            'MDR1-MDCK II: Permeability Class': ['low'],
        })
        col_ori = _make_fake_col_ori()
        out = normalize_ori_columns(ori, col_ori)
        # prefix should be gone on every prefixed column
        self.assertIn('Efflux ratio', out.columns)
        self.assertIn('Permeability Class', out.columns)
        # non-prefixed columns left alone
        self.assertIn('Molecule Name', out.columns)

    def test_unit_suffix_rename(self):
        """
        Input    : column 'MDR1-MDCK II: Mean Papp A to B (10-6 cm/s)';
                   col_ori row Name='Mean Papp A to B', Unit='(10-6 cm/s)'.
        Expected : output column is the bare 'Mean Papp A to B'.
        Rationale: locks the unit-rename that lets unit-bearing CDD columns
                   line up with col_ori's separate Name/Unit schema.
        """
        ori = pd.DataFrame({'MDR1-MDCK II: Mean Papp A to B (10-6 cm/s)': ['10.5']})
        col_ori = _make_fake_col_ori()
        out = normalize_ori_columns(ori, col_ori)
        # bare canonical name is the survivor
        self.assertIn('Mean Papp A to B', out.columns)
        # the unit-bearing variant should NOT remain in the output
        self.assertNotIn('Mean Papp A to B (10-6 cm/s)', out.columns)

    def test_does_not_mutate_input(self):
        """
        Input    : ori with prefixed column.
        Expected : input DataFrame's columns unchanged after the call.
        Rationale: callers (incl. visualize_conversion) keep referring to the
                   original ori_df after normalization; mutation would surprise them.
        """
        ori = pd.DataFrame({'MDR1-MDCK II: Efflux ratio': ['1.0']})
        before = list(ori.columns)
        _ = normalize_ori_columns(ori, _make_fake_col_ori())
        # original columns preserved exactly
        self.assertEqual(list(ori.columns), before)


# ---------- numeric coercion preserves lab notations ----------

class NumericCoercionTests(unittest.TestCase):
    """Number columns: parseable → float, unparseable strings preserved, empties → NaN."""

    def _convert_with_papp_value(self, papp_ab_str):
        """Run the pivot on a 1-compound ori where Mean Papp A to B = the given string.

        Suppresses stdout to silence the all-False mask warning — these tests
        only care about the base-column coercion, not the inhibitor side.
        """
        ori = pd.DataFrame([
            {
                'Molecule Name': 'TEST-0001',
                'Batch Molecule-Batch ID': 'TEST-0001-001',
                'MDR1-MDCK II: Run Conditions': 'no_inhibitor',
                'MDR1-MDCK II: Study number': 'S1',
                'MDR1-MDCK II: Mean Papp A to B (10-6 cm/s)': papp_ab_str,
                'MDR1-MDCK II: Efflux ratio': '1.5',
                'MDR1-MDCK II: Permeability Class': 'low',
            }
        ])
        mask = ori['MDR1-MDCK II: Run Conditions'] == 'with_inhibitor'  # all False
        with contextlib.redirect_stdout(io.StringIO()):
            return convert_to_target_format(
                ori, _make_fake_col_ori(), _make_fake_col_target(), mask,
            )

    def test_below_detection_limit_string_is_preserved(self):
        """
        Input    : Mean Papp A to B = '<0.38' (a below-detection-limit notation).
        Expected : output cell holds the literal string '<0.38', not NaN.
        Rationale: regression for the bug where pd.to_numeric(errors='coerce')
                   silently lost qualified lab values.
        """
        target = self._convert_with_papp_value('<0.38')
        v = target.loc[0, 'Mean Papp A to B']
        # value must be the original string, not NaN / not parsed
        self.assertEqual(v, '<0.38')
        # and the column dtype falls back to object to accommodate the string
        self.assertEqual(target['Mean Papp A to B'].dtype, object)

    def test_all_parseable_column_stays_numeric_dtype(self):
        """
        Input    : Mean Papp A to B = '10.5' (parseable as float).
        Expected : output column dtype is numeric and the value is 10.5.
        Rationale: don't regress the all-parseable case — preserves downstream math.
        """
        target = self._convert_with_papp_value('10.5')
        # parseable value becomes a float
        self.assertEqual(target.loc[0, 'Mean Papp A to B'], 10.5)
        # dtype stays numeric (no fallback to object needed)
        self.assertTrue(pd.api.types.is_numeric_dtype(target['Mean Papp A to B']))

    def test_empty_string_becomes_nan(self):
        """
        Input    : Mean Papp A to B = '' (empty cell, not a qualified value).
        Expected : output cell is NaN.
        Rationale: empties are missing data, not lab notations — they shouldn't
                   be preserved as the literal empty string.
        """
        target = self._convert_with_papp_value('')
        # truly empty cell → NaN, not ''
        self.assertTrue(pd.isna(target.loc[0, 'Mean Papp A to B']))


# ---------- mask distribution warnings ----------

class MaskDistributionWarningTests(unittest.TestCase):
    """Warn loudly when the inhibitor mask is degenerate (all True or all False).

    A typo like 'inhinitor' vs 'inhibitor' in the caller's `.str.contains(...)`
    expression silently yields an all-False mask; without these warnings, the
    only symptom is NaN-filled inhibitor columns far downstream.
    """

    def _run_and_capture(self, mask):
        """Call the conversion and return whatever it printed to stdout."""
        ori = _make_fake_ori()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            convert_to_target_format(
                ori, _make_fake_col_ori(), _make_fake_col_target(), mask,
            )
        return buf.getvalue()

    def test_all_false_mask_emits_warning(self):
        """
        Input    : inhibitor_mask = Series of all False (mimics 'inhinitor' typo).
        Expected : stdout contains 'all False' and the True/total counts.
        Rationale: classic silent-failure mode — needs a loud warning at the source.
        """
        mask = pd.Series([False] * len(_make_fake_ori()))
        out = self._run_and_capture(mask)
        # warning text must mention the all-False state
        self.assertIn('all False', out)
        # and the mask counts must appear so the user can confirm the diagnosis
        self.assertIn('mask True=0', out)

    def test_all_true_mask_emits_warning(self):
        """
        Input    : inhibitor_mask = Series of all True.
        Expected : stdout contains 'all True' and the True/total counts.
        Rationale: symmetric guard — wrong column or inverted predicate.
        """
        mask = pd.Series([True] * len(_make_fake_ori()))
        out = self._run_and_capture(mask)
        # warning text must mention the all-True state
        self.assertIn('all True', out)
        # and the counts (5 True out of 5 total in the fake fixture)
        self.assertIn(f'mask True={len(_make_fake_ori())}', out)

    def test_balanced_mask_emits_no_distribution_warning(self):
        """
        Input    : mixed mask (some True, some False) from the standard fixture.
        Expected : neither 'all False' nor 'all True' appears in stdout.
        Rationale: don't cry wolf — the warning must stay silent in the normal case.
        """
        ori = _make_fake_ori()
        mask = ori['MDR1-MDCK II: Run Conditions'] == 'with_inhibitor'
        out = self._run_and_capture(mask)
        # neither degenerate-mask warning fires
        self.assertNotIn('all False', out)
        self.assertNotIn('all True', out)


# ---------- column-equivalence guard ----------

class CheckColumnsMatchTests(unittest.TestCase):
    """check_columns_match — strict name+order equality between two column lists."""

    def _capture(self, fn, *a, **kw):
        """Run fn under stdout capture and return (result, captured_text)."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = fn(*a, **kw)
        return result, buf.getvalue()

    def test_identical_lists_return_true_and_no_diff(self):
        """
        Input    : two identical column lists.
        Expected : returns True; stdout reports identical_and_in_order=True
                   and prints no diff lines.
        Rationale: happy-path baseline.
        """
        cols = ['a', 'b', 'c']
        result, out = self._capture(check_columns_match, cols, cols)
        # match returns True
        self.assertTrue(result)
        # success line includes the True marker
        self.assertIn('identical_and_in_order: True', out)
        # no diff sections were printed
        self.assertNotIn('only in OLD', out)
        self.assertNotIn('only in NEW', out)

    def test_extra_column_in_new_returns_false_and_lists_it(self):
        """
        Input    : new_cols has one column the old doesn't.
        Expected : returns False; diff names the extra column on the NEW side.
        Rationale: catches the most common drift — a new schema gained a field.
        """
        old = ['a', 'b']
        new = ['a', 'b', 'c']
        result, out = self._capture(check_columns_match, old, new)
        # match is False
        self.assertFalse(result)
        # diff identifies the new-only column
        self.assertIn("only in NEW (1): ['c']", out)
        self.assertIn('only in OLD (0):', out)

    def test_missing_column_in_new_returns_false_and_lists_it(self):
        """
        Input    : new_cols dropped one column the old has.
        Expected : returns False; diff names the missing column on the OLD side.
        Rationale: catches data loss between runs.
        """
        old = ['a', 'b', 'c']
        new = ['a', 'b']
        result, out = self._capture(check_columns_match, old, new)
        # match is False
        self.assertFalse(result)
        # diff identifies the old-only column
        self.assertIn("only in OLD (1): ['c']", out)

    def test_reordered_shared_columns_returns_false_with_order_note(self):
        """
        Input    : same column set, different order.
        Expected : returns False; diff says 'order of shared columns differs'.
        Rationale: catches reordering bugs that would break positional concat.
        """
        old = ['a', 'b', 'c']
        new = ['c', 'b', 'a']
        result, out = self._capture(check_columns_match, old, new)
        # match is False
        self.assertFalse(result)
        # order-mismatch hint is surfaced
        self.assertIn('order of shared columns differs', out)


# ---------- read_xlsx_preserving_qualifiers ----------

class ReadXlsxPreservingQualifiersTests(unittest.TestCase):
    """Recover '<x' / '>x' display-formatted values from xlsx cells."""

    def _make_xlsx(self, dirpath):
        """Build a tiny xlsx with one '\\< 0.000' formatted cell, one plain float,
        and one plain text cell. Returns the file path."""
        import openpyxl
        from openpyxl.styles import NamedStyle  # noqa: F401 — not used but imports openpyxl side-effects
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Upload'
        ws.append(['Compound', 'Mean Papp'])
        # Row 2: qualifier-formatted cell
        ws.append(['TEST-0001', 0.384])
        ws.cell(row=2, column=2).number_format = r'\<\ 0.000'
        # Row 3: plain numeric cell
        ws.append(['TEST-0002', 5.5])
        # Row 4: plain text cell
        ws.append(['TEST-0003', 'NQ'])
        path = f'{dirpath}/qualifiers.xlsx'
        wb.save(path)
        return path

    def test_qualifier_cell_becomes_string(self):
        """
        Input    : xlsx cell value=0.384, format='\\< 0.000'.
        Expected : column value is the string '< 0.384'.
        Rationale: regression test for the exact bug in the Wuxi xlsx
                   where '<' was hidden in Excel format and lost on read.
        """
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = self._make_xlsx(d)
            df = read_xlsx_preserving_qualifiers(path, 'Upload')
        # qualifier-formatted cell came back as the displayed string
        self.assertEqual(df.iloc[0]['Mean Papp'], '< 0.384')

    def test_plain_numeric_cell_unchanged(self):
        """
        Input    : xlsx cell value=5.5, format='General'.
        Expected : column value is the float 5.5.
        Rationale: don't disturb cells that didn't have a qualifier format.
        """
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = self._make_xlsx(d)
            df = read_xlsx_preserving_qualifiers(path, 'Upload')
        # plain numeric cell passes through unchanged
        self.assertEqual(df.iloc[1]['Mean Papp'], 5.5)

    def test_plain_text_cell_unchanged(self):
        """
        Input    : xlsx cell value='NQ' (text), no special format.
        Expected : column value is the string 'NQ'.
        Rationale: existing text cells must not be re-interpreted.
        """
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = self._make_xlsx(d)
            df = read_xlsx_preserving_qualifiers(path, 'Upload')
        # text cell passes through unchanged
        self.assertEqual(df.iloc[2]['Mean Papp'], 'NQ')


# ---------- validate_pivoted_output ----------

class ValidatePivotedOutputTests(unittest.TestCase):
    """Run the validate_pivoted_output check suite on synthetic small DataFrames."""

    def _good_df(self):
        """A small wide-format DataFrame that should pass every check."""
        return pd.DataFrame({
            'Molecule Name':                    ['SRB-0000001', 'SRB-0000002'],
            'Batch Molecule-Batch ID':          ['SRB-0000001-001', 'SRB-0000002-001'],
            'Mean Papp A to B':                 [10.0, 5.0],
            'Mean Papp B to A':                 [20.0, 10.0],
            'Efflux ratio':                     [2.0, 2.0],
            'Mean Papp A to B - PgP Inhibitor': [4.0, 2.0],
            'Mean Papp B to A - PgP inhibitor': [4.0, 2.0],
            'Efflux ratio - PgP inhibitor':     [1.0, 1.0],
        })

    def _capture(self, fn, *a, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            r = fn(*a, **kw)
        return r, buf.getvalue()

    def test_passes_on_clean_input(self):
        """
        Input    : well-formed ids, batch ids prefixed correctly, consistent efflux.
        Expected : returns True; final line says 'PASS'.
        Rationale: confirms no check spuriously fires on good data.
        """
        result, out = self._capture(validate_pivoted_output, self._good_df())
        # all checks pass
        self.assertTrue(result)
        self.assertIn('PASS', out)

    def test_flags_bad_molecule_name(self):
        """
        Input    : Molecule Name 'NOT-AN-ID' (doesn't match SRB-\\d{7}).
        Expected : returns False; the relevant check shows 'FAIL'.
        Rationale: id-format regression — exactly the class of bug the user
                   asked to catch.
        """
        df = self._good_df()
        df.loc[0, 'Molecule Name'] = 'NOT-AN-ID'
        result, out = self._capture(validate_pivoted_output, df)
        # whole suite fails
        self.assertFalse(result)
        # specifically the molecule-name check fired
        self.assertIn('Molecule Name matches', out)
        self.assertIn('FAIL', out)

    def test_flags_batch_id_prefix_mismatch(self):
        """
        Input    : Batch ID 'SRB-9999999-001' for compound 'SRB-0000001'.
        Expected : returns False; the prefix-check fails.
        Rationale: direct analog of the Wuxi oversight — batch id detached
                   from the compound.
        """
        df = self._good_df()
        df.loc[0, 'Batch Molecule-Batch ID'] = 'SRB-9999999-001'
        result, out = self._capture(validate_pivoted_output, df)
        # whole suite fails
        self.assertFalse(result)
        # specifically the prefix check fired
        self.assertIn('Batch Molecule-Batch ID starts with', out)

    def test_flags_efflux_ratio_inconsistency(self):
        """
        Input    : Efflux ratio is 99 (wildly wrong vs Papp B→A / Papp A→B = 2).
        Expected : returns False; the efflux-consistency check fails.
        Rationale: catches transposed columns or formula errors.
        """
        df = self._good_df()
        df.loc[0, 'Efflux ratio'] = 99.0
        result, out = self._capture(validate_pivoted_output, df)
        # whole suite fails
        self.assertFalse(result)
        # specifically the efflux ratio check fired
        self.assertIn('Efflux ratio', out)

    def test_flags_duplicate_compound(self):
        """
        Input    : same (Molecule Name, Batch Molecule-Batch ID) on two rows.
        Expected : returns False; uniqueness check fails.
        Rationale: catches accidental wide-format dupes.
        """
        df = self._good_df()
        df.loc[1, 'Molecule Name'] = df.loc[0, 'Molecule Name']
        df.loc[1, 'Batch Molecule-Batch ID'] = df.loc[0, 'Batch Molecule-Batch ID']
        result, out = self._capture(validate_pivoted_output, df)
        # whole suite fails
        self.assertFalse(result)
        # specifically the uniqueness check fired
        self.assertIn('Unique', out)


class NormalizeSpeciesTests(unittest.TestCase):
    """convert_upload.normalize_species — map raw WuXi Species cells (e.g. 'FBS')
    onto the `species:` value the protocol blocks route on (e.g. '10%FBS').
    Synthetic ids only."""

    HEADER = ['Molecule-Batch ID', 'Study number', 'species', '%Unbound']
    ALIASES = {'FBS': '10%FBS'}

    def _rows(self, *species):
        return [['TEST-0000001-001', 'STU-1', sp, 1.0] for sp in species]

    def test_renames_fbs(self):
        """'FBS' becomes '10%FBS' so it routes to the 10% FBS protocol."""
        out = normalize_species(self.HEADER, self._rows('FBS'), self.ALIASES)
        # the species cell now carries the routing value
        self.assertEqual(out[0][2], '10%FBS')

    def test_match_ignores_case_and_spaces(self):
        """' fbs ' still matches; WuXi spacing/case is not reliable."""
        out = normalize_species(self.HEADER, self._rows(' fbs '), self.ALIASES)
        # normalised despite the stray spaces and lower case
        self.assertEqual(out[0][2], '10%FBS')

    def test_leaves_other_species_alone(self):
        """Mouse/Human/Rat are already correct and must not change."""
        out = normalize_species(self.HEADER, self._rows('Mouse', 'Human', 'Rat'), self.ALIASES)
        # every non-aliased species passes through untouched
        self.assertEqual([r[2] for r in out], ['Mouse', 'Human', 'Rat'])

    def test_already_correct_value_is_kept(self):
        """A file that already says '10%FBS' stays '10%FBS'."""
        out = normalize_species(self.HEADER, self._rows('10%FBS'), self.ALIASES)
        # idempotent
        self.assertEqual(out[0][2], '10%FBS')

    def test_does_not_mutate_caller_rows(self):
        """The caller's list must survive unchanged."""
        rows = self._rows('FBS')
        normalize_species(self.HEADER, rows, self.ALIASES)
        # original row still holds the raw value
        self.assertEqual(rows[0][2], 'FBS')

    def test_no_species_column_is_a_no_op(self):
        """A LogD file has no species column; rows return untouched."""
        header = ['Molecule-Batch ID', 'Study number']
        rows = [['TEST-0000001-001', 'STU-1']]
        # same object back, nothing to do
        self.assertIs(normalize_species(header, rows, self.ALIASES), rows)

    def test_empty_alias_map_is_a_no_op(self):
        """No `species_aliases:` in config must not break the import."""
        rows = self._rows('FBS')
        # returns the rows unchanged when the map is empty or None
        self.assertIs(normalize_species(self.HEADER, rows, None), rows)

    def test_split_routes_renamed_rows(self):
        """After the rename, split_species yields a '10%FBS' unit, not 'FBS'."""
        rows = normalize_species(self.HEADER, self._rows('FBS', 'Mouse'), self.ALIASES)
        units = dict(split_species(self.HEADER, rows))
        # the unit key now matches the config `species:` value
        self.assertEqual(sorted(units), ['10%FBS', 'Mouse'])



class SpeciesAliasMapTests(unittest.TestCase):
    """convert_upload.species_alias_map — fold each protocol's own `species:` value
    and the `species_aliases:` short forms into one lookup, so case differences and
    CRO spellings collapse onto one canonical value per protocol."""

    CONFIG = {
        'protocols': {
            125963: {'species': 'Mouse'},
            135299: {'species': 'Human'},
            135303: {'species': '10%FBS'},
            85979: {},                      # no species (LogD) — must be skipped
        },
        'species_aliases': {'FBS': '10%FBS'},
    }
    HEADER = ['Molecule-Batch ID', 'species', '%Unbound']

    def _rows(self, *species):
        return [['TEST-0000001-001', sp, 1.0] for sp in species]

    def test_own_species_values_are_canonical(self):
        """Each block's `species:` maps to itself, keyed lowercase."""
        m = species_alias_map(self.CONFIG)
        # the config value is both the key (lowercased) and the canonical result
        self.assertEqual(m['mouse'], 'Mouse')

    def test_blocks_without_species_are_skipped(self):
        """LogD has no `species:`, so it contributes no entry."""
        m = species_alias_map(self.CONFIG)
        # only the three species-bearing blocks plus the one alias
        self.assertEqual(sorted(m), ['10%fbs', 'fbs', 'human', 'mouse'])

    def test_alias_layers_on_top(self):
        """`species_aliases:` adds the CRO short form."""
        m = species_alias_map(self.CONFIG)
        # FBS resolves to the canonical 10%FBS
        self.assertEqual(m['fbs'], '10%FBS')

    def test_lowercase_species_merges_with_canonical(self):
        """A file writing both 'mouse' and 'Mouse' must yield ONE unit."""
        rows = normalize_species(self.HEADER, self._rows('mouse', 'Mouse'),
                                 species_alias_map(self.CONFIG))
        # both spellings collapse to the canonical 'Mouse'
        self.assertEqual([r[1] for r in rows], ['Mouse', 'Mouse'])

    def test_fbs_and_10pct_fbs_merge_into_one_unit(self):
        """'FBS' and '10%FBS' must land in a single split unit."""
        rows = normalize_species(self.HEADER, self._rows('FBS', '10%FBS'),
                                 species_alias_map(self.CONFIG))
        units = dict(split_species(self.HEADER, rows))
        # one key, holding both rows
        self.assertEqual(list(units), ['10%FBS'])
        self.assertEqual(len(units['10%FBS']), 2)

    def test_inner_spaces_are_ignored(self):
        """'10% FBS' (the CDD protocol's own spelling) must match '10%FBS'."""
        rows = normalize_species(self.HEADER, self._rows('10% FBS', '10 % fbs'),
                                 species_alias_map(self.CONFIG))
        # inner spacing and case are both irrelevant to routing
        self.assertEqual([r[1] for r in rows], ['10%FBS', '10%FBS'])

    def test_unknown_species_passes_through(self):
        """An unrecognised species is left alone, so it shows up for manual review."""
        rows = normalize_species(self.HEADER, self._rows('Hamster'),
                                 species_alias_map(self.CONFIG))
        # untouched, rather than silently dropped or mis-routed
        self.assertEqual(rows[0][1], 'Hamster')



class ApplyCorrectionsTests(unittest.TestCase):
    """convert_upload.apply_corrections — config-driven NA fills + decimal rounding, so a
    RAW CRO file imports the same as a hand-corrected one. Synthetic ids only."""

    BLOCK = {'corrections': {'fill_na': {'%Unbound': 0, '%Bound': 100},
                             'round_to': {1: ['%Unbound', '%Bound', '%Remaining']}}}
    HEADER = ['Molecule-Batch ID', '%Unbound', '%Bound', '%Remaining', 'Comment']

    def _rows(self, *vals):
        return [['TEST-0000001-001', *v] for v in vals]

    def test_fills_na_unbound_with_zero(self):
        """An empty %Unbound becomes 0, per config."""
        out, _ = apply_corrections(self.HEADER, self._rows(['', 50.0, 90.0, '']), self.BLOCK)
        # blank cell replaced by the configured fill
        self.assertEqual(out[0][1], 0)

    def test_fills_na_bound_with_hundred(self):
        """A literal 'NA' in %Bound becomes 100."""
        out, _ = apply_corrections(self.HEADER, self._rows([1.0, 'NA', 90.0, '']), self.BLOCK)
        # 'NA' counts as not-available, not as text to keep
        self.assertEqual(out[0][2], 100)

    def test_rounds_to_one_decimal(self):
        """Values are rounded to the configured number of decimals."""
        out, _ = apply_corrections(self.HEADER, self._rows([1.2345, 98.7654, 95.4321, '']), self.BLOCK)
        # all three configured columns rounded to 1 dp
        self.assertEqual([out[0][1], out[0][2], out[0][3]], [1.2, 98.8, 95.4])

    def test_keeps_qualifier_when_rounding(self):
        """A '<'/'>' qualified value keeps its qualifier."""
        out, _ = apply_corrections(self.HEADER, self._rows(['<0.567', 99.0, 90.0, '']), self.BLOCK)
        # qualifier preserved, number rounded
        self.assertEqual(out[0][1], '< 0.6')

    def test_remaining_na_is_left_alone(self):
        """%Remaining has no fill rule, so an NA stays NA (only rounding applies)."""
        out, _ = apply_corrections(self.HEADER, self._rows([1.0, 99.0, 'NA', '']), self.BLOCK)
        # not filled, because config lists no fill_na for %Remaining
        self.assertEqual(out[0][3], 'NA')

    def test_text_columns_untouched(self):
        """Columns outside the rules are never modified."""
        out, _ = apply_corrections(self.HEADER, self._rows([1.0, 99.0, 90.0, 'keep me']), self.BLOCK)
        # the Comment column passes through verbatim
        self.assertEqual(out[0][4], 'keep me')

    def test_does_not_mutate_caller_rows(self):
        """The caller's rows must survive unchanged."""
        rows = self._rows(['', 50.0, 90.0, ''])
        apply_corrections(self.HEADER, rows, self.BLOCK)
        # original still blank
        self.assertEqual(rows[0][1], '')

    def test_no_corrections_block_is_a_no_op(self):
        """A protocol without `corrections:` (e.g. LogD) is returned untouched."""
        rows = self._rows(['', 50.0, 90.0, ''])
        out, summary = apply_corrections(self.HEADER, rows, {})
        # same object back, empty summary
        self.assertIs(out, rows)
        self.assertEqual(summary, {})

    def test_missing_column_is_skipped(self):
        """A rule naming a column the file lacks must not raise."""
        header = ['Molecule-Batch ID', '%Unbound']
        out, _ = apply_corrections(header, [['TEST-0000001-001', '']], self.BLOCK)
        # %Bound/%Remaining absent -> skipped silently, %Unbound still filled
        self.assertEqual(out[0][1], 0)

    def test_summary_counts_what_changed(self):
        """The summary reports per-column counts for logging."""
        _, summary = apply_corrections(self.HEADER,
                                       self._rows(['', 'NA', 1.234, ''], ['', 50.0, 2.0, '']),
                                       self.BLOCK)
        # two blank %Unbound cells were filled
        self.assertEqual(summary.get('%Unbound: NA->0'), 2)



class GraphNotificationTests(unittest.TestCase):
    """notify._send_graph — Microsoft Graph app-only send. M365 disables SMTP basic
    auth, so this is the supported transport. Fully stubbed: no network, no secrets."""

    N = {'transport': 'graph', 'recipient': 'a@example.com', 'sender': 'auto@example.com',
         'tenant_id': 'TENANT', 'client_id': 'CLIENT', 'client_secret_file': '/nonexistent'}

    def _stub(self, token_ok=True, send_status=202):
        """Fake `requests` capturing what would be sent."""
        calls = {}
        class R:
            def __init__(s, ok, status, payload=None):
                s.ok, s.status_code, s._p, s.text = ok, status, payload or {}, ''
            def json(s): return s._p
        class Fake:
            @staticmethod
            def post(url, data=None, headers=None, json=None, timeout=None):
                calls.setdefault('urls', []).append(url)
                if 'login.microsoftonline.com' in url:
                    calls['token_data'] = data
                    return R(token_ok, 200 if token_ok else 401, {'access_token': 'TOK'})
                calls['headers'], calls['payload'] = headers, json
                return R(send_status == 202, send_status)
        return Fake, calls

    def _run(self, subject='S', body='B', html=None, **kw):
        import notify
        fake, calls = self._stub(**kw)
        real = sys.modules.get('requests')
        sys.modules['requests'] = fake
        notify._secret = lambda *a, **k: 'SECRET'          # stub the on-disk secret
        try:
            return notify._send_graph(self.N, subject, body, html), calls
        finally:
            if real is not None: sys.modules['requests'] = real
            else: sys.modules.pop('requests', None)

    def test_returns_true_on_202(self):
        """Graph answers 202 Accepted on a successful sendMail."""
        ok, _ = self._run()
        # 202 is success for sendMail (no body returned)
        self.assertTrue(ok)

    def test_posts_to_the_sender_mailbox(self):
        """The send URL addresses the configured sender mailbox."""
        _, calls = self._run()
        # app-only sends AS a named mailbox
        self.assertIn('https://graph.microsoft.com/v1.0/users/auto@example.com/sendMail', calls['urls'])

    def test_uses_client_credentials_grant(self):
        """Token request is the app-only client-credentials flow, not a user login."""
        _, calls = self._run()
        # no user sign-in, hence no MFA prompt
        self.assertEqual(calls['token_data']['grant_type'], 'client_credentials')
        self.assertEqual(calls['token_data']['scope'], 'https://graph.microsoft.com/.default')

    def test_sends_bearer_token(self):
        """The access token is presented as a Bearer header."""
        _, calls = self._run()
        # token from the first call is reused on the send
        self.assertEqual(calls['headers']['Authorization'], 'Bearer TOK')

    def test_prefers_html_body(self):
        """Graph carries one body part, so the HTML rendering wins when present."""
        _, calls = self._run(html='<b>x</b>')
        b = calls['payload']['message']['body']
        # HTML chosen over the plain-text alternative
        self.assertEqual(b['contentType'], 'HTML')
        self.assertEqual(b['content'], '<b>x</b>')

    def test_falls_back_to_text(self):
        """Without HTML the plain body is sent as Text."""
        _, calls = self._run()
        # plain text when no HTML rendering was built
        self.assertEqual(calls['payload']['message']['body']['contentType'], 'Text')

    def test_splits_multiple_recipients(self):
        """A comma-separated recipient list becomes several toRecipients entries."""
        import notify
        fake, calls = self._stub()
        real = sys.modules.get('requests'); sys.modules['requests'] = fake
        notify._secret = lambda *a, **k: 'SECRET'
        try:
            notify._send_graph({**self.N, 'recipient': 'a@x.com, b@x.com'}, 'S', 'B')
        finally:
            if real is not None: sys.modules['requests'] = real
            else: sys.modules.pop('requests', None)
        got = [r['emailAddress']['address'] for r in calls['payload']['message']['toRecipients']]
        # both addresses, trimmed
        self.assertEqual(got, ['a@x.com', 'b@x.com'])

    def test_returns_false_on_send_error(self):
        """A non-202 response fails softly — notifications never break an import."""
        ok, _ = self._run(send_status=403)
        # False, not an exception
        self.assertFalse(ok)

    def test_returns_false_when_token_fails(self):
        """A rejected token request fails softly too."""
        ok, _ = self._run(token_ok=False)
        # e.g. admin consent not granted yet
        self.assertFalse(ok)



class ApplyGlobalIgnoresTests(unittest.TestCase):
    """convert_upload.apply_global_ignores — the top-level `ignore_columns:` list is
    folded into every protocol's own `ignore:` at config load, so a column the CRO
    adds to every report stops blocking validation without being copied per block."""

    def test_global_column_is_added_to_every_block(self):
        """Each protocol gains the global column alongside its own ignores."""
        cfg = {
            "ignore_columns": ["Compound ID"],
            "protocols": {1: {"ignore": ["Run Lab"]}, 2: {"ignore": ["Molecule Name"]}},
        }
        apply_global_ignores(cfg)
        # every block keeps its own entries and gains the global one
        self.assertEqual(cfg["protocols"][1]["ignore"], ["Run Lab", "Compound ID"])
        self.assertEqual(cfg["protocols"][2]["ignore"], ["Molecule Name", "Compound ID"])

    def test_block_without_ignore_key_gets_one(self):
        """A block with no `ignore:` still receives the global columns."""
        cfg = {"ignore_columns": ["Compound ID"], "protocols": {1: {"readouts": {}}}}
        apply_global_ignores(cfg)
        # the key is created rather than skipped
        self.assertEqual(cfg["protocols"][1]["ignore"], ["Compound ID"])

    def test_no_duplicate_when_block_already_lists_it(self):
        """A column named both globally and per block appears exactly once."""
        cfg = {"ignore_columns": ["Compound ID"], "protocols": {1: {"ignore": ["Compound  ID"]}}}
        apply_global_ignores(cfg)
        # whitespace-insensitive match, so the block's own spelling is kept alone
        self.assertEqual(cfg["protocols"][1]["ignore"], ["Compound  ID"])

    def test_missing_or_empty_global_list_is_a_noop(self):
        """Config without `ignore_columns:` is returned untouched."""
        cfg = {"protocols": {1: {"ignore": ["Run Lab"]}}}
        apply_global_ignores(cfg)
        # nothing added when there is no global list
        self.assertEqual(cfg["protocols"][1]["ignore"], ["Run Lab"])

    def test_global_ignore_unblocks_mapping(self):
        """The folded column counts as ignored, not unmapped, so `ok` becomes True."""
        cfg = {
            "ignore_columns": ["Compound ID"],
            "protocols": {1: {"identifiers": {"batch_id": "Molecule-Batch ID"},
                              "readouts": {"LogD": 1}}},
        }
        block = cfg["protocols"][1]
        header = ["Compound ID", "Molecule-Batch ID", "LogD"]
        # before folding, the extra column blocks the gate
        self.assertFalse(evaluate_mapping(header, block)["ok"])
        apply_global_ignores(cfg)
        res = evaluate_mapping(header, block)
        # after folding it is reported as ignored and the gate opens
        self.assertTrue(res["ok"])
        self.assertEqual(res["ignored"], ["Compound ID"])
        self.assertEqual(res["unmapped"], [])


class GroupNameTests(unittest.TestCase):
    """detect_protocol._group_name — label a species group from what the tied protocol
    names share, so a hepatocyte file is not labelled 'Microsomal stability'."""

    def test_shared_prefix_becomes_the_label(self):
        """Names sharing 'Microsomal stability species' yield that assay's label."""
        tied = [{"name": "Microsomal stability species dog"},
                {"name": "Microsomal stability species human"}]
        # the trailing 'species' word is stripped, the assay name kept
        self.assertEqual(_group_name(tied), "Microsomal stability (species split)")

    def test_a_different_assay_gets_its_own_label(self):
        """Hepatocyte protocols must not inherit the microsomal label."""
        tied = [{"name": "Hepatocyte stability species dog"},
                {"name": "Hepatocyte stability species monkey"}]
        # proves the label follows the data, not a hard-coded string
        self.assertEqual(_group_name(tied), "Hepatocyte stability (species split)")

    def test_prefix_is_cut_at_a_whole_word(self):
        """'Ppb UC (mouse)' vs 'ppb UC (Human)' share only 'pp' — too little to name."""
        tied = [{"name": "ppp UC (mouse)"}, {"name": "ppb UC (Human)"}]
        # a mid-word fragment is rejected in favour of the generic label
        self.assertEqual(_group_name(tied), "Species split")

    def test_missing_names_fall_back(self):
        """Blocks with no name still produce a usable label instead of raising."""
        tied = [{"name": None}, {"name": None}]
        # None is tolerated and the generic label is returned
        self.assertEqual(_group_name(tied), "Species split")


def _mpk_workbook(path, species="Male BALB/c Mouse, Fed",
                  forms=("0.2 mg/mL in vehicle", None, "1 mg/mL in vehicle", None), concs=(0.2, 0.2, 1, 1)):
    """Write a 2-analyte cassette MPK report with the real report layout and fake TEST- ids.
    `forms` are the 4 group formulation cells (None = merged); `concs` the 4 Dose-tab concentrations."""
    import openpyxl
    from datetime import datetime
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PK Report"
    head = {8: ("Study No.", ["STUDY-1"]), 9: ("Species", [species]),
            10: ("Administered compound", ["TEST-0000001", "TEST-0000002", "TEST-0000001", "TEST-0000002", "PK Calculation Settings"]),
            11: ("Study Group", ["IV bolus1", "IV bolus1", "PO2", "PO2", "Program"]),
            12: ("Nominal dose (mg/kg)", [1, 1, 5, 5, "Model"]),
            14: ("Formulation", list(forms)),
            15: ("In-life start date", [datetime(2026, 10, 1)]),
            19: ("Analyte compound", ["TEST-0000001", "TEST-0000002", None, None, "Calculated by"]),
            20: ("Batch No.", ["TEST-0000001-001", "TEST-0000002-001"])}
    for r, (label, vals) in head.items():
        ws.cell(r, 2, label)
        for i, v in enumerate(vals):
            ws.cell(r, 3 + i, v)
    for top, cpd, iv, po in ((22, "TEST-0000001", [100, 2.5, 300, "--"], [50, "ND", 150, 50]),
                             (32, "TEST-0000002", [80, 3.0, 200, "--"], [40, 4.0, 120, 30])):
        ws.cell(top, 2, f"Pharmacokinetics of {cpd} (ng/mL)"); ws.cell(top + 1, 2, cpd)
        ws.cell(top + 2, 2, "IV bolus1"); ws.cell(top + 2, 10, "PO2")
        for c, m in ((2, 6), (10, 14)):
            ws.cell(top + 3, c, "PK Parameters"); ws.cell(top + 3, m, "Mean")
        for i, (a, b) in enumerate(zip(["C0 (ng/mL)", "T1/2 (h)", "AUC0-last (ng.h/mL)", "Rsq_adj"],
                                       ["Cmax (ng/mL)", "T1/2 (h)", "AUC0-last (ng.h/mL)", "Bioavailability (%)a"])):
            ws.cell(top + 4 + i, 2, a); ws.cell(top + 4 + i, 6, iv[i])
            ws.cell(top + 4 + i, 10, b); ws.cell(top + 4 + i, 14, po[i])
    d = wb.create_sheet("Dose")
    d.append(["Group No.", "Dose Route", "Test Article", "Nominal Conc. (mg/mL)"])
    for (g, cpd), conc in zip(((1, "TEST-0000001"), (1, "TEST-0000002"), (2, "TEST-0000001"), (2, "TEST-0000002")), concs):
        d.append([g, "[Pre]IV bolus" if g == 1 else "[Pre]PO", cpd, conc])
    wb.save(path)


class MpkToUploadTests(unittest.TestCase):
    """mpk_to_upload.report_rows — build one upload row per (analyte, group) from a WuXi
    MPK report with no Upload tab, using the real `report:` map of protocol 137872."""

    @classmethod
    def setUpClass(cls):
        import tempfile, import_to_protocol as itp
        cls.protos = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"]
        cls.block = {k: v for k, v in cls.protos[137872].items() if k != "route"}
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = Path(cls.dir.name) / "mpk.xlsx"
        _mpk_workbook(cls.path)
        cls.header, rows, cls.blanked, cls.conflicts = mpk.report_rows(cls.path, cls.block)
        cls.rows = [dict(zip(cls.header, r)) for r in rows]
        cls.by = {(r["Molecule-Batch ID"], r["Route"]): r for r in cls.rows}

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_one_row_per_analyte_and_route(self):
        """2 analytes x (IV, PO) give 4 rows keyed on the r20 batch id and the group name minus its number."""
        # every (batch, route) pair appears exactly once
        self.assertEqual(sorted(self.by), [("TEST-0000001-001", "IV bolus"), ("TEST-0000001-001", "PO"),
                                           ("TEST-0000002-001", "IV bolus"), ("TEST-0000002-001", "PO")])

    def test_header_is_identifier_plus_config_readouts(self):
        """The CSV columns are the identifier, then the block's readouts in config order."""
        # column order is the contract handed to WuXi
        self.assertEqual(self.header, ["Molecule-Batch ID"] + list(self.block["readouts"]))

    def test_mean_column_is_read_by_label(self):
        """IV and PO params come from each side's Mean column, matched by row label."""
        iv, po = self.by[("TEST-0000001-001", "IV bolus")], self.by[("TEST-0000001-001", "PO")]
        # IV-only params on the IV row, PO-only on the PO row
        self.assertEqual((iv["C0 (ng/mL)"], iv["AUC(last) (ng.h/mL)"]), (100, 300))
        self.assertEqual((po["Cmax (ng/mL)"], po["Bioavailability (%)"]), (50, 50))
        # an IV row carries no PO-only value and vice versa
        self.assertEqual((iv["Cmax (ng/mL)"], po["C0 (ng/mL)"]), ("", ""))

    def test_nd_is_blanked_and_counted(self):
        """'ND' in a numeric field is written blank and counted, since CDD rejects text in a Number readout."""
        # the PO T1/2 of the first analyte was 'ND'
        self.assertEqual(self.by[("TEST-0000001-001", "PO")]["T1/2 (hr)"], "")
        self.assertEqual(dict(self.blanked["T1/2 (hr)"]), {"ND": 1})

    def test_unmapped_label_is_ignored(self):
        """A params row whose label is not in the map ('Rsq_adj' = '--') neither errors nor lands anywhere."""
        # no blank count is charged to a field for an unmapped row
        self.assertNotIn("--", {tok for c in self.blanked.values() for tok in c})

    def test_report_kind_tells_cassette_from_single(self):
        """More than one compound in a dosing group -> 'cassette'; one per group -> 'single'.
        The CLI fills only the blocks whose `dosing:` equals it (2026-11-26)."""
        import openpyxl
        single = Path(self.dir.name) / "single.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "PK Report"
        head = {"Administered compound": ["TEST-0000001", "TEST-0000001"], "Study Group": ["IV bolus1", "PO2"],
                "Nominal dose (mg/kg)": [1, 5], "Formulation": ["0.2 mg/mL in vehicle", "1 mg/mL in vehicle"]}
        for r, (label, vals) in enumerate(head.items(), 10):
            ws.cell(r, 2, label)
            for i, v in enumerate(vals):
                ws.cell(r, 3 + i, v)
        ws.cell(20, 2, "Pharmacokinetics of TEST-0000001")
        wb.save(single)
        spec = self.block["report"]
        # the 2-compound synthetic report is a cassette, the 1-compound one is single
        self.assertEqual((mpk.report_kind(self.path, spec), mpk.report_kind(single, spec)), ("cassette", "single"))

    def test_species_text_is_split(self):
        """'Male BALB/c Mouse, Fed' -> Gender / Strain / Species, with the fed state in Comment."""
        r = self.rows[0]
        # each part lands in its own readout
        self.assertEqual((r["Gender"], r["Strain"], r["Species"], r["Comment"]), ("Male", "BALB/c", "Mouse", "Fed"))

    def test_group_level_fields(self):
        """Nominal dose per column, formulation forward-filled over a merged group, ISO date, Dose-tab conc."""
        r = self.by[("TEST-0000002-001", "IV bolus")]
        # the second IV column had a blank (merged) formulation cell; the '0.2 mg/mL in' prefix is cut
        self.assertEqual(r["Formulation"], "vehicle")
        # nominal dose, date and concentration come from their own sources
        self.assertEqual((r["Dose (mg/kg)"], r["Date"], r["Concentration (mg/mL)"]), (1, "2026-10-01", 0.2))
        self.assertEqual(self.by[("TEST-0000002-001", "PO")]["Concentration (mg/mL)"], 1)

    def test_route_block_keeps_only_its_route(self):
        """The IV block (route 'IV bolus') and the PO block (route 'PO') each take only their own rows."""
        for pid, route in ((137872, "IV bolus"), (138367, "PO")):
            _, rows, _, _ = mpk.report_rows(self.path, self.protos[pid])
            ri = self.header.index("Route")
            # 2 analytes, one row each, all on this block's route
            self.assertEqual([r[ri] for r in rows], [route, route])

    def test_route_split_loses_and_duplicates_nothing(self):
        """IV rows + PO rows == the unfiltered rows, so no row is dropped or written twice."""
        both = [mpk.report_rows(self.path, self.protos[pid])[1] for pid in (137872, 138367)]
        # the two route files together are exactly the whole report
        self.assertEqual(sorted(map(tuple, both[0] + both[1])),
                         sorted(tuple(r.get(h, "") for h in self.header) for r in self.rows))

    def test_iv_and_po_share_one_report_map(self):
        """The PO block reuses the IV block's `report:` map through a YAML anchor, not a copy."""
        # one object, so a label fix applies to both routes
        self.assertIs(self.protos[137872]["report"], self.protos[138367]["report"])

    def test_formulation_holds_the_vehicle_only(self):
        """Every row's Formulation is the vehicle (the '<conc> mg/mL in' prefix is cut, operator
        request 2026-11-25); the concentration stays in its own column, and the two agree here."""
        # IV and PO texts both lose their (different) concentration prefix
        self.assertEqual({r["Formulation"] for r in self.rows}, {"vehicle"})
        # Concentration keeps the Dose-tab value per route
        self.assertEqual({(r["Route"], r["Concentration (mg/mL)"]) for r in self.rows}, {("IV bolus", 0.2), ("PO", 1)})
        # text and Dose tab agree, so no row is reported
        self.assertEqual(self.conflicts, [])

    def test_formulation_concentration_conflict_is_reported(self):
        """A Dose-tab concentration that differs from the one named in the formulation text is
        reported by row position; Concentration keeps the Dose-tab value (no silent switch)."""
        path = Path(self.dir.name) / "conflict.xlsx"
        _mpk_workbook(path, concs=(0.2, 0.5, 1, 1))
        header, rows, _, conflicts = mpk.report_rows(path, self.protos[137872])
        # the second IV row (TEST-0000002) is the one whose Dose tab says 0.5, not 0.2
        self.assertEqual(conflicts, [2])
        # its Concentration is still the Dose-tab value
        self.assertEqual(rows[1][header.index("Concentration (mg/mL)")], 0.5)

    def test_formulation_without_a_concentration_is_kept_whole(self):
        """A formulation text with no '<conc> mg/mL in' prefix is kept as written, with no conflict."""
        path = Path(self.dir.name) / "plain.xlsx"
        _mpk_workbook(path, forms=("5%DMSO in water, clear solution", None, "vehicle B", None))
        header, rows, _, conflicts = mpk.report_rows(path, self.block)
        # the text passes through unchanged, merged cells still forward-filled
        self.assertEqual([r[header.index("Formulation")] for r in rows],
                         ["5%DMSO in water, clear solution", "vehicle B"] * 2)
        # nothing to compare against, so nothing is reported
        self.assertEqual(conflicts, [])

    def test_unparseable_species_raises(self):
        """Species text that does not fit species_pattern stops the run instead of guessing."""
        bad = Path(self.dir.name) / "bad.xlsx"
        _mpk_workbook(bad, species="mouse")
        # a guess would put wrong Strain/Gender into CDD
        with self.assertRaises(ValueError):
            mpk.report_rows(bad, self.block)

    def test_report_species_reads_the_species_text(self):
        """'Male SD Rat' -> 'Rat', the mouse report -> 'Mouse', text off the pattern -> None. The CLI
        fills only the blocks of that species, so a rat report never overwrites a mouse CSV (2026-11-30)."""
        rat, bad = Path(self.dir.name) / "rat.xlsx", Path(self.dir.name) / "bad_species.xlsx"
        _mpk_workbook(rat, species="Male SD Rat")
        _mpk_workbook(bad, species="mouse")
        spec = self.block["report"]
        # one species per report, read from the study header
        self.assertEqual([mpk.report_species(p, spec) for p in (self.path, rat, bad)], ["Mouse", "Rat", None])


class SpeciesRouteSplitTests(unittest.TestCase):
    """Mouse and Rat PK protocols share every column and both split by Route, so no single key tells
    the four blocks apart. Detection then splits on Species and Route together (2026-11-30)."""

    BASE = {"identifiers": {"batch_id": "Molecule-Batch ID"}, "readouts": {"Species": 1, "Route": 2, "Cmax": 3}}
    CONFIG = {"protocols": {
        1: {**BASE, "name": "Mouse PK Single IV", "species": "Mouse", "route": "IV bolus"},
        2: {**BASE, "name": "Mouse PK Single PO", "species": "Mouse", "route": "PO"},
        3: {**BASE, "name": "Rat PK Single IV", "species": "Rat", "route": "IV bolus"},
        4: {**BASE, "name": "Rat PK Single PO", "species": "Rat", "route": "PO"},
    }}
    HEADER = ["Molecule-Batch ID", "Species", "Route", "Cmax"]

    def test_four_blocks_split_on_species_and_route(self):
        """Every (species, route) pair maps to its own protocol."""
        from detect_protocol import detect
        d = detect(self.HEADER, self.CONFIG)
        # a two-key group, not 'ambiguous' and not a colliding one-key group
        self.assertEqual((d["status"], d["split_keys"]), ("species+route_group", ["species", "route"]))
        self.assertEqual(d["split_pids"], {("Mouse", "IV bolus"): 1, ("Mouse", "PO"): 2,
                                           ("Rat", "IV bolus"): 3, ("Rat", "PO"): 4})
        # the one-key maps stay empty, so no caller reads a half answer
        self.assertEqual((d["species_pids"], d["route_pids"]), ({}, {}))

    def test_rat_rows_find_no_mouse_protocol(self):
        """With only the Mouse pair, a rat file still splits on Species + Route, so its rows map to
        no protocol and the user must pick one. A Route-only split would file them as mouse data."""
        from convert_upload import split_key, split_rows
        from detect_protocol import detect
        cfg = {"protocols": {k: self.CONFIG["protocols"][k] for k in (1, 2)}}
        d = detect(self.HEADER, cfg)
        # both keys are kept, although Route alone tells the two blocks apart
        self.assertEqual((d["status"], d["split_pids"]), ("species+route_group", {("Mouse", "IV bolus"): 1, ("Mouse", "PO"): 2}))
        pids = {tuple(map(split_key, v)): p for v, p in d["split_pids"].items()}
        units = split_rows(self.HEADER, [["A-1-001", "Rat", "IV bolus", 1]], ["species", "route"])
        # the webapp's lookup gives no protocol for (Rat, IV bolus)
        self.assertEqual([pids.get(tuple(map(split_key, v))) for v, _ in units], [None])

    def test_colliding_values_stay_ambiguous(self):
        """Two blocks with the same species AND route cannot be told apart: 'ambiguous', not a silent pick."""
        from detect_protocol import detect
        cfg = {"protocols": {1: self.CONFIG["protocols"][1],
                             5: {**self.CONFIG["protocols"][1], "name": "Mouse PK Single IV copy"}}}
        # the user picks the protocol instead of the last block read
        self.assertEqual(detect(self.HEADER, cfg)["status"], "ambiguous")

    def test_split_rows_nests_the_columns(self):
        """split_rows(['species', 'route']) gives one unit per pair; every row lands once."""
        from convert_upload import split_rows
        rows = [["A-1-001", "Rat", "IV bolus", 1], ["A-1-001", "Rat", "PO", 2], ["B-2-001", "Mouse", "PO", 3]]
        out = split_rows(self.HEADER, rows, ["species", "route"])
        # first-seen order inside each level, row counts add up to the file
        self.assertEqual([(v, len(r)) for v, r in out],
                         [(("Rat", "IV bolus"), 1), (("Rat", "PO"), 1), (("Mouse", "PO"), 1)])
        # a missing column gives None, like split_species
        self.assertIsNone(split_rows(["Molecule-Batch ID", "Route"], rows, ["species", "route"]))


class RouteSplitTests(unittest.TestCase):
    """A route split is the twin of the species split: blocks that tie on columns and carry
    `route:` form a route group, and the webapp splits rows on the Route column."""

    CONFIG = {"protocols": {
        1: {"name": "PK X IV", "route": "IV bolus", "identifiers": {"batch_id": "Molecule-Batch ID"},
            "readouts": {"Route": 1, "Cmax": 2}},
        2: {"name": "PK X PO", "route": "PO", "identifiers": {"batch_id": "Molecule-Batch ID"},
            "readouts": {"Route": 3, "Cmax": 4}},
    }}

    def test_tied_route_blocks_form_a_route_group(self):
        """Identical columns + a `route:` on each block -> 'route_group' with route -> pid."""
        from detect_protocol import detect
        d = detect(["Molecule-Batch ID", "Route", "Cmax"], self.CONFIG)
        # the tie is resolved by route, not left 'ambiguous'
        self.assertEqual(d["status"], "route_group")
        self.assertEqual(d["route_pids"], {"IV bolus": 1, "PO": 2})
        # the label names the split it is
        self.assertEqual(d["name"], "PK X (route split)")

    def test_split_on_route_column(self):
        """split_species(..., 'route') splits on a 'Route' header, case-insensitively."""
        rows = [["A-1-001", "IV bolus"], ["A-1-001", "PO"], ["B-2-001", "IV bolus"]]
        out = split_species(["Molecule-Batch ID", "Route"], rows, "route")
        # first-seen order, every row kept exactly once
        self.assertEqual([(r, len(x)) for r, x in out], [("IV bolus", 2), ("PO", 1)])

    def test_species_is_still_the_default_split(self):
        """Without a column argument split_species keeps splitting on Species."""
        out = split_species(["id", "Species"], [["a", "Rat"], ["b", "Dog"]])
        # the existing species behaviour is unchanged
        self.assertEqual([s for s, _ in out], ["Rat", "Dog"])

    def test_real_mpk_blocks_form_a_route_group(self):
        """The real IV/PO Mouse PK blocks route an Upload header to 137872 / 138367, keyed on
        (Species, Route) since the blocks carry `species: Mouse` (2026-11-30)."""
        import import_to_protocol as itp
        from detect_protocol import detect
        cfg = itp.load_config(str(ROOT / "config" / "config.yaml"))
        b = cfg["protocols"][137872]
        d = detect([b["identifiers"]["batch_id"]] + list(b["readouts"]), cfg)
        # both routes resolve to their own protocol
        self.assertEqual(d["split_pids"], {("Mouse", "IV bolus"): 137872, ("Mouse", "PO"): 138367})

    def test_real_mpk_single_blocks_take_a_header_without_analyte(self):
        """A single-compound Upload header (no Analyte) routes to 138986 / 138987, not to the cassette
        pair. Both pairs split on the same Route values, so the missing Analyte column is the only
        thing that tells them apart (2026-11-26)."""
        import import_to_protocol as itp
        from detect_protocol import detect
        cfg = itp.load_config(str(ROOT / "config" / "config.yaml"))
        b = cfg["protocols"][138986]
        d = detect([b["identifiers"]["batch_id"]] + list(b["readouts"]), cfg)
        # each route resolves to the single-compound protocol of that route
        self.assertEqual({v: p for v, p in d["split_pids"].items() if v[0] == "Mouse"},
                         {("Mouse", "IV bolus"): 138986, ("Mouse", "PO"): 138987})

    def test_real_rat_and_mouse_single_blocks_split_on_species_and_route(self):
        """Rat PK Single IV/PO (139056 / 139057) copy every Mouse PK Single column, so a single-compound
        header splits on (Species, Route) into four protocols (2026-11-30)."""
        import import_to_protocol as itp
        from detect_protocol import detect
        cfg = itp.load_config(str(ROOT / "config" / "config.yaml"))
        b = cfg["protocols"][139056]
        d = detect([b["identifiers"]["batch_id"]] + list(b["readouts"]), cfg)
        # each (species, route) pair has its own protocol
        self.assertEqual((d["status"], d["split_pids"]), ("species+route_group", {
            ("Mouse", "IV bolus"): 138986, ("Mouse", "PO"): 138987, ("Rat", "IV bolus"): 139056, ("Rat", "PO"): 139057}))


class AddUploadSheetTests(unittest.TestCase):
    """mpk_to_upload.add_upload_sheet — add an 'Upload' tab at the zip level so charts and every
    other part of the CRO workbook survive byte-for-byte (an openpyxl re-save drops charts)."""

    @classmethod
    def setUpClass(cls):
        import tempfile, zipfile, openpyxl
        from openpyxl.chart import BarChart, Reference
        cls.dir = tempfile.TemporaryDirectory()
        cls.src, cls.dst = Path(cls.dir.name) / "src.xlsx", Path(cls.dir.name) / "dst.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "PK Report"
        for i in range(1, 5):
            ws.append([i, i * 2])
        ch = BarChart()
        ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=4))
        ws.add_chart(ch, "D2")
        wb.save(cls.src)
        cls.header = ["Molecule-Batch ID", "Route", "Cmax (ng/mL)"]
        cls.rows = [["TEST-0000001-001", "IV bolus", ""], ["TEST-0000001-001", "PO", 12.5]]
        mpk.add_upload_sheet(cls.src, cls.dst, cls.header, cls.rows)
        cls.zs, cls.zd = zipfile.ZipFile(cls.src), zipfile.ZipFile(cls.dst)

    @classmethod
    def tearDownClass(cls):
        cls.zs.close(); cls.zd.close(); cls.dir.cleanup()

    def test_chart_and_every_other_part_survive(self):
        """Only the 3 index parts change; the chart part and all others are byte-identical."""
        patched = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml"}
        names = set(self.zs.namelist())
        # the source really had a chart to lose
        self.assertTrue(any("charts/" in n for n in names))
        # nothing lost, nothing altered outside the index parts
        self.assertTrue(names <= set(self.zd.namelist()))
        self.assertTrue(all(self.zs.read(n) == self.zd.read(n) for n in names - patched))

    def test_upload_tab_is_last_and_reads_back(self):
        """The new tab is appended last and read_upload_sheet returns the rows given."""
        import openpyxl
        from convert_upload import read_upload_sheet
        # appended, so sheet-position references are untouched
        self.assertEqual(openpyxl.load_workbook(self.dst).sheetnames, ["PK Report", "Upload"])
        h, r = read_upload_sheet(self.dst)
        # a blank cell stays blank, a number stays a number
        self.assertEqual((h, r), (self.header, [["TEST-0000001-001", "IV bolus", ""], ["TEST-0000001-001", "PO", 12.5]]))

    def test_refuses_a_second_upload_tab(self):
        """Running on a workbook that already has 'Upload' raises instead of adding a duplicate."""
        # a duplicate sheet name would make the workbook unreadable in Excel
        with self.assertRaises(ValueError):
            mpk.add_upload_sheet(self.dst, Path(self.dir.name) / "again.xlsx", self.header, self.rows)

    def test_numeric_text_is_written_as_a_number(self):
        """A '0.100' text cell becomes a numeric cell; a qualified '< 5' stays text."""
        x = mpk.sheet_xml(["a", "b"], [["0.100", "< 5"]])
        # plain numbers become <v>, qualifiers stay inline strings
        self.assertIn("<v>0.1</v>", x)
        self.assertIn("&lt; 5", x)


class StreamingReadTests(unittest.TestCase):
    """read_upload_sheet(read_only=True) streams the Upload tab alone and returns what the full parse
    returns. ChromLogD / EPSA reports take 25-50 s to parse in full (2026-11-30)."""

    def test_streaming_read_equals_full_read(self):
        """A '<' qualifier format, a real date, a blank row and a second sheet read the same in both modes."""
        import tempfile, openpyxl
        from datetime import datetime
        from convert_upload import read_upload_sheet
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "report.xlsx"
            wb = openpyxl.Workbook()
            wb.active.title = "Results"
            wb["Results"].append(["x"] * 5)
            ws = wb.create_sheet("Upload")
            ws.append(["Batch", "Date", "LogD"])
            ws.append(["TEST-0000001-001", datetime(2026, 1, 2), 0.5])
            ws["C2"].number_format = "\\<0.00"
            ws.append([None, None, None])
            ws.append(["TEST-0000002-001", "20260103", 1.25])
            wb.save(path)
            full, stream = read_upload_sheet(path), read_upload_sheet(path, read_only=True)
        # same header and rows, the blank row dropped in both
        self.assertEqual(stream, full)
        # the qualifier and the date are rebuilt in streaming mode too
        self.assertEqual(stream[1][0][1:], ["2026-01-02", "< 0.50"])


class CheckSampleTests(unittest.TestCase):
    """check_cdd_commit.verify — a block's `check_sample: N` checks N random rows per unit and
    `sample=0` checks every row. The operator asked for 10-row samples on EPSA / ChromLogD (2026-11-30)."""

    def setUp(self):
        import tempfile, yaml
        from unittest import mock
        import check_cdd_commit as ccc
        from convert_upload import write_csv
        self.ccc = ccc
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.cfg, self.csv = d / "config.yaml", d / "x.csv"
        self.cfg.write_text(yaml.safe_dump({"protocols": {1: {
            "name": "X", "check_sample": 10, "identifiers": {"batch_id": "Batch"}, "readouts": {"Value": 11}}}}))
        rows = [[f"TEST-{i:07d}-001", i] for i in range(30)]
        write_csv(self.csv, ["Batch", "Value"], rows)
        lookup = {r[0]: [{"11": r[1]}] for r in rows}
        for name, kw in (("make_session", {}), ("load_token", {}), ("cdd_lookup", {"return_value": lookup})):
            p = mock.patch.object(ccc, name, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def run_verify(self, **kw):
        return self.ccc.verify([str(self.csv)], config_path=str(self.cfg), write_report=False, verbose=False, **kw)

    def test_block_sample_checks_n_random_rows(self):
        """check_sample: 10 on a 30-row file checks 10 rows and still reports the 30."""
        ok, out = self.run_verify()
        unit = out[0]["units"][0]
        # 10 checked, all found and equal, the file size reported
        self.assertEqual((ok, unit["rows"], unit["checked"], unit["matched"]), (True, 30, 10, 10))

    def test_sample_zero_checks_every_row(self):
        """sample=0 overrides check_sample and checks the whole file."""
        ok, out = self.run_verify(sample=0)
        # every row checked
        self.assertEqual(out[0]["units"][0]["checked"], 30)


class CellLineSplitTests(unittest.TestCase):
    """MDR1-MDCK II (131399) and MDCK II (138368) share all 26 columns and differ only in the
    Cell line VALUE, so detection must form a cell-line group and route each row by that value."""

    def test_split_key_folds_the_roman_numeral(self):
        """'MDR1-MDCKⅡ' (one Unicode character, an older WuXi spelling) keys like 'MDR1-MDCK II'."""
        from convert_upload import split_key
        # NFKC turns the roman numeral into 'II'; case and spaces are ignored
        self.assertEqual(split_key("MDR1-MDCK\u2161"), split_key("MDR1-MDCK II"))
        # the two cell lines stay distinct
        self.assertNotEqual(split_key("MDCK II"), split_key("MDR1-MDCK II"))

    def test_tied_cell_line_blocks_form_a_group(self):
        """Identical columns + a `cell_line:` on each block -> 'cell_line_group' with value -> pid."""
        from detect_protocol import detect
        cfg = {"protocols": {
            1: {"name": "A", "cell_line": "MDR1-MDCK II", "identifiers": {"b": "ID"}, "readouts": {"Cell line": 1, "Papp": 2}},
            2: {"name": "B", "cell_line": "MDCK II", "identifiers": {"b": "ID"}, "readouts": {"Cell line": 3, "Papp": 4}}}}
        d = detect(["ID", "Cell line", "Papp"], cfg)
        # the tie is resolved by cell line, not left 'ambiguous'
        self.assertEqual((d["status"], d["cell_line_pids"]), ("cell_line_group", {"MDR1-MDCK II": 1, "MDCK II": 2}))

    def test_real_mdck_blocks_tie_whatever_the_identifier_spelling(self):
        """Both identifier spellings WuXi has used give a cell-line group, never a 'single' winner.

        Regression: with different identifier names on the two blocks, the un-prefixed spelling
        made 138368 'explain' one more column, so MDR1 reports were routed to MDCK II by precision
        before the cell-line split could run.
        """
        import import_to_protocol as itp
        from detect_protocol import detect
        cfg = itp.load_config(str(ROOT / "config" / "config.yaml"))
        cols = list(cfg["protocols"][131399]["readouts"])
        for ident in ("Batch Molecule-Batch ID", "Molecule-Batch ID"):
            d = detect([ident] + cols, cfg)
            # both spellings reach the value split
            self.assertEqual(d["status"], "cell_line_group", ident)
            self.assertEqual(d["cell_line_pids"], {"MDR1-MDCK II": 131399, "MDCK II": 138368})

    def test_split_groups_differ_only_in_the_split_value(self):
        """In the real config, blocks that share a column set and a split key share their identifiers.

        Detection scores precision on readouts + identifiers, so any other difference can pick a
        winner before the value split runs — the bug the test above pins down for MDCK.
        """
        import import_to_protocol as itp
        from detect_protocol import SPLIT_KEYS
        protos = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"]
        for key in SPLIT_KEYS:
            groups = {}
            for pid, b in protos.items():
                if b.get(key) and b.get("readouts"):
                    groups.setdefault(frozenset(b["readouts"]), []).append(b)
            for blocks in groups.values():
                # every block in the group carries the same identifier columns
                self.assertEqual(len({str(sorted(b["identifiers"].values())) for b in blocks}), 1,
                                 f"{key}: {[b['name'] for b in blocks]}")

    def test_split_values_are_unique_within_a_column_set(self):
        """In the real config, two blocks with the same column set never carry the same split values.

        A protocol duplicated in CDD with unchanged columns shares both, and detection then cannot
        tell the copies apart (MPK single vs cassette, 2026-11-26). Since the Mouse / Rat PK split
        (2026-11-30) the check is on all split values together, e.g. (Mouse, IV bolus).
        """
        import import_to_protocol as itp
        from convert_upload import split_key
        from detect_protocol import SPLIT_KEYS
        protos = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"]
        groups = {}
        for b in protos.values():
            if b.get("readouts") and any(b.get(k) for k in SPLIT_KEYS):
                groups.setdefault(frozenset(b["readouts"]), []).append(b)
        for blocks in groups.values():
            values = [tuple(split_key(b.get(k) or "") for k in SPLIT_KEYS) for b in blocks]
            # no combination of split values appears twice among blocks that share their columns
            self.assertEqual(len(values), len(set(values)), f"{[b['name'] for b in blocks]}")


class InvalidCellsTests(unittest.TestCase):
    """convert_upload.invalid_cells — the cells CDD rejects (an empty `required` readout, text
    in a `Number` readout), so the webapp blocks Submit before the import. With autoreject, one
    such row rejects the whole import (HMS, 2026-11-16). Synthetic ids and values only."""

    BLOCK = {'readouts': {'T½ (min)': 1, 'Provider Name': 2, 'Provider Comment': 3, 'Score': 4}}
    DEFS = {1: {'name': 'T½', 'type': 'Number', 'required': True},
            2: {'name': 'Provider Name', 'type': 'Text', 'required': True},
            3: {'name': 'Provider Comment', 'type': 'Text', 'required': False},
            4: {'name': 'Score', 'type': 'Number', 'required': False}}
    HEADER = ['Molecule-Batch ID', 'T½ (min)', 'Provider Name', 'Provider Comment', 'Score']

    def _rows(self, *vals):
        return [['TEST-0000001-001', *v] for v in vals]

    def _summary(self, out):
        return [(p['column'], p['problem'], p['rows'], p['required']) for p in out]

    def test_clean_rows_pass(self):
        """Numbers (cell types and text), qualifiers and filled required text give no problem."""
        rows = self._rows([12.5, 'Lab A', '', 3], ['> 240', 'Lab A', '', '<=0.5'],
                          [7, 'Lab A', 'note', '≥ 1e-3'], ['-0.5', 'Lab A', '', '.5'])
        # nothing CDD would reject
        self.assertEqual(invalid_cells(self.HEADER, rows, self.BLOCK, self.DEFS), [])

    def test_empty_required_text_is_flagged(self):
        """A blank required Provider Name is counted; a spaces-only cell counts as blank."""
        rows = self._rows([1, '', '', 1], [1, '   ', '', 1], [1, 'Lab A', '', 1])
        out = invalid_cells(self.HEADER, rows, self.BLOCK, self.DEFS)
        # one problem: 2 of 3 rows have no Provider Name
        self.assertEqual(self._summary(out), [('Provider Name', 'required-empty', 2, True)])

    def test_na_in_a_required_number_is_text_not_blank(self):
        """'NA' in a required Number readout is text (CDD: 'is invalid (NA)'), and the problem
        carries required=True so the UI can say that an empty cell is rejected too."""
        out = invalid_cells(self.HEADER, self._rows(['NA', 'Lab A', '', 1]), self.BLOCK, self.DEFS)
        # exactly one text-in-number problem on T½, flagged as required
        self.assertEqual(self._summary(out), [('T½ (min)', 'text-in-number', 1, True)])
        # the offending text is reported so the user can find it
        self.assertEqual(out[0]['examples'], ['NA'])

    def test_optional_columns(self):
        """An empty optional readout passes; text in an optional Number readout still fails."""
        out = invalid_cells(self.HEADER, self._rows([1, 'Lab A', '', 'ND']), self.BLOCK, self.DEFS)
        # only the text in the optional Score is flagged
        self.assertEqual(self._summary(out), [('Score', 'text-in-number', 1, False)])

    def test_unknown_readout_and_absent_column_are_skipped(self):
        """A readout id the live protocol lacks, or a column the file lacks, is skipped."""
        block = {'readouts': {'T½ (min)': 99, 'Not In File': 2}}
        # neither the unknown id nor the absent column raises or flags
        self.assertEqual(invalid_cells(self.HEADER, self._rows(['NA', '', '', 1]), block, self.DEFS), [])

    def test_real_hms_block_finds_both_cdd_errors(self):
        """The REAL human hepatocyte block (138104): a blank Provider Name and an 'NA' T½ are
        both found through the config's column -> readout-id map. Flags mirror CDD 2026-11-16."""
        import import_to_protocol as itp
        block = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"][138104]
        numeric = {"T½ (min)", "Clint_hep (uL/min/10^6)", "Clint_liver (mL/min/kg)"}
        optional = {"Provider Comment", "Comment"}
        defs = {rid: {"name": col, "type": "Number" if col in numeric else "Text",
                      "required": col not in optional} for col, rid in block["readouts"].items()}
        header = ["Molecule-Batch ID", *block["readouts"]]
        row = {"Molecule-Batch ID": "TEST-0000001-001", "Species": "Human", "Provider Name": "",
               "T½ (min)": "NA", "Clint_hep (uL/min/10^6)": 1.5, "Clint_liver (mL/min/kg)": "> 3",
               "Provider Comment": "", "Comment": ""}
        out = invalid_cells(header, [[row.get(h, "x") for h in header]], block, defs)
        # the two errors CDD raised on 2026-11-16, in config order; empty comments pass
        self.assertEqual([(p['column'], p['problem']) for p in out],
                         [('T½ (min)', 'text-in-number'), ('Provider Name', 'required-empty')])


class DosingProblemTests(unittest.TestCase):
    """convert_upload.dosing_problem / count_titles — the webapp blocks a PK file unless the file name
    ('cassette' in it, case ignored), the PK Report compound blocks, the Upload tab ('Analyte' column)
    and the protocol's `dosing:` agree. Two cassette reports with a single-layout Upload tab went into
    Mouse PK Single (2026-12-05); the operator then made 'cassette' in the file name a rule."""

    SPEC = {"sheet": "PK Report", "block_title": "Pharmacokinetics of", "cassette_name": "cassette",
            "fields": {"analyte": "Analyte"}}
    CASSETTE = {"name": "Mouse PK Cassette IV", "dosing": "cassette", "report": SPEC}
    SINGLE = {"name": "Mouse PK Single IV", "dosing": "single", "report": SPEC}
    CAS_TAB = ["Molecule-Batch ID", "Route", "Analyte"]
    SGL_TAB = ["Molecule-Batch ID", "Route"]

    def test_agreeing_signals_pass(self):
        """All cassette, all single, or no PK Report sheet with the rest agreeing."""
        from convert_upload import dosing_problem
        # a cassette file, a single file, and a single file without a PK Report
        self.assertIsNone(dosing_problem(self.CASSETTE, "S_MPK_Cassette_4_in_1.xlsx", self.CAS_TAB, 4))
        self.assertIsNone(dosing_problem(self.SINGLE, "S_MPK_TEST-0000001.xlsx", self.SGL_TAB, 1))
        self.assertIsNone(dosing_problem(self.SINGLE, "S_MPK_TEST-0000001.xlsx", self.SGL_TAB, None))

    def test_cassette_report_with_single_layout_is_blocked(self):
        """The 2026-12-04 files: name and PK Report say cassette, the Upload tab has no Analyte column."""
        from convert_upload import dosing_problem
        p = dosing_problem(self.SINGLE, "S_MPK_cassette_4_in_1.xlsx", self.SGL_TAB, 4)
        # every signal is named with its evidence
        for part in ("file name: cassette (has 'cassette')", "PK Report: cassette (4 compounds)",
                     "Upload tab: single (no 'Analyte' column)"):
            self.assertIn(part, p)
        # the protocol agrees with the tab, so it is not repeated
        self.assertNotIn("protocol:", p)

    def test_cassette_needs_the_word_in_the_name(self):
        """A cassette file named '4 compounds' blocks; the word matches in any case."""
        from convert_upload import dosing_problem
        # no 'cassette' in the name
        self.assertIn("file name: single (no 'cassette')",
                      dosing_problem(self.CASSETTE, "S_MPK_4_compounds.xlsx", self.CAS_TAB, 4))
        # upper case passes
        self.assertIsNone(dosing_problem(self.CASSETTE, "S_MPK_CASSETTE.xlsx", self.CAS_TAB, 4))

    def test_single_file_must_not_say_cassette(self):
        """A single file named 'cassette' blocks; without a PK Report the message has no PK Report part."""
        from convert_upload import dosing_problem
        p = dosing_problem(self.SINGLE, "S_MPK_cassette.xlsx", self.SGL_TAB, None)
        # the name disagrees, and the absent report is not mentioned
        self.assertIn("file name: cassette", p)
        self.assertNotIn("PK Report", p)

    def test_pk_report_alone_can_block(self):
        """Name and tab agree, but the PK Report disagrees."""
        from convert_upload import dosing_problem
        # 4 compound blocks in a single file
        self.assertIn("PK Report: cassette (4 compounds)", dosing_problem(self.SINGLE, "S_MPK_TEST.xlsx", self.SGL_TAB, 4))
        # 1 block in a cassette file, in the singular
        self.assertIn("PK Report: single (1 compound)", dosing_problem(self.CASSETTE, "S_MPK_cassette.xlsx", self.CAS_TAB, 1))

    def test_manual_pick_must_fit_the_tab(self):
        """A cassette protocol picked for a tab without Analyte blocks, although name and report agree:
        evaluate_mapping accepts the missing column, so the rows would go in without Analyte."""
        from convert_upload import dosing_problem
        p = dosing_problem(self.CASSETTE, "S_MPK_cassette.xlsx", self.SGL_TAB, 4)
        # the tab and the picked protocol are both named
        self.assertIn("Upload tab: single (no 'Analyte' column); protocol: cassette (Mouse PK Cassette IV)", p)

    def test_block_without_dosing_is_not_checked(self):
        """A non-PK block (no `dosing:`) passes whatever the file name and report say."""
        from convert_upload import dosing_problem
        # e.g. a ChromLogD block and a file name that holds 'cassette'
        self.assertIsNone(dosing_problem({"name": "CHROMLOGD"}, "cassette.xlsx", self.SGL_TAB, 4))

    def test_count_titles_streams_column_b(self):
        """count_titles counts column-B cells that start with the title, whitespace collapsed; a title
        in another column does not count; a workbook without the sheet gives None."""
        import tempfile, openpyxl
        from convert_upload import count_titles
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "report.xlsx"
            wb = openpyxl.Workbook()
            wb.active.title = "Upload"
            ws = wb.create_sheet("PK Report")
            ws["B2"], ws["B5"], ws["B9"] = "Study No.", "Pharmacokinetics of\nTEST-0000001", "Pharmacokinetics  of TEST-0000002"
            ws["C12"], ws["B30"] = "Pharmacokinetics of TEST-0000003", "PK Parameters"
            wb.save(path)
            got = count_titles(path, "PK Report", "Pharmacokinetics of"), count_titles(path, "Dose", "Pharmacokinetics of")
        # two blocks in column B, none in a missing sheet
        self.assertEqual(got, (2, None))

    def test_real_config_blocks_the_misfiled_case(self):
        """config.yaml: every `dosing:` block reads the word 'cassette'; Mouse PK Single IV blocks a
        cassette-named file with 4 compound blocks, and Mouse PK Cassette IV takes it with its own columns."""
        import import_to_protocol as itp
        from convert_upload import dosing_problem
        protos = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"]
        pk = [b for b in protos.values() if b.get("dosing")]
        tab = lambda pid: ["Molecule-Batch ID", *protos[pid]["readouts"]]
        # the six PK blocks share the keyword
        self.assertEqual((len(pk), {b["report"]["cassette_name"] for b in pk}), (6, {"cassette"}))
        # the 2026-12-04 case, then the corrected copy
        self.assertIsNotNone(dosing_problem(protos[138986], "S_MPK_cassette_4_in_1.xlsx", tab(138986), 4))
        self.assertIsNone(dosing_problem(protos[137872], "S_MPK_cassette_4_in_1.xlsx", tab(137872), 4))


class ReadoutDefinitionsTests(unittest.TestCase):
    """get_protocol_data.readout_definitions — the live readout flags the webapp checks
    cells against. Offline: a fake session returns a protocol payload."""

    def test_parses_type_and_required(self):
        """data_type as a string or as {'name': ...}; a missing `required` means False; a
        readout without an id is skipped."""
        import get_protocol_data as gpd

        payload = {"readout_definitions": [
            {"id": 1, "name": "T½", "data_type": "Number", "required": True},
            {"id": 2, "name": "Provider Name", "data_type": {"name": "Text"}},
            {"name": "no id", "data_type": "Text", "required": True}]}

        class Resp:
            status_code, content = 200, b""
            def json(self):
                return payload

        class Session:
            def get(self, url, params=None, timeout=None):
                return Resp()

        out = gpd.readout_definitions(Session(), 7108, 1)
        # both readouts with an id, each with name, type and a boolean required flag
        self.assertEqual(out, {1: {"name": "T½", "required": True, "type": "Number"},
                               2: {"name": "Provider Name", "required": False, "type": "Text"}})


class EpsaChromLogdConfigTests(unittest.TestCase):
    """EPSA (138427) and CHROMLOGD (138435): the operator's Upload headers from the 2026-11-12
    reports, keyed by `Batch` instead of `Molecule-Batch ID`."""

    EPSA = ["Date", "Compound ID", "Batch", "Retention Time (min)", "EPSA Result (Å2)"]
    CHROMLOGD = ["Batch", "Date", "Chromatographic LogDpH 7.4", "R2", "S"]

    def test_real_headers_detect_their_protocol(self):
        """Each operator header gives one protocol; the shared 'Date' column pulls in no other block."""
        import import_to_protocol as itp
        from detect_protocol import detect
        cfg = itp.load_config(str(ROOT / "config" / "config.yaml"))
        for header, pid in ((self.EPSA, 138427), (self.CHROMLOGD, 138435)):
            d = detect(header, cfg)
            # a single winner, the right protocol
            self.assertEqual((d["status"], d["pid"]), ("single", pid))

    def test_epsa_header_leaves_no_unmapped_column(self):
        """'Compound ID' is ignored through the global `ignore_columns`, so nothing blocks the import."""
        import import_to_protocol as itp
        block = itp.load_config(str(ROOT / "config" / "config.yaml"))["protocols"][138427]
        mapped, ignored, unmapped, missing = itp.validate_header(self.EPSA, block)
        # every column is mapped or ignored, and every readout is present
        self.assertEqual((ignored, unmapped, missing), (["Compound ID"], [], []))


if __name__ == '__main__':
    unittest.main()
