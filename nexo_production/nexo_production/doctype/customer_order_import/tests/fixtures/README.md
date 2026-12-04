# Test fixtures

| Folder | What it holds |
| --- | --- |
| `real/` | Customer files as received, pictures removed. Private: this repository must stay private. |
| `rebuilt/` | Copies rebuilt from screenshots and exported values (cells as JSON). Not the customer's files. |
| `registry.json` | For every fixture: customer, original file name, expected PO, dates, styles, size columns, quantities, total, and what is unusual about the file. |

## Adding a customer file

1. Find the file attached on the site:

   ```bash
   find ~/frappe-bench/sites -iname "AE45323*.xls*"
   ```

2. Copy it here without pictures (values, merged cells and sheets are kept):

   ```bash
   cd ~/frappe-bench/apps/nexo_production
   ../../env/bin/python -c "import openpyxl,sys; wb=openpyxl.load_workbook(sys.argv[1], data_only=True); [setattr(ws,'_images',[]) for ws in wb.worksheets]; wb.save(sys.argv[2])" <file on site> nexo_production/nexo_production/doctype/customer_order_import/tests/fixtures/real/<customer>_<po>.xlsx
   ```

3. Add an entry to `registry.json` with the figures checked by hand on the customer's file (not the import's
   output): PO, dates, styles, size columns, total, and per-size totals if known.
4. Run the tests. A new customer file that fails shows a real defect: keep the failing test and fix the code.
