"""docs/template-spec.md, generated from the spec JSON (PLAN.md §9.7). Never edit the
Markdown by hand: change the JSON and run `python -m app.cli template-docs`."""

from __future__ import annotations

from app.template.spec import Column, LoadedSpec, TemplateSpec

TYPE_NAMES = {
    "text": "text",
    "code": "code",
    "date": "date",
    "num": "number",
    "int": "whole number",
    "pct": "percent",
    "yn": "Y/N",
    "id": "system ID",
}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _allowed(spec: TemplateSpec, column: Column) -> str:
    if column.list is None:
        return ""
    value_list = spec.lists[column.list]
    if value_list.source == "enum":
        labels = ", ".join(v.label for v in value_list.values)
        return labels if value_list.strict else f"{labels} (or other)"
    if value_list.source == "sheet":
        return f"codes from the {value_list.sheet} sheet"
    return f"from IntelBook: {value_list.description or column.list}"


def render_markdown(loaded: LoadedSpec) -> str:
    spec = loaded.spec
    out: list[str] = [
        f"# {spec.title} ({spec.version})",
        "",
        "Generated from `packages/template-spec/spec/"
        f"{spec.version}.json` by `python -m app.cli template-docs`. Do not edit by hand.",
        "",
        f"Spec checksum (SHA-256 of the canonical JSON): `{loaded.checksum}`",
        "",
        f"Maximum data rows per sheet: {spec.max_data_rows:,}.",
        "",
        "Percent columns are not formatted as percentages (Excel would turn a typed 0.5 into "
        "50%). A plain number is percentage points: 12.5 means 12.5%, 0.5 means 0.5%. A value "
        "typed with % (12.5%) is stored by Excel as the fraction 0.125 in a cell with a "
        "percent format; the upload reader checks each cell's number format to tell the two "
        "apart.",
        "",
        "## Sheets",
        "",
        "| # | Sheet | Purpose | Applied on upload as | Key |",
        "|---|---|---|---|---|",
    ]
    for sheet in spec.sheets:
        index = "—" if sheet.index is None else str(sheet.index)
        name = f"`{sheet.name}` (hidden)" if sheet.hidden else sheet.name
        key = ", ".join(sheet.key)
        out.append(f"| {index} | {name} | {_cell(sheet.purpose)} | `{sheet.apply}` | {key} |")
    for sheet in spec.data_sheets:
        out += [
            "",
            f"## {sheet.index}. {sheet.name}",
            "",
            "| Column | Key | Required | Type | Allowed values | Rule | Maps to |",
            "|---|---|---|---|---|---|---|",
        ]
        for column in sheet.columns:
            required = "R" if column.required else ("system" if column.system else "")
            rule = column.rule or ""
            if column.unit:
                rule = f"Unit: {column.unit}. {rule}".strip()
            if column.pattern:
                rule = f"{rule} Pattern `{column.pattern}`.".strip()
            out.append(
                f"| {_cell(column.header)} | `{column.key}` | {required} | "
                f"{TYPE_NAMES[column.type]} | {_cell(_allowed(spec, column))} | {_cell(rule)} | "
                f"{_cell(column.maps_to)} |"
            )
    out += [
        "",
        "## Lists",
        "",
        "| List | Source | Values (label → stored value) |",
        "|---|---|---|",
    ]
    for name, value_list in spec.lists.items():
        if value_list.source == "enum":
            values = ", ".join(f"{v.label} → `{v.value}`" for v in value_list.values)
            source = "fixed" if value_list.strict else "fixed (others allowed)"
        elif value_list.source == "sheet":
            values = f"{value_list.sheet} sheet, column `{value_list.column}`"
            source = "this file"
        elif value_list.source == "combined":
            parts = " + ".join(f"`{part}`" for part in value_list.parts)
            values = f"{value_list.description or ''} ({parts})".strip()
            source = "combined"
        else:
            values = value_list.description or ""
            if value_list.defaults:
                values += "; defaults: " + ", ".join(value_list.defaults)
            source = "IntelBook"
        out.append(f"| `{name}` | {source} | {_cell(values)} |")
    out += ["", "## Asset classes allowed per holdings sheet", ""]
    for sheet_name, classes in spec.sheet_asset_classes.items():
        out.append(f"- {sheet_name}: " + ", ".join(f"`{c}`" for c in classes))
    out += ["", "## `_meta` fields", "", "| Key | Meaning |", "|---|---|"]
    for meta in spec.meta_fields:
        out.append(f"| `{meta.key}` | {_cell(meta.description)} |")
    return "\n".join(out) + "\n"
