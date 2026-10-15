# Nexo Production

Frappe app for sports garment production at Spry Sports: Customer Order → PLM (work order with garment parts, markers, consumption, operations, packing).

## Install

```bash
cd frappe-bench
bench get-app <repo-url>
bench --site <site> install-app nexo_production
bench --site <site> run-tests --app nexo_production
```

Needs ERPNext (uses its Customer and Incoterm).

## Masters

| DocType | What it holds |
|---|---|
| Style | Style code (the design), style name, customer, dress category, gender, image |
| Color | Frappe's own Color list (name + color swatch), reused as is |
| Size | Size name and sort order (so 1X, 2X, 3X print in the right order) |
| Team | Team name and league (49ERS, BILLS ...) |

Masters stop spelling mistakes like `1x` vs `1X` that break size-wise totals later in PLM and cutting.

## Customer Order

- **Header:** Customer PO Number, Customer, Order Type, Status, Merchandiser, Designer, Order Date, Ship Date, Port, Mode of Delivery, Incoterm, Comments.
- **Style Detail:** one row per style + colorway + team + color + size, with qty. The same combination can't be entered twice and qty must be more than 0.
- **Styles:** filled automatically, one row per style with its total qty. The merchandiser enters the rate; amount = rate × qty. The PLM column is filled when a PLM is made from the order.
- **Totals:** Order Qty, Total Amount, Delivered Qty.
- **Status:** Draft → Confirmed → In Production → Shipped (Cancelled from Draft or Confirmed). Every change is saved in Status History with user and time.
