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
../../env/bin/python -m $T benchmark     # timings and memory on this machine
```

Each prints one report (E): total, passed, failed, errors, expected failures, unexpected successes, skipped,
time, and the case counts of the generated suites. The exit code is 1 when a test fails, errors, or passes
unexpectedly.

**Expected failures are open defects, not passing tests.** Each one fails today for the reason the audit
gives. When a fix makes one pass it shows as an *unexpected success*: remove its `@unittest.expectedFailure`
mark in the same commit as the fix.

## Modules

| Module | What it guards |
| --- | --- |
| test_excel_reader.py | Cells, merged text, trimming, hidden sheets, the row limit, refused and broken files |
| test_extractor.py | Header row, size columns (letters, numbers, unknown, empty), TOTAL and Price, column meaning, carry-down |
| test_matcher.py | Style/Team/Color/Size by name and alias (never by likeness); fabric and accessory suggestions |
| test_style_detection.py | Style codes carrying the team or color; different styles never joined (generated cases) |
| test_quantity_validation.py | Row totals and total rows checked; zero, text, decimal and negative quantities |
| test_document_fields.py | PO number, customer, order and ship dates around the table |
| test_customer_files.py | Customer files in `fixtures/registry.json` keep their hand-checked figures |
| test_regressions.py | The 16 defects of the Phase 1 audit (D1-D16) |
| test_generated_files.py | Purchase orders in random layouts (generated) |
| test_site.py | The DocTypes as installed on the site (read-only, needs `bench execute`) |

Every bug found from now on gets a test here before it is fixed.

## Fixtures

See `fixtures/README.md`: what is real and what is rebuilt, and how to add a customer file.
