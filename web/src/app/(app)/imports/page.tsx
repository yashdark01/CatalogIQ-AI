"use client";

import { useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import {
  useCancelImportMutation,
  useDeleteImportMutation,
  useGetImportsQuery,
  useRetryImportMutation,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { FileSpreadsheet, Plus, RefreshCw, Ban, Trash2 } from "lucide-react";

function statusVariant(status: string) {
  switch (status) {
    case "QUEUED":
      return "warning";
    case "PROCESSING":
      return "secondary";
    case "COMPLETED":
    case "DONE":
      return "success";
    case "PARTIALLY_COMPLETED":
      return "warning";
    case "CANCELLED":
      return "outline";
    case "FAILED":
      return "destructive";
    default:
      return "outline";
  }
}

export default function ImportsListPage() {
  const { data: jobs = [], isLoading } = useGetImportsQuery();
  const [retryImport] = useRetryImportMutation();
  const [cancelImport] = useCancelImportMutation();
  const [deleteImport] = useDeleteImportMutation();
  const [pendingId, setPendingId] = useState<string | null>(null);

  async function handleRetry(id: string) {
    setPendingId(id);
    try {
      await retryImport(id).unwrap();
      toast.success("Import re-queued");
    } catch {
      toast.error("Failed to retry import");
    } finally {
      setPendingId(null);
    }
  }

  async function handleCancel(id: string) {
    setPendingId(id);
    try {
      await cancelImport(id).unwrap();
      toast.success("Import cancelled");
    } catch {
      toast.error("Failed to cancel import");
    } finally {
      setPendingId(null);
    }
  }

  async function handleDelete(id: string, filename: string) {
    if (!window.confirm(`Delete import "${filename}"? This cannot be undone.`)) {
      return;
    }
    setPendingId(id);
    try {
      await deleteImport(id).unwrap();
      toast.success("Import deleted");
    } catch {
      toast.error("Failed to delete import");
    } finally {
      setPendingId(null);
    }
  }

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Import Jobs"
        description="Monitor file ingestion, validation results, retries, and AI enrichment triggers."
        actions={
          <Link href="/imports/new">
            <Button size="sm">
              <Plus className="h-4 w-4 mr-1.5" />
              New Import
            </Button>
          </Link>
        }
      />

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-12 w-full" />
          ))}
        </div>
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={FileSpreadsheet}
          title="No import jobs yet"
          description="Upload a supplier CSV, XLSX, or JSON file to start validating and enriching products."
          action={
            <Link href="/imports/new">
              <Button size="sm">
                <Plus className="h-4 w-4 mr-1.5" />
                New Import
              </Button>
            </Link>
          }
        />
      ) : (
        <div className="rounded-lg border bg-card overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-muted/50">
                <th className="text-left px-4 py-3 font-medium">File</th>
                <th className="text-left px-4 py-3 font-medium">Status</th>
                <th className="text-right px-4 py-3 font-medium">Rows</th>
                <th className="text-right px-4 py-3 font-medium">Failed</th>
                <th className="text-left px-4 py-3 font-medium">Created</th>
                <th className="text-right px-4 py-3 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id} className="border-b last:border-b-0 hover:bg-muted/30">
                  <td className="px-4 py-3 font-medium">{j.filename}</td>
                  <td className="px-4 py-3">
                    <Badge variant={statusVariant(j.status) as any}>{j.status}</Badge>
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {j.processed_rows} / {j.total_rows}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums text-destructive">
                    {j.failed_rows}
                  </td>
                  <td className="px-4 py-3 text-muted-foreground text-xs">
                    {new Date(j.created_at).toLocaleString()}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1">
                      {(j.status === "QUEUED" || j.status === "PROCESSING") && (
                        <Button
                          size="sm"
                          variant="ghost"
                          title="Cancel"
                          aria-label={`Cancel ${j.filename}`}
                          disabled={pendingId === j.id}
                          onClick={() => handleCancel(j.id)}
                        >
                          <Ban className="h-3.5 w-3.5" />
                        </Button>
                      )}
                      {(j.status === "FAILED" ||
                        j.status === "PARTIALLY_COMPLETED" ||
                        j.status === "CANCELLED") && (
                        <Button
                          size="sm"
                          variant="ghost"
                          title="Retry"
                          aria-label={`Retry ${j.filename}`}
                          disabled={pendingId === j.id}
                          onClick={() => handleRetry(j.id)}
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                        </Button>
                      )}
                      {j.status !== "PROCESSING" && (
                        <Button
                          size="sm"
                          variant="ghost"
                          title="Delete"
                          aria-label={`Delete ${j.filename}`}
                          disabled={pendingId === j.id}
                          onClick={() => handleDelete(j.id, j.filename)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-destructive" />
                        </Button>
                      )}
                      <Link href={`/imports/${j.id}`}>
                        <Button size="sm" variant="outline">
                          View
                        </Button>
                      </Link>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
