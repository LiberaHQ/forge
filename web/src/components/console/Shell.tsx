"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, clearCreds, getCreds, type Me, type Project } from "@/lib/api";
import { rememberProject, setLocal, useLastProject, useLocal } from "@/lib/project";
import { useApi } from "@/lib/hooks";
import { Icons } from "./icons";
import { LogoMark } from "@/components/Logo";
import { ActivityTray, Toasts } from "./activity";
import { GettingStarted } from "./guide";
import { CommandPalette, type PaletteEntry } from "./palette";

type NavItem = { label: string; docs: string; href: (pid: string) => string; icon: keyof typeof Icons; match: RegExp; external?: boolean };
const NAV: { group: string; items: NavItem[] }[] = [
  { group: "", items: [  // no heading: Chat sits on top, above the sections
    { label: "Chat", docs: "gateway", href: () => "/chat", icon: "chat", match: /^\/chat/ },
  ] },
  { group: "GPU", items: [
    { label: "Your GPUs", docs: "rent-a-gpu", href: () => "/gpus", icon: "gpu", match: /^\/gpus/ },
  ] },
  { group: "Runs", items: [
    { label: "Training", docs: "training", href: (p) => `/projects/${p}/training`, icon: "training", match: /\/training$|^\/runs\// },
    { label: "Evals", docs: "evals", href: (p) => `/projects/${p}/evals`, icon: "evals", match: /\/evals$/ },
    { label: "Workflows", docs: "workflows", href: (p) => `/projects/${p}/workflows`, icon: "routers", match: /\/workflows$/ },
  ] },
  { group: "Project", items: [
    { label: "Overview", docs: "quickstart", href: (p) => `/projects/${p}`, icon: "folder", match: /^\/projects\/[0-9a-f-]{36}$/ },
    { label: "Datasets", docs: "datasets", href: (p) => `/projects/${p}/datasets`, icon: "datasets", match: /\/datasets$/ },
    { label: "Models", docs: "checkpoints", href: (p) => `/projects/${p}/models`, icon: "models", match: /\/models$/ },
    { label: "Code", docs: "projects", href: (p) => `/projects/${p}/code`, icon: "compare", match: /\/code$/ },
    { label: "Collections", docs: "projects", href: (p) => `/projects/${p}/collections`, icon: "folder", match: /\/collections$/ },
    { label: "Secrets", docs: "projects", href: (p) => `/projects/${p}/secrets`, icon: "secrets", match: /\/secrets$/ },
  ] },
  { group: "Deployments", items: [
    { label: "Inference", docs: "deployments", href: (p) => `/projects/${p}/inference`, icon: "inference", match: /\/inference$/ },
    { label: "Hugging Face", docs: "deployments", href: (p) => `/projects/${p}/huggingface`, icon: "huggingface", match: /\/huggingface$/ },
    { label: "Routers", docs: "routers", href: (p) => `/projects/${p}/routers`, icon: "routers", match: /\/routers$/ },
    { label: "Conversations", docs: "online-evals", href: (p) => `/projects/${p}/conversations`, icon: "chat", match: /\/conversations$/ },
  ] },
  { group: "Analysis", items: [
    { label: "Playground", docs: "gateway", href: () => "/playground", icon: "chat", match: /^\/playground/ },
    { label: "Compare", docs: "evals", href: (p) => `/compare?project=${p}`, icon: "compare", match: /^\/compare/ },
    { label: "Credits", docs: "credits", href: () => "/credits", icon: "datasets", match: /^\/credits/ },
    { label: "Usage & billing", docs: "billing", href: () => "/billing", icon: "building", match: /^\/billing/ },
    { label: "Organization", docs: "teams", href: () => "/org", icon: "secrets", match: /^\/org$/ },
  ] },
];

function projectFromPath(path: string): string | null {
  return path.match(/^\/projects\/([0-9a-f-]{36})/)?.[1] ?? null;
}

export default function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [needProject, setNeedProject] = useState<string | null>(null);
  const remembered = useLastProject();
  const collapsed = useLocal("ancore.sidebar") === "collapsed";
  const isLogin = pathname === "/login";

  useEffect(() => {
    if (isLogin) return;
    if (!getCreds().key) { router.replace("/login"); return; }
    api<Me>("/v1/me").then(setMe).catch(() => router.replace("/login"));
    api<Project[]>("/v1/projects").then(setProjects).catch(() => setProjects([]));
  }, [isLogin, router, pathname]);

  const fromPath = projectFromPath(pathname);
  useEffect(() => { if (fromPath) rememberProject(fromPath); }, [fromPath]);
  const pid = fromPath ?? (projects.some((p) => p.id === remembered) ? remembered : projects[0]?.id) ?? null;
  const project = projects.find((p) => p.id === pid);

  const section = NAV.flatMap((g) => g.items).find((it) => it.match.test(pathname));
  const runId = pathname.match(/^\/runs\/([0-9a-f-]{36})/)?.[1];
  const docsSlug = section?.docs ?? (pathname === "/projects" ? "projects" : "introduction");
  const onProjectPage = Boolean(fromPath) && !/^\/projects\/[0-9a-f-]{36}$/.test(pathname);
  const paletteEntries: PaletteEntry[] = [
    ...NAV.flatMap((g) => g.items)
      .filter((it) => pid || !it.href("x").includes("/projects/"))
      .map((it) => ({ label: it.label, hint: g(it), href: it.href(pid ?? ""), group: "Pages" })),
    { label: "All projects", hint: "create or switch projects", href: "/projects", group: "Pages" },
    ...NAV.flatMap((g) => g.items).map((it) => ({ label: `${it.label} docs`, hint: `/docs/${it.docs}`, href: `/docs/${it.docs}`, group: "Docs" })),
  ];
  function g(it: NavItem) { return NAV.find((x) => x.items.includes(it))?.group || "Chat"; }

  if (isLogin) return <main className="ancore-shell flex flex-1 items-start justify-center bg-zinc-50 px-6 py-16 text-zinc-900">{children}</main>;
  // Nothing of the console (or its pages' requests) until the key is checked: signed-out visitors go
  // straight to /login instead of seeing the dashboard flash first.
  if (!me) return (
    <div className="ancore-shell min-h-screen flex-1 bg-zinc-50" aria-busy="true">
      <div className="hidden" aria-hidden="true">{children}</div>
    </div>
  );

  function toggle() {
    setLocal("ancore.sidebar", collapsed ? "open" : "collapsed");
  }

  return (
    <div className="ancore-shell flex min-h-screen flex-1 bg-zinc-50 text-zinc-900">
      <aside className={`sticky top-0 flex h-screen shrink-0 flex-col border-r border-zinc-200 bg-zinc-50 dark:border-[#25272d] dark:bg-[#16171b] transition-[width] ${collapsed ? "w-[68px]" : "w-60"}`}>
        <div className="flex h-16 items-center justify-between border-b border-zinc-200 px-4">
          <Link href="/" aria-label="Ancore home" className="flex items-center gap-2">
            <LogoMark size={28} />
            {!collapsed && <span className="font-serif text-[22px] leading-none">Ancore</span>}
          </Link>
          {!collapsed && (
            <button onClick={toggle} title="Collapse sidebar" className="rounded p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700">
              <Icons.panel />
            </button>
          )}
        </div>
        <nav className="flex-1 overflow-y-auto px-3 py-4">
          {collapsed && (
            <button onClick={toggle} title="Expand sidebar" className="mb-3 flex w-full justify-center rounded-lg py-2 text-zinc-400 hover:bg-zinc-100">
              <Icons.panel />
            </button>
          )}
          {NAV.map(({ group, items }) => (
            <div key={group || "top"} className="mb-5">
              {!collapsed && group && <div className="mb-1.5 px-3 text-[13px] font-semibold text-zinc-700">{group}</div>}
              {items.map((it) => {
                const Icon = Icons[it.icon];
                const active = it.match.test(pathname);
                const disabled = !pid && it.href("x").includes("/projects/");
                return (
                  <Link key={it.label} href={disabled ? "/projects" : it.href(pid ?? "")} title={it.label}
                    onClick={disabled ? () => setNeedProject(it.label) : undefined}
                    className={`mb-0.5 flex items-center gap-3 rounded-lg px-3 py-2 text-[14px] transition ${
                      active ? "bg-ember-50 font-medium text-ember-500 dark:border dark:border-ember-500/25 dark:bg-ember-500/12" : "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900"
                    } ${collapsed ? "justify-center px-0" : ""}`}>
                    <Icon className={active ? "text-ember-500" : "text-zinc-500"} />
                    {!collapsed && it.label}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
        <a href="/docs" target="_blank" rel="noreferrer"
          className={`flex items-center gap-3 border-t border-zinc-200 px-6 py-4 text-[14px] text-zinc-600 hover:text-zinc-900 ${collapsed ? "justify-center px-0" : ""}`}>
          <Icons.docs className="text-zinc-500" />
          {!collapsed && <><span className="flex-1">Documentation</span><Icons.external width={15} height={15} className="text-zinc-400" /></>}
        </a>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex h-16 items-center gap-3 border-b border-zinc-200 bg-zinc-50/90 px-8 backdrop-blur dark:border-[#25272d] dark:bg-[#16171b]/90">
          <Icons.building className="text-zinc-500" />
          <span className="text-[15px] font-semibold">{me?.org_name ?? "…"}</span>
          <span className="text-zinc-300">/</span>
          <ProjectSwitcher projects={projects} current={project} />
          {(section || runId) && <>
            <span className="text-zinc-300">/</span>
            {runId ? <>
              {project && <Link href={`/projects/${project.id}/training`} className="hidden text-[15px] text-zinc-600 hover:text-zinc-900 md:inline">Runs</Link>}
              <span className="hidden text-zinc-300 md:inline">/</span>
              <span className="font-mono text-[14px] text-zinc-900 dark:text-zinc-100">run {runId.slice(0, 8)}</span>
            </> : <span className="text-[15px] text-zinc-900 dark:text-zinc-100">{section!.label}</span>}
          </>}
          {project && <span className="hidden font-mono text-[13px] text-zinc-400 xl:inline">prj_{project.id.replace(/-/g, "").slice(0, 12)}</span>}
          <div className="ml-auto flex items-center gap-2">
            <button onClick={() => window.dispatchEvent(new Event("ancore-palette"))} title="Search pages, projects, runs and models (Cmd+K)"
              className="hidden h-9 items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 text-sm text-zinc-500 hover:bg-zinc-50 md:flex dark:border-[#34373f] dark:bg-[#22242a]">
              <span>Search</span><kbd className="rounded border border-zinc-200 px-1.5 font-mono text-[11px] dark:border-[#34373f]">⌘K</kbd>
            </button>
            <ActivityTray />
            <a href={`/docs/${docsSlug}`} target="_blank" rel="noreferrer" title={`Help: how ${section?.label ?? "this page"} works`}
              aria-label="Help for this page"
              className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-200 bg-white text-[15px] font-semibold text-zinc-500 hover:bg-zinc-50 hover:text-zinc-900 dark:border-[#34373f] dark:bg-[#22242a]">?</a>
            <ThemeToggle />
            {me && <Avatar me={me} onLogout={async () => {
              await api("/v1/auth/logout", { method: "POST" }).catch(() => undefined);  // ends a Google session
              clearCreds();
              router.push("/login");
            }} />}
          </div>
        </header>
        <main className={pathname === "/chat" ? "w-full min-w-0 flex-1" : "w-full min-w-0 flex-1 px-8 py-8"}>
          {needProject && !pid && pathname === "/projects" && (
            <div role="status" className="mb-6 flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[15px] text-amber-900">
              <span className="mt-0.5">ⓘ</span>
              <div className="flex-1">
                <b>Create a project first.</b> {needProject} lives inside a project: make one below, then open {needProject} again.
              </div>
              <button onClick={() => setNeedProject(null)} aria-label="Dismiss" className="text-amber-700 hover:text-amber-950">✕</button>
            </div>
          )}
          {pathname !== "/credits" && pathname !== "/chat" && <CreditBanner />}
          {onProjectPage && pid && <GettingStarted pid={pid} compact />}
          {children}
        </main>
      </div>
      <CommandPalette pages={paletteEntries} projects={projects} pid={pid} />
      <Toasts />
    </div>
  );
}

function useClickAway(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close(); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open, close]);
  return ref;
}

function ProjectSwitcher({ projects, current }: { projects: Project[]; current?: Project }) {
  const [open, setOpen] = useState(false);
  const ref = useClickAway(open, () => setOpen(false));
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-[15px] font-semibold hover:bg-zinc-50">
        <Icons.folder className="text-zinc-500" width={17} height={17} />
        {current?.name ?? "Choose a project"}
        <Icons.chevronDown className="text-zinc-400" width={15} height={15} />
      </button>
      {open && (
        <div className="absolute left-0 top-11 z-20 w-64 overflow-hidden rounded-xl border border-zinc-200 bg-white py-1 shadow-lg">
          {projects.map((p) => (
            <Link key={p.id} href={`/projects/${p.id}`} onClick={() => setOpen(false)}
              className={`flex items-center gap-2 px-3 py-2 text-sm hover:bg-zinc-50 ${p.id === current?.id ? "font-medium text-ember-500" : ""}`}>
              <Icons.folder width={15} height={15} className="text-zinc-400" />{p.name}
            </Link>
          ))}
          <div className="my-1 border-t border-zinc-100" />
          <Link href="/projects" onClick={() => setOpen(false)} className="flex items-center gap-2 px-3 py-2 text-sm text-zinc-600 hover:bg-zinc-50">
            <Icons.plus width={15} height={15} /> All projects / new project
          </Link>
        </div>
      )}
    </div>
  );
}

function CreditBanner() {
  const { data } = useApi<{ enabled: boolean; exempt: boolean; balance_usd: number; low_usd: number }>("/v1/credits", 60000);
  if (!data || !data.enabled || data.exempt || data.balance_usd >= data.low_usd) return null;
  const out = data.balance_usd <= 0;
  return (
    <div role="status" className={`mb-6 flex items-center gap-3 rounded-xl border px-4 py-3 text-[15px] ${out
      ? "border-red-200 bg-red-50 text-red-900 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-200"
      : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200"}`}>
      <span>{out ? "⛔" : "⚠"}</span>
      <div className="flex-1">
        {out ? <><b>You&apos;re out of credit.</b> New runs, requests and serving are refused until you add some.</>
          : <><b>Your credit is low: ${data.balance_usd.toFixed(2)}.</b> Runs, requests and serving stop at $0.</>}
      </div>
      <Link href="/credits" className="font-medium underline underline-offset-2">Add credit</Link>
    </div>
  );
}

function ThemeToggle() {
  const dark = useLocal("ancore.theme") === "dark";
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  function flip() {
    const next = dark ? "light" : "dark";
    setLocal("ancore.theme", next);
    document.documentElement.classList.toggle("dark", next === "dark");
  }
  return (
    <button onClick={flip} role="switch" aria-checked={dark}
      title={dark ? "Switch to light theme" : "Switch to dark theme"}
      aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
      className="relative flex h-7 w-12 items-center rounded-full border border-zinc-200 bg-zinc-100 p-0.5 transition dark:border-[#34373f] dark:bg-[#22242a]">
      <span className={`flex h-5.5 w-5.5 items-center justify-center rounded-full bg-white text-zinc-700 shadow-sm transition-transform dark:bg-[#34373f] dark:text-zinc-100 ${dark ? "translate-x-5" : "translate-x-0"}`}>
        {dark ? <Icons.moon width={13} height={13} /> : <Icons.sun width={13} height={13} />}
      </span>
    </button>
  );
}

function Avatar({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useClickAway(open, () => setOpen(false));
  const initials = (me.org_name || me.email).split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} title={me.email}
        className="flex h-10 w-10 items-center justify-center rounded-full bg-ember-100 text-[14px] font-semibold text-ember-500">
        {initials || "?"}
      </button>
      {open && (
        <div className="absolute right-0 top-12 z-20 w-56 rounded-xl border border-zinc-200 bg-white py-1 text-sm shadow-lg">
          <div className="px-3 py-2"><div className="font-medium">{me.email}</div><div className="text-zinc-500">{me.org_name}</div></div>
          <div className="my-1 border-t border-zinc-100" />
          <button onClick={onLogout} className="w-full px-3 py-2 text-left hover:bg-zinc-50">Log out</button>
        </div>
      )}
    </div>
  );
}
