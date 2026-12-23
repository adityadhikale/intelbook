"""The template spec (PLAN.md §9.7): one JSON file per version, the single source for the
writer, the reader, the Instructions sheet and the docs.

The JSON is validated strictly on load, so a mistake in the spec fails here (and in the tests),
never halfway through writing or reading a client's file.
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ColumnType = Literal["text", "code", "date", "num", "int", "pct", "yn", "id"]
SheetRole = Literal["instructions", "key_value", "table", "summary", "meta", "lists"]
ApplyRule = Literal[
    "ignored",
    "meta",
    "upsert_client",
    "upsert_by_key",
    "holdings_snapshot",
    "upsert_investment",
    "allocation_plan_version",
    "by_id",
]
ListSource = Literal["enum", "database", "sheet", "combined"]

VERSION_PATTERN = re.compile(r"^IB-T[1-9][0-9]*\.[0-9]+$")
# Excel limits a sheet name to 31 characters and forbids : \ / ? * [ ], a leading or trailing
# apostrophe, and the reserved name History.
SHEET_NAME_FORBIDDEN = re.compile(r"[:\\/?*\[\]]")
# The _meta fields the writer fills and the reader relies on (PLAN.md §9.3).
REQUIRED_META_KEYS = (
    "template_version",
    "client_code",
    "data_version",
    "mode",
    "exported_at",
    "exported_by",
    "spec_checksum",
    "file_nonce",
)
# Which apply rules each sheet role allows.
ROLE_APPLY: dict[str, set[str]] = {
    "instructions": {"ignored"},
    "summary": {"ignored"},
    "lists": {"ignored"},
    "meta": {"meta"},
    "key_value": {"upsert_client"},
    "table": {
        "upsert_by_key",
        "holdings_snapshot",
        "upsert_investment",
        "allocation_plan_version",
        "by_id",
    },
}
KEYED_APPLY = {"upsert_by_key", "upsert_investment", "allocation_plan_version", "by_id"}
NUMERIC_TYPES = {"num", "int", "pct"}
ASSET_CLASS_LIST = "asset_classes"
YES_NO_VALUES = {"Y", "N"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ListValue(_Strict):
    label: str = Field(min_length=1)
    value: str = Field(min_length=1)


class ValueList(_Strict):
    """A dropdown source. `enum`: fixed values in the spec. `database`: filled from IntelBook
    on download (with optional defaults when there is no database, e.g. sleeves). `sheet`: the
    codes typed in another sheet of the same file (e.g. Account Codes)."""

    source: ListSource
    strict: bool
    description: str | None = None
    values: list[ListValue] = []
    defaults: list[str] = []
    sheet: str | None = None
    column: str | None = None
    # `combined`: the labels of other lists, in order (e.g. products, then asset classes).
    parts: list[str] = []

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.source == "enum":
            if not self.values:
                raise ValueError("an enum list needs values")
            labels = [v.label for v in self.values]
            values = [v.value for v in self.values]
            if len(set(labels)) != len(labels) or len(set(values)) != len(values):
                raise ValueError("enum labels and values must be unique")
        elif self.values:
            raise ValueError("only an enum list has values")
        if (self.source == "sheet") != (self.sheet is not None and self.column is not None):
            raise ValueError("a sheet list (and only a sheet list) names a sheet and a column")
        if self.defaults and self.source != "database":
            raise ValueError("only a database list has defaults")
        if len(set(self.defaults)) != len(self.defaults):
            raise ValueError("defaults must be unique")
        if (self.source == "combined") != bool(self.parts):
            raise ValueError("a combined list (and only a combined list) names its parts")
        return self

    def labels(self) -> list[str]:
        """Fixed labels (enum) or defaults (database). Combined lists are resolved by the
        spec, which knows the parts."""
        return [v.label for v in self.values] if self.source == "enum" else list(self.defaults)


class Column(_Strict):
    header: str = Field(min_length=1)
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: ColumnType
    required: bool = False
    system: bool = False
    list: str | None = None
    pattern: str | None = None
    max_length: int | None = Field(default=None, gt=0)
    min: float | None = None
    min_exclusive: float | None = None
    decimals: int | None = Field(default=None, ge=0, le=12)
    unit: str | None = None
    rule: str | None = None
    maps_to: str = Field(min_length=1)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        # A code is picked from a list, or typed to a pattern (Client ID, Holder/Account Code).
        if self.type == "yn" and self.list is None:
            raise ValueError(f"{self.header}: a Y/N column needs a list")
        if self.type == "code" and self.list is None and self.pattern is None:
            raise ValueError(f"{self.header}: a code column needs a list or a pattern")
        if self.system and (self.required or self.type != "id"):
            raise ValueError(f"{self.header}: a system column is an optional id column")
        if self.type == "id" and not self.system:
            raise ValueError(f"{self.header}: an id column is a system column")
        if self.pattern is not None:
            if self.type not in ("text", "code"):
                raise ValueError(f"{self.header}: a pattern is for text and code columns")
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"{self.header}: pattern is not a valid regex: {exc}") from None
        if self.max_length is not None and self.type != "text":
            raise ValueError(f"{self.header}: max_length is for text columns")
        numeric_only = (self.min, self.min_exclusive, self.decimals)
        if any(v is not None for v in numeric_only) and self.type not in NUMERIC_TYPES:
            raise ValueError(f"{self.header}: min and decimals are for number columns")
        if self.type == "pct" and self.min_exclusive is not None:
            raise ValueError(
                f"{self.header}: a percent column takes min (in percent), not min_exclusive"
            )
        if self.min is not None and self.min_exclusive is not None:
            raise ValueError(f"{self.header}: set min or min_exclusive, not both")
        return self


class Sheet(_Strict):
    index: int | None = Field(default=None, ge=0)
    name: str = Field(min_length=1, max_length=31)
    role: SheetRole
    purpose: str
    apply: ApplyRule
    key: list[str] = []
    columns: list[Column] = []

    @property
    def hidden(self) -> bool:
        return self.role in ("meta", "lists")

    @property
    def has_columns(self) -> bool:
        return self.role in ("key_value", "table")

    def column(self, key: str) -> Column:
        for column in self.columns:
            if column.key == key:
                return column
        raise KeyError(f"{self.name} has no column {key}")

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if (
            SHEET_NAME_FORBIDDEN.search(self.name)
            or self.name.startswith("'")
            or self.name.endswith("'")
            or self.name.lower() == "history"
        ):
            raise ValueError(f"{self.name}: not a valid Excel sheet name")
        if self.apply not in ROLE_APPLY[self.role]:
            raise ValueError(f"{self.name}: a {self.role} sheet cannot be applied as {self.apply}")
        if (self.apply in KEYED_APPLY) != bool(self.key):
            raise ValueError(f"{self.name}: {self.apply} needs key columns (and only it has them)")
        if self.apply == "holdings_snapshot":
            missing_cols = {"account_code", "as_of_date"} - {c.key for c in self.columns}
            if missing_cols:
                raise ValueError(f"{self.name}: holdings rows need {sorted(missing_cols)}")
        if self.apply == "by_id":
            first = self.columns[0] if self.columns else None
            if first is None or first.key != "id" or not first.system or self.key != ["id"]:
                raise ValueError(f"{self.name}: a by_id sheet starts with the system ID column")
        if self.hidden == (self.index is not None):
            raise ValueError(f"{self.name}: visible sheets are numbered, hidden ones are not")
        if self.has_columns != bool(self.columns):
            raise ValueError(f"{self.name}: only data sheets have columns")
        keys = [c.key for c in self.columns]
        headers = [c.header for c in self.columns]
        if len(set(keys)) != len(keys) or len(set(headers)) != len(headers):
            raise ValueError(f"{self.name}: column keys and headers must be unique")
        missing = [k for k in self.key if k not in keys]
        if missing:
            raise ValueError(f"{self.name}: key columns not in the sheet: {missing}")
        return self


class MetaField(_Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    description: str


class TemplateSpec(_Strict):
    version: str = Field(pattern=VERSION_PATTERN.pattern)
    title: str
    author: Literal["CREST"]
    max_data_rows: int = Field(gt=0, le=1_000_000)
    lists: dict[str, ValueList]
    sheet_asset_classes: dict[str, list[str]]
    meta_fields: list[MetaField]
    sheets: list[Sheet]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        # Excel compares sheet names without case.
        names = [s.name.casefold() for s in self.sheets]
        if len(set(names)) != len(names):
            raise ValueError("sheet names must be unique (ignoring case)")
        visible = [s for s in self.sheets if not s.hidden]
        if [s.index for s in visible] != list(range(len(visible))):
            raise ValueError("visible sheets must be numbered 0, 1, 2, ... in order")
        if self.sheets[: len(visible)] != visible:
            raise ValueError("hidden sheets come after the visible ones")
        roles = [s.role for s in self.sheets]
        for role in ("instructions", "summary", "meta", "lists"):
            if roles.count(role) != 1:
                raise ValueError(f"exactly one sheet must have the role {role}")
        if [s.role for s in self.sheets if s.role == "key_value"] != ["key_value"]:
            raise ValueError("exactly one key/value sheet (Client)")
        client = next(s for s in self.sheets if s.role == "key_value")
        client_code = next((c for c in client.columns if c.key == "client_code"), None)
        if client_code is None or client_code.pattern is None:
            raise ValueError(f"{client.name}: needs a client_code column with a pattern")
        for sheet in self.sheets:
            for column in sheet.columns:
                if column.list is not None and column.list not in self.lists:
                    raise ValueError(f"{sheet.name}.{column.key}: unknown list {column.list}")
                if column.type == "yn" and column.list is not None:
                    yn = self.lists[column.list]
                    if yn.source != "enum" or {v.value for v in yn.values} != YES_NO_VALUES:
                        raise ValueError(f"{sheet.name}.{column.key}: a Y/N column uses a Y/N list")
        for name, value_list in self.lists.items():
            for part in value_list.parts:
                if part not in self.lists or self.lists[part].source in ("combined", "sheet"):
                    raise ValueError(f"list {name}: part {part} must be an enum or database list")
        self._check_asset_classes()
        meta_keys = [m.key for m in self.meta_fields]
        if sorted(meta_keys) != sorted(REQUIRED_META_KEYS):
            raise ValueError(f"meta_fields must be exactly {list(REQUIRED_META_KEYS)}")
        # Lookups raise KeyError, which validation would not report: turn them into errors.
        try:
            for name, value_list in self.lists.items():
                if value_list.source == "sheet":
                    target = self.sheet(value_list.sheet or "")
                    target.column(value_list.column or "")
                    if target.role != "table":
                        raise ValueError(f"list {name}: source sheet must be a table")
            for sheet_name in self.sheet_asset_classes:
                if self.sheet(sheet_name).apply != "holdings_snapshot":
                    raise ValueError(f"{sheet_name}: asset classes are for holdings sheets only")
        except KeyError as exc:
            raise ValueError(str(exc.args[0])) from None
        return self

    def _check_asset_classes(self) -> None:
        """The instrument asset classes of §9.4 are one fixed list. Each holdings sheet allows
        some of them, and a sheet's Type dropdown may only offer those."""
        classes = self.lists.get(ASSET_CLASS_LIST)
        if classes is None or classes.source != "enum":
            raise ValueError(f"the {ASSET_CLASS_LIST} enum list is required (PLAN.md §9.4)")
        known = {v.value for v in classes.values}
        for sheet_name, allowed in self.sheet_asset_classes.items():
            unknown = set(allowed) - known
            if unknown:
                raise ValueError(f"{sheet_name}: unknown asset classes {sorted(unknown)}")
        for sheet in self.sheets:
            if sheet.apply != "holdings_snapshot":
                continue
            on_sheet = set(self.sheet_asset_classes.get(sheet.name, []))
            if not on_sheet:
                raise ValueError(f"{sheet.name}: list its asset classes in sheet_asset_classes")
            for column in sheet.columns:
                # A Type column picks the asset class (Equity's Listed Y/N maps to it too).
                if column.maps_to == "ib_instruments.asset_class" and column.type == "code":
                    type_list = self.lists.get(column.list or "")
                    if type_list is None or type_list.source != "enum":
                        raise ValueError(
                            f"{sheet.name}.{column.key}: asset classes need an enum list"
                        )
                    offered = {v.value for v in type_list.values}
                    if not offered <= on_sheet:
                        raise ValueError(
                            f"{sheet.name}.{column.key}: offers {sorted(offered - on_sheet)}, "
                            "not allowed on this sheet"
                        )

    def sheet(self, name: str) -> Sheet:
        for sheet in self.sheets:
            if sheet.name == name:
                return sheet
        raise KeyError(f"no sheet named {name}")

    def sheet_by_role(self, role: SheetRole) -> Sheet:
        return next(s for s in self.sheets if s.role == role)

    @property
    def visible_sheets(self) -> list[Sheet]:
        return [s for s in self.sheets if not s.hidden]

    @property
    def data_sheets(self) -> list[Sheet]:
        return [s for s in self.sheets if s.has_columns]


def canonical_json(data: Any) -> bytes:
    """The bytes the checksum is taken over: sorted keys, no whitespace, UTF-8."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class LoadedSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    spec: TemplateSpec
    checksum: str  # SHA-256 of the canonical JSON (PLAN.md §9.3 `_meta.spec_checksum`)
    # Columns by sheet that this release reads but does not save (a newer spec added them).
    unsaved: dict[str, list[str]] = {}


class TemplateSpecError(ValueError):
    """The spec JSON is not valid. The message names each problem."""


def parse_spec(raw: bytes | str) -> LoadedSpec:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise TemplateSpecError(f"template spec is not valid JSON: {exc}") from None
    try:
        spec = TemplateSpec.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        raise TemplateSpecError(f"template spec is not valid: {problems}") from None
    return LoadedSpec(spec=spec, checksum=hashlib.sha256(canonical_json(data)).hexdigest())


def spec_path(spec_dir: Path, version: str) -> Path:
    if not VERSION_PATTERN.match(version):
        raise TemplateSpecError(f"not a template version: {version!r}")
    return spec_dir / f"{version}.json"


@lru_cache(maxsize=8)
def load_spec(spec_dir: Path, version: str = "IB-T1.0") -> LoadedSpec:
    path = spec_path(spec_dir, version)
    if not path.is_file():
        raise TemplateSpecError(
            f"template spec {version} not found in {spec_dir} (set IB_TEMPLATE_SPEC_DIR)"
        )
    loaded = parse_spec(path.read_bytes())
    if loaded.spec.version != version:
        raise TemplateSpecError(f"{path.name} declares version {loaded.spec.version}")
    return loaded
