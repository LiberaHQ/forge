"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Card, Empty, ErrorNote, ago, inputCls } from "@/components/ui";
import { post, type Project } from "@/lib/api";
import { useApi } from "@/lib/hooks";

export default function ProjectsPage() {
  const { data: projects, error, reload } = useApi<Project[]>("/v1/projects");
  const [name, setName] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    try {
      await post("/v1/projects", { name: name.trim() });
      setName("");
      setFormError(null);
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Projects</h1>
      <ErrorNote error={error} />
      <Card title="All projects">
        {projects === null ? <Empty>Loading…</Empty> : projects.length === 0 ? (
          <Empty>No projects yet. Create one below.</Empty>
        ) : (
          <ul className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {projects.map((p) => (
              <li key={p.id}>
                <Link href={`/projects/${p.id}`}
                  className="flex items-center justify-between py-3 hover:text-zinc-500">
                  <span className="font-medium">{p.name}</span>
                  <span className="text-sm text-zinc-500">created {ago(p.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="New project">
        <form onSubmit={create} className="flex gap-3">
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)}
            placeholder="e.g. writing" required pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{0,99}"
            title="Letters, numbers, dots, dashes and underscores" />
          <Button type="submit">Create</Button>
        </form>
        <div className="mt-3"><ErrorNote error={formError} /></div>
      </Card>
    </div>
  );
}
