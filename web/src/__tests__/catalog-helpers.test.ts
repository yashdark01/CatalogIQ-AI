import { describe, expect, it } from "vitest";
import { IMPORT_WIZARD_STEPS } from "@/components/ui/import-stepper";
import {
  extractApiErrorDetail,
  hasRouteAccess,
  importStatusVariant,
  importStepIndex,
  isStaleVersionConflict,
  isTerminalImportStatus,
  parseImportSseEvent,
  unwrapApiEnvelope,
  validateImportFileSelection,
} from "@/lib/catalog-helpers";

describe("import SSE and wizard helpers", () => {
  it("maps workflow steps and terminal states accurately", () => {
    expect(IMPORT_WIZARD_STEPS).toHaveLength(6);
    expect(IMPORT_WIZARD_STEPS[0].label).toBe("Upload");
    expect(IMPORT_WIZARD_STEPS[5].label).toBe("Submit");

    expect(importStepIndex("QUEUED", "QUEUED")).toBe(0);
    expect(importStepIndex("ACQUIRING_LEASE", "PROCESSING")).toBe(1);
    expect(importStepIndex("DOWNLOADING_FILE", "PROCESSING")).toBe(2);
    expect(importStepIndex("PARSING_BATCH", "PROCESSING")).toBe(3);
    expect(importStepIndex("PERSISTING_BATCH", "PROCESSING")).toBe(4);
    expect(importStepIndex("ANY", "COMPLETED")).toBe(5);
    expect(importStepIndex("ANY", "PARTIALLY_COMPLETED")).toBe(5);

    expect(isTerminalImportStatus("COMPLETED")).toBe(true);
    expect(isTerminalImportStatus("failed")).toBe(true);
    expect(isTerminalImportStatus("PROCESSING")).toBe(false);
    expect(isTerminalImportStatus(null)).toBe(false);
  });

  it("maps status badges safely", () => {
    expect(importStatusVariant("COMPLETED")).toBe("success");
    expect(importStatusVariant("VALID")).toBe("success");
    expect(importStatusVariant("FAILED")).toBe("destructive");
    expect(importStatusVariant("REVIEW")).toBe("warning");
    expect(importStatusVariant("PROCESSING")).toBe("secondary");
    expect(importStatusVariant("UNKNOWN")).toBe("outline");
  });

  it("parses valid SSE JSON payloads and rejects malformed events", () => {
    expect(parseImportSseEvent("")).toBeNull();
    expect(parseImportSseEvent("   ")).toBeNull();
    expect(parseImportSseEvent("{not json")).toBeNull();
    expect(parseImportSseEvent(JSON.stringify({ status: "QUEUED" }))).toBeNull();

    const ev = parseImportSseEvent(
      JSON.stringify({
        import_id: "imp-123",
        step: "PARSING_BATCH",
        status: "PROCESSING",
        message: "Batch 1",
        total_rows: 100,
        processed_rows: 50,
        valid_rows: 45,
        review_rows: 5,
        failed_rows: 0,
      })
    );
    expect(ev).toMatchObject({
      import_id: "imp-123",
      step: "PARSING_BATCH",
      status: "PROCESSING",
      total_rows: 100,
      processed_rows: 50,
    });
  });
});

describe("API envelope and conflict helpers", () => {
  it("unwraps data envelopes and preserves raw objects", () => {
    expect(unwrapApiEnvelope({ data: { ok: true }, request_id: "r1" })).toEqual({ ok: true });
    expect(unwrapApiEnvelope({ plain: 42 })).toEqual({ plain: 42 });
  });

  it("extracts API error detail and identifies 409 version conflicts", () => {
    expect(extractApiErrorDetail({ status: 409, data: { detail: "Stale version" } })).toBe(
      "Stale version"
    );
    expect(extractApiErrorDetail({ error: "Network failure" })).toBe("Network failure");
    expect(extractApiErrorDetail(null, "Default message")).toBe("Default message");

    expect(isStaleVersionConflict({ status: 409 })).toBe(true);
    expect(isStaleVersionConflict({ originalStatus: 409 })).toBe(true);
    expect(isStaleVersionConflict({ status: 422 })).toBe(false);
    expect(isStaleVersionConflict(null)).toBe(false);
  });
});

describe("RBAC route guard and file selection validation", () => {
  it("enforces route access across all six RBAC roles", () => {
    expect(hasRouteAccess("tenant_admin", "/admin")).toBe(true);
    expect(hasRouteAccess("tenant_admin", "/imports/new")).toBe(true);

    expect(hasRouteAccess("catalogue_manager", "/admin")).toBe(false);
    expect(hasRouteAccess("catalogue_manager", "/reviews")).toBe(true);

    expect(hasRouteAccess("supplier_operator", "/imports/new")).toBe(true);
    expect(hasRouteAccess("supplier_operator", "/products")).toBe(false);
    expect(hasRouteAccess("supplier_operator", "/admin")).toBe(false);

    expect(hasRouteAccess("reviewer", "/reviews")).toBe(true);
    expect(hasRouteAccess("reviewer", "/imports/new")).toBe(false);
    expect(hasRouteAccess("reviewer", "/imports/job-1")).toBe(true);

    expect(hasRouteAccess("analyst", "/products")).toBe(true);
    expect(hasRouteAccess("analyst", "/imports/new")).toBe(false);

    expect(hasRouteAccess("integration_service", "/listings")).toBe(true);
    expect(hasRouteAccess("integration_service", "/reviews")).toBe(false);
    expect(hasRouteAccess(null, "/dashboard")).toBe(false);
  });

  it("validates upload extension, emptiness, and byte size ceiling", () => {
    expect(validateImportFileSelection("catalog.csv", 1024)).toEqual({ ok: true });
    expect(validateImportFileSelection("catalog.XLSX", 2048)).toEqual({ ok: true });
    expect(validateImportFileSelection("catalog.json", 512)).toEqual({ ok: true });

    expect(validateImportFileSelection("malware.exe", 100)).toEqual({
      ok: false,
      error: "Unsupported file extension; use CSV, XLSX, or JSON.",
    });
    expect(validateImportFileSelection("empty.csv", 0)).toEqual({
      ok: false,
      error: "Selected file is empty.",
    });
    expect(validateImportFileSelection("huge.csv", 60 * 1024 * 1024).ok).toBe(false);
  });
});
