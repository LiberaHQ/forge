// A small markdown renderer for the docs (headings, paragraphs, lists, tables, code blocks, callouts,
// inline code, bold, italics, links). The docs are our own text, so no HTML passthrough.

import Link from "next/link";
import { Fragment, type ReactNode } from "react";
import { ArchitectureDiagram } from "@/components/Architecture";
import { CodeBlock } from "./client";

export function slugify(s: string) {
  return s.toLowerCase().replace(/`/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

export function headings(md: string): { level: number; text: string; id: string }[] {
  const out: { level: number; text: string; id: string }[] = [];
  let inCode = false;
  for (const line of md.split("\n")) {
    if (line.startsWith("```")) inCode = !inCode;
    const m = !inCode && line.match(/^(##|###) (.+)$/);
    if (m) out.push({ level: m[1].length, text: m[2].replace(/`/g, ""), id: slugify(m[2]) });
  }
  return out;
}

function inline(text: string, key = 0): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*]+\*)|(\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    const k = `${key}-${i++}`;
    if (t.startsWith("`")) out.push(<code key={k} className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[0.85em] text-zinc-800 dark:bg-[#22242a] dark:text-[#eceef2]">{t.slice(1, -1)}</code>);
    else if (t.startsWith("**")) out.push(<strong key={k} className="font-semibold text-zinc-900">{inline(t.slice(2, -2), i)}</strong>);
    else if (t.startsWith("*")) out.push(<em key={k}>{t.slice(1, -1)}</em>);
    else {
      const [, label, href] = t.match(/^\[([^\]]+)\]\(([^)]+)\)$/)!;
      out.push(href.startsWith("/") || href.startsWith("#")
        ? <Link key={k} href={href} className="font-medium text-ember-600 underline decoration-ember-100 underline-offset-2 hover:decoration-ember-500">{inline(label, i)}</Link>
        : <a key={k} href={href} target="_blank" rel="noreferrer" className="font-medium text-ember-600 underline decoration-ember-100 underline-offset-2">{inline(label, i)}</a>);
    }
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const CALLOUT: Record<string, string> = {
  Note: "border-sky-200 bg-sky-50 text-sky-950",
  Tip: "border-emerald-200 bg-emerald-50 text-emerald-950",
  Warning: "border-amber-200 bg-amber-50 text-amber-950 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-200",
};

export function Markdown({ source }: { source: string }) {
  const lines = source.replace(/\r/g, "").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let n = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const key = n++;
    if (line.trim() === "<!-- diagram: architecture -->") {
      blocks.push(<div key={key} className="my-8"><ArchitectureDiagram className="" /></div>);
      i++;
      continue;
    }
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      blocks.push(<CodeBlock key={key} lang={lang} code={body.join("\n")} />);
      continue;
    }
    const h = line.match(/^(#{2,4}) (.+)$/);
    if (h) {
      const level = h[1].length;
      const id = slugify(h[2]);
      const cls = level === 2 ? "mt-12 mb-4 scroll-mt-24 text-[22px] font-semibold tracking-tight text-zinc-900"
        : level === 3 ? "mt-8 mb-3 scroll-mt-24 text-[17px] font-semibold text-zinc-900" : "mt-6 mb-2 font-semibold text-zinc-900";
      const Tag = (level === 2 ? "h2" : level === 3 ? "h3" : "h4") as "h2";
      blocks.push(<Tag key={key} id={id} className={`group ${cls}`}>{inline(h[2])}<a href={`#${id}`} className="ml-2 text-zinc-300 opacity-0 group-hover:opacity-100">#</a></Tag>);
      i++;
      continue;
    }
    if (line.startsWith("> ")) {
      const body: string[] = [];
      while (i < lines.length && lines[i].startsWith(">")) body.push(lines[i++].replace(/^> ?/, ""));
      const m = body[0].match(/^\*\*(Note|Tip|Warning)\*\*:? ?(.*)$/);
      const kind = m ? m[1] : "Note";
      if (m) body[0] = m[2];
      blocks.push(
        <div key={key} className={`my-5 rounded-xl border px-4 py-3 text-[15px] leading-7 ${CALLOUT[kind]}`}>
          <span className="mr-1 font-semibold">{kind}.</span>{inline(body.join(" "))}
        </div>,
      );
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        const cells = lines[i].trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!cells.every((c) => /^:?-+:?$/.test(c))) rows.push(cells);
        i++;
      }
      const [head, ...body] = rows;
      blocks.push(
        <div key={key} className="my-5 overflow-x-auto rounded-xl border border-zinc-200">
          <table className="w-full text-left text-[14px]">
            <thead className="bg-zinc-50 text-zinc-600"><tr>{head.map((c, j) => <th key={j} className="px-4 py-2.5 font-medium">{inline(c)}</th>)}</tr></thead>
            <tbody className="divide-y divide-zinc-100">
              {body.map((r, ri) => <tr key={ri}>{r.map((c, j) => <td key={j} className="px-4 py-2.5 align-top text-zinc-700">{inline(c)}</td>)}</tr>)}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^(- |\d+\. )/.test(line)) {
      const ordered = /^\d+\. /.test(line);
      const items: string[] = [];
      while (i < lines.length && /^(- |\d+\. |  )/.test(lines[i]) && lines[i].trim()) {
        if (/^(- |\d+\. )/.test(lines[i])) items.push(lines[i].replace(/^(- |\d+\. )/, ""));
        else items[items.length - 1] += " " + lines[i].trim();
        i++;
      }
      const L = ordered ? "ol" : "ul";
      blocks.push(
        <L key={key} className={`my-4 space-y-1.5 pl-6 text-[15.5px] leading-7 text-zinc-700 ${ordered ? "list-decimal" : "list-disc"} marker:text-zinc-400`}>
          {items.map((it, j) => <li key={j}>{inline(it)}</li>)}
        </L>,
      );
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^(#{2,4} |```|> |\||- |\d+\. )/.test(lines[i])) para.push(lines[i++]);
    blocks.push(<p key={key} className="my-4 text-[15.5px] leading-7 text-zinc-700">{inline(para.join(" "))}</p>);
  }
  return <Fragment>{blocks}</Fragment>;
}
