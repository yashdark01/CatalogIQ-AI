"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import { toast } from "sonner";
import {
  useCreateSupplierMappingMutation,
  useGetSupplierMappingsQuery,
} from "@/store/catalogApi";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { PageHeader } from "@/components/ui/page-header";
import { Info } from "lucide-react";

interface CanonicalFieldMeta {
  key: string;
  label: string;
  placeholder: string;
  defaultColumn: string;
  aliases?: string[];
  required?: boolean;
  info: string;
}

const CANONICAL_FIELDS: CanonicalFieldMeta[] = [
  {
    key: "supplier_sku",
    label: "Supplier SKU *",
    placeholder: "Default: supplier_sku (e.g. Product Code)",
    defaultColumn: "supplier_sku",
    required: true,
    info: "Required. Unique SKU from this supplier used for deduplication, validation, and tracking.",
  },
  {
    key: "title",
    label: "Title *",
    placeholder: "Default: title (e.g. Item Name)",
    defaultColumn: "title",
    aliases: ["product_title", "product_name", "item_name", "name"],
    required: true,
    info: "Required. Product name used for fuzzy matching, AI classification/enrichment, and channel listings.",
  },
  {
    key: "price",
    label: "Price",
    placeholder: "Default: price (e.g. Cost)",
    defaultColumn: "price",
    info: "Optional numeric price validated as >= 0 and used when publishing channel offers.",
  },
  {
    key: "currency",
    label: "Currency",
    placeholder: "Default: currency (e.g. Currency)",
    defaultColumn: "currency",
    info: "Optional 3-letter ISO currency code (e.g. USD, EUR). Defaults to USD if omitted.",
  },
  {
    key: "brand",
    label: "Brand",
    placeholder: "Default: brand (e.g. Brand Name)",
    defaultColumn: "brand",
    info: "Optional brand or manufacturer name used for catalog matching, AI enrichment, and channel listings.",
  },
  {
    key: "barcode",
    label: "Barcode",
    placeholder: "Default: barcode (e.g. EAN)",
    defaultColumn: "barcode",
    aliases: ["gtin", "ean", "upc"],
    info: "Optional GTIN/EAN/UPC. Enables deterministic exact barcode matching to merge products across suppliers.",
  },
  {
    key: "description",
    label: "Description",
    placeholder: "Default: description (e.g. Details)",
    defaultColumn: "description",
    aliases: ["product_description", "desc"],
    info: "Optional raw product text passed to the AI enrichment graph to extract attributes and write SEO copy.",
  },
  {
    key: "mpn",
    label: "MPN",
    placeholder: "Default: mpn (e.g. Part Number)",
    defaultColumn: "mpn",
    aliases: ["manufacturer_part_number", "model_number"],
    info: "Optional manufacturer part number used for canonical product matching.",
  },
  {
    key: "category",
    label: "Category",
    placeholder: "Default: category (e.g. Product Type)",
    defaultColumn: "category",
    aliases: ["product_category", "category_path"],
    info: "Optional supplier category or taxonomy path.",
  },
  {
    key: "stock_quantity",
    label: "Stock Quantity",
    placeholder: "Default: stock_quantity (e.g. Qty)",
    defaultColumn: "stock_quantity",
    aliases: ["qty", "inventory", "available_qty"],
    info: "Optional integer inventory count.",
  },
  {
    key: "image_url",
    label: "Image URL",
    placeholder: "Default: image_url (e.g. Main Image)",
    defaultColumn: "image_url",
    aliases: ["image", "photo_url"],
    info: "Optional HTTPS product image URL for marketplace listings.",
  },
  {
    key: "weight",
    label: "Weight",
    placeholder: "Default: weight (e.g. Net Weight)",
    defaultColumn: "weight",
    info: "Optional numeric product weight.",
  },
  {
    key: "weight_unit",
    label: "Weight Unit",
    placeholder: "Default: weight_unit (e.g. kg, g, lb)",
    defaultColumn: "weight_unit",
    info: "Optional unit for weight (g, kg, lb).",
  },
  {
    key: "color",
    label: "Color",
    placeholder: "Default: color (e.g. Colour)",
    defaultColumn: "color",
    aliases: ["colour"],
    info: "Optional variant colour attribute.",
  },
  {
    key: "size",
    label: "Size",
    placeholder: "Default: size (e.g. Dimensions)",
    defaultColumn: "size",
    info: "Optional variant size or dimensions.",
  },
  {
    key: "material",
    label: "Material",
    placeholder: "Default: material (e.g. Fabric)",
    defaultColumn: "material",
    info: "Optional product material.",
  },
];

export default function SupplierMappingsPage() {
  const { id } = useParams<{ id: string }>();
  const { data: mappings = [], isLoading } = useGetSupplierMappingsQuery(id);
  const [createMapping, { isLoading: saving }] = useCreateSupplierMappingMutation();

  const [fields, setFields] = useState<Record<string, string>>({});

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleaned: Record<string, string> = {};
    for (const [k, v] of Object.entries(fields)) {
      if (v.trim()) cleaned[k] = v.trim();
    }
    if (Object.keys(cleaned).length === 0) {
      toast.error("Enter at least one column mapping");
      return;
    }
    try {
      await createMapping({ supplierId: id, fields: cleaned }).unwrap();
      toast.success("Mapping profile saved");
      setFields({});
    } catch {
      toast.error("Failed to save mapping profile");
    }
  }

  return (
    <div className="max-w-4xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Column Mappings"
        description={<span className="font-mono text-xs">{id}</span>}
        backHref="/suppliers"
      />

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Create new mapping version</CardTitle>
          <p className="text-xs text-muted-foreground">
            Map canonical fields to the exact column headers in this supplier&apos;s files.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-start gap-2.5 rounded-lg border bg-muted/40 px-3.5 py-2.5 text-xs text-muted-foreground">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
            <span>
              Leave any field blank to use its <strong>Default</strong> canonical column name (or auto-detected aliases). Any extra columns in your CSV/XLSX that are not mapped here are automatically preserved in <code className="rounded bg-muted px-1 py-0.5 text-[11px]">attributes</code> for AI enrichment.
            </span>
          </div>
          <form onSubmit={handleSubmit} className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {CANONICAL_FIELDS.map((f) => (
              <div key={f.key} className="flex flex-col gap-1.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <Label htmlFor={f.key}>{f.label}</Label>
                    <span
                      title={f.info}
                      aria-label={f.info}
                      className="inline-flex cursor-help items-center text-muted-foreground hover:text-foreground"
                    >
                      <Info className="h-3.5 w-3.5" />
                    </span>
                  </div>
                  <span className="text-[11px] font-mono text-muted-foreground">
                    Default: {f.defaultColumn}
                  </span>
                </div>
                <Input
                  id={f.key}
                  placeholder={f.placeholder}
                  value={fields[f.key] ?? ""}
                  onChange={(e) =>
                    setFields((prev) => ({ ...prev, [f.key]: e.target.value }))
                  }
                />
                <p className="text-[11px] leading-snug text-muted-foreground">
                  {f.info}
                  {f.aliases && f.aliases.length > 0 && (
                    <>
                      {" "}
                      <span className="text-foreground/80">
                        Auto-aliases: <code className="rounded bg-muted px-1">{f.aliases.join(", ")}</code>
                      </span>
                    </>
                  )}
                </p>
              </div>
            ))}
            <div className="sm:col-span-2 flex justify-end">
              <Button type="submit" disabled={saving}>
                {saving ? "Saving…" : "Save New Version"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Version History</CardTitle>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : mappings.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No custom mappings yet. Default canonical column names will be used.
            </p>
          ) : (
            <div className="flex flex-col gap-3">
              {mappings.map((m) => (
                <div key={m.id} className="rounded-md border p-3 text-sm">
                  <div className="flex items-center justify-between mb-2">
                    <span className="font-semibold">Version {m.version}</span>
                    {m.is_active && <Badge variant="success">Active</Badge>}
                  </div>
                  <pre className="text-xs bg-muted/50 p-2 rounded overflow-x-auto">
                    {JSON.stringify(m.fields, null, 2)}
                  </pre>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
