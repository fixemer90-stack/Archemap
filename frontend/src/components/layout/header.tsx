"use client";

import Link from "next/link";
import { Menu, Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";
import { useUIStore } from "@/stores/ui-store";

const subscribeToHydration = () => () => undefined;

export function Header() {
  const toggleMobileSidebar = useUIStore((state) => state.toggleMobileSidebar);
  const mobileSidebarOpen = useUIStore((state) => state.mobileSidebarOpen);
  return (
    <header className="sticky top-0 z-30 flex min-h-16 items-center border-b border-border-default bg-surface/90 pt-[env(safe-area-inset-top)] pr-[max(var(--shell-gutter),env(safe-area-inset-right))] pl-[max(var(--shell-gutter),env(safe-area-inset-left))] backdrop-blur-2xl">
      <div className="flex min-w-0 items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          type="button"
          onClick={(event) => {
            event.currentTarget.focus();
            toggleMobileSidebar();
          }}
          className="size-11 shrink-0 md:hidden"
          aria-controls="dashboard-mobile-navigation"
          aria-expanded={mobileSidebarOpen}
          aria-label="Открыть меню"
          title="Открыть меню"
        >
          <Menu className="h-5 w-5" />
        </Button>
        <Link
          href="/dashboard"
          className="font-[family-name:var(--font-cormorant)] text-xl font-semibold tracking-[0.04em] text-text-primary [overflow-wrap:anywhere] md:hidden"
        >
          Astrotype
        </Link>
        <p className="hidden text-xs font-semibold uppercase tracking-[0.18em] text-text-muted md:block">
          Личный кабинет
        </p>
      </div>

      <QuickThemeToggle />
    </header>
  );
}

export function QuickThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(
    subscribeToHydration,
    () => true,
    () => false,
  );
  const nextTheme = resolvedTheme === "dark" ? "light" : "dark";
  const themeToggleLabel =
    nextTheme === "light" ? "Включить светлую тему" : "Включить тёмную тему";

  return (
    <Button
      variant="ghost"
      size="icon"
      type="button"
      data-theme-toggle="quick"
      disabled={!mounted}
      onClick={() => setTheme(nextTheme)}
      className="ml-auto shrink-0 rounded-full border border-border-default bg-surface-subtle text-text-secondary shadow-soft hover:border-border-strong hover:bg-control-hover hover:text-text-primary disabled:opacity-0 max-md:size-11"
      aria-label={themeToggleLabel}
      title={themeToggleLabel}
    >
      {resolvedTheme === "dark" ? (
        <Sun className="h-[18px] w-[18px]" aria-hidden="true" />
      ) : (
        <Moon className="h-[18px] w-[18px]" aria-hidden="true" />
      )}
    </Button>
  );
}
