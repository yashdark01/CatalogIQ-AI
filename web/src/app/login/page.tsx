"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { useLoginMutation } from "@/store/catalogApi";
import { useAppDispatch } from "@/store/hooks";
import { setUser } from "@/store/authSlice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Eye, EyeOff, PackageOpen, ShieldCheck, Sparkles, Workflow } from "lucide-react";

export default function LoginPage() {
  const router = useRouter();
  const dispatch = useAppDispatch();
  const [login, { isLoading }] = useLoginMutation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    try {
      const user = await login({ email, password }).unwrap();
      dispatch(setUser(user));
      router.push("/dashboard");
    } catch (err: any) {
      const detail = err?.data?.detail;
      if (detail) {
        toast.error(String(detail));
      } else if (err?.status === "FETCH_ERROR") {
        toast.error("Unable to reach server. Please check your connection.");
      } else {
        toast.error("Invalid credentials. Please try again.");
      }
    }
  }

  return (
    <div className="min-h-screen grid grid-cols-1 lg:grid-cols-2">
      {/* Left Brand Panel */}
      <div className="hidden lg:flex flex-col justify-between bg-slate-950 text-slate-50 p-12">
        <div className="flex items-center gap-2.5">
          <div className="h-9 w-9 rounded-lg bg-primary flex items-center justify-center">
            <PackageOpen className="h-5 w-5 text-primary-foreground" />
          </div>
          <span className="font-semibold text-lg tracking-tight">CatalogIQ AI</span>
        </div>

        <div className="max-w-md space-y-6">
          <h1 className="text-3xl font-bold tracking-tight leading-tight">
            Turn messy supplier feeds into marketplace-ready catalogues.
          </h1>
          <div className="space-y-4 text-sm text-slate-300">
            <div className="flex items-start gap-3">
              <Workflow className="h-5 w-5 text-blue-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-medium text-white">Multi-Supplier Ingestion &amp; Live SSE</p>
                <p className="text-xs text-slate-400">
                  Stream CSV, XLSX, and JSON with automatic supplier approval and row-level error reports.
                </p>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <Sparkles className="h-5 w-5 text-blue-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-medium text-white">Multi-Model AI (Groq Default)</p>
                <p className="text-xs text-slate-400">
                  Evidence-grounded attribute extraction, deduplication, and variant protection.
                </p>
              </div>
            </div>
            <div className="flex items-start gap-3">
              <ShieldCheck className="h-5 w-5 text-blue-400 shrink-0 mt-0.5" />
              <div>
                <p className="font-medium text-white">Human-in-the-Loop Governance</p>
                <p className="text-xs text-slate-400">
                  Side-by-side review, optimistic concurrency, immutable audit logs, and sandbox publishing.
                </p>
              </div>
            </div>
          </div>
        </div>

        <p className="text-xs text-slate-500">CatalogIQ AI · Product Catalogue Intelligence</p>
      </div>

      {/* Right Sign-In Panel */}
      <div className="flex items-center justify-center p-6 bg-muted/20">
        <Card className="w-full max-w-sm shadow-sm">
          <CardHeader className="space-y-1">
            <div className="flex lg:hidden items-center justify-center gap-2 mb-2">
              <PackageOpen className="h-6 w-6 text-primary" />
              <span className="font-semibold text-lg">CatalogIQ AI</span>
            </div>
            <CardTitle className="text-2xl text-center lg:text-left">Welcome back</CardTitle>
            <p className="text-sm text-muted-foreground text-center lg:text-left">
              Sign in to your tenant workspace
            </p>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit} className="flex flex-col gap-4">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="email">Email</Label>
                <Input
                  id="email"
                  type="email"
                  placeholder="admin@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                  autoComplete="email"
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="password">Password</Label>
                <div className="relative">
                  <Input
                    id="password"
                    type={showPw ? "text" : "password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    autoComplete="current-password"
                    className="pr-10"
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    onClick={() => setShowPw((v) => !v)}
                    className="absolute right-1 top-1 h-8 w-8 text-muted-foreground hover:text-foreground"
                    aria-label={showPw ? "Hide password" : "Show password"}
                  >
                    {showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </Button>
                </div>
              </div>
              <Button type="submit" disabled={isLoading} className="w-full mt-1">
                {isLoading ? "Signing in…" : "Sign in"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
