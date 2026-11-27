import { readFileSync } from "node:fs";
import path from "node:path";
import { NAV } from "./nav";

export interface DocPage { slug: string; group: string; title: string; description: string; body: string }

const DIR = path.join(process.cwd(), "src", "docs", "pages");

export function allPages(): DocPage[] {
  return NAV.flatMap(({ group, pages }) =>
    pages.map((slug) => {
      const [first, second, ...rest] = readFileSync(path.join(DIR, `${slug}.md`), "utf8").split("\n");
      return { slug, group, title: first.replace(/^# /, ""), description: second.trim(), body: rest.join("\n") };
    }),
  );
}
