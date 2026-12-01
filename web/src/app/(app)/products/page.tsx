"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import {
  CanonicalProduct,
  useApproveProductMutation,
  useGetProductsQuery,
  usePublishProductMutation,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet } from "@/components/ui/sheet";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { useAppSelector } from "@/store/hooks";
import { Boxes, Check, ClipboardCheck, Search, Send, Store } from "lucide-react";

function statusVariant(status: string) {
  switch (status) {
    case "APPROVED":
    case "READY_FOR_APPROVAL":
      return "success";
    case "NEEDS_REVIEW":
      return "warning";
    case "REJECTED":
      return "destructive";
    default:
      return "outline";
  }
}

export default function ProductsPage() {
  const role = useAppSelector((s) => s.auth.user?.role);
  const canManageCatalog = role === "tenant_admin" || role === "catalogue_manager";
  const { data: products = [], isLoading } = useGetProductsQuery();
  const [approveProduct] = useApproveProductMutation();
  const [publishProduct] = usePublishProductMutation();
  const [channelByProduct, setChannelByProduct] = useState<Record<string, string>>({});
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const PAGE_SIZE = 25;
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [drawerProduct, setDrawerProduct] = useState<CanonicalProduct | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [bulkApproving, setBulkApproving] = useState(false);

  const filtered = useMemo(() => {
    return products.filter((p) => {
      if (statusFilter !== "ALL" && p.status !== statusFilter) return false;
      if (search.trim()) {
        const q = search.trim().toLowerCase();
        const hay = `${p.canonical_title} ${p.brand ?? ""} ${p.model ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [products, statusFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const pagedProducts = filtered.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  async function handleApprove(id: string) {
    setPendingId(id);
    try {
      await approveProduct(id).unwrap();
      toast.success("Product approved for publishing");
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to approve product");
    } finally {
      setPendingId(null);
    }
  }

  async function handleBulkApprove() {
    setBulkApproving(true);
    let ok = 0;
    let failed = 0;
    for (const id of selectedIds) {
      try {
        await approveProduct(id).unwrap();
        ok += 1;
      } catch {
        failed += 1;
      }
    }
    setBulkApproving(false);
    setSelectedIds(new Set());
    if (ok > 0 && failed === 0) toast.success(`Approved ${ok} product(s)`);
    else if (ok > 0 && failed > 0) toast.warning(`Approved ${ok} product(s), ${failed} failed`);
    else if (failed > 0) toast.error(`Failed to approve ${failed} product(s)`);
  }

  async function handlePublish(id: string) {
    const channel = channelByProduct[id] || "amazon_sandbox";
    setPendingId(id);
    try {
      await publishProduct({ id, channel }).unwrap();
      toast.success(`Queued publish to ${channel}`);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to publish product");
    } finally {
      setPendingId(null);
    }
  }

  function toggleSelect(id: string) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Canonical Products"
        description="Click any product to inspect offers & attributes, approve, and publish."
        actions={
          <>
            <Link href="/reviews">
              <Button size="sm" variant="outline">
                <ClipboardCheck className="h-4 w-4 mr-1.5" />
                Review Queue
              </Button>
            </Link>
            <Link href="/listings">
              <Button size="sm" variant="outline">
                <Store className="h-4 w-4 mr-1.5" />
                Listings
              </Button>
            </Link>
          </>
        }
      />

      {/* Filters & Bulk Actions */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative w-64">
          <Search className="h-4 w-4 absolute left-3 top-2.5 text-muted-foreground" />
          <Input
            placeholder="Search title, brand, model…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-9 h-9"
          />
        </div>
        <div className="inline-flex rounded-md border bg-muted/40 p-0.5 flex-wrap">
          {["ALL", "READY_FOR_APPROVAL", "NEEDS_REVIEW", "APPROVED", "REJECTED"].map((st) => (
            <button
              key={st}
              type="button"
              onClick={() => setStatusFilter(st)}
              className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                statusFilter === st
                  ? "bg-background shadow-sm text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {st === "ALL" ? "All" : st.replace(/_/g, " ")}
            </button>
          ))}
        </div>
        {canManageCatalog && selectedIds.size > 0 && (
          <Button size="sm" onClick={handleBulkApprove} disabled={bulkApproving} className="ml-auto">
            <Check className="h-3.5 w-3.5 mr-1" />
            {bulkApproving ? "Approving…" : `Approve Selected (${selectedIds.size})`}
          </Button>
        )}
      </div>

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Boxes}
          title="No canonical products found"
          description="Run Enrich & Match on a completed import or adjust your filter."
          action={
            <Link href="/imports">
              <Button size="sm" variant="outline">
                View Imports
              </Button>
            </Link>
          }
        />
      ) : (
        <div className="rounded-lg border bg-card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-muted/50">
                <th className="w-10 px-3 py-3" />
                <th className="text-left px-4 py-3 font-medium">Title</th>
                <th className="text-left px-4 py-3 font-medium">Brand / Model</th>
                <th className="text-right px-4 py-3 font-medium">Quality</th>
                <th className="text-right px-4 py-3 font-medium">Offers</th>
                <th className="text-left px-4 py-3 font-medium">Status</th>
                <th className="text-right px-4 py-3 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {pagedProducts.map((p) => (
                <tr
                  key={p.id}
                  onClick={() => setDrawerProduct(p)}
                  className="border-b last:border-b-0 hover:bg-muted/30 cursor-pointer"
                >
                  <td className="px-3 py-3" onClick={(e) => e.stopPropagation()}>
                    {canManageCatalog && (
                      <input
                        type="checkbox"
                        aria-label={`Select ${p.canonical_title}`}
                        checked={selectedIds.has(p.id)}
                        onChange={() => toggleSelect(p.id)}
                        className="rounded border-input"
                      />
                    )}
                  </td>
                  <td className="px-4 py-3 font-medium max-w-xs truncate">{p.canonical_title}</td>
                  <td className="px-4 py-3 text-muted-foreground text-xs">
                    {[p.brand, p.model].filter(Boolean).join(" · ") || "—"}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums font-medium">
                    {p.quality_score}/100
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{p.offer_count}</td>
                  <td className="px-4 py-3">
                    <Badge variant={statusVariant(p.status) as any}>{p.status}</Badge>
                  </td>
                  <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                    {canManageCatalog && (
                      <div className="inline-flex items-center gap-1.5">
                        {p.status !== "APPROVED" && p.status !== "REJECTED" && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={pendingId === p.id || bulkApproving}
                            onClick={() => handleApprove(p.id)}
                          >
                            <Check className="h-3.5 w-3.5 mr-1" />
                            {pendingId === p.id ? "Approving…" : "Approve"}
                          </Button>
                        )}
                        {p.status === "APPROVED" && (
                          <>
                            <select
                              aria-label={`Target channel for ${p.canonical_title}`}
                              value={channelByProduct[p.id] || "amazon_sandbox"}
                              onChange={(e) =>
                                setChannelByProduct((prev) => ({
                                  ...prev,
                                  [p.id]: e.target.value,
                                }))
                              }
                              className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                            >
                              <option value="amazon_sandbox">Amazon Sandbox</option>
                              <option value="shopify_sandbox">Shopify Sandbox</option>
                              <option value="flipkart_sandbox">Flipkart Sandbox</option>
                            </select>
                            <Button
                              size="sm"
                              disabled={pendingId === p.id}
                              onClick={() => handlePublish(p.id)}
                            >
                              <Send className="h-3.5 w-3.5 mr-1" />
                              {pendingId === p.id ? "Publishing…" : "Publish"}
                            </Button>
                          </>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {totalPages > 1 && (
            <div className="flex items-center justify-between px-4 py-2.5 border-t text-xs text-muted-foreground">
              <span>
                Page {safePage + 1} of {totalPages} ({filtered.length} products)
              </span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={safePage === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={safePage >= totalPages - 1}
                  onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Slide-Over Product Detail Drawer */}
      <Sheet
        open={Boolean(drawerProduct)}
        onClose={() => setDrawerProduct(null)}
        title={drawerProduct?.canonical_title ?? ""}
        subtitle={[drawerProduct?.brand, drawerProduct?.model, drawerProduct?.category_path]
          .filter(Boolean)
          .join(" · ")}
      >
        {drawerProduct && (
          <div className="flex flex-col gap-5 text-sm">
            <div className="flex items-center justify-between">
              <Badge variant={statusVariant(drawerProduct.status) as any}>
                {drawerProduct.status}
              </Badge>
              <span className="text-xs font-medium tabular-nums">
                Quality Score: {drawerProduct.quality_score}/100
              </span>
            </div>

            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground mb-2">
                Linked Supplier Offers ({drawerProduct.offers.length})
              </h3>
              {drawerProduct.offers.length === 0 ? (
                <p className="text-xs text-muted-foreground">No supplier offers linked.</p>
              ) : (
                <div className="rounded-md border divide-y text-xs">
                  {drawerProduct.offers.map((o) => (
                    <div key={o.id} className="flex items-center justify-between px-3 py-2">
                      <span className="font-mono">{o.supplier_sku ?? "—"}</span>
                      <span className="font-semibold tabular-nums">
                        {o.price != null ? `${o.currency ?? ""} ${o.price}` : "—"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground mb-2">
                Attributes
              </h3>
              <div className="rounded-md border divide-y text-xs">
                {Object.entries(drawerProduct.attributes || {}).map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-4 px-3 py-2">
                    <span className="text-muted-foreground">{k}</span>
                    <span className="font-medium text-right break-all">{String(v)}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </Sheet>
    </div>
  );
}
