"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { AudioWaveform, Database, FileText, HelpCircle, LayoutDashboard, SlidersHorizontal } from "lucide-react";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/data", label: "Data Explorer", icon: Database },
  { href: "/workbench", label: "DSP Workbench", icon: SlidersHorizontal },
  { href: "/analysis", label: "Analysis", icon: AudioWaveform },
  { href: "/reports", label: "Reports", icon: FileText },
  { href: "/how-it-works", label: "How it works?", icon: HelpCircle },
] as const;

function Brand() {
  return (
    <Link href="/" className="group flex items-center gap-2.5 px-1">
      <svg viewBox="0 0 32 32" className="size-6" aria-hidden>
        <path className="trace-draw" pathLength={1} d="M2 17h5l3-9 5 17 4-12 3 4h8" fill="none" stroke="#7f9bff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      <span className="text-[15px] font-semibold tracking-tight text-white">Spectrion</span>
    </Link>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const active = (href: string) => (href === "/" ? path === "/" : path.startsWith(href));
  return (
    <div className="flex h-full flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col gap-4 bg-sidebar p-3 md:w-[224px] md:p-4">
        <div className="flex items-center justify-between md:block">
          <Brand />
        </div>
        <nav aria-label="Main" className="-mx-1 flex gap-1 overflow-x-auto md:mx-0 md:flex-1 md:flex-col md:overflow-visible">
          {NAV.map(({ href, label, icon: Icon }) => (
            <Link
              key={href}
              href={href}
              aria-current={active(href) ? "page" : undefined}
              className={cn(
                "group flex shrink-0 items-center gap-2.5 rounded-sm border-l-2 px-2.5 py-1.5 text-sm text-sidebar-foreground transition-colors hover:bg-sidebar-accent hover:text-white",
                active(href) ? "border-sidebar-primary bg-sidebar-accent text-white" : "border-transparent"
              )}
            >
              <Icon className="size-4 transition-transform duration-200 group-hover:scale-125" aria-hidden />
              {label}
            </Link>
          ))}
        </nav>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div key={path} className="page-enter mx-auto flex max-w-[1280px] flex-col gap-5 p-4 md:p-6">{children}</div>
      </main>
    </div>
  );
}
