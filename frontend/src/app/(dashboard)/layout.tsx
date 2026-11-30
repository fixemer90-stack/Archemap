"use client";

import { DashboardAuthGuard } from "@/components/layout/dashboard-auth-guard";
import { Header } from "@/components/layout/header";
import { Sidebar } from "@/components/layout/sidebar";
import { usePathname } from "next/navigation";

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const isStandaloneReport =
    pathname.startsWith("/report/v2/") ||
    pathname === "/products/career" ||
    pathname.startsWith("/products/career/report/") ||
    pathname.startsWith("/reports/child/");

  if (isStandaloneReport) {
    return (
      <DashboardAuthGuard>
        <div className="min-h-screen">{children}</div>
      </DashboardAuthGuard>
    );
  }

  return (
    <DashboardAuthGuard>
      <div className="flex min-h-dvh min-w-0 [--shell-gutter:1rem] sm:[--shell-gutter:1.5rem]">
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col">
          <Header />
          <main className="min-w-0 flex-1 pt-[var(--shell-gutter)] pr-[max(var(--shell-gutter),env(safe-area-inset-right))] pb-[max(var(--shell-gutter),env(safe-area-inset-bottom))] pl-[max(var(--shell-gutter),env(safe-area-inset-left))]">
            {children}
          </main>
        </div>
      </div>
    </DashboardAuthGuard>
  );
}
