"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import {
  ReviewTask,
  useAssignReviewMutation,
  useDecideReviewMutation,
  useGetAuditEventsQuery,
  useGetReviewsQuery,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Check,
  ClipboardCheck,
  Code2,
  Eye,
  GitMerge,
  History,
  Pencil,
  UserCheck,
  X,
} from "lucide-react";

function ReviewCard({ r }: { r: ReviewTask }) {
  const [viewMode, setViewMode] = useState<"visual" | "json">("visual");
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");

  const norm = (r.normalized_data || {}) as Record<string, any>;
  const raw = (r.raw_data || {}) as Record<string, any>;
  const enrich = (r.enrichment || {}) as Record<string, any>;
  const validated = (enrich.validated_output || {}) as Record<string, any>;
  const extracted = (validated.extracted_attributes || {}) as Record<string, any>;
  const warnings = (validated.warnings || []) as string[];

  const aiAttrEntries = Object.entries(extracted);
  const categoryField = validated.category_path;
  const categoryValue =
    categoryField && typeof categoryField === "object"
      ? categoryField.value
      : categoryField;
  const categorySource =
    categoryField && typeof categoryField === "object" ? categoryField.source : null;
  const categoryConfidence =
    categoryField && typeof categoryField === "object" ? categoryField.confidence : null;

  const [overrides, setOverrides] = useState({
    canonical_title: String(r.canonical_product?.canonical_title ?? norm.title ?? ""),
    brand: String(
      r.canonical_product?.brand ?? norm.brand ?? validated.brand?.value ?? ""
    ),
    model: String(
      r.canonical_product?.model ?? validated.model_number?.value ?? ""
    ),
    category_path: String(
      r.canonical_product?.category_path ?? categoryValue ?? ""
    ),
  });

  useEffect(() => {
    setOverrides({
      canonical_title: String(r.canonical_product?.canonical_title ?? norm.title ?? ""),
      brand: String(
        r.canonical_product?.brand ?? norm.brand ?? validated.brand?.value ?? ""
      ),
      model: String(
        r.canonical_product?.model ?? validated.model_number?.value ?? ""
      ),
      category_path: String(
        r.canonical_product?.category_path ?? categoryValue ?? ""
      ),
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [r.id, r.supplier_product_version]);

  const [assignReview, { isLoading: assigning }] = useAssignReviewMutation();
  const [decideReview, { isLoading: deciding }] = useDecideReviewMutation();

  async function handleAssign() {
    try {
      await assignReview(r.id).unwrap();
      toast.success("Assigned to you");
    } catch {
      toast.error("Failed to assign review");
    }
  }

  async function handleDecide(
    decision: "APPROVED" | "REJECTED" | "EDIT_APPROVE" | "MERGE"
  ) {
    if (
      decision === "REJECTED" &&
      !window.confirm("Reject this product review? This marks the item as rejected.")
    ) {
      return;
    }
    if (
      decision === "MERGE" &&
      !window.confirm("Merge this supplier product into the existing canonical product?")
    ) {
      return;
    }
    try {
      await decideReview({
        id: r.id,
        decision,
        note: note.trim() || undefined,
        expected_version: r.supplier_product_version,
        field_overrides: decision === "EDIT_APPROVE" ? overrides : undefined,
        target_canonical_id:
          decision === "MERGE"
            ? r.match?.canonical_product_id ?? r.canonical_product_id ?? undefined
            : undefined,
      }).unwrap();
      toast.success(`Review ${decision.toLowerCase().replace("_", " ")}`);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to submit decision");
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4 pb-3">
        <div>
          <CardTitle className="text-base">
            {String(norm.title || raw.product_title || r.supplier_sku || "Product")}
          </CardTitle>
          <p className="text-xs text-muted-foreground mt-1">
            SKU: <span className="font-mono">{r.supplier_sku ?? "—"}</span> · v
            {r.supplier_product_version}
            {r.model_name ? ` · Model: ${r.model_name}` : ""}
            {enrich.quality_score != null ? ` · Quality: ${enrich.quality_score}/100` : ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {/* Visual | JSON Tab Switcher */}
          <div className="inline-flex rounded-md border bg-muted/40 p-0.5">
            <button
              type="button"
              onClick={() => setViewMode("visual")}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium transition-colors ${
                viewMode === "visual"
                  ? "bg-background shadow-sm text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <Eye className="h-3.5 w-3.5" />
              Visual
            </button>
            <button
              type="button"
              onClick={() => setViewMode("json")}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium transition-colors ${
                viewMode === "json"
                  ? "bg-background shadow-sm text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              JSON
            </button>
          </div>
          <Badge variant="warning">{r.status}</Badge>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        <div className="text-xs text-amber-800 dark:text-amber-200 bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800/60 rounded px-3 py-2">
          <strong>Review Reason:</strong> {r.reason}
        </div>

        {viewMode === "json" ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <p className="text-xs font-medium mb-1 text-muted-foreground">
                Source / Normalized Data
              </p>
              <pre className="text-xs bg-muted/50 p-3 rounded overflow-x-auto max-h-64">
                {JSON.stringify({ normalized_data: norm, raw_data: raw }, null, 2)}
              </pre>
            </div>
            <div>
              <p className="text-xs font-medium mb-1 text-muted-foreground">
                AI Enrichment &amp; Match Output
              </p>
              <pre className="text-xs bg-muted/50 p-3 rounded overflow-x-auto max-h-64">
                {JSON.stringify({ enrichment: enrich, match: r.match }, null, 2)}
              </pre>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {/* Side-by-side Source vs AI Proposed */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="rounded-md border p-3 bg-muted/20">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground mb-2">
                  Supplier Source Values
                </p>
                <dl className="grid grid-cols-2 gap-y-1.5 text-xs">
                  <dt className="text-muted-foreground">Title</dt>
                  <dd className="font-medium truncate">{String(norm.title ?? "—")}</dd>
                  <dt className="text-muted-foreground">Brand</dt>
                  <dd className="font-medium">{String(norm.brand ?? "—")}</dd>
                  <dt className="text-muted-foreground">Price</dt>
                  <dd className="font-medium">
                    {norm.price != null ? `${norm.currency ?? ""} ${norm.price}` : "—"}
                  </dd>
                  <dt className="text-muted-foreground">Barcode / GTIN</dt>
                  <dd className="font-mono">{String(norm.barcode ?? raw.gtin ?? "—")}</dd>
                  <dt className="text-muted-foreground">MPN</dt>
                  <dd className="font-mono">{String(raw.mpn ?? "—")}</dd>
                </dl>
              </div>

              <div className="rounded-md border p-3">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground mb-2">
                  AI Proposed &amp; Evidence
                </p>
                <dl className="grid grid-cols-2 gap-y-1.5 text-xs">
                  <dt className="text-muted-foreground">Brand</dt>
                  <dd className="font-medium">
                    {validated.brand?.value ?? "—"}{" "}
                    {validated.brand?.source && (
                      <span className="text-[10px] text-muted-foreground">
                        ({validated.brand.source} · {Math.round((validated.brand.confidence ?? 0) * 100)}%)
                      </span>
                    )}
                  </dd>
                  <dt className="text-muted-foreground">Model</dt>
                  <dd className="font-medium">
                    {validated.model_number?.value ?? "—"}{" "}
                    {validated.model_number?.source && (
                      <span className="text-[10px] text-muted-foreground">
                        ({validated.model_number.source})
                      </span>
                    )}
                  </dd>
                  <dt className="text-muted-foreground">Category</dt>
                  <dd className="font-medium">
                    {categoryValue ?? "—"}{" "}
                    {categorySource && (
                      <span className="text-[10px] text-muted-foreground">
                        ({categorySource}
                        {categoryConfidence != null
                          ? ` · ${Math.round(categoryConfidence * 100)}%`
                          : ""}
                        )
                      </span>
                    )}
                  </dd>
                </dl>

                {aiAttrEntries.length > 0 && (
                  <div className="mt-3 pt-2 border-t flex flex-wrap gap-1.5">
                    {aiAttrEntries.map(([k, v]) => (
                      <span
                        key={k}
                        className="inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-[11px]"
                      >
                        <span className="text-muted-foreground">{k}:</span>
                        <span className="font-medium">{String(v?.value ?? v)}</span>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Match Candidate Evidence */}
            {r.match && r.match.evidence?.length > 0 && (
              <div className="rounded-md border p-3 text-xs">
                <p className="font-semibold mb-1.5">
                  Match Candidate ({r.match.decision} · Score {(r.match.score * 100).toFixed(0)}%)
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {r.match.evidence.map((ev, i) => (
                    <Badge key={i} variant="secondary">
                      {ev}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            {/* Warnings */}
            {warnings.length > 0 && (
              <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-xs text-destructive">
                <p className="font-semibold mb-1">Validation Warnings:</p>
                <ul className="list-disc pl-4 space-y-0.5">
                  {warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              </div>
            )}

            {/* Inline Edit Overrides */}
            {editing && (
              <div className="rounded-md border p-3 bg-muted/20 grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <Label className="text-xs">Canonical Title</Label>
                  <Input
                    value={overrides.canonical_title}
                    onChange={(e) =>
                      setOverrides((p) => ({ ...p, canonical_title: e.target.value }))
                    }
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <Label className="text-xs">Brand</Label>
                  <Input
                    value={overrides.brand}
                    onChange={(e) => setOverrides((p) => ({ ...p, brand: e.target.value }))}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <Label className="text-xs">Model</Label>
                  <Input
                    value={overrides.model}
                    onChange={(e) => setOverrides((p) => ({ ...p, model: e.target.value }))}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <Label className="text-xs">Category Path</Label>
                  <Input
                    value={overrides.category_path}
                    onChange={(e) =>
                      setOverrides((p) => ({ ...p, category_path: e.target.value }))
                    }
                  />
                </div>
              </div>
            )}
          </div>
        )}

        {/* Reviewer Note & Action Bar */}
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t">
          <Input
            placeholder="Reviewer note (optional)…"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="h-9 max-w-xs text-xs"
          />
          <div className="ml-auto flex flex-wrap gap-2">
            {!r.assigned_to && (
              <Button size="sm" variant="ghost" disabled={assigning} onClick={handleAssign}>
                <UserCheck className="h-4 w-4 mr-1" />
                Assign to me
              </Button>
            )}
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setViewMode("visual");
                setEditing((v) => !v);
              }}
            >
              <Pencil className="h-3.5 w-3.5 mr-1" />
              {editing ? "Close Edit" : "Edit"}
            </Button>
            {r.match?.decision === "REVIEW" && r.match.canonical_product_id && (
              <Button
                size="sm"
                variant="secondary"
                disabled={deciding}
                onClick={() => handleDecide("MERGE")}
              >
                <GitMerge className="h-4 w-4 mr-1" />
                Merge into Existing
              </Button>
            )}
            <Button
              size="sm"
              variant="outline"
              disabled={deciding}
              onClick={() => handleDecide("REJECTED")}
            >
              <X className="h-4 w-4 mr-1 text-destructive" />
              Reject
            </Button>
            {editing ? (
              <Button
                size="sm"
                disabled={deciding}
                onClick={() => handleDecide("EDIT_APPROVE")}
              >
                <Check className="h-4 w-4 mr-1" />
                Save &amp; Approve
              </Button>
            ) : (
              <Button
                size="sm"
                disabled={deciding}
                onClick={() => handleDecide("APPROVED")}
              >
                <Check className="h-4 w-4 mr-1" />
                Approve
              </Button>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export default function ReviewsPage() {
  const [tab, setTab] = useState<"PENDING" | "APPROVED" | "REJECTED" | "AUDIT">("PENDING");
  const { data: reviews = [], isLoading } = useGetReviewsQuery(
    tab === "AUDIT" ? "PENDING" : tab
  );
  const { data: auditEvents = [], isLoading: loadingAudit } = useGetAuditEventsQuery(undefined, {
    skip: tab !== "AUDIT",
  });

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Human Review Queue"
        description="Compare source vs. AI proposed values, resolve variant matches, or inspect JSON."
        actions={
          <div className="inline-flex rounded-md border bg-muted/40 p-0.5 flex-wrap">
            {(["PENDING", "APPROVED", "REJECTED"] as const).map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => setTab(st)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                  tab === st
                    ? "bg-background shadow-sm text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {st === "PENDING"
                  ? `Pending (${tab === "PENDING" ? reviews.length : "…"})`
                  : st.charAt(0) + st.slice(1).toLowerCase()}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setTab("AUDIT")}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                tab === "AUDIT"
                  ? "bg-background shadow-sm text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <History className="h-3.5 w-3.5" />
              Audit History
            </button>
          </div>
        }
      />

      {tab !== "AUDIT" ? (
        isLoading ? (
          <div className="space-y-3">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-36 w-full" />
            ))}
          </div>
        ) : reviews.length === 0 ? (
          <EmptyState
            icon={ClipboardCheck}
            title={`No ${tab.toLowerCase()} review tasks`}
            description="Items flagged by AI confidence or fuzzy matching will appear here for human review."
          />
        ) : (
          <div className="flex flex-col gap-4">
            {reviews.map((r) => (
              <ReviewCard key={r.id} r={r} />
            ))}
          </div>
        )
      ) : loadingAudit ? (
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : auditEvents.length === 0 ? (
        <EmptyState
          icon={History}
          title="No audit events yet"
          description="Human review decisions and approvals will be logged here."
        />
      ) : (
        <div className="rounded-lg border bg-card overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b bg-muted/50">
                <th className="text-left px-3 py-2.5 font-medium">When</th>
                <th className="text-left px-3 py-2.5 font-medium">Entity</th>
                <th className="text-left px-3 py-2.5 font-medium">Action</th>
                <th className="text-left px-3 py-2.5 font-medium">Note</th>
              </tr>
            </thead>
            <tbody>
              {auditEvents.map((e) => (
                <tr key={e.id} className="border-b last:border-b-0">
                  <td className="px-3 py-2 text-muted-foreground">
                    {new Date(e.created_at).toLocaleString()}
                  </td>
                  <td className="px-3 py-2 font-mono">
                    {e.entity_type}:{e.entity_id.slice(0, 8)}
                  </td>
                  <td className="px-3 py-2">
                    <Badge variant="outline">{e.action}</Badge>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{e.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
