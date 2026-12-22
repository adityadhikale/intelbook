// Audit log helpers (PLAN.md §23.2): readable names, what changed, and the CSV download.
import type { AdminAuditSearchAuditParams } from "@/api/generated/model";
import { fileNameFrom, saveBlob } from "@/lib/uploads";
import { API_PREFIX, api, toApiError } from "@/services/api";

const UPPER = new Set(["mfa", "pan", "pms"]);

/** SETTINGS_CHANGE -> "Settings change", MFA_RESET -> "MFA reset", holding_line -> "Holding line". */
export function readable(code: string): string {
  const words = code.toLowerCase().split("_").map((w) => (UPPER.has(w) ? w.toUpperCase() : w));
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

type State = Record<string, unknown> | null;

export interface FieldChange {
  field: string;
  before: string;
  after: string;
  changed: boolean;
}

function asText(value: unknown): string {
  if (value === undefined || value === null || value === "") return "—";
  return typeof value === "object" ? JSON.stringify(value, null, 1) : String(value);
}

/** Every field of either state, the changed ones first. */
export function fieldChanges(before: State, after: State): FieldChange[] {
  const fields = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])];
  return fields
    .map((field) => {
      const [b, a] = [asText(before?.[field]), asText(after?.[field])];
      return { field, before: b, after: a, changed: b !== a };
    })
    .sort((x, y) => Number(y.changed) - Number(x.changed));
}

/** Downloads the matching rows. Throws an ApiError with the server's message on failure. */
export async function downloadAuditCsv(params: AdminAuditSearchAuditParams): Promise<string> {
  try {
    const response = await api.get<Blob>(`${API_PREFIX}/admin/audit-log/export`, {
      params,
      responseType: "blob",
      timeout: 120_000,
    });
    const name = fileNameFrom(
      response.headers["content-disposition"] as string | undefined,
      "IntelBook_audit-log.csv",
    );
    saveBlob(response.data, name);
    return name;
  } catch (e) {
    throw toApiError(e);
  }
}
