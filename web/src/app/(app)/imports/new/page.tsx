"use client";

import { Suspense, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { v4 as uuidv4 } from "uuid";
import {
  useApproveMappingRunMutation,
  useCreateImportMutation,
  useGetSuppliersQuery,
  useSuggestMappingsMutation,
  useUpdateMappingRunMutation,
} from "@/store/catalogApi";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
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
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { AlertTriangle, CheckCircle2, Info, Sparkles, Upload } from "lucide-react";

const ALLOWED = [".csv", ".xlsx", ".json"];
const MAX_BYTES = 20 * 1024 * 1024;

function NewImportContent() {
  const router = useRouter();
  const params = useSearchParams();
  const { data: suppliers = [] } = useGetSuppliersQuery();
  const [suggestMappings, { isLoading: profiling }] = useSuggestMappingsMutation();
  const [updateMappingRun, { isLoading: updatingMap }] = useUpdateMappingRunMutation();
  const [approveMappingRun, { isLoading: approvingMap }] = useApproveMappingRunMutation();
  const [createImport, { isLoading: submitting }] = useCreateImportMutation();

  const [step, setStep] = useState(1);
  const [supplierId, setSupplierId] = useState(params.get("supplier_id") ?? "");
  const [file, setFile] = useState<File | null>(null);
  const [useLlm, setUseLlm] = useState(false);
  const [saveProfile, setSaveProfile] = useState(true);
  const [profileName, setProfileName] = useState("Default Profile");
  const [mappingRun, setMappingRun] = useState<any | null>(null);
  const [approvedRunId, setApprovedRunId] = useState<string | null>(null);
  const [editableMappings, setEditableMappings] = useState<any[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);

  function handleFile(e: React.ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    const ext = "." + f.name.split(".").pop()!.toLowerCase();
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

  async function handleAnalyzeUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!supplierId || !file) return;

    const form = new FormData();
    form.append("file", file);
    form.append("supplier_id", supplierId);
    form.append("use_saved_profile", "true");
    form.append("use_llm", useLlm ? "true" : "false");

    try {
      const res = await suggestMappings(form).unwrap();
      setMappingRun(res);
      setEditableMappings(res.mappings || []);
      setStep(2);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to profile file");
    }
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
    if (!mappingRun || !file || !supplierId) return;
    try {
      if (approvedRunId !== mappingRun.mapping_run_id) {
        await approveMappingRun({
          id: mappingRun.mapping_run_id,
          save_profile: saveProfile,
          profile_name: profileName.trim() || "Default Profile",
        }).unwrap();
        setApprovedRunId(mappingRun.mapping_run_id);
      }

      const form = new FormData();
      form.append("supplier_id", supplierId);
      form.append("file", file);
      const job = (await createImport({
        formData: form,
        idempotencyKey: uuidv4(),
      }).unwrap()) as any;
      toast.success("Mapping approved & import job queued!");
      router.push(`/imports/${job?.id ?? job}`);
    } catch (err: any) {
      toast.error(err?.data?.detail || "Failed to approve mapping & submit import");
    }
  }

  const profileCols: any[] = mappingRun?.profile?.columns || [];
  const sampleRows: Record<string, any>[] = mappingRun?.profile?.sample_rows || [];
  const canonicalFields: any[] = mappingRun?.canonical_fields || [];
  const warnings: string[] = mappingRun?.warnings || [];

  const activeMappingPairs = editableMappings.filter(
    (m) => m.target_field && m.status !== "rejected"
  );

  return (
    <div className="max-w-5xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="New Import"
        description="Profile, map, clean up, and validate supplier files before ingestion."
        backHref="/imports"
      />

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
            <CardTitle className="text-base">1. Upload Supplier File</CardTitle>
            <p className="text-sm text-muted-foreground">
              Supported formats: CSV, XLSX, JSON — max 20 MB.
            </p>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleAnalyzeUpload} className="flex flex-col gap-5">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="supplier">Supplier</Label>
                <Select value={supplierId} onValueChange={setSupplierId}>
                  <SelectTrigger id="supplier" aria-label="Supplier" className="h-10">
                    <SelectValue placeholder="Select a supplier…" />
                  </SelectTrigger>
                  <SelectContent>
                    {suppliers.map((s) => (
                      <SelectItem key={s.id} value={s.id}>
                        {s.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="flex flex-col gap-1.5">
                <Label htmlFor="file">File</Label>
                <div
                  className="border-2 border-dashed rounded-lg p-8 flex flex-col items-center gap-3 cursor-pointer hover:bg-muted/30 transition-colors"
                  onClick={() => fileRef.current?.click()}
                >
                  <Upload className="h-8 w-8 text-muted-foreground" />
                  <p className="text-sm text-center text-muted-foreground">
                    {file ? (
                      <span className="font-medium text-foreground">
                        {file.name} ({(file.size / 1024).toFixed(1)} KB)
                      </span>
                    ) : (
                      "Click to browse CSV, XLSX, or JSON"
                    )}
                  </p>
                  <input
                    ref={fileRef}
                    id="file"
                    type="file"
                    accept=".csv,.xlsx,.json"
                    className="hidden"
                    onChange={handleFile}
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
                <Button type="submit" disabled={!supplierId || !file || profiling}>
                  <Sparkles className="h-4 w-4 mr-1.5" />
                  {profiling ? "Profiling & Auto-Mapping…" : "Analyze & Continue"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {/* Step 2: Preprocessing */}
      {step === 2 && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">2. Preprocessing &amp; File Profiling</CardTitle>
            <p className="text-sm text-muted-foreground">
              Sampled {mappingRun.profile?.sampled_rows ?? 0} rows from{" "}
              <span className="font-mono">{mappingRun.profile?.filename}</span>.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            {mappingRun.schema_drift?.has_drift && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-300">
                <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                <div>
                  <strong>Schema Drift Detected:</strong> Incoming columns differ from this
                  supplier&apos;s saved profile. Review mappings carefully in the next step.
                </div>
              </div>
            )}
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
            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(1)}>
                Back
              </Button>
              <Button onClick={() => setStep(3)}>Continue to AutoMapping</Button>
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
              Review, edit, or ignore suggested mappings from supplier headers to canonical fields.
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
              Verify sample rows after mapping and check any validation or ambiguity warnings.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            {warnings.length > 0 ? (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 space-y-1 text-xs text-amber-800 dark:text-amber-300">
                {warnings.map((w, i) => (
                  <div key={i} className="flex items-start gap-2">
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                    <span>{w}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-800 dark:text-emerald-300">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <span>No schema or type compatibility warnings detected.</span>
              </div>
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
      {step === 5 && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">5. Review &amp; Save Profile</CardTitle>
            <p className="text-sm text-muted-foreground">
              Confirm final column mappings and optionally save as a reusable supplier profile.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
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

            <div className="rounded-lg border p-3 space-y-3 bg-muted/20">
              <label className="flex items-center gap-2 text-xs font-medium cursor-pointer">
                <Checkbox
                  checked={saveProfile}
                  onCheckedChange={(checked) => setSaveProfile(Boolean(checked))}
                />
                Save approved mappings as a versioned Supplier Mapping Profile
              </label>
              {saveProfile && (
                <div className="flex flex-col gap-1">
                  <Label htmlFor="profile-name" className="text-xs">
                    Profile Name
                  </Label>
                  <Input
                    id="profile-name"
                    value={profileName}
                    onChange={(e) => setProfileName(e.target.value)}
                    className="h-8 text-xs max-w-sm"
                  />
                </div>
              )}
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
      {step === 6 && mappingRun && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">6. Submit Import Job</CardTitle>
            <p className="text-sm text-muted-foreground">
              Ready to approve mapping and enqueue{" "}
              <span className="font-mono text-foreground">{file?.name}</span> for background
              ingestion.
            </p>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex items-start gap-2 rounded-lg border bg-muted/30 p-3 text-xs text-muted-foreground">
              <Info className="h-4 w-4 shrink-0 text-primary mt-0.5" />
              <span>
                Submitting approves the mapping run ({activeMappingPairs.length} mapped fields),
                saves the supplier profile version if enabled, and starts the Redis worker pipeline.
              </span>
            </div>
            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep(5)}>
                Back
              </Button>
              <Button onClick={handleFinalSubmit} disabled={approvingMap || submitting}>
                {approvingMap || submitting ? "Submitting…" : "Approve Mapping & Start Import"}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

export default function NewImportPage() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading…</p>}>
      <NewImportContent />
    </Suspense>
  );
}
