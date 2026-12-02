"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import {
  CatalogInspectResponse,
  useApproveMappingRunMutation,
  useConfirmCatalogImportMutation,
  useGetCatalogItemsQuery,
  useGetSuppliersQuery,
  useInspectCatalogMutation,
  useSuggestMappingsMutation,
  useUpdateMappingRunMutation,
} from "@/store/catalogApi";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { EmptyState } from "@/components/ui/empty-state";
import { ImportStepper } from "@/components/ui/import-stepper";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  FolderKanban,
  Info,
  SkipForward,
  Sparkles,
  Upload,
} from "lucide-react";

const ALLOWED = [".csv", ".xlsx", ".json"];
const MAX_BYTES = 20 * 1024 * 1024;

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
  const [suggestMappings, { isLoading: profiling }] = useSuggestMappingsMutation();
  const [updateMappingRun, { isLoading: updatingMap }] = useUpdateMappingRunMutation();
  const [approveMappingRun, { isLoading: approvingMap }] = useApproveMappingRunMutation();

  const [step, setStep] = useState(1);
  const [file, setFile] = useState<File | null>(null);
  const [useLlm, setUseLlm] = useState(false);
  const [dragging, setDragging] = useState(false);

  const [inspection, setInspection] = useState<CatalogInspectResponse | null>(null);
  const [decisions, setDecisions] = useState<Record<string, "CREATE" | "SKIP">>({});
  const [mappingRun, setMappingRun] = useState<any | null>(null);
  const [approvedRunId, setApprovedRunId] = useState<string | null>(null);
  const [editableMappings, setEditableMappings] = useState<any[]>([]);

  const [filterSupplier, setFilterSupplier] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [debouncedSearchQ, setDebouncedSearchQ] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearchQ(searchQ), 300);
    return () => clearTimeout(timer);
  }, [searchQ]);

  const { data: items = [], isLoading: loadingItems } = useGetCatalogItemsQuery({
    supplier_id: filterSupplier || undefined,
    status: filterStatus || undefined,
    q: debouncedSearchQ || undefined,
  });

  function validateAndSetFile(f: File | undefined) {
    if (!f) return;
    const ext = "." + (f.name.split(".").pop() || "").toLowerCase();
    if (!ALLOWED.includes(ext)) {
      toast.error(`Unsupported file type. Use ${ALLOWED.join(", ")}`);
      return;
    }
    if (f.size > MAX_BYTES) {
      toast.error("File exceeds 20 MB limit");
      return;
    }
    setFile(f);
  }

  function handleFileSelect(e: React.ChangeEvent<HTMLInputElement>) {
    validateAndSetFile(e.target.files?.[0]);
  }

  function handleDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    validateAndSetFile(e.dataTransfer.files?.[0]);
  }

  async function handleAnalyzeUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;

    const inspectForm = new FormData();
    inspectForm.append("file", file);

    const mapForm = new FormData();
    mapForm.append("file", file);
    mapForm.append("use_saved_profile", "false");
    mapForm.append("use_llm", useLlm ? "true" : "false");

    try {
      const [inspectRes, mapRes] = await Promise.all([
        inspectCatalog(inspectForm).unwrap(),
        suggestMappings(mapForm).unwrap(),
      ]);

      if (inspectRes.missing_suppliers.length === 0) {
        toast.success(`All suppliers matched — import queued (${inspectRes.total_rows} rows)`);
        router.push(`/imports/${inspectRes.import_id}`);
        return;
      }

      const initial: Record<string, "CREATE" | "SKIP"> = {};
      for (const m of inspectRes.missing_suppliers) {
        initial[m.code] = "CREATE";
      }
      setDecisions(initial);
      setInspection(inspectRes);
      setMappingRun(mapRes);
      setEditableMappings(mapRes.mappings || []);
      setApprovedRunId(null);
      setStep(2);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to inspect catalogue file");
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function setAllDecisions(action: "CREATE" | "SKIP") {
    if (!inspection) return;
    const next: Record<string, "CREATE" | "SKIP"> = {};
    for (const m of inspection.missing_suppliers) {
      next[m.code] = action;
    }
    setDecisions(next);
    toast.success(
      action === "CREATE"
        ? `Marked all ${inspection.missing_suppliers.length} supplier(s) to Create`
        : `Marked all ${inspection.missing_suppliers.length} supplier(s) to Skip`
    );
  }

  async function handleSaveAutoMapping() {
    if (!mappingRun) return;
    try {
      const res = await updateMappingRun({
        id: mappingRun.mapping_run_id,
        mappings: editableMappings,
      }).unwrap();
      setMappingRun(res);
      setEditableMappings(res.mappings || []);
      setApprovedRunId(null);
      setStep(4);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to validate mappings");
    }
  }

  async function handleFinalSubmit() {
    if (!inspection || !mappingRun) return;
    try {
      if (approvedRunId !== mappingRun.mapping_run_id) {
        await approveMappingRun({
          id: mappingRun.mapping_run_id,
          save_profile: false,
          profile_name: "Multi-Supplier Run",
        }).unwrap();
        setApprovedRunId(mappingRun.mapping_run_id);
      }

      const payload = inspection.missing_suppliers.map((m) => ({
        code: m.code,
        name: m.name,
        action: decisions[m.code] ?? "CREATE",
      }));

      const res = await confirmCatalog({
        id: inspection.import_id,
        decisions: payload,
      }).unwrap();
      toast.success(
        `Created ${res.created_suppliers} supplier(s), skipped ${res.skipped_suppliers}`
      );
      setInspection(null);
      setMappingRun(null);
      setFile(null);
      setStep(1);
      router.push(`/imports/${res.import_id}`);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to confirm supplier decisions & start import");
    }
  }

  const profileCols: any[] = mappingRun?.profile?.columns || [];
  const sampleRows: Record<string, any>[] = mappingRun?.profile?.sample_rows || [];
  const canonicalFields: any[] = mappingRun?.canonical_fields || [];
  const warnings: string[] = mappingRun?.warnings || [];
  const activeMappingPairs = editableMappings.filter(
    (m) => m.target_field && m.status !== "rejected"
  );
  const createCount = Object.values(decisions).filter((d) => d === "CREATE").length;
  const skipCount = Object.values(decisions).filter((d) => d === "SKIP").length;
  const totalMissing = inspection?.missing_suppliers.length ?? 0;
  const allCreate = totalMissing > 0 && createCount === totalMissing;
  const allSkip = totalMissing > 0 && skipCount === totalMissing;

  return (
    <div className="max-w-5xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Multi-Supplier Catalog"
        description="Inspect multi-supplier files, approve new suppliers, map columns, and browse unified catalog items."
        backHref="/dashboard"
      />

      {/* 6-Step Horizontal Wizard Stepper */}
      <Card>
        <CardContent className="pt-5 pb-4">
          <ImportStepper
            currentStep={step}
            onStepClick={(target) => {
              if (target < step) setStep(target);
            }}
          />
        </CardContent>
      </Card>

      {/* Step 1: Upload */}
      {step === 1 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">1. Upload Multi-Supplier Catalog File</CardTitle>
            <p className="text-sm text-muted-foreground">
              Supported formats: CSV, XLSX, JSON — max 20 MB. Detects{" "}
              <span className="font-mono">supplier_id</span> /{" "}
              <span className="font-mono">supplier_name</span> automatically.
            </p>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleAnalyzeUpload} className="flex flex-col gap-5">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="catalog-file">File</Label>
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={handleDrop}
                  onClick={() => fileRef.current?.click()}
                  className={`border-2 border-dashed rounded-lg p-8 flex flex-col items-center gap-3 cursor-pointer transition-colors ${
                    dragging
                      ? "border-primary bg-primary/5"
                      : "border-border hover:bg-muted/30"
                  }`}
                >
                  <Upload className="h-8 w-8 text-muted-foreground" />
                  <p className="text-sm text-center text-muted-foreground">
                    {file ? (
                      <span className="font-medium text-foreground">
                        {file.name} ({(file.size / 1024).toFixed(1)} KB)
                      </span>
                    ) : (
                      "Drag & drop CSV, XLSX, or JSON here, or click to browse"
                    )}
                  </p>
                  <input
                    ref={fileRef}
                    id="catalog-file"
                    type="file"
                    accept=".csv,.xlsx,.json"
                    className="hidden"
                    onChange={handleFileSelect}
                  />
                </div>
              </div>

              <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
                <Checkbox
                  checked={useLlm}
                  onCheckedChange={(checked) => setUseLlm(Boolean(checked))}
                />
                Use AI LLM fallback for unresolved or unfamiliar column headers
              </label>

              <div className="flex justify-end">
                <Button type="submit" disabled={!file || inspecting || profiling}>
                  <Sparkles className="h-4 w-4 mr-1.5" />
                  {inspecting || profiling ? "Analyzing & Inspecting…" : "Analyze & Continue"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {/* Step 2: Preprocessing & Supplier Detection */}
      {step === 2 && inspection && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              2. Preprocessing &amp; Supplier Detection
            </CardTitle>
            <p className="text-sm text-muted-foreground">
              {inspection.total_rows} total rows · {inspection.existing_suppliers.length} existing
              supplier(s) matched · {inspection.missing_suppliers.length} new supplier(s) detected.
            </p>
          </CardHeader>
          <CardContent className="space-y-5">
            <Alert variant="warning">
              <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
              <div className="flex-1">
                <AlertTitle>New Suppliers Detected ({inspection.missing_suppliers.length})</AlertTitle>
                <AlertDescription>
                  Choose whether to create or skip each missing supplier before importing.
                </AlertDescription>
              </div>
              <div className="flex gap-1.5 shrink-0">
                <Button
                  type="button"
                  size="sm"
                  variant={allCreate ? "default" : "outline"}
                  onClick={() => setAllDecisions("CREATE")}
                >
                  Create All
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={allSkip ? "destructive" : "outline"}
                  onClick={() => setAllDecisions("SKIP")}
                >
                  Skip All
                </Button>
              </div>
            </Alert>

            <div className="rounded-lg border bg-card overflow-hidden">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="h-9">Code</TableHead>
                    <TableHead className="h-9">Supplier Name</TableHead>
                    <TableHead className="h-9 text-right">Rows</TableHead>
                    <TableHead className="h-9 text-right">Decision</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {inspection.missing_suppliers.map((m) => {
                    const act = decisions[m.code] ?? "CREATE";
                    return (
                      <TableRow key={m.code}>
                        <TableCell className="py-2.5 font-mono text-xs">{m.code}</TableCell>
                        <TableCell className="py-2.5 font-medium">{m.name}</TableCell>
                        <TableCell className="py-2.5 text-right tabular-nums">
                          {m.row_count}
                        </TableCell>
                        <TableCell className="py-2.5 text-right">
                          <div className="inline-flex gap-1">
                            <Button
                              type="button"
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
                              type="button"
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
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>

            <div className="flex items-center justify-between">
              <Button type="button" variant="outline" onClick={() => setStep(1)}>
                Back
              </Button>
              <Button type="button" onClick={() => setStep(3)}>
                Continue to AutoMapping
              </Button>
            </div>

            <Separator />

            <div className="space-y-2">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Column Profiling ({mappingRun.profile?.sampled_rows ?? 0} sampled rows)
              </p>
              <div className="rounded-lg border bg-card overflow-hidden">
                <Table className="text-xs">
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="px-3">Source Header</TableHead>
                      <TableHead className="px-3">Normalised</TableHead>
                      <TableHead className="px-3">Inferred Type</TableHead>
                      <TableHead className="px-3 text-right">Null %</TableHead>
                      <TableHead className="px-3">Sample Values</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {profileCols.map((c) => (
                      <TableRow key={c.source_field}>
                        <TableCell className="px-3 py-2 font-mono font-medium">
                          {c.source_field}
                        </TableCell>
                        <TableCell className="px-3 py-2 font-mono text-muted-foreground">
                          {c.normalised_field}
                        </TableCell>
                        <TableCell className="px-3 py-2">
                          <Badge variant="outline">{c.inferred_type}</Badge>
                        </TableCell>
                        <TableCell className="px-3 py-2 text-right font-mono">
                          {Math.round((c.null_ratio || 0) * 100)}%
                        </TableCell>
                        <TableCell className="px-3 py-2 text-muted-foreground truncate max-w-xs">
                          {(c.sample_values || []).slice(0, 3).join(" · ") || "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </div>

            <div className="flex justify-between">
              <Button type="button" variant="outline" onClick={() => setStep(1)}>
                Back
              </Button>
              <Button type="button" onClick={() => setStep(3)}>
                Continue to AutoMapping
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Step 3: AutoMapping */}
      {step === 3 && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">3. AutoMapping Suggestions</CardTitle>
            <p className="text-sm text-muted-foreground">
              Review, edit, or ignore suggested mappings from file headers to canonical fields.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="rounded-lg border bg-card overflow-hidden">
              <Table className="text-xs">
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="px-3">Source Field</TableHead>
                    <TableHead className="px-3">Target Canonical Field</TableHead>
                    <TableHead className="px-3">Method</TableHead>
                    <TableHead className="px-3 text-right">Confidence</TableHead>
                    <TableHead className="px-3">Validation</TableHead>
                    <TableHead className="px-3">Reason</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {editableMappings.map((m, idx) => (
                    <TableRow key={m.source_field}>
                      <TableCell className="px-3 py-2 font-mono font-medium">
                        {m.source_field}
                      </TableCell>
                      <TableCell className="px-3 py-2">
                        <Select
                          value={
                            m.status === "rejected"
                              ? "__IGNORE__"
                              : m.target_field || "__UNMAPPED__"
                          }
                          onValueChange={(rawVal) => {
                            const val = rawVal === "__UNMAPPED__" ? "" : rawVal;
                            setApprovedRunId(null);
                            setEditableMappings((prev) =>
                              prev.map((row, i) =>
                                i !== idx
                                  ? row
                                  : val === "__IGNORE__"
                                  ? { ...row, target_field: null, status: "rejected" }
                                  : {
                                      ...row,
                                      target_field: val || null,
                                      method: "manual",
                                      status: val ? "approved" : "unmapped",
                                    }
                              )
                            );
                          }}
                        >
                          <SelectTrigger
                            aria-label={`Target canonical field for ${m.source_field}`}
                            className="h-8 w-[240px] text-xs"
                          >
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="__UNMAPPED__">
                              Unmapped (keep in attributes)
                            </SelectItem>
                            <SelectItem value="__IGNORE__">Ignore column</SelectItem>
                            {canonicalFields.map((cf) => (
                              <SelectItem key={cf.name} value={cf.name}>
                                {cf.name} {cf.required ? "*" : ""} ({cf.type})
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </TableCell>
                      <TableCell className="px-3 py-2">
                        <Badge variant="outline">{m.method}</Badge>
                      </TableCell>
                      <TableCell className="px-3 py-2 text-right font-mono">
                        {Math.round((m.confidence || 0) * 100)}%
                      </TableCell>
                      <TableCell className="px-3 py-2">
                        <Badge
                          variant={
                            m.validation === "invalid"
                              ? "destructive"
                              : m.validation === "warning"
                              ? "warning"
                              : "success"
                          }
                        >
                          {m.validation}
                        </Badge>
                      </TableCell>
                      <TableCell className="px-3 py-2 text-muted-foreground max-w-xs">
                        {m.reason}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(2)}>
                Back
              </Button>
              <Button onClick={handleSaveAutoMapping} disabled={updatingMap}>
                {updatingMap ? "Validating…" : "Validate & Continue to Cleanup"}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Step 4: Cleanup & Preview */}
      {step === 4 && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">4. Cleanup &amp; Transformed Preview</CardTitle>
            <p className="text-sm text-muted-foreground">
              Verify sample rows after mapping and check any validation warnings.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            {warnings.length > 0 ? (
              <Alert variant="warning">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <div className="space-y-1">
                  {warnings.map((w, i) => (
                    <AlertDescription key={i}>{w}</AlertDescription>
                  ))}
                </div>
              </Alert>
            ) : (
              <Alert variant="success">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <AlertDescription>No schema or type compatibility warnings detected.</AlertDescription>
              </Alert>
            )}

            <div className="rounded-lg border bg-card overflow-hidden">
              <Table className="text-xs">
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    {activeMappingPairs.map((m) => (
                      <TableHead key={m.target_field} className="px-3 font-mono">
                        {m.target_field}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sampleRows.slice(0, 5).map((row, rIdx) => (
                    <TableRow key={rIdx}>
                      {activeMappingPairs.map((m) => (
                        <TableCell key={m.target_field} className="px-3 py-2 truncate max-w-[180px]">
                          {String(row[m.source_field] ?? "—")}
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>

            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(3)}>
                Back to AutoMapping
              </Button>
              <Button onClick={() => setStep(5)} disabled={mappingRun.status === "blocked"}>
                Continue to Review
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Step 5: Review */}
      {step === 5 && inspection && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">5. Review Suppliers &amp; Mappings</CardTitle>
            <p className="text-sm text-muted-foreground">
              Confirm supplier creation decisions and canonical field mappings.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <Card className="bg-muted/20">
                <CardHeader className="pb-1 pt-3 px-4">
                  <CardTitle className="text-xs text-muted-foreground">Existing Matched</CardTitle>
                </CardHeader>
                <CardContent className="pb-3 px-4 text-xl font-bold tabular-nums">
                  {inspection.existing_suppliers.length}
                </CardContent>
              </Card>
              <Card className="bg-muted/20">
                <CardHeader className="pb-1 pt-3 px-4">
                  <CardTitle className="text-xs text-muted-foreground">To Create</CardTitle>
                </CardHeader>
                <CardContent className="pb-3 px-4 text-xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                  {createCount}
                </CardContent>
              </Card>
              <Card className="bg-muted/20">
                <CardHeader className="pb-1 pt-3 px-4">
                  <CardTitle className="text-xs text-muted-foreground">To Skip</CardTitle>
                </CardHeader>
                <CardContent className="pb-3 px-4 text-xl font-bold tabular-nums text-muted-foreground">
                  {skipCount}
                </CardContent>
              </Card>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
              {activeMappingPairs.map((m) => (
                <div
                  key={m.source_field}
                  className="flex items-center justify-between rounded-md border px-3 py-2 bg-muted/20"
                >
                  <span className="font-mono text-muted-foreground">{m.source_field}</span>
                  <span className="font-mono font-semibold text-primary">→ {m.target_field}</span>
                </div>
              ))}
            </div>

            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(4)}>
                Back
              </Button>
              <Button onClick={() => setStep(6)}>Continue to Submit</Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Step 6: Submit */}
      {step === 6 && inspection && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">6. Submit Multi-Supplier Import</CardTitle>
            <p className="text-sm text-muted-foreground">
              Ready to create {createCount} supplier(s), skip {skipCount}, and enqueue{" "}
              <span className="font-mono text-foreground">{file?.name}</span> ({inspection.total_rows} rows).
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            <Alert>
              <Info className="h-4 w-4 shrink-0 text-primary mt-0.5" />
              <AlertDescription>
                Submitting approves the mapping run ({activeMappingPairs.length} mapped fields),
                applies your supplier creation decisions, and starts the background Redis worker.
              </AlertDescription>
            </Alert>
            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(5)}>
                Back
              </Button>
              <Button
                onClick={handleFinalSubmit}
                disabled={approvingMap || confirming}
              >
                {approvingMap || confirming ? "Starting Import…" : "Confirm & Start Import"}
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
            <Select
              value={filterSupplier || "__ALL__"}
              onValueChange={(val) => setFilterSupplier(val === "__ALL__" ? "" : val)}
            >
              <SelectTrigger aria-label="Filter by supplier" className="w-[190px]">
                <SelectValue placeholder="All Suppliers" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__ALL__">All Suppliers</SelectItem>
                {suppliers.map((s) => (
                  <SelectItem key={s.id} value={s.id}>
                    {s.external_code ? `${s.external_code} · ` : ""}
                    {s.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select
              value={filterStatus || "__ALL__"}
              onValueChange={(val) => setFilterStatus(val === "__ALL__" ? "" : val)}
            >
              <SelectTrigger aria-label="Filter by status" className="w-[150px]">
                <SelectValue placeholder="All Statuses" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__ALL__">All Statuses</SelectItem>
                <SelectItem value="VALID">VALID</SelectItem>
                <SelectItem value="REVIEW">REVIEW</SelectItem>
                <SelectItem value="FAILED">FAILED</SelectItem>
                <SelectItem value="SKIPPED">SKIPPED</SelectItem>
              </SelectContent>
            </Select>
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
            <div className="rounded-lg border bg-card overflow-hidden">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="px-3">Supplier</TableHead>
                    <TableHead className="px-3">SKU</TableHead>
                    <TableHead className="px-3">Title</TableHead>
                    <TableHead className="px-3">Brand</TableHead>
                    <TableHead className="px-3 text-right">Price</TableHead>
                    <TableHead className="px-3">Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell className="px-3 py-2.5 text-xs">
                        <div className="font-medium">{item.supplier_name}</div>
                        <div className="font-mono text-muted-foreground">{item.supplier_code}</div>
                      </TableCell>
                      <TableCell className="px-3 py-2.5 font-mono text-xs">
                        {item.supplier_sku ?? "—"}
                      </TableCell>
                      <TableCell className="px-3 py-2.5 font-medium max-w-xs truncate">
                        {item.title}
                      </TableCell>
                      <TableCell className="px-3 py-2.5 text-muted-foreground">
                        {item.brand ?? "—"}
                      </TableCell>
                      <TableCell className="px-3 py-2.5 text-right tabular-nums">
                        {item.price != null ? `${item.currency ?? ""} ${item.price}` : "—"}
                      </TableCell>
                      <TableCell className="px-3 py-2.5">
                        <Badge variant={statusVariant(item.status) as any}>{item.status}</Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
