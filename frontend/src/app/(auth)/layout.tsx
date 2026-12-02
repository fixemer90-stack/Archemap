export default function AuthLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-h-dvh flex-col [--auth-gutter:1rem] pt-[max(1.5rem,env(safe-area-inset-top))] pr-[max(var(--auth-gutter),env(safe-area-inset-right))] pb-[max(1.5rem,env(safe-area-inset-bottom))] pl-[max(var(--auth-gutter),env(safe-area-inset-left))] sm:py-8">
      {/* Star grid decoration */}
      <div
        className="pointer-events-none fixed inset-0 opacity-[0.03]"
        style={{
          backgroundImage: `radial-gradient(circle, var(--text-secondary) 1px, transparent 1px)`,
          backgroundSize: "40px 40px",
        }}
      />
      <main className="relative z-10 mx-auto my-auto w-full min-w-0 max-w-sm wrap-anywhere max-sm:[&_[data-slot=button]]:h-auto max-sm:[&_[data-slot=button]]:min-h-11 max-sm:[&_[data-slot=button]]:min-w-0 max-sm:[&_[data-slot=button]]:px-3 max-sm:[&_[data-slot=button]]:whitespace-normal max-sm:[&_[data-slot=input]]:min-h-11 max-sm:[&_[data-slot=input]]:text-base">
        {children}
      </main>
    </div>
  );
}
