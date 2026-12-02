"use client";

import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import {
  useGetListingsQuery,
  usePublishProductMutation,
  useReconcileListingMutation,
} from "@/store/catalogApi";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Sheet } from "@/components/ui/sheet";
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

  const queuedNow = useMemo(
    () => listings.some((l) => l.status === "QUEUED"),
    [listings]
  );
  useEffect(() => {
    setHasQueued(queuedNow);
  }, [queuedNow]);

  const counts = useMemo(() => {
    let published = 0;
    let queued = 0;
    let failed = 0;
    for (const l of listings) {
      if (l.status === "PUBLISHED") published += 1;
      else if (l.status === "QUEUED") queued += 1;
      else if (l.status === "FAILED" || l.status === "VALIDATION_FAILED") failed += 1;
    }
    return { total: listings.length, published, queued, failed };
  }, [listings]);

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
          <Tabs value={channelFilter} onValueChange={setChannelFilter}>
            <TabsList>
              {[
                { key: "ALL", label: "All Channels" },
                { key: "amazon_sandbox", label: "Amazon" },
                { key: "shopify_sandbox", label: "Shopify" },
                { key: "flipkart_sandbox", label: "Flipkart" },
              ].map((c) => (
                <TabsTrigger key={c.key} value={c.key}>
                  {c.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        }
      />

      {!isLoading && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <Card>
            <CardHeader className="pb-1 pt-3 px-4">
              <CardTitle className="text-xs font-medium text-muted-foreground">
                Total Listings
              </CardTitle>
            </CardHeader>
            <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums">
              {counts.total}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-1 pt-3 px-4">
              <CardTitle className="text-xs font-medium text-muted-foreground">
                Published
              </CardTitle>
            </CardHeader>
            <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
              {counts.published}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-1 pt-3 px-4">
              <CardTitle className="text-xs font-medium text-muted-foreground">
                Queued
              </CardTitle>
            </CardHeader>
            <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-amber-600 dark:text-amber-400">
              {counts.queued}
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-1 pt-3 px-4">
              <CardTitle className="text-xs font-medium text-muted-foreground">
                Failed / Validation
              </CardTitle>
            </CardHeader>
            <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-destructive">
              {counts.failed}
            </CardContent>
          </Card>
        </div>
      )}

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
        <div className="rounded-lg border bg-card overflow-hidden">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Product</TableHead>
                <TableHead>Channel</TableHead>
                <TableHead>External ID</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Error</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {filtered.map((l) => (
                <TableRow
                  key={l.id}
                  onClick={() => setSelectedId(l.id)}
                  className="cursor-pointer"
                >
                  <TableCell className="font-medium">{l.canonical_title}</TableCell>
                  <TableCell className="font-mono text-xs">{l.channel}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {l.external_listing_id ?? "—"}
                  </TableCell>
                  <TableCell>
                    <Badge variant={statusVariant(l.status) as any}>{l.status}</Badge>
                  </TableCell>
                  <TableCell className="text-xs text-destructive max-w-xs truncate">
                    {l.error_message ?? "—"}
                  </TableCell>
                  <TableCell className="text-right" onClick={(e) => e.stopPropagation()}>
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
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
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
            <Separator />
            {selected.error_message && (
              <Alert variant="destructive">
                <div>
                  <AlertTitle>Publishing Error</AlertTitle>
                  <AlertDescription>{selected.error_message}</AlertDescription>
                </div>
              </Alert>
            )}
            <Card>
              <CardHeader className="py-3 px-4">
                <CardTitle className="text-xs uppercase tracking-wide text-muted-foreground">
                  Listing Metadata
                </CardTitle>
              </CardHeader>
              <CardContent className="p-0">
                <Table className="text-xs">
                  <TableBody>
                    <TableRow>
                      <TableCell className="text-muted-foreground py-2">Channel</TableCell>
                      <TableCell className="font-mono text-right py-2">{selected.channel}</TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="text-muted-foreground py-2">External ID</TableCell>
                      <TableCell className="font-mono text-right py-2">
                        {selected.external_listing_id ?? "—"}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="text-muted-foreground py-2">Brand</TableCell>
                      <TableCell className="text-right py-2">{selected.brand ?? "—"}</TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="text-muted-foreground py-2">Published At</TableCell>
                      <TableCell className="text-right py-2">
                        {selected.published_at
                          ? new Date(selected.published_at).toLocaleString()
                          : "—"}
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
            <div className="flex justify-end gap-2">
              {(selected.status === "FAILED" || selected.status === "VALIDATION_FAILED") && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pendingId === selected.id}
                  onClick={() =>
                    handleRetryPublish(selected.canonical_product_id, selected.channel, selected.id)
                  }
                >
                  <RefreshCw className="h-3.5 w-3.5 mr-1" />
                  Retry Publish
                </Button>
              )}
              {selected.external_listing_id && (
                <Button
                  size="sm"
                  disabled={pendingId === selected.id}
                  onClick={() => handleReconcile(selected.id)}
                >
                  <RefreshCw className="h-3.5 w-3.5 mr-1" />
                  Reconcile Status
                </Button>
              )}
            </div>
          </div>
        )}
      </Sheet>
    </div>
  );
}
