"use client";

import { useMemo, useState } from "react";
import { toast } from "sonner";
import {
  useGetListingsQuery,
  usePublishProductMutation,
  useReconcileListingMutation,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet } from "@/components/ui/sheet";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { RefreshCw, Store } from "lucide-react";

function statusVariant(status: string) {
  switch (status) {
    case "PUBLISHED":
      return "success";
    case "QUEUED":
      return "warning";
    case "VALIDATION_FAILED":
    case "FAILED":
      return "destructive";
    default:
      return "outline";
  }
}

export default function ListingsPage() {
  const [hasQueued, setHasQueued] = useState(false);
  const { data: listings = [], isLoading } = useGetListingsQuery(undefined, {
    pollingInterval: hasQueued ? 4000 : 0,
  });
  const [reconcileListing] = useReconcileListingMutation();
  const [publishProduct] = usePublishProductMutation();
  const [channelFilter, setChannelFilter] = useState("ALL");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);

  const selected = useMemo(
    () => listings.find((l) => l.id === selectedId) ?? null,
    [listings, selectedId]
  );

  // Enable polling only while at least one listing is QUEUED
  const queuedNow = listings.some((l) => l.status === "QUEUED");
  if (queuedNow !== hasQueued) {
    setHasQueued(queuedNow);
  }

  const filtered = useMemo(() => {
    if (channelFilter === "ALL") return listings;
    return listings.filter((l) => l.channel === channelFilter);
  }, [listings, channelFilter]);

  async function handleReconcile(id: string) {
    setPendingId(id);
    try {
      const res = await reconcileListing(id).unwrap();
      toast.success(`Remote status: ${String(res.remote?.remote_status ?? "ACTIVE")}`);
    } catch {
      toast.error("Failed to reconcile listing");
    } finally {
      setPendingId(null);
    }
  }

  async function handleRetryPublish(canonicalProductId: string, channel: string, id: string) {
    setPendingId(id);
    try {
      await publishProduct({ id: canonicalProductId, channel }).unwrap();
      toast.success(`Re-queued publish to ${channel}`);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to retry publish");
    } finally {
      setPendingId(null);
    }
  }

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Marketplace Listings"
        description="Track channel validation, external listing IDs, and remote status reconciliation."
        actions={
          <div className="inline-flex rounded-md border bg-muted/40 p-0.5 flex-wrap">
            {[
              { key: "ALL", label: "All Channels" },
              { key: "amazon_sandbox", label: "Amazon" },
              { key: "shopify_sandbox", label: "Shopify" },
              { key: "flipkart_sandbox", label: "Flipkart" },
            ].map((c) => (
              <button
                key={c.key}
                type="button"
                onClick={() => setChannelFilter(c.key)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition-colors ${
                  channelFilter === c.key
                    ? "bg-background shadow-sm text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {c.label}
              </button>
            ))}
          </div>
        }
      />

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Store}
          title="No marketplace listings yet"
          description="Approve and publish a canonical product from the Products page."
        />
      ) : (
        <div className="rounded-lg border bg-card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-muted/50">
                <th className="text-left px-4 py-3 font-medium">Product</th>
                <th className="text-left px-4 py-3 font-medium">Channel</th>
                <th className="text-left px-4 py-3 font-medium">External ID</th>
                <th className="text-left px-4 py-3 font-medium">Status</th>
                <th className="text-left px-4 py-3 font-medium">Error</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody>
              {filtered.map((l) => (
                <tr
                  key={l.id}
                  onClick={() => setSelectedId(l.id)}
                  className="border-b last:border-b-0 hover:bg-muted/30 cursor-pointer"
                >
                  <td className="px-4 py-3 font-medium">{l.canonical_title}</td>
                  <td className="px-4 py-3 font-mono text-xs">{l.channel}</td>
                  <td className="px-4 py-3 font-mono text-xs">
                    {l.external_listing_id ?? "—"}
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant={statusVariant(l.status) as any}>{l.status}</Badge>
                  </td>
                  <td className="px-4 py-3 text-xs text-destructive max-w-xs truncate">
                    {l.error_message ?? "—"}
                  </td>
                  <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                    <div className="inline-flex items-center gap-1.5">
                      {(l.status === "FAILED" || l.status === "VALIDATION_FAILED") && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={pendingId === l.id}
                          onClick={() => handleRetryPublish(l.canonical_product_id, l.channel, l.id)}
                        >
                          <RefreshCw className="h-3.5 w-3.5 mr-1" />
                          Retry
                        </Button>
                      )}
                      {l.external_listing_id && (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={pendingId === l.id}
                          onClick={() => handleReconcile(l.id)}
                        >
                          <RefreshCw className="h-3.5 w-3.5 mr-1" />
                          Reconcile
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Sheet
        open={Boolean(selected)}
        onClose={() => setSelectedId(null)}
        title={selected?.canonical_title ?? ""}
        subtitle={`${selected?.channel ?? ""} · ${selected?.external_listing_id ?? "Pending"}`}
      >
        {selected && (
          <div className="flex flex-col gap-4 text-xs">
            <div className="flex items-center justify-between">
              <Badge variant={statusVariant(selected.status) as any}>{selected.status}</Badge>
              <span className="text-muted-foreground">
                Updated {new Date(selected.updated_at).toLocaleString()}
              </span>
            </div>
            {selected.error_message && (
              <div className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-destructive">
                {selected.error_message}
              </div>
            )}
            <pre className="bg-muted/50 p-3 rounded-md overflow-x-auto">
              {JSON.stringify(selected, null, 2)}
            </pre>
          </div>
        )}
      </Sheet>
    </div>
  );
}
