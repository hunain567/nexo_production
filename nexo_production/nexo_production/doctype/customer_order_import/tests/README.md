# Customer Order Import tests

The safety net for every change to the import. Most tests need no site: they read Excel files with the
same code the import uses, and the controller tests replace Frappe's database calls (see
`controller_harness.py`), so nothing is read from or written to a database.

## Commands

Run from the app folder with the bench's Python:

```bash
cd ~/frappe-bench/apps/nexo_production
T=nexo_production.nexo_production.doctype.customer_order_import.tests.run_tests

../../env/bin/python -m $T fast          # A. every module, generated suites on 3 seeds (about 25 s)
../../env/bin/python -m $T extended      # B. every module, all seeds: about 79,000 style codes and 10,000 files
../../env/bin/python -m $T regressions   # C. only the 16 audit defects
bench --site spry.local execute $T.run_on_site   # D. the fast group with the real Frappe and the site's DocTypes (read-only)
../../env/bin/python -m $T benchmark     # timings and memory on this machine (5,000 to 50,000-row files)
```

Each prints one report (E): total, passed, failed, errors, expected failures, unexpected successes, skipped,
time, and the case counts of the generated suites. The exit code is 1 when a test fails, errors, or passes
unexpectedly.

**Expected failures are open defects, not passing tests.** Each one fails today for the reason the audit
gives. When a fix makes one pass it shows as an *unexpected success*: remove its `@unittest.expectedFailure`
mark in the same commit as the fix.

## Messages that stop an import

A warning that starts with `Must fix:` (written by `extractor.py` and the controller) is an Error in
Validate, so the import can't be approved: a sheet past the row limit, a formula with no saved result in the
order table, a quantity merged over several rows, the same size in two columns (e.g. ordered and shipped with
no word saying which is which). `Must fix (Order Date):` and `Must fix (Ship Date):` stop it only while that
date is empty. The generated suites count any `Must fix` on a clean file as a problem.

## Modules

| Module | What it guards |
| --- | --- |
| test_excel_reader.py | Cells, merged text, trimming, hidden sheets (returned, marked), the row limit, formulas, .xls, refused and broken files |
| test_extractor.py | Header row, size columns (letters, numbers, unknown, empty), TOTAL and Price, column meaning, carry-down |
| test_matcher.py | Style/Team/Color/Size by name and alias (never by likeness); fabric and accessory suggestions |
| test_style_detection.py | Style codes carrying the team or color; different styles never joined (generated cases) |
| test_quantity_validation.py | Row totals and total rows checked; zero, text, decimal and negative quantities |
| test_document_fields.py | PO number, customer, order and ship dates around the table |
| test_customer_files.py | Customer files in `fixtures/registry.json` keep their hand-checked figures |
| test_regressions.py | The 16 defects of the Phase 1 audit (D1-D16); D1-D6 and D12 fixed in Phase 3, with the layouts of each |
| test_generated_files.py | Purchase orders in random layouts (generated) |
| test_site.py | The DocTypes as installed on the site (read-only, needs `bench execute`) |
| test_matching.py | Phase 4: match categories and reasons, aliases per customer, the Matches review (confirm, choose, reject, leave unmatched), learning only from confirmations, Match Again without reading the file (D16), speed (D13) |
| test_site_matching.py | Phase 4 on the site's database: approved aliases with who and when, conflicts, history, customers kept apart, a Customer Order from confirmed matches. Writes inside a transaction that is always rolled back; any commit fails the test |
| test_learning.py | Learning Phase 1 without a site: which events may be approved, the event key, alias confidence, what a template learned, and the learning events each import action leaves (decisions, items chosen or accepted in bulk, corrections by hand) |
| test_site_learning.py | Learning Phase 1 on the site's database: events with who and when and no duplicates, approved mappings only from decisions, customers kept apart, general and customer mappings, conflicts, disable, enable and correct with history, permissions, locks, feedback from the import, and the import, matching and Customer Order unchanged. Rolled back like test_site_matching |

Every bug found from now on gets a test here before it is fixed.

## Fixtures

See `fixtures/README.md`: what is real and what is rebuilt, and how to add a customer file.
