"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Baby,
  Briefcase,
  ChevronLeft,
  ChevronRight,
  CreditCard,
  Crown,
  Heart,
  Layers,
  LayoutDashboard,
  LogOut,
  Settings,
  Sparkles,
  User,
  X,
  type LucideIcon,
} from "lucide-react";

import { useBillingAccess } from "@/hooks/use-billing-access";
import { getTarotOverview, tarotJournalHref } from "@/lib/tarot";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth-store";
import { useUIStore } from "@/stores/ui-store";

const navItems = [
  { title: "Главная", href: "/dashboard", icon: LayoutDashboard },
];

const productItems = [
  {
    title: "Self",
    href: "/products/self",
    icon: User,
    color: "var(--product-self)",
  },
  {
    title: "Love",
    href: "/products/love",
    icon: Heart,
    color: "var(--product-love)",
    disabled: true,
  },
  {
    title: "Child",
    href: "/products/child",
    icon: Baby,
    color: "var(--product-child)",
    disabled: true,
  },
  {
    title: "Career",
    href: "/products/career",
    icon: Briefcase,
    color: "var(--chart-series-2)",
  },
];

const settingsItems = [
  { title: "Оплата", href: "/billing", icon: CreditCard },
  { title: "Настройки", href: "/settings", icon: Settings },
];

const tarotItem = {
  title: "Нейротаро",
  href: tarotJournalHref,
  icon: Layers,
  color: "var(--accent-gold)",
};

type NavigationItem = {
  title: string;
  href: string;
  icon: LucideIcon;
  color?: string;
  disabled?: boolean;
};

export function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const sidebarOpen = useUIStore((state) => state.sidebarOpen);
  const mobileSidebarOpen = useUIStore((state) => state.mobileSidebarOpen);
  const toggleSidebar = useUIStore((state) => state.toggleSidebar);
  const setMobileSidebarOpen = useUIStore(
    (state) => state.setMobileSidebarOpen,
  );
  const logout = useAuthStore((state) => state.logout);
  const accountId = useAuthStore((state) => state.user?.id);
  const [tarotAvailableFor, setTarotAvailableFor] = useState<string | null>(
    null,
  );
  const { access, isPlusActive, isLoadingAccess, isChildEnabled } =
    useBillingAccess();
  const mobileDialog = useRef<HTMLDialogElement>(null);
  const mobileCloseButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!accountId) return;
    let active = true;
    // The journal remains readable with generation disabled or without a natal profile.
    getTarotOverview().then(
      (overview) => {
        if (active)
          setTarotAvailableFor(
            typeof overview?.generation_enabled === "boolean"
              ? accountId
              : null,
          );
      },
      () => {
        if (active) setTarotAvailableFor(null);
      },
    );
    return () => {
      active = false;
    };
  }, [accountId]);

  useEffect(() => {
    setMobileSidebarOpen(false);
  }, [pathname, setMobileSidebarOpen]);

  useEffect(() => {
    const dialog = mobileDialog.current;
    if (!mobileSidebarOpen || !dialog) return;

    // Keep in sync with the Tailwind md breakpoint used by the desktop rail.
    const railViewport = window.matchMedia("(min-width: 48rem)");
    if (railViewport.matches) {
      setMobileSidebarOpen(false);
      return;
    }

    const previousOverflow = document.body.style.overflow;
    dialog.showModal();
    mobileCloseButton.current?.focus();
    document.body.style.overflow = "hidden";
    const closeOnResize = (event: MediaQueryListEvent) => {
      if (event.matches) setMobileSidebarOpen(false);
    };
    railViewport.addEventListener("change", closeOnResize);

    return () => {
      dialog.close();
      document.body.style.overflow = previousOverflow;
      railViewport.removeEventListener("change", closeOnResize);
    };
  }, [mobileSidebarOpen, setMobileSidebarOpen]);

  const activeUntil = access?.subscription?.current_period_end
    ? new Intl.DateTimeFormat("ru-RU", {
        day: "numeric",
        month: "short",
      }).format(new Date(access.subscription.current_period_end))
    : null;

  async function handleLogout() {
    try {
      await fetch("/api/v1/auth/logout", {
        method: "POST",
        credentials: "include",
      });
    } catch {
      // Proceed with local logout even if API fails.
    }
    logout();
    router.push("/login");
  }

  const sharedPanelProps = {
    pathname,
    isChildEnabled,
    isTarotAvailable: accountId != null && tarotAvailableFor === accountId,
    closeMobileMenu: () => setMobileSidebarOpen(false),
    isPlusActive,
    isLoadingAccess,
    activeUntil,
    handleLogout,
  };

  return (
    <>
      <aside
        className={cn(
          "sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-border-default bg-surface/90 shadow-elevated backdrop-blur-2xl transition-[width] duration-300 motion-reduce:transition-none md:flex md:w-[4.75rem]",
          sidebarOpen && "xl:w-[17.5rem]",
        )}
      >
        <SidebarPanel expanded={sidebarOpen} {...sharedPanelProps} />
        <button
          type="button"
          onClick={toggleSidebar}
          className="absolute -right-3 top-[5.15rem] hidden h-7 w-7 items-center justify-center rounded-full border border-border-default bg-surface text-text-secondary shadow-lg transition hover:border-accent-gold/40 hover:text-text-primary motion-reduce:transition-none xl:flex"
          aria-label={sidebarOpen ? "Свернуть меню" : "Развернуть меню"}
          title={sidebarOpen ? "Свернуть меню" : "Развернуть меню"}
        >
          {sidebarOpen ? (
            <ChevronLeft className="h-3.5 w-3.5" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" />
          )}
        </button>
      </aside>

      <dialog
        ref={mobileDialog}
        id="dashboard-mobile-navigation"
        aria-modal="true"
        aria-label="Навигация"
        className="fixed inset-y-0 left-0 m-0 h-dvh max-h-none w-[88vw] max-w-[21rem] overflow-hidden border-r border-border-default bg-surface text-text-primary shadow-elevated backdrop:bg-surface/78 backdrop:backdrop-blur-sm"
        onCancel={(event) => {
          event.preventDefault();
          setMobileSidebarOpen(false);
        }}
        onClick={(event) => {
          if (event.target !== event.currentTarget) return;
          const bounds = event.currentTarget.getBoundingClientRect();
          if (event.clientX > bounds.right) setMobileSidebarOpen(false);
        }}
      >
        {mobileSidebarOpen && (
          <div className="relative flex h-full flex-col overflow-y-auto overscroll-contain pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)]">
            <button
              ref={mobileCloseButton}
              type="button"
              onClick={() => setMobileSidebarOpen(false)}
              className="absolute right-3 top-[calc(0.5rem+env(safe-area-inset-top))] z-10 flex size-11 items-center justify-center rounded-full border border-border-default bg-surface-elevated/[0.04] text-text-secondary transition hover:bg-surface-elevated/[0.08] hover:text-text-primary motion-reduce:transition-none"
              aria-label="Закрыть меню"
              title="Закрыть меню"
            >
              <X className="h-5 w-5" />
            </button>
            <SidebarPanel mobile expanded {...sharedPanelProps} />
          </div>
        )}
      </dialog>
    </>
  );
}

function SidebarPanel({
  pathname,
  expanded,
  mobile = false,
  isPlusActive,
  isLoadingAccess,
  isChildEnabled,
  isTarotAvailable,
  closeMobileMenu,
  activeUntil,
  handleLogout,
}: {
  pathname: string;
  expanded: boolean;
  mobile?: boolean;
  isPlusActive: boolean;
  isLoadingAccess: boolean;
  isChildEnabled: boolean;
  isTarotAvailable: boolean;
  closeMobileMenu: () => void;
  activeUntil: string | null;
  handleLogout: () => void;
}) {
  const showFullBrand = mobile || expanded;
  const labelClass = mobile ? "block" : expanded ? "hidden xl:block" : "hidden";
  const itemAlignment = mobile
    ? "justify-start"
    : expanded
      ? "justify-center xl:justify-start"
      : "justify-center";

  return (
    <div
      className={cn(
        "relative flex min-h-0 flex-1 flex-col overflow-hidden",
        mobile && "min-h-64",
      )}
    >
      <div
        className="pointer-events-none absolute inset-x-0 top-0 h-44 bg-[var(--hero-background)]"
        aria-hidden="true"
      />

      <div
        className={cn(
          "relative flex shrink-0 items-center border-b border-border-default",
          mobile
            ? "min-h-16 px-4 py-2 pr-16"
            : "h-[4.75rem] justify-center px-3 xl:justify-start xl:px-5",
        )}
      >
        <Link
          href="/dashboard"
          aria-label="Astrotype — в кабинет"
          className="flex min-w-0 items-center gap-3 text-text-primary"
        >
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-accent-gold/30 bg-[var(--hero-background)] text-accent-gold shadow-elevated">
            <Sparkles className="h-[18px] w-[18px]" />
          </span>
          {showFullBrand && (
            <span
              className={cn(
                "min-w-0",
                mobile && "[overflow-wrap:anywhere]",
                labelClass,
              )}
            >
              <span
                className={cn(
                  "block font-[family-name:var(--font-cormorant)] text-xl font-semibold tracking-[0.04em]",
                  !mobile && "truncate",
                )}
              >
                Astrotype
              </span>
              <span className="block text-[10px] font-semibold uppercase tracking-[0.18em] text-accent-gold/70">
                карта личности
              </span>
            </span>
          )}
        </Link>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2.5 py-4 [scrollbar-width:thin] [scrollbar-color:var(--border-default)_transparent]">
        <Link
          href="/billing"
          className={cn(
            "mb-4 flex min-h-12 items-center gap-3 rounded-2xl border px-2.5 py-2.5 transition motion-reduce:transition-none",
            isPlusActive
              ? "border-accent-gold/35 bg-[var(--hero-background)] text-text-primary"
              : "border-border-default bg-surface-elevated/[0.035] text-text-secondary hover:border-accent-gold/25 hover:bg-surface-elevated/[0.055]",
            itemAlignment,
          )}
          aria-label={isPlusActive ? "Аккаунт Plus активен" : "Plus не активен"}
          title={isPlusActive ? "Аккаунт Plus активен" : "Plus не активен"}
        >
          <span className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-accent-gold/12 text-accent-gold">
            <Crown className="h-4 w-4" />
            {isPlusActive && (
              <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full bg-success ring-2 ring-background" />
            )}
          </span>
          <span
            className={cn(
              "min-w-0",
              mobile && "[overflow-wrap:anywhere]",
              labelClass,
            )}
          >
            <span
              className={cn(
                "block text-sm font-semibold",
                !mobile && "truncate",
              )}
            >
              {isLoadingAccess
                ? "Проверяем Plus"
                : isPlusActive
                  ? "Plus активен"
                  : "Plus не активен"}
            </span>
            <span
              className={cn(
                "block text-[11px] text-text-muted",
                !mobile && "truncate",
              )}
            >
              {isPlusActive && activeUntil
                ? `активен до ${activeUntil}`
                : "Статус аккаунта"}
            </span>
          </span>
        </Link>

        <nav className="space-y-1" aria-label="Главная навигация">
          {navItems.map((item) => (
            <SidebarLink
              key={item.href}
              item={item}
              active={pathname === item.href}
              labelClass={labelClass}
              itemAlignment={itemAlignment}
            />
          ))}
        </nav>

        <div className="my-4 h-px bg-gradient-to-r from-transparent via-white/10 to-transparent" />

        <nav className="space-y-1" aria-label="Продукты">
          <p
            className={cn(
              "mb-2 px-3 text-[10px] font-semibold uppercase tracking-[0.2em] text-text-muted/55",
              labelClass,
            )}
          >
            Продукты
          </p>
          {productItems.map((item) => (
            <SidebarLink
              key={item.href}
              item={
                item.href === "/products/child"
                  ? { ...item, disabled: !isChildEnabled }
                  : item
              }
              active={pathname === item.href}
              labelClass={labelClass}
              itemAlignment={itemAlignment}
            />
          ))}
          {isTarotAvailable && (
            <SidebarLink
              item={tarotItem}
              active={
                pathname === "/products/tarot" ||
                pathname.startsWith("/products/tarot/")
              }
              labelClass={labelClass}
              itemAlignment={itemAlignment}
              onNavigate={mobile ? closeMobileMenu : undefined}
            />
          )}
        </nav>
      </div>

      <nav
        className="relative shrink-0 space-y-1 border-t border-border-default bg-surface/72 p-2.5"
        aria-label="Настройки"
      >
        {settingsItems.map((item) => (
          <SidebarLink
            key={item.href}
            item={item}
            active={pathname === item.href}
            labelClass={labelClass}
            itemAlignment={itemAlignment}
          />
        ))}
        <button
          type="button"
          onClick={handleLogout}
          className={cn(
            "flex min-h-11 w-full items-center gap-3 rounded-xl px-3 py-2 text-sm font-medium text-text-muted transition hover:bg-surface-elevated/[0.05] hover:text-text-primary motion-reduce:transition-none",
            itemAlignment,
          )}
          aria-label="Выйти"
          title="Выйти"
        >
          <LogOut className="h-[18px] w-[18px] shrink-0" />
          <span className={labelClass}>Выйти</span>
        </button>
      </nav>
    </div>
  );
}

function SidebarLink({
  item,
  active,
  labelClass,
  itemAlignment,
  onNavigate,
}: {
  item: NavigationItem;
  active: boolean;
  labelClass: string;
  itemAlignment: string;
  onNavigate?: () => void;
}) {
  return (
    <Link
      href={item.disabled ? "#" : item.href}
      className={cn(
        "group relative flex min-h-11 items-center gap-3 overflow-hidden rounded-xl px-3 py-2 text-sm font-medium transition motion-reduce:transition-none",
        item.disabled
          ? "cursor-not-allowed text-text-muted/30"
          : active
            ? "border border-link/20 bg-[var(--hero-background)] text-text-primary shadow-elevated"
            : "text-text-secondary hover:bg-surface-elevated/[0.05] hover:text-text-primary",
        itemAlignment,
      )}
      aria-label={item.title}
      aria-current={active ? "page" : undefined}
      aria-disabled={item.disabled || undefined}
      title={item.disabled ? `${item.title} — скоро` : item.title}
      onClick={item.disabled ? (event) => event.preventDefault() : undefined}
      onNavigate={onNavigate}
    >
      <item.icon
        className="h-[18px] w-[18px] shrink-0 transition-transform group-hover:scale-105 motion-reduce:transition-none"
        style={{ color: item.disabled ? undefined : item.color }}
      />
      <span className={cn("min-w-0 flex-1 truncate", labelClass)}>
        {item.title}
      </span>
      {item.disabled && (
        <span
          className={cn(
            "rounded-full border border-border-default px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-text-muted/45",
            labelClass,
          )}
        >
          скоро
        </span>
      )}
    </Link>
  );
}
