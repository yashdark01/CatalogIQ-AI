"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { toast } from "sonner";
import {
  catalogApi,
  useCancelImportMutation,
  useDeleteImportMutation,
  useEnrichImportMutation,
  useGetAiModelsQuery,
  useGetImportQuery,
  useGetImportRowsQuery,
  useRetryImportMutation,
  useUpdateImportMutation,
} from "@/store/catalogApi";
import { useAppDispatch } from "@/store/hooks";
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
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  ArrowLeft,
  Ban,
  CheckCircle2,
  Circle,
  Download,
  FileText,
  Loader2,
  Pencil,
  RefreshCw,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";

interface LiveEvent {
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

const WORKFLOW_STEPS = [
  { key: "QUEUED", label: "Queued" },
  { key: "ACQUIRING_LEASE", label: "Acquire Lease" },
  { key: "DOWNLOADING_FILE", label: "Download Source" },
  { key: "PARSING_BATCH", label: "Parse & Map" },
  { key: "PERSISTING_BATCH", label: "Validate & Save" },
  { key: "DONE_STEP", label: "Finished" },
] as const;

const TERMINAL_STATUSES = new Set([
  "COMPLETED",
  "PARTIALLY_COMPLETED",
  "CANCELLED",
  "FAILED",
  "DONE",
]);

function stepIndex(step: string, status: string): number {
  if (TERMINAL_STATUSES.has(status)) return 5;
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

function statusVariant(status: string) {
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

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between py-2 border-b last:border-b-0 text-sm">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-medium">{value}</span>
    </div>
  );
}

export default function ImportDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const dispatch = useAppDispatch();
  const {
    data: job,
    isLoading,
    isError,
    refetch: refetchJob,
  } = useGetImportQuery(id);
  const [rowFilter, setRowFilter] = useState<string>("");
  const [rowOffset, setRowOffset] = useState<number>(0);
  const ROW_PAGE_SIZE = 50;
  const { data: rows = [], refetch: refetchRows } = useGetImportRowsQuery({
    id,
    status: rowFilter || undefined,
    limit: ROW_PAGE_SIZE,
    offset: rowOffset,
  });
  const [retryImport, { isLoading: retrying }] = useRetryImportMutation();
  const [cancelImport, { isLoading: cancelling }] = useCancelImportMutation();
  const [updateImport, { isLoading: renaming }] = useUpdateImportMutation();
  const [deleteImport, { isLoading: deleting }] = useDeleteImportMutation();
  const { data: aiModels } = useGetAiModelsQuery();
  const [enrichImport, { isLoading: enrichingTrigger }] = useEnrichImportMutation();

  const [selectedModelKey, setSelectedModelKey] = useState<string>("groq:openai/gpt-oss-120b");
  const [enrichStatusMsg, setEnrichStatusMsg] = useState<string>("");
  const [enrichingLive, setEnrichingLive] = useState(false);

  const [editingName, setEditingName] = useState(false);
  const [newName, setNewName] = useState("");
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const [live, setLive] = useState<LiveEvent | null>(null);
  const [eventLog, setEventLog] = useState<LiveEvent[]>([]);
  const [sseConnected, setSseConnected] = useState(false);
  const [streamEpoch, setStreamEpoch] = useState(0);
  const enrichEsRef = useRef<EventSource | null>(null);

  useEffect(() => {
    return () => {
      enrichEsRef.current?.close();
      enrichEsRef.current = null;
    };
  }, []);

  // Connect to SSE stream whenever job is active or on initial load
  useEffect(() => {
    if (!id) return;
    const es = new EventSource(`/api/v1/catalog/imports/${id}/events`);
    es.onopen = () => setSseConnected(true);

    es.onmessage = (e) => {
      try {
        const data: LiveEvent = JSON.parse(e.data);
        setLive(data);
        setEventLog((prev) => {
          const last = prev[prev.length - 1];
          if (
            last &&
            last.step === data.step &&
            last.processed_rows === data.processed_rows &&
            last.status === data.status
          ) {
            return prev;
          }
          return [...prev.slice(-14), data];
        });

        if (TERMINAL_STATUSES.has(data.status)) {
          es.close();
          setSseConnected(false);
          refetchJob();
          refetchRows();
        }
      } catch {
        // ignore heartbeat / malformed
      }
    };

    es.onerror = () => {
      setSseConnected(false);
      es.close();
    };

    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [id, streamEpoch, refetchJob, refetchRows]);

  const currentStatus = live?.status ?? job?.status ?? "QUEUED";
  const currentStep = live?.step ?? currentStatus;
  const totalRows = live?.total_rows ?? job?.total_rows ?? 0;
  const processedRows = live?.processed_rows ?? job?.processed_rows ?? 0;
  const validRows = live?.valid_rows ?? job?.valid_rows ?? 0;
  const reviewRows = live?.review_rows ?? job?.review_rows ?? 0;
  const failedRows = live?.failed_rows ?? job?.failed_rows ?? 0;
  const mappingVersion = live?.mapping_version ?? job?.mapping_version ?? null;
  const errorSummary = live?.error_summary ?? job?.error_summary ?? null;

  const activeIdx = useMemo(
    () => stepIndex(currentStep, currentStatus),
    [currentStep, currentStatus]
  );

  const progressPct =
    totalRows > 0 ? Math.min(100, Math.round((processedRows / totalRows) * 100)) : 0;

  async function handleRetry() {
    try {
      await retryImport(id).unwrap();
      toast.success("Import re-queued");
      setEventLog([]);
      setLive(null);
      setStreamEpoch((e) => e + 1);
      refetchJob();
    } catch {
      toast.error("Unable to retry import");
    }
  }

  async function handleCancel() {
    try {
      await cancelImport(id).unwrap();
      toast.success("Import cancelled");
      refetchJob();
    } catch {
      toast.error("Unable to cancel import");
    }
  }

  async function handleRename(e: React.FormEvent) {
    e.preventDefault();
    if (!newName.trim()) return;
    try {
      await updateImport({ id, filename: newName.trim() }).unwrap();
      toast.success("Import renamed");
      setEditingName(false);
      refetchJob();
    } catch {
      toast.error("Unable to rename import");
    }
  }

  async function confirmDelete() {
    try {
      await deleteImport(id).unwrap();
      toast.success("Import deleted");
      router.push("/imports");
    } catch {
      toast.error("Unable to delete import");
    }
  }

  async function handleEnrich() {
    const models = aiModels?.models ?? [];
    const chosen =
      models.find((m) => `${m.provider}:${m.model}` === selectedModelKey) ??
      models.find((m) => m.is_default);

    try {
      await enrichImport({
        id,
        provider: chosen?.provider ?? "groq",
        model: chosen?.model ?? "openai/gpt-oss-120b",
      }).unwrap();
      toast.success(`AI enrichment queued (${chosen?.provider ?? "groq"})`);
      setEnrichingLive(true);
      setEnrichStatusMsg("Queued for AI enrichment…");

      enrichEsRef.current?.close();
      const es = new EventSource(`/api/v1/catalog/imports/${id}/events?watch=enrich`);
      enrichEsRef.current = es;
      es.onmessage = (e) => {
        try {
          const ev: LiveEvent = JSON.parse(e.data);
          if (ev.step.startsWith("ENRICH")) {
            setEnrichStatusMsg(ev.message);
            setEventLog((prev) => [...prev.slice(-14), ev]);
          }
          if (ev.step === "ENRICHMENT_COMPLETED" || ev.step === "ENRICHMENT_FAILED") {
            es.close();
            enrichEsRef.current = null;
            setEnrichingLive(false);
            dispatch(
              catalogApi.util.invalidateTags([
                "Product",
                "Review",
                "ImportJob",
                { type: "ImportJob", id },
              ])
            );
            refetchJob();
            refetchRows();
          }
        } catch {
          // ignore
        }
      };
      es.onerror = () => {
        es.close();
        enrichEsRef.current = null;
        setEnrichingLive(false);
      };
    } catch (err: any) {
      toast.error(err?.data?.detail || "Unable to start AI enrichment (check API key in .env)");
    }
  }

  if (isLoading) {
    return (
      <div className="max-w-4xl mx-auto w-full flex flex-col gap-6">
        <Skeleton className="h-12 w-72" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  }

  if (isError || !job) {
    return (
      <div className="max-w-4xl mx-auto w-full flex flex-col gap-4">
        <p className="text-destructive text-sm">Import job not found.</p>
        <Link href="/imports/new">
          <Button variant="outline" size="sm">
            <ArrowLeft className="h-4 w-4 mr-1" /> New import
          </Button>
        </Link>
      </div>
    );
  }

  return (
    <div className="max-w-4xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Import Job"
        description={<span className="font-mono text-xs">{job.id}</span>}
        backHref="/imports"
        actions={
          <>
            {sseConnected && (
              <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                <span className="h-2 w-2 rounded-full bg-green-500 animate-pulse" />
                Live
              </span>
            )}
            <Badge variant={statusVariant(currentStatus) as any}>{currentStatus}</Badge>
            {(currentStatus === "QUEUED" || currentStatus === "PROCESSING") && (
              <Button size="sm" variant="outline" onClick={handleCancel} disabled={cancelling}>
                <Ban className="h-4 w-4 mr-1" />
                {cancelling ? "Cancelling…" : "Cancel"}
              </Button>
            )}
            {(currentStatus === "FAILED" ||
              currentStatus === "PARTIALLY_COMPLETED" ||
              currentStatus === "CANCELLED") && (
              <Button size="sm" variant="outline" onClick={handleRetry} disabled={retrying}>
                <RefreshCw className="h-4 w-4 mr-1" />
                {retrying ? "Retrying…" : "Retry"}
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              aria-label="Rename import"
              onClick={() => {
                setNewName(job.filename);
                setEditingName((v) => !v);
              }}
            >
              <Pencil className="h-4 w-4" />
            </Button>
            {currentStatus !== "PROCESSING" && (
              <Button
                size="sm"
                variant="ghost"
                aria-label="Delete import"
                onClick={() => setConfirmDeleteOpen(true)}
                disabled={deleting}
              >
                <Trash2 className="h-4 w-4 text-destructive" />
              </Button>
            )}
          </>
        }
      />

      {editingName && (
        <form onSubmit={handleRename} className="flex gap-2 items-center">
          <Input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="New filename"
            className="max-w-sm"
            required
          />
          <Button type="submit" size="sm" disabled={renaming}>
            {renaming ? "Saving…" : "Save"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setEditingName(false)}
          >
            Cancel
          </Button>
        </form>
      )}

      {/* Prioritized Validation KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <Card>
          <CardHeader className="pb-1 pt-3 px-4">
            <CardTitle className="text-xs font-medium text-muted-foreground">Total Rows</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums">{totalRows}</CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3 px-4">
            <CardTitle className="text-xs font-medium text-muted-foreground">Valid</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
            {validRows}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3 px-4">
            <CardTitle className="text-xs font-medium text-muted-foreground">Review</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-amber-600 dark:text-amber-400">
            {reviewRows}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3 px-4">
            <CardTitle className="text-xs font-medium text-muted-foreground">Failed</CardTitle>
          </CardHeader>
          <CardContent className="pb-3 px-4 text-2xl font-bold tabular-nums text-destructive">
            {failedRows}
          </CardContent>
        </Card>
      </div>

      {/* Live Workflow Stepper */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm font-medium">Workflow Progress</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2">
            {WORKFLOW_STEPS.map((s, idx) => {
              const isDone =
                idx < activeIdx ||
                (idx === 5 &&
                  TERMINAL_STATUSES.has(currentStatus) &&
                  currentStatus !== "FAILED");
              const isFailed = idx === activeIdx && currentStatus === "FAILED";
              const isCurrent =
                idx === activeIdx && !TERMINAL_STATUSES.has(currentStatus);

              return (
                <div
                  key={s.key}
                  className={`flex flex-col items-center text-center gap-1.5 p-2 rounded-md border text-xs ${
                    isCurrent
                      ? "border-primary bg-primary/5 font-medium"
                      : isFailed
                      ? "border-destructive bg-destructive/5 text-destructive"
                      : isDone
                      ? "border-green-500/30 bg-green-500/10 text-green-700 dark:text-green-400"
                      : "text-muted-foreground"
                  }`}
                >
                  {isFailed ? (
                    <XCircle className="h-4 w-4 text-destructive" />
                  ) : isDone ? (
                    <CheckCircle2 className="h-4 w-4 text-green-600" />
                  ) : isCurrent ? (
                    <Loader2 className="h-4 w-4 text-primary animate-spin" />
                  ) : (
                    <Circle className="h-4 w-4 opacity-30" />
                  )}
                  <span>{s.label}</span>
                </div>
              );
            })}
          </div>

          {totalRows > 0 && (
            <div className="flex flex-col gap-1">
              <div className="flex justify-between text-xs text-muted-foreground">
                <span>{live?.message ?? "Processing…"}</span>
                <span className="tabular-nums">
                  {processedRows} / {totalRows} ({progressPct}%)
                </span>
              </div>
              <div className="h-2 w-full rounded-full bg-muted overflow-hidden">
                <div
                  className="h-full bg-primary transition-all duration-300"
                  style={{ width: `${progressPct}%` }}
                />
              </div>
            </div>
          )}

          {errorSummary && (
            <Alert variant="destructive">
              <div>
                <AlertTitle>Import Error</AlertTitle>
                <AlertDescription>{errorSummary}</AlertDescription>
              </div>
            </Alert>
          )}

          {eventLog.length > 0 && (
            <div className="rounded-md bg-muted/50 p-3 text-xs font-mono max-h-32 overflow-y-auto flex flex-col gap-1">
              {eventLog.map((ev, i) => (
                <div key={i} className="text-muted-foreground">
                  <span className="text-foreground font-semibold">[{ev.step}]</span>{" "}
                  {ev.message}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* AI Multi-Model Enrichment & Matching */}
      {(currentStatus === "COMPLETED" || currentStatus === "PARTIALLY_COMPLETED") && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" />
              AI Enrichment &amp; Canonical Matching
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <Select
                value={
                  selectedModelKey ||
                  (aiModels
                    ? `${aiModels.default_provider}:${aiModels.default_model}`
                    : "")
                }
                onValueChange={setSelectedModelKey}
              >
                <SelectTrigger aria-label="Select AI model for enrichment" className="w-[260px]">
                  <SelectValue placeholder="Select AI model…" />
                </SelectTrigger>
                <SelectContent>
                  {(aiModels?.models ?? []).map((m) => (
                    <SelectItem
                      key={`${m.provider}:${m.model}`}
                      value={`${m.provider}:${m.model}`}
                    >
                      {m.label}
                      {m.is_default ? " (Default)" : ""}
                      {!m.configured ? " — No API Key" : ""}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                size="sm"
                onClick={handleEnrich}
                disabled={enrichingTrigger || enrichingLive}
              >
                {enrichingLive ? (
                  <Loader2 className="h-4 w-4 mr-1.5 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4 mr-1.5" />
                )}
                {enrichingLive ? "Enriching…" : "Enrich & Match"}
              </Button>
              <Link href="/products" className="text-xs underline text-muted-foreground ml-auto">
                View Products →
              </Link>
            </div>
            {enrichStatusMsg && (
              <p className="text-xs text-muted-foreground">{enrichStatusMsg}</p>
            )}
          </CardContent>
        </Card>
      )}

      {/* File & Counts */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <Card>
          <CardHeader>
            <CardTitle className="text-sm font-medium">File Details</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex items-center gap-3 pb-3 mb-2 border-b">
              <FileText className="h-6 w-6 text-muted-foreground" />
              <div>
                <p className="font-medium text-sm">{job.filename}</p>
                <p className="text-xs text-muted-foreground">
                  {(job.byte_size / 1024).toFixed(1)} KB · {job.content_type}
                </p>
              </div>
            </div>
            <Row
              label="Supplier"
              value={<span className="font-mono text-xs">{job.supplier_id}</span>}
            />
            <Row
              label="Mapping Version"
              value={mappingVersion ? `v${mappingVersion}` : "Default"}
            />
            <Row
              label="Checksum"
              value={<span className="font-mono text-xs">{job.checksum.slice(0, 16)}…</span>}
            />
            <Row label="Created" value={new Date(job.created_at).toLocaleString()} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm font-medium">Row Counts</CardTitle>
          </CardHeader>
          <CardContent>
            <Row label="Total rows" value={totalRows} />
            <Row label="Processed rows" value={processedRows} />
            <Row
              label="Valid rows"
              value={<span className="text-green-700 dark:text-green-400">{validRows}</span>}
            />
            <Row
              label="Review rows"
              value={<span className="text-yellow-700 dark:text-yellow-400">{reviewRows}</span>}
            />
            <Row
              label="Failed rows"
              value={<span className="text-destructive">{failedRows}</span>}
            />
          </CardContent>
        </Card>
      </div>

      {/* Row Results & Error Report */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 flex-wrap">
          <CardTitle className="text-sm font-medium">Row Results &amp; Errors</CardTitle>
          <div className="flex items-center gap-2 flex-wrap">
            {failedRows > 0 && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  const a = document.createElement("a");
                  a.href = `/api/v1/catalog/imports/${id}/rows/export?status=FAILED`;
                  a.download = `failed_rows_${id.slice(0, 8)}.csv`;
                  a.click();
                }}
              >
                <Download className="h-3.5 w-3.5 mr-1" />
                Export Failed CSV
              </Button>
            )}
            <Tabs
              value={rowFilter || "__ALL__"}
              onValueChange={(val) => {
                setRowFilter(val === "__ALL__" ? "" : val);
                setRowOffset(0);
              }}
            >
              <TabsList>
                {[
                  { label: "All", val: "__ALL__" },
                  { label: "Failed", val: "FAILED" },
                  { label: "Review", val: "REVIEW" },
                  { label: "Valid", val: "VALID" },
                ].map((t) => (
                  <TabsTrigger key={t.label} value={t.val}>
                    {t.label}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          </div>
        </CardHeader>
        <CardContent>
          {rows.length === 0 ? (
            <p className="text-sm text-muted-foreground py-6 text-center">
              No rows recorded{rowFilter ? ` with status ${rowFilter}` : " yet"}.
            </p>
          ) : (
            <div className="rounded-md border overflow-hidden">
              <Table className="text-xs">
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="px-3">Row</TableHead>
                    <TableHead className="px-3">SKU</TableHead>
                    <TableHead className="px-3">Status</TableHead>
                    <TableHead className="px-3">Error / Note</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell className="px-3 py-2 font-mono">{r.source_record_key}</TableCell>
                      <TableCell className="px-3 py-2 font-mono">{r.supplier_sku ?? "—"}</TableCell>
                      <TableCell className="px-3 py-2">
                        <Badge variant={statusVariant(r.status) as any}>{r.status}</Badge>
                      </TableCell>
                      <TableCell className="px-3 py-2 text-muted-foreground">
                        {r.error_code ? (
                          <span>
                            <strong className="text-foreground">{r.error_code}:</strong>{" "}
                            {r.error_detail}
                          </span>
                        ) : (
                          "—"
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          {(rowOffset > 0 || rows.length === ROW_PAGE_SIZE) && (
            <div className="flex items-center justify-between pt-3 text-xs text-muted-foreground">
              <span>
                Showing {rowOffset + 1}–{rowOffset + rows.length}
              </span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={rowOffset === 0}
                  onClick={() => setRowOffset((o) => Math.max(0, o - ROW_PAGE_SIZE))}
                >
                  Previous
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={rows.length < ROW_PAGE_SIZE}
                  onClick={() => setRowOffset((o) => o + ROW_PAGE_SIZE)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      <AlertDialog open={confirmDeleteOpen} onOpenChange={setConfirmDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete import job?</AlertDialogTitle>
            <AlertDialogDescription>
              Delete &ldquo;{job?.filename ?? id}&rdquo;? This permanently removes the import job
              and its associated rows and cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setConfirmDeleteOpen(false);
                void confirmDelete();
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
