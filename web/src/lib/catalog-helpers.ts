export interface LiveImportEvent {
  import_id: string;
  step: string;
  status: string;
  message: string;
  total_rows: number;
  processed_rows: number;
  valid_rows: number;
  review_rows: number;
  failed_rows: number;
  mapping_version?: number | null;
  error_summary?: string | null;
  timestamp?: string;
}

export const TERMINAL_IMPORT_STATUSES = new Set([
  "COMPLETED",
  "PARTIALLY_COMPLETED",
  "CANCELLED",
  "FAILED",
  "DONE",
]);

export function isTerminalImportStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  return TERMINAL_IMPORT_STATUSES.has(status.toUpperCase());
}

export function importStepIndex(step: string, status: string): number {
  if (isTerminalImportStatus(status)) return 5;
  switch (step) {
    case "QUEUED":
      return 0;
    case "ACQUIRING_LEASE":
      return 1;
    case "DOWNLOADING_FILE":
      return 2;
    case "PARSING_BATCH":
      return 3;
    case "PERSISTING_BATCH":
      return 4;
    default:
      return status === "PROCESSING" ? 3 : 0;
  }
}

export function importStatusVariant(
  status: string
): "warning" | "secondary" | "success" | "destructive" | "outline" {
  switch (status) {
    case "QUEUED":
      return "warning";
    case "PROCESSING":
      return "secondary";
    case "COMPLETED":
    case "DONE":
    case "VALID":
      return "success";
    case "PARTIALLY_COMPLETED":
    case "REVIEW":
      return "warning";
    case "FAILED":
      return "destructive";
    default:
      return "outline";
  }
}

export function parseImportSseEvent(raw: string): LiveImportEvent | null {
  if (!raw || !raw.trim()) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<LiveImportEvent>;
    if (!parsed || typeof parsed !== "object" || !parsed.import_id || !parsed.status) {
      return null;
    }
    return {
      import_id: String(parsed.import_id),
      step: String(parsed.step || parsed.status),
      status: String(parsed.status),
      message: String(parsed.message || ""),
      total_rows: Number(parsed.total_rows ?? 0),
      processed_rows: Number(parsed.processed_rows ?? 0),
      valid_rows: Number(parsed.valid_rows ?? 0),
      review_rows: Number(parsed.review_rows ?? 0),
      failed_rows: Number(parsed.failed_rows ?? 0),
      mapping_version: parsed.mapping_version ?? null,
      error_summary: parsed.error_summary ?? null,
      timestamp: parsed.timestamp,
    };
  } catch {
    return null;
  }
}

export function unwrapApiEnvelope<T>(payload: unknown): T {
  if (payload && typeof payload === "object" && "data" in payload) {
    return (payload as { data: T }).data;
  }
  return payload as T;
}

export function extractApiErrorDetail(err: unknown, fallback = "Request failed"): string {
  if (!err || typeof err !== "object") return fallback;
  const e = err as { data?: { detail?: unknown; message?: unknown }; status?: number; error?: string };
  if (e.data && typeof e.data === "object") {
    if (typeof e.data.detail === "string" && e.data.detail.trim()) return e.data.detail;
    if (typeof e.data.message === "string" && e.data.message.trim()) return e.data.message;
  }
  if (typeof e.error === "string" && e.error.trim()) return e.error;
  return fallback;
}

export function isStaleVersionConflict(err: unknown): boolean {
  if (!err || typeof err !== "object") return false;
  const e = err as { status?: number; originalStatus?: number };
  return e.status === 409 || e.originalStatus === 409;
}

export const ROLE_ALLOWED_ROUTES: Record<string, string[]> = {
  tenant_admin: [
    "/dashboard",
    "/catalog",
    "/suppliers",
    "/imports",
    "/imports/new",
    "/products",
    "/reviews",
    "/listings",
    "/admin",
  ],
  catalogue_manager: [
    "/dashboard",
    "/catalog",
    "/suppliers",
    "/imports",
    "/imports/new",
    "/products",
    "/reviews",
    "/listings",
  ],
  supplier_operator: ["/dashboard", "/catalog", "/suppliers", "/imports", "/imports/new"],
  reviewer: ["/dashboard", "/catalog", "/imports", "/products", "/reviews", "/listings"],
  analyst: [
    "/dashboard",
    "/catalog",
    "/suppliers",
    "/imports",
    "/products",
    "/reviews",
    "/listings",
  ],
  integration_service: [
    "/dashboard",
    "/catalog",
    "/suppliers",
    "/imports",
    "/imports/new",
    "/products",
    "/listings",
  ],
};

export function hasRouteAccess(role: string | null | undefined, pathname: string): boolean {
  if (!role) return false;
  const allowed = ROLE_ALLOWED_ROUTES[role];
  if (!allowed) return false;
  return allowed.some((route) => {
    if (route === "/imports/new") return pathname === "/imports/new";
    if (route === "/imports") {
      return pathname === "/imports" || (pathname.startsWith("/imports/") && pathname !== "/imports/new");
    }
    return pathname === route || pathname.startsWith(`${route}/`);
  });
}

const ALLOWED_UPLOAD_EXTENSIONS = new Set([".csv", ".xlsx", ".json"]);

export function validateImportFileSelection(
  filename: string,
  byteSize: number,
  maxBytes = 50 * 1024 * 1024
): { ok: true } | { ok: false; error: string } {
  const lower = filename.trim().toLowerCase();
  const dot = lower.lastIndexOf(".");
  const ext = dot >= 0 ? lower.slice(dot) : "";
  if (!ALLOWED_UPLOAD_EXTENSIONS.has(ext)) {
    return { ok: false, error: "Unsupported file extension; use CSV, XLSX, or JSON." };
  }
  if (byteSize <= 0) {
    return { ok: false, error: "Selected file is empty." };
  }
  if (byteSize > maxBytes) {
    return {
      ok: false,
      error: `File exceeds maximum allowed size (${Math.round(maxBytes / (1024 * 1024))} MB).`,
    };
  }
  return { ok: true };
}
