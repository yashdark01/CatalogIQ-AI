"use client";

import { memo, useCallback, useEffect, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import { catalogApi, useGetMeQuery, useGetReviewsQuery, useLogoutMutation } from "@/store/catalogApi";
import { useAppDispatch } from "@/store/hooks";
import { setUser, clearUser } from "@/store/authSlice";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  PackageOpen,
  Building2,
  Upload,
  FileSpreadsheet,
  Boxes,
  ClipboardCheck,
  FolderKanban,
  LayoutDashboard,
  Store,
  LogOut,
  Menu,
  Moon,
  ShieldCheck,
  Sun,
  X,
} from "lucide-react";

const NAV_GROUPS: {
  title: string;
  items: {
    href: string;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
    badgeKey?: string;
    roles: string[];
  }[];
}[] = [
  {
    title: "Overview",
    items: [
      {
        href: "/dashboard",
        label: "Dashboard",
        icon: LayoutDashboard,
        roles: ["tenant_admin", "catalogue_manager", "supplier_operator", "reviewer", "analyst", "integration_service"],
      },
    ],
  },
  {
    title: "Ingestion",
    items: [
      {
        href: "/catalog",
        label: "Catalog",
        icon: FolderKanban,
        roles: ["tenant_admin", "catalogue_manager", "supplier_operator", "reviewer", "analyst", "integration_service"],
      },
      {
        href: "/suppliers",
        label: "Suppliers",
        icon: Building2,
        roles: ["tenant_admin", "catalogue_manager", "supplier_operator", "analyst", "integration_service"],
      },
      {
        href: "/imports",
        label: "Imports",
        icon: FileSpreadsheet,
        roles: ["tenant_admin", "catalogue_manager", "supplier_operator", "reviewer", "analyst", "integration_service"],
      },
      {
        href: "/imports/new",
        label: "New Import",
        icon: Upload,
        roles: ["tenant_admin", "catalogue_manager", "supplier_operator", "integration_service"],
      },
    ],
  },
  {
    title: "Catalogue & Channels",
    items: [
      {
        href: "/products",
        label: "Products",
        icon: Boxes,
        roles: ["tenant_admin", "catalogue_manager", "reviewer", "analyst", "integration_service"],
      },
      {
        href: "/reviews",
        label: "Reviews",
        icon: ClipboardCheck,
        badgeKey: "reviews",
        roles: ["tenant_admin", "catalogue_manager", "reviewer", "analyst"],
      },
      {
        href: "/listings",
        label: "Listings",
        icon: Store,
        roles: ["tenant_admin", "catalogue_manager", "reviewer", "analyst", "integration_service"],
      },
      {
        href: "/admin",
        label: "Admin & DLQ",
        icon: ShieldCheck,
        roles: ["tenant_admin"],
      },
    ],
  },
];

function pageTitleFromPath(pathname: string): string {
  if (pathname.startsWith("/admin")) return "Tenant Administration & DLQ";
  if (pathname.startsWith("/dashboard")) return "Operations Dashboard";
  if (pathname.startsWith("/catalog")) return "Multi-Supplier Catalog";
  if (pathname.startsWith("/suppliers")) return "Suppliers";
  if (pathname === "/imports/new") return "New Import";
  if (pathname.startsWith("/imports/")) return "Import Job";
  if (pathname.startsWith("/imports")) return "Import Jobs";
  if (pathname.startsWith("/products")) return "Canonical Products";
  if (pathname.startsWith("/reviews")) return "Human Review Queue";
  if (pathname.startsWith("/listings")) return "Marketplace Listings";
  return "CatalogIQ AI";
}

const PendingReviewsBadge = memo(function PendingReviewsBadge() {
  const { data: pendingReviews = [] } = useGetReviewsQuery("PENDING");
  if (pendingReviews.length === 0) return null;
  return (
    <Badge variant="warning" className="h-5 px-1.5 text-[10px]">
      {pendingReviews.length}
    </Badge>
  );
});

const SidebarContent = memo(function SidebarContent({
  email,
  role,
  onNavigate,
}: {
  email: string;
  role: string;
  onNavigate?: () => void;
}) {
  const router = useRouter();
  const dispatch = useAppDispatch();
  const [logout] = useLogoutMutation();
  const pathname = usePathname();

  async function handleLogout() {
    try {
      await logout();
    } finally {
      dispatch(catalogApi.util.resetApiState());
      dispatch(clearUser());
      router.push("/login");
    }
  }

  return (
    <div className="flex flex-col h-full bg-card">
      <div className="flex items-center gap-2.5 px-4 h-14 border-b">
        <div className="h-7 w-7 rounded-md bg-primary/10 flex items-center justify-center">
          <PackageOpen className="h-4 w-4 text-primary" />
        </div>
        <div className="leading-tight">
          <span className="font-semibold text-sm tracking-tight block">CatalogIQ AI</span>
          <span className="text-[10px] text-muted-foreground">Intelligence Platform</span>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto py-4 px-2.5 flex flex-col gap-5">
        {NAV_GROUPS.map((group) => {
          const visibleItems = group.items.filter((item) => item.roles.includes(role));
          if (visibleItems.length === 0) return null;
          return (
            <div key={group.title} className="flex flex-col gap-1">
              <p className="px-2.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/80 mb-0.5">
                {group.title}
              </p>
              {visibleItems.map(({ href, label, icon: Icon, badgeKey }) => {
                const active =
                  href === "/imports"
                    ? pathname === "/imports" ||
                      (pathname.startsWith("/imports/") && pathname !== "/imports/new")
                    : pathname.startsWith(href);
                return (
                  <Link
                    key={href}
                    href={href}
                    onClick={onNavigate}
                    className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm transition-colors ${
                      active
                        ? "bg-primary/10 text-primary font-medium"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground"
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="flex-1 truncate">{label}</span>
                    {badgeKey === "reviews" && <PendingReviewsBadge />}
                  </Link>
                );
              })}
            </div>
          );
        })}
      </nav>

      <div className="p-3 border-t bg-muted/20">
        <div className="flex items-center justify-between gap-2 mb-2 px-1">
          <p className="text-xs font-medium truncate">{email}</p>
          <Badge variant="outline" className="text-[10px] shrink-0">
            {role}
          </Badge>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="w-full justify-start gap-2 text-muted-foreground hover:text-foreground"
          onClick={handleLogout}
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </Button>
      </div>
    </div>
  );
});

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const dispatch = useAppDispatch();
  const { data: user, isLoading, isError } = useGetMeQuery();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [dark, setDark] = useState(false);

  useEffect(() => {
    const saved = localStorage.getItem("catalogiq_theme");
    if (saved === "dark") {
      document.documentElement.classList.add("dark");
      setDark(true);
    }
  }, []);

  const toggleTheme = useCallback(() => {
    setDark((prev) => {
      const next = !prev;
      if (next) {
        document.documentElement.classList.add("dark");
        localStorage.setItem("catalogiq_theme", "dark");
      } else {
        document.documentElement.classList.remove("dark");
        localStorage.setItem("catalogiq_theme", "light");
      }
      return next;
    });
  }, []);

  useEffect(() => {
    if (!isLoading) {
      if (isError || !user) {
        dispatch(clearUser());
        router.push("/login");
      } else {
        dispatch(setUser(user));
      }
    }
  }, [user, isLoading, isError, dispatch, router]);

  if (isLoading) {
    return (
      <div className="min-h-screen flex">
        <div className="hidden md:block w-60 border-r p-4 space-y-3">
          <Skeleton className="h-8 w-36" />
          <Skeleton className="h-6 w-full" />
          <Skeleton className="h-6 w-full" />
          <Skeleton className="h-6 w-3/4" />
        </div>
        <div className="flex-1 p-6 space-y-4">
          <Skeleton className="h-10 w-64" />
          <Skeleton className="h-48 w-full" />
        </div>
      </div>
    );
  }

  if (!user) return null;

  return (
    <div className="min-h-screen flex bg-muted/15">
      {/* Desktop Sidebar */}
      <aside className="hidden md:block w-60 shrink-0 border-r">
        <div className="sticky top-0 h-screen">
          <SidebarContent
            email={user.email}
            role={user.role}
          />
        </div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden flex">
          <div
            className="fixed inset-0 bg-black/50"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-10 w-64 h-full border-r shadow-xl">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Close navigation menu"
              onClick={() => setMobileOpen(false)}
              className="absolute right-2 top-3 h-8 w-8 text-muted-foreground hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </Button>
            <SidebarContent
              email={user.email}
              role={user.role}
              onNavigate={() => setMobileOpen(false)}
            />
          </div>
        </div>
      )}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 h-14 border-b bg-background/85 backdrop-blur flex items-center justify-between px-4 md:px-6">
          <div className="flex items-center gap-3">
            <Button
              variant="ghost"
              size="icon"
              className="md:hidden"
              onClick={() => setMobileOpen(true)}
            >
              <Menu className="h-5 w-5" />
            </Button>
            <span className="text-sm font-medium text-muted-foreground">
              {pageTitleFromPath(pathname)}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="icon"
              onClick={toggleTheme}
              title={dark ? "Switch to Light mode" : "Switch to Dark mode"}
            >
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
          </div>
        </header>
        <main className="flex-1 p-4 md:p-6 lg:p-8">{children}</main>
      </div>
    </div>
  );
}
