"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import {
  CatalogInspectResponse,
  useConfirmCatalogImportMutation,
  useGetCatalogItemsQuery,
  useGetSuppliersQuery,
  useInspectCatalogMutation,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { AlertTriangle, Check, FolderKanban, SkipForward, Upload } from "lucide-react";

function statusVariant(status: string) {
  switch (status) {
    case "VALID":
      return "success";
    case "REVIEW":
      return "warning";
    case "FAILED":
      return "destructive";
    case "SKIPPED":
      return "outline";
    default:
      return "secondary";
  }
}

export default function CatalogPage() {
  const router = useRouter();
  const fileRef = useRef<HTMLInputElement>(null);
  const { data: suppliers = [] } = useGetSuppliersQuery();
  const [inspectCatalog, { isLoading: inspecting }] = useInspectCatalogMutation();
  const [confirmCatalog, { isLoading: confirming }] = useConfirmCatalogImportMutation();

  const [inspection, setInspection] = useState<CatalogInspectResponse | null>(null);
  const [decisions, setDecisions] = useState<Record<string, "CREATE" | "SKIP">>({});
  const [dragging, setDragging] = useState(false);

  const [filterSupplier, setFilterSupplier] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [searchQ, setSearchQ] = useState("");

  const { data: items = [], isLoading: loadingItems } = useGetCatalogItemsQuery({
    supplier_id: filterSupplier || undefined,
    status: filterStatus || undefined,
    q: searchQ || undefined,
  });

  async function processFile(file: File) {
    const form = new FormData();
    form.append("file", file);

    try {
      const res = await inspectCatalog(form).unwrap();
      if (res.missing_suppliers.length === 0) {
        toast.success(`All suppliers matched — import queued (${res.total_rows} rows)`);
        router.push(`/imports/${res.import_id}`);
        return;
      }
      const initial: Record<string, "CREATE" | "SKIP"> = {};
      for (const m of res.missing_suppliers) {
        initial[m.code] = "CREATE";
      }
      setDecisions(initial);
      setInspection(res);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to inspect catalogue file");
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleFileSelect(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) await processFile(file);
  }

  async function handleDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) await processFile(file);
  }

  function setAll(action: "CREATE" | "SKIP") {
    if (!inspection) return;
    const next: Record<string, "CREATE" | "SKIP"> = {};
    for (const m of inspection.missing_suppliers) {
      next[m.code] = action;
    }
    setDecisions(next);
  }

  async function handleConfirm() {
    if (!inspection) return;
    const payload = inspection.missing_suppliers.map((m) => ({
      code: m.code,
      name: m.name,
      action: decisions[m.code] ?? "CREATE",
    }));

    try {
      const res = await confirmCatalog({
        id: inspection.import_id,
        decisions: payload,
      }).unwrap();
      toast.success(
        `Created ${res.created_suppliers} supplier(s), skipped ${res.skipped_suppliers}`
      );
      setInspection(null);
      router.push(`/imports/${res.import_id}`);
    } catch {
      toast.error("Failed to confirm supplier decisions");
    }
  }

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Multi-Supplier Catalog"
        description="Upload multi-supplier catalogues and browse all supplier products in one place."
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              accept=".csv,.xlsx,.json"
              className="hidden"
              onChange={handleFileSelect}
            />
            <Button size="sm" onClick={() => fileRef.current?.click()} disabled={inspecting}>
              <Upload className="h-4 w-4 mr-1.5" />
              {inspecting ? "Inspecting…" : "Upload Multi-Supplier Catalog"}
            </Button>
          </>
        }
      />

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        onClick={() => fileRef.current?.click()}
        className={`rounded-lg border-2 border-dashed p-6 text-center cursor-pointer transition-colors ${
          dragging
            ? "border-primary bg-primary/5"
            : "border-border hover:border-primary/50 hover:bg-muted/30"
        }`}
      >
        <Upload className="h-6 w-6 mx-auto mb-2 text-muted-foreground" />
        <p className="text-sm font-medium">
          Drag &amp; drop a multi-supplier CSV, XLSX, or JSON file here, or click to browse
        </p>
        <p className="text-xs text-muted-foreground mt-1">
          Detects <span className="font-mono">supplier_id</span> /{" "}
          <span className="font-mono">supplier_name</span> and asks approval before creating missing suppliers.
        </p>
      </div>

      {/* Missing Supplier Approval Gate */}
      {inspection && (
        <Card className="border-amber-300 dark:border-amber-800 bg-amber-50/30 dark:bg-amber-950/20">
          <CardHeader className="pb-3">
            <CardTitle className="text-base flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-amber-600" />
              New Suppliers Detected ({inspection.missing_suppliers.length})
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              {inspection.total_rows} total rows · {inspection.existing_suppliers.length} existing
              supplier(s) matched. Choose whether to create or skip each missing supplier before
              importing.
            </p>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="flex gap-2">
              <Button size="sm" variant="outline" onClick={() => setAll("CREATE")}>
                Approve &amp; Create All
              </Button>
              <Button size="sm" variant="outline" onClick={() => setAll("SKIP")}>
                Skip All Missing
              </Button>
            </div>

            <div className="rounded-md border bg-background overflow-hidden">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/50">
                    <th className="text-left px-4 py-2 font-medium">Code</th>
                    <th className="text-left px-4 py-2 font-medium">Supplier Name</th>
                    <th className="text-right px-4 py-2 font-medium">Rows</th>
                    <th className="text-right px-4 py-2 font-medium">Decision</th>
                  </tr>
                </thead>
                <tbody>
                  {inspection.missing_suppliers.map((m) => {
                    const act = decisions[m.code] ?? "CREATE";
                    return (
                      <tr key={m.code} className="border-b last:border-b-0">
                        <td className="px-4 py-2.5 font-mono text-xs">{m.code}</td>
                        <td className="px-4 py-2.5 font-medium">{m.name}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{m.row_count}</td>
                        <td className="px-4 py-2.5 text-right">
                          <div className="inline-flex gap-1">
                            <Button
                              size="sm"
                              variant={act === "CREATE" ? "default" : "outline"}
                              onClick={() =>
                                setDecisions((prev) => ({ ...prev, [m.code]: "CREATE" }))
                              }
                            >
                              <Check className="h-3.5 w-3.5 mr-1" />
                              Create
                            </Button>
                            <Button
                              size="sm"
                              variant={act === "SKIP" ? "destructive" : "outline"}
                              onClick={() =>
                                setDecisions((prev) => ({ ...prev, [m.code]: "SKIP" }))
                              }
                            >
                              <SkipForward className="h-3.5 w-3.5 mr-1" />
                              Skip
                            </Button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setInspection(null)}>
                Cancel
              </Button>
              <Button onClick={handleConfirm} disabled={confirming}>
                {confirming ? "Starting Import…" : "Confirm & Start Import"}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Unified Catalog Explorer */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center gap-3">
            <CardTitle className="text-base mr-auto">Supplier Catalog Items</CardTitle>
            <Input
              placeholder="Search SKU or title…"
              value={searchQ}
              onChange={(e) => setSearchQ(e.target.value)}
              className="w-56 h-9"
            />
            <select
              aria-label="Filter by supplier"
              value={filterSupplier}
              onChange={(e) => setFilterSupplier(e.target.value)}
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
            >
              <option value="">All Suppliers</option>
              {suppliers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.external_code ? `${s.external_code} · ` : ""}
                  {s.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter by status"
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
              className="h-9 rounded-md border border-input bg-background px-3 text-sm"
            >
              <option value="">All Statuses</option>
              <option value="VALID">VALID</option>
              <option value="REVIEW">REVIEW</option>
              <option value="FAILED">FAILED</option>
              <option value="SKIPPED">SKIPPED</option>
            </select>
          </div>
        </CardHeader>
        <CardContent>
          {loadingItems ? (
            <div className="space-y-2">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-11 w-full" />
              ))}
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={FolderKanban}
              title="No catalog items yet"
              description="Upload a multi-supplier CSV, XLSX, or JSON file above to begin."
            />
          ) : (
            <div className="rounded-lg border bg-card overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/50">
                    <th className="text-left px-3 py-2.5 font-medium">Supplier</th>
                    <th className="text-left px-3 py-2.5 font-medium">SKU</th>
                    <th className="text-left px-3 py-2.5 font-medium">Title</th>
                    <th className="text-left px-3 py-2.5 font-medium">Brand</th>
                    <th className="text-right px-3 py-2.5 font-medium">Price</th>
                    <th className="text-left px-3 py-2.5 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr key={item.id} className="border-b last:border-b-0 hover:bg-muted/30">
                      <td className="px-3 py-2.5 text-xs">
                        <div className="font-medium">{item.supplier_name}</div>
                        <div className="font-mono text-muted-foreground">{item.supplier_code}</div>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-xs">{item.supplier_sku ?? "—"}</td>
                      <td className="px-3 py-2.5 font-medium max-w-xs truncate">{item.title}</td>
                      <td className="px-3 py-2.5 text-muted-foreground">{item.brand ?? "—"}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums">
                        {item.price != null ? `${item.currency ?? ""} ${item.price}` : "—"}
                      </td>
                      <td className="px-3 py-2.5">
                        <Badge variant={statusVariant(item.status) as any}>{item.status}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
