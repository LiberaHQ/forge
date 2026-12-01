import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import { MobileNav, Search, Toc } from "@/docs/client";
import { allPages } from "@/docs/load";
import { Markdown, headings } from "@/docs/markdown";
import { NAV } from "@/docs/nav";
import { LogoMark, XLink } from "@/components/Logo";
import { PlatformMenu } from "@/components/PlatformMenu";

type Params = { params: Promise<{ slug?: string[] }> };

export function generateStaticParams() {
  return [{ slug: [] }, ...allPages().map((p) => ({ slug: [p.slug] }))];
}

function find(slug?: string[]) {
  const pages = allPages();
  const key = slug?.[0] ?? "introduction";
  return { pages, page: slug && slug.length > 1 ? undefined : pages.find((p) => p.slug === key) };
}

export async function generateMetadata({ params }: Params): Promise<Metadata> {
  const { page } = find((await params).slug);
  return { title: { absolute: page ? `${page.title} · Ancore docs` : "Ancore docs" }, description: page?.description };
}

export default function DocsPage({ params }: Params) {
  return (
    <Suspense fallback={<div className="min-h-screen bg-white" />}>
      <Doc params={params} />
    </Suspense>
  );
}

async function Doc({ params }: Params) {
  const { pages, page } = find((await params).slug);
  if (!page) notFound();
  const i = pages.indexOf(page);
  const prev = pages[i - 1];
  const next = pages[i + 1];
  const toc = headings(page.body);
  const search = pages.map((p) => ({ slug: p.slug, title: p.title, group: p.group, text: `${p.description} ${p.body}` }));

  return (
    <div className="min-h-screen bg-white text-zinc-900">
      <header className="sticky top-0 z-30 border-b border-zinc-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-[1440px] items-center gap-3 px-4 sm:gap-6 sm:px-6">
          <MobileNav current={page.slug} groups={NAV.map(({ group, pages: slugs }) => ({
            group, pages: slugs.map((s) => ({ slug: s, title: pages.find((x) => x.slug === s)!.title })),
          }))} />
          <Link href="/docs" className="flex items-center gap-2">
            <LogoMark size={26} />
            <span className="font-serif text-[22px] leading-none">Ancore</span>
            <span className="rounded-md bg-zinc-100 px-1.5 py-0.5 text-xs font-medium text-zinc-500">docs</span>
          </Link>
          <div className="flex flex-1 justify-end sm:justify-center"><Search items={search} /></div>
          <nav className="hidden items-center gap-5 text-sm text-zinc-600 sm:flex">
            <PlatformMenu />
            <Link href="/docs/rest-api" className="hover:text-zinc-900">API</Link>
            <Link href="/" className="hover:text-zinc-900">Home</Link>
            <XLink className="text-zinc-500 hover:text-zinc-900" />
            <Link href="/projects" className="rounded-lg bg-zinc-900 px-3 py-1.5 font-medium text-white hover:bg-zinc-700">Console</Link>
          </nav>
        </div>
      </header>

      <div className="mx-auto flex max-w-[1440px] gap-10 px-4 sm:px-6">
        <aside className="sticky top-16 hidden h-[calc(100vh-4rem)] w-64 shrink-0 overflow-y-auto py-8 lg:block">
          {NAV.map(({ group, pages: slugs }) => (
            <div key={group} className="mb-6">
              <div className="mb-2 px-3 text-[13px] font-semibold text-zinc-900">{group}</div>
              {slugs.map((s) => {
                const p = pages.find((x) => x.slug === s)!;
                const active = s === page.slug;
                return (
                  <Link key={s} href={`/docs/${s}`}
                    className={`block rounded-lg px-3 py-1.5 text-[14px] ${active ? "bg-ember-50 font-medium text-ember-600" : "text-zinc-600 hover:bg-zinc-50 hover:text-zinc-900"}`}>
                    {p.title}
                  </Link>
                );
              })}
            </div>
          ))}
        </aside>

        <main className="min-w-0 flex-1 py-8 sm:py-10">
          <article className="mx-auto max-w-3xl">
            <div className="mb-2 text-sm font-medium text-ember-600">{page.group}</div>
            <h1 className="text-[28px] font-semibold tracking-tight sm:text-[34px]">{page.title}</h1>
            <p className="mt-2 text-lg text-zinc-500">{page.description}</p>
            <div className="mt-8"><Markdown source={page.body} /></div>
            <div className="mt-16 grid grid-cols-2 gap-4 border-t border-zinc-200 pt-6">
              {prev ? (
                <Link href={`/docs/${prev.slug}`} className="rounded-xl border border-zinc-200 p-4 hover:border-zinc-300">
                  <div className="text-xs text-zinc-500">Previous</div><div className="font-medium">{prev.title}</div>
                </Link>
              ) : <span />}
              {next && (
                <Link href={`/docs/${next.slug}`} className="rounded-xl border border-zinc-200 p-4 text-right hover:border-zinc-300">
                  <div className="text-xs text-zinc-500">Next</div><div className="font-medium">{next.title}</div>
                </Link>
              )}
            </div>
          </article>
        </main>

        <aside className="sticky top-16 hidden h-[calc(100vh-4rem)] w-56 shrink-0 overflow-y-auto py-10 xl:block">
          <Toc items={toc} />
        </aside>
      </div>
    </div>
  );
}
