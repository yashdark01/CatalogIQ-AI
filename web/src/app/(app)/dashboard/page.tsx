"use client";

import Link from "next/link";
import {
  useGetAuditEventsQuery,
  useGetDashboardQuery,
  useGetImportsQuery,
} from "@/store/catalogApi";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ArrowRight,
  Boxes,
  Building2,
  CheckCircle2,
  ClipboardCheck,
  FileSpreadsheet,
  FolderKanban,
  Store,
} from "lucide-react";

export default function DashboardPage() {
  const { data: stats, isLoading } = useGetDashboardQuery();
  const { data: recentImports = [] } = useGetImportsQuery();
  const { data: recentAudit = [] } = useGetAuditEventsQuery();

  const cards = [
    { label: "Suppliers", value: stats?.suppliers ?? 0, href: "/suppliers", icon: Building2, color: "text-blue-600 bg-blue-500/10" },
    { label: "Import Jobs", value: stats?.imports ?? 0, href: "/imports", icon: FileSpreadsheet, color: "text-indigo-600 bg-indigo-500/10" },
    { label: "Pending Reviews", value: stats?.pending_reviews ?? 0, href: "/reviews", icon: ClipboardCheck, color: "text-amber-600 bg-amber-500/10" },
    { label: "Canonical Products", value: stats?.canonical_products ?? 0, href: "/products", icon: Boxes, color: "text-emerald-600 bg-emerald-500/10" },
    { label: "Approved Products", value: stats?.approved_products ?? 0, href: "/products", icon: CheckCircle2, color: "text-green-600 bg-green-500/10" },
    { label: "Published Listings", value: stats?.published_listings ?? 0, href: "/listings", icon: Store, color: "text-purple-600 bg-purple-500/10" },
  ];

  const funnel = [
    { label: "Ingested Imports", count: stats?.imports ?? 0, href: "/imports" },
    { label: "Canonical Products", count: stats?.canonical_products ?? 0, href: "/products" },
    { label: "Pending HITL", count: stats?.pending_reviews ?? 0, href: "/reviews" },
    { label: "Approved", count: stats?.approved_products ?? 0, href: "/products" },
    { label: "Published", count: stats?.published_listings ?? 0, href: "/listings" },
  ];

  return (
    <div className="max-w-6xl mx-auto w-full flex flex-col gap-6">
      <PageHeader
        title="Operations Dashboard"
        description="End-to-end pipeline from multi-supplier ingestion to marketplace publishing."
        actions={
          <>
            <Link href="/reviews">
              <Button size="sm" variant="outline">
                <ClipboardCheck className="h-4 w-4 mr-1.5" />
                Review Queue
              </Button>
            </Link>
            <Link href="/catalog">
              <Button size="sm">
                <FolderKanban className="h-4 w-4 mr-1.5" />
                Upload Catalog
              </Button>
            </Link>
          </>
        }
      />

      {/* KPI Cards */}
      {isLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-28 w-full" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {cards.map(({ label, value, href, icon: Icon, color }) => (
            <Link key={label} href={href}>
              <Card className="hover:border-primary/50 hover:shadow-sm transition-all">
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="text-sm font-medium text-muted-foreground">
                    {label}
                  </CardTitle>
                  <div className={`p-2 rounded-md ${color}`}>
                    <Icon className="h-4 w-4" />
                  </div>
                </CardHeader>
                <CardContent className="flex items-end justify-between">
                  <div className="text-3xl font-bold tabular-nums">{value}</div>
                  <ArrowRight className="h-4 w-4 text-muted-foreground/50" />
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}

      {/* Pipeline Funnel */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-sm font-medium">Catalogue Pipeline</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
            {funnel.map((step, i) => (
              <Link
                key={step.label}
                href={step.href}
                className="rounded-lg border p-3 hover:bg-accent/50 transition-colors flex flex-col gap-1"
              >
                <span className="text-[11px] font-medium text-muted-foreground">
                  {i + 1}. {step.label}
                </span>
                <span className="text-2xl font-bold tabular-nums">{step.count}</span>
              </Link>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Recent Activity */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-3">
            <CardTitle className="text-sm font-medium">Recent Imports</CardTitle>
            <Link href="/imports" className="text-xs text-primary underline">
              View all
            </Link>
          </CardHeader>
          <CardContent>
            {recentImports.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">No imports yet.</p>
            ) : (
              <div className="divide-y text-xs">
                {recentImports.slice(0, 5).map((j) => (
                  <Link
                    key={j.id}
                    href={`/imports/${j.id}`}
                    className="flex items-center justify-between py-2.5 hover:bg-muted/30 px-1 rounded"
                  >
                    <div className="min-w-0">
                      <p className="font-medium truncate">{j.filename}</p>
                      <p className="text-muted-foreground tabular-nums">
                        {j.processed_rows}/{j.total_rows} rows · {j.failed_rows} failed
                      </p>
                    </div>
                    <Badge variant="outline">{j.status}</Badge>
                  </Link>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-3">
            <CardTitle className="text-sm font-medium">Recent Audit Activity</CardTitle>
            <Link href="/reviews" className="text-xs text-primary underline">
              Open Reviews
            </Link>
          </CardHeader>
          <CardContent>
            {recentAudit.length === 0 ? (
              <p className="text-xs text-muted-foreground py-6 text-center">
                No audit events recorded yet.
              </p>
            ) : (
              <div className="divide-y text-xs">
                {recentAudit.slice(0, 5).map((e) => (
                  <div key={e.id} className="flex items-center justify-between py-2.5 px-1">
                    <div className="min-w-0">
                      <p className="font-medium">
                        <span className="font-mono">{e.entity_type}</span> · {e.action}
                      </p>
                      <p className="text-muted-foreground truncate">
                        {e.reason || new Date(e.created_at).toLocaleString()}
                      </p>
                    </div>
                    <Badge variant="secondary">{e.action}</Badge>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
