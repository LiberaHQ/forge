"use client";

import Link from "next/link";
import { useState } from "react";
import { Button, Card, Empty, ErrorNote, ago, inputCls } from "@/components/ui";
import { del, post, type Project } from "@/lib/api";
import { PageHeader } from "@/components/console/pages";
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
      <PageHeader title="Projects" sub="Each project holds its datasets, runs, checkpoints, deployments and secrets." />
      <ErrorNote error={error} />
      <Card title="All projects">
        {projects === null ? <Empty>Loading…</Empty> : projects.length === 0 ? (
          <Empty title="Create your first project">
            A project keeps one model&apos;s datasets, training runs, evals and deployments together. Give it a name
            below, for example support-bot.
          </Empty>
        ) : (
          <ul className="divide-y divide-zinc-100">
            {projects.map((p) => (
              <li key={p.id}>
                <div className="flex items-center justify-between py-3">
                  <Link href={`/projects/${p.id}`} className="font-medium hover:text-ember-500">{p.name}</Link>
                  <span className="flex items-center gap-4 text-sm text-zinc-500">
                    <span className="font-mono text-xs text-zinc-400">prj_{p.id.replace(/-/g, "").slice(0, 12)}</span>
                    created {ago(p.created_at)}
                    <button className="text-red-600 hover:underline" onClick={async () => {
                      if (confirm(`Delete project "${p.name}" with all its runs, datasets, deployments and secrets?`)) {
                        await del(`/v1/projects/${p.id}`); reload();
                      }
                    }}>Delete</button>
                  </span>
                </div>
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
