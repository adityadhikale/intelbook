# Reconciling the reference client

How to check that IntelBook gives the same totals as the old workbook (PLAN.md §26.6). The check
runs on your own computer, on the filled template. Nothing is saved and no database is used.

**Do not load the real client into the development database.** It is loaded once production is
set up; then step 4 is run again on the database.

## 1. Fill in the template

Fill in an empty IntelBook template with the client's holders, accounts and holdings. For each PMS
account, also fill in the PMS Summary. Where a statement is known to differ, say why in
"Notes & Reconciliation" with the account's code.

Keep the client's files in `apps/api/var/reconcile/`. Git ignores this folder. Use file names
without the client's name, as below.

## 2. Make the sheet for the expected figures

Open PowerShell in `apps/api`:

```powershell
.venv\Scripts\python.exe -m app.cli reconcile-sheet --file var\reconcile\template.xlsx --out var\reconcile\expected.xlsx
```

Fill in the sheet from the Dashboard of the **old workbook**, never from IntelBook. Its first tab
says how. In short:

- Amounts in rupees; a loss is negative.
- `n/a` where the old workbook has no such figure. An empty cell means the check does not pass.
  The current value of each account and sleeve, and the three figures of the advised total, are
  always needed.
- "Advised holdings only": `Y` if the old figure leaves out the non-advised holdings.
- The Holdings tab is optional. If you list an account there, list all its holdings.

## 3. Compare

```powershell
.venv\Scripts\python.exe -m app.cli reconcile --file var\reconcile\template.xlsx --expected var\reconcile\expected.xlsx --out var\reconcile\report.xlsx
```

The screen shows only counts and `PASSED` or `NOT PASSED`, with no names, codes or amounts, so you
can pass it on. **The Excel report has the client's figures: keep it on your computer.**

| Result in the report | What to do |
|---|---|
| Agrees | Nothing. |
| Differs | Find out which side is wrong. The remark counts holdings without an Invested amount: they are left out of Invested and P&L. |
| Not filled in | Fill in the figure, or write `n/a` if it is not one of the figures that are always needed. |
| Not in IntelBook / Not in your sheet | An account, sleeve or holding is on one side only. |
| Differs, has a reconciliation note | A PMS account differs from its PMS Summary and has a note. Read the note and decide whether it explains the difference. |
| Cannot be checked | A PMS account has no PMS Summary for the date of its holdings. |

"Template errors" lists the errors that can be found without the database. Correct these first.
Repeating the command writes over the earlier report, but over no other file.

What counts as equal: within 0.1% for totals (one rupee if that is more), within one rupee for a
single holding, and the 0.5% and ₹1,000 rule of the upload for a PMS account and its PMS Summary.

This check does not match holdings to the instrument list or products to the product list. The
upload does that.

## 4. After production is set up

Upload and commit the template in the portal, then compare again with the database. This only
reads:

```powershell
.venv\Scripts\python.exe -m app.cli reconcile --client CCL-000001 --expected var\reconcile\expected.xlsx --out var\reconcile\report-database.xlsx
```

Use the client's own Client ID. Add `--date 2026-11-30` to compare the holdings of an earlier day.
The client counts as reconciled when this run passes and you have accepted each PMS account that
differs with a note.
