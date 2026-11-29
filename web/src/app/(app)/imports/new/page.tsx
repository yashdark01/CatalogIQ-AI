"use client";

import { Suspense, useState, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { v4 as uuidv4 } from "uuid";
import { useGetSuppliersQuery, useCreateImportMutation } from "@/store/catalogApi";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Upload } from "lucide-react";

const ALLOWED = [".csv", ".xlsx", ".json"];
const MAX_BYTES = 20 * 1024 * 1024;

function NewImportContent() {
  const router = useRouter();
  const params = useSearchParams();
  const { data: suppliers = [] } = useGetSuppliersQuery();
  const [createImport, { isLoading }] = useCreateImportMutation();
  const [supplierId, setSupplierId] = useState(params.get("supplier_id") ?? "");
  const [file, setFile] = useState<File | null>(null);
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

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!supplierId || !file) return;

    const idempotencyKey = uuidv4();
    const form = new FormData();
    form.append("supplier_id", supplierId);
    form.append("file", file);

    try {
      const job = await createImport({ formData: form, idempotencyKey }).unwrap() as any;
      const id = job?.id ?? job;
      toast.success("Import job created!");
      router.push(`/imports/${id}`);
    } catch {
      toast.error("Failed to create import");
    }
  }

  return (
    <div className="max-w-2xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="New Import"
        description="Upload a supplier CSV, XLSX, or JSON file for validation and AI enrichment."
        backHref="/imports"
      />
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Upload a product file</CardTitle>
          <p className="text-sm text-muted-foreground">
            Supported formats: CSV, XLSX, JSON — max 20 MB
          </p>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="flex flex-col gap-5">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="supplier">Supplier</Label>
              <select
                id="supplier"
                value={supplierId}
                onChange={(e) => setSupplierId(e.target.value)}
                required
                className="flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
              >
                <option value="">Select a supplier…</option>
                {suppliers.map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="file">File</Label>
              <div
                className="border-2 border-dashed rounded-lg p-8 flex flex-col items-center gap-3 cursor-pointer hover:bg-muted/30 transition-colors"
                onClick={() => fileRef.current?.click()}
              >
                <Upload className="h-8 w-8 text-muted-foreground" />
                {file ? (
                  <p className="text-sm font-medium">{file.name}</p>
                ) : (
                  <p className="text-sm text-muted-foreground">Click to choose a file</p>
                )}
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

            <Button type="submit" disabled={isLoading || !supplierId || !file}>
              {isLoading ? "Uploading…" : "Upload & Create Job"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}

export default function NewImportPage() {
  return (
    <Suspense fallback={<p className="text-muted-foreground text-sm">Loading…</p>}>
      <NewImportContent />
    </Suspense>
  );
}
