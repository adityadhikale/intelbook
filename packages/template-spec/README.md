# Template spec

The IntelBook Excel template specification, one JSON file per version: `spec/IB-T1.0.json`.
It is the single source for the template writer and reader in `apps/api`, the Instructions
sheet, the validation messages and [docs/template-spec.md](../../docs/template-spec.md)
(PLAN.md §9.7).

- Change the JSON, never the generated Markdown. Then, from `apps/api`:
  `uv run python -m app.cli template-docs --out ../../docs/template-spec.md`
- A blank workbook to look at: `uv run python -m app.cli template-blank --out var/templates`
  (optionally `--client-code CCL-000001`). Files under `var/` are not committed.
- `IB-T1.0` is frozen once signed off by the research team. An optional new column is
  `IB-T1.1`; a renamed, removed or newly required column is `IB-T2.0` (PLAN.md §9.7). The
  API tests compare every sheet's headers and required columns with the plan.
- The spec checksum written into each file (`_meta.spec_checksum`) is the SHA-256 of the
  JSON with sorted keys and no whitespace, so reformatting the file does not change it.
