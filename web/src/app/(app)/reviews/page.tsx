"use client";

import { memo, useEffect, useState } from "react";
import { toast } from "sonner";
import { extractApiErrorDetail, isStaleVersionConflict } from "@/lib/catalog-helpers";
import {
  ReviewTask,
  useAssignReviewMutation,
  useDecideReviewMutation,
  useGetAuditEventsQuery,
  useGetReviewsQuery,
} from "@/store/catalogApi";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AlertTriangle,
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

const ReviewCard = memo(function ReviewCard({ r }: { r: ReviewTask }) {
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
  const [confirmAction, setConfirmAction] = useState<"REJECTED" | "MERGE" | null>(null);

  async function handleAssign() {
    try {
      await assignReview(r.id).unwrap();
      toast.success("Assigned to you");
    } catch {
      toast.error("Failed to assign review");
    }
  }

  async function submitDecision(
    decision: "APPROVED" | "REJECTED" | "EDIT_APPROVE" | "MERGE"
  ) {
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
    } catch (err: unknown) {
      if (isStaleVersionConflict(err)) {
        toast.error("This item was modified concurrently — please refresh before retrying.");
      } else {
        toast.error(extractApiErrorDetail(err, "Failed to submit decision"));
      }
    }
  }

  function handleDecide(
    decision: "APPROVED" | "REJECTED" | "EDIT_APPROVE" | "MERGE"
  ) {
    if (decision === "REJECTED" || decision === "MERGE") {
      setConfirmAction(decision);
      return;
    }
    void submitDecision(decision);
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
          <Tabs
            value={viewMode}
            onValueChange={(v) => setViewMode(v as "visual" | "json")}
          >
            <TabsList>
              <TabsTrigger value="visual" className="gap-1">
                <Eye className="h-3.5 w-3.5" />
                Visual
              </TabsTrigger>
              <TabsTrigger value="json" className="gap-1">
                <Code2 className="h-3.5 w-3.5" />
                JSON
              </TabsTrigger>
            </TabsList>
          </Tabs>
          {r.assigned_to && (
            <Badge variant="secondary" className="gap-1">
              <UserCheck className="h-3 w-3" />
              Assigned
            </Badge>
          )}
          <Badge variant="warning">{r.status}</Badge>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-4">
        <Alert variant="warning">
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
          <div>
            <AlertTitle>Review Reason</AlertTitle>
            <AlertDescription>{r.reason}</AlertDescription>
          </div>
        </Alert>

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
              <Card className="bg-muted/20">
                <CardHeader className="py-2.5 px-4">
                  <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
                    Supplier Source Values
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <Table className="text-xs">
                    <TableBody>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Title</TableCell>
                        <TableCell className="font-medium text-right truncate max-w-[220px] py-2">
                          {String(norm.title ?? "—")}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Brand</TableCell>
                        <TableCell className="font-medium text-right py-2">
                          {String(norm.brand ?? "—")}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Price</TableCell>
                        <TableCell className="font-medium text-right tabular-nums py-2">
                          {norm.price != null ? `${norm.currency ?? ""} ${norm.price}` : "—"}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Barcode / GTIN</TableCell>
                        <TableCell className="font-mono text-right py-2">
                          {String(norm.barcode ?? raw.gtin ?? "—")}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">MPN</TableCell>
                        <TableCell className="font-mono text-right py-2">
                          {String(raw.mpn ?? "—")}
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="py-2.5 px-4">
                  <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
                    AI Proposed &amp; Evidence
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <Table className="text-xs">
                    <TableBody>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Brand</TableCell>
                        <TableCell className="font-medium text-right py-2">
                          {validated.brand?.value ?? "—"}{" "}
                          {validated.brand?.source && (
                            <span className="text-[10px] text-muted-foreground">
                              ({validated.brand.source} ·{" "}
                              {Math.round((validated.brand.confidence ?? 0) * 100)}%)
                            </span>
                          )}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Model</TableCell>
                        <TableCell className="font-medium text-right py-2">
                          {validated.model_number?.value ?? "—"}{" "}
                          {validated.model_number?.source && (
                            <span className="text-[10px] text-muted-foreground">
                              ({validated.model_number.source})
                            </span>
                          )}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="text-muted-foreground py-2">Category</TableCell>
                        <TableCell className="font-medium text-right py-2">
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
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>

                  {aiAttrEntries.length > 0 && (
                    <div className="p-3 border-t flex flex-wrap gap-1.5">
                      {aiAttrEntries.map(([k, v]) => (
                        <Badge key={k} variant="secondary" className="font-normal">
                          <span className="text-muted-foreground mr-1">{k}:</span>
                          <span className="font-medium">{String(v?.value ?? v)}</span>
                        </Badge>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>

            {/* Match Candidate Evidence */}
            {r.match && r.match.evidence?.length > 0 && (
              <Card>
                <CardHeader className="py-2.5 px-4">
                  <CardTitle className="text-xs">
                    Match Candidate ({r.match.decision} · Score {(r.match.score * 100).toFixed(0)}%)
                  </CardTitle>
                </CardHeader>
                <CardContent className="pt-0 pb-3 px-4 flex flex-wrap gap-1.5">
                  {r.match.evidence.map((ev, i) => (
                    <Badge key={i} variant="secondary">
                      {ev}
                    </Badge>
                  ))}
                </CardContent>
              </Card>
            )}

            {/* Warnings */}
            {warnings.length > 0 && (
              <Alert variant="destructive">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <div>
                  <AlertTitle className="mb-1">Validation Warnings</AlertTitle>
                  <AlertDescription>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </div>
              </Alert>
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
        <Separator />
        <div className="flex flex-wrap items-center gap-2">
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

      <AlertDialog
        open={Boolean(confirmAction)}
        onOpenChange={(open) => !open && setConfirmAction(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirmAction === "REJECTED"
                ? "Reject this product review?"
                : "Merge into existing canonical product?"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirmAction === "REJECTED"
                ? "This marks the supplier product as rejected and removes it from the pending queue."
                : "This links the supplier offer to the matched canonical product."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const action = confirmAction;
                setConfirmAction(null);
                if (action) void submitDecision(action);
              }}
            >
              {confirmAction === "REJECTED" ? "Reject" : "Confirm Merge"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
});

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
          <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)}>
            <TabsList>
              {(["PENDING", "APPROVED", "REJECTED"] as const).map((st) => (
                <TabsTrigger key={st} value={st}>
                  {st === "PENDING"
                    ? `Pending (${tab === "PENDING" ? reviews.length : "…"})`
                    : st.charAt(0) + st.slice(1).toLowerCase()}
                </TabsTrigger>
              ))}
              <TabsTrigger value="AUDIT" className="gap-1">
                <History className="h-3.5 w-3.5" />
                Audit History
              </TabsTrigger>
            </TabsList>
          </Tabs>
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
        <div className="rounded-lg border bg-card overflow-hidden">
          <Table className="text-xs">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="px-3">When</TableHead>
                <TableHead className="px-3">Entity</TableHead>
                <TableHead className="px-3">Action</TableHead>
                <TableHead className="px-3">Note</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {auditEvents.map((e) => (
                <TableRow key={e.id}>
                  <TableCell className="px-3 py-2 text-muted-foreground">
                    {new Date(e.created_at).toLocaleString()}
                  </TableCell>
                  <TableCell className="px-3 py-2 font-mono">
                    {e.entity_type}:{e.entity_id.slice(0, 8)}
                  </TableCell>
                  <TableCell className="px-3 py-2">
                    <Badge variant="outline">{e.action}</Badge>
                  </TableCell>
                  <TableCell className="px-3 py-2 text-muted-foreground">{e.reason || "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
