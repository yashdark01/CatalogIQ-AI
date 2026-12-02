"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import {
  useCancelImportMutation,
  useDeleteImportMutation,
  useGetImportsQuery,
  useRetryImportMutation,
} from "@/store/catalogApi";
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
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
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
  const [hasActive, setHasActive] = useState(false);
  const { data: jobs = [], isLoading } = useGetImportsQuery(undefined, {
    pollingInterval: hasActive ? 3000 : 0,
  });
  const [retryImport] = useRetryImportMutation();
  const [cancelImport] = useCancelImportMutation();
  const [deleteImport] = useDeleteImportMutation();
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; filename: string } | null>(null);

  const activeNow = useMemo(
    () => jobs.some((j) => j.status === "QUEUED" || j.status === "PROCESSING"),
    [jobs]
  );
  useEffect(() => {
    setHasActive(activeNow);
  }, [activeNow]);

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

  async function confirmDelete(id: string) {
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
        <div className="rounded-lg border bg-card overflow-hidden">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>File</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Rows</TableHead>
                <TableHead className="text-right">Failed</TableHead>
                <TableHead>Created</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {jobs.map((j) => (
                <TableRow key={j.id}>
                  <TableCell className="font-medium">{j.filename}</TableCell>
                  <TableCell>
                    <Badge variant={statusVariant(j.status) as any}>{j.status}</Badge>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {j.processed_rows} / {j.total_rows}
                  </TableCell>
                  <TableCell className="text-right tabular-nums text-destructive">
                    {j.failed_rows}
                  </TableCell>
                  <TableCell className="text-muted-foreground text-xs">
                    {new Date(j.created_at).toLocaleString()}
                  </TableCell>
                  <TableCell className="text-right">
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
                          onClick={() => setDeleteTarget({ id: j.id, filename: j.filename })}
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
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <AlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete import job?</AlertDialogTitle>
            <AlertDialogDescription>
              Delete &ldquo;{deleteTarget?.filename}&rdquo;? This permanently removes the import job
              and its associated rows and cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const target = deleteTarget;
                setDeleteTarget(null);
                if (target) void confirmDelete(target.id);
              }}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
