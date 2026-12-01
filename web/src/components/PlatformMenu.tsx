import Link from "next/link";

// The "Platform" dropdown in the site header: opens on hover or keyboard focus, no JavaScript needed.

const O = "#d9541e";

function Glyph({ name }: { name: string }) {
  const common = { width: 40, height: 32, viewBox: "0 0 40 32", fill: "none", "aria-hidden": true } as const;
  switch (name) {
    case "training": // stacked layers: a model being built up
      return (
        <svg {...common}>
          <rect x="16" y="5" width="16" height="20" rx="2" fill="#fff" stroke={O} strokeOpacity=".45" />
          <rect x="11" y="7" width="16" height="20" rx="2" fill="#fff" stroke={O} strokeOpacity=".7" />
          <rect x="6" y="9" width="16" height="20" rx="2" fill="#ffd9c7" stroke={O} />
        </svg>
      );
    case "evals": // a bar chart with a check
      return (
        <svg {...common}>
          <rect x="6" y="18" width="6" height="10" rx="1" fill="#ffd9c7" stroke={O} />
          <rect x="15" y="12" width="6" height="16" rx="1" fill="#ffd9c7" stroke={O} />
          <rect x="24" y="7" width="6" height="21" rx="1" fill={O} fillOpacity=".85" stroke={O} />
          <path d="M28 4l2 2 4-4" stroke={O} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case "inference": // a server disc, always on
      return (
        <svg {...common}>
          <ellipse cx="20" cy="22" rx="14" ry="5" fill="#fff" stroke={O} strokeOpacity=".5" strokeDasharray="2 2" />
          <ellipse cx="20" cy="16" rx="11" ry="4.5" fill="#ffd9c7" stroke={O} />
          <path d="M9 16v3c0 2.5 4.9 4.5 11 4.5S31 21.5 31 19v-3" stroke={O} />
          <circle cx="20" cy="16" r="2" fill={O} />
        </svg>
      );
    case "chat": // two speech bubbles
      return (
        <svg {...common}>
          <path d="M5 8a3 3 0 0 1 3-3h14a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3h-9l-5 4v-4H8a3 3 0 0 1-3-3z" fill="#ffd9c7" stroke={O} />
          <path d="M28 12h3a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3h-1v4l-4-4h-7a3 3 0 0 1-3-3v-1" fill="#fff" stroke={O} strokeOpacity=".7" />
        </svg>
      );
    case "routing": // one request fanning out to three models
      return (
        <svg {...common}>
          <rect x="15" y="3" width="10" height="8" rx="1.5" fill={O} fillOpacity=".85" stroke={O} />
          <path d="M20 11v5M9 16h22M9 16v4M20 16v4M31 16v4" stroke={O} />
          <rect x="4" y="20" width="10" height="8" rx="1.5" fill="#ffd9c7" stroke={O} />
          <rect x="15" y="20" width="10" height="8" rx="1.5" fill="#ffd9c7" stroke={O} />
          <rect x="26" y="20" width="10" height="8" rx="1.5" fill="#ffd9c7" stroke={O} />
        </svg>
      );
    default: // workflows: steps in a row
      return (
        <svg {...common}>
          <circle cx="8" cy="16" r="4" fill="#ffd9c7" stroke={O} />
          <circle cx="20" cy="16" r="4" fill="#ffd9c7" stroke={O} />
          <circle cx="32" cy="16" r="4" fill={O} fillOpacity=".85" stroke={O} />
          <path d="M12 16h4M24 16h4" stroke={O} />
        </svg>
      );
  }
}

const ITEMS: { name: string; title: string; body: string; href: string }[] = [
  { name: "training", title: "Training", body: "Fine-tune open models on your own data.", href: "/docs/training" },
  { name: "evals", title: "Evaluation", body: "Score every model with graders you write.", href: "/docs/evals" },
  { name: "inference", title: "Inference", body: "Serve models behind an OpenAI-compatible API.", href: "/docs/deployments" },
  { name: "chat", title: "Chat", body: "Talk to the models you trained, like any assistant.", href: "/chat" },
  { name: "routing", title: "Routing", body: "Send each request to the right model.", href: "/docs/routers" },
  { name: "workflows", title: "Workflows", body: "Train, test and ship behind a quality gate.", href: "/docs/workflows" },
];

export function PlatformMenu() {
  return (
    <div className="group relative">
      <button type="button" aria-haspopup="true"
        className="flex items-center gap-1 rounded-full px-3 py-1.5 transition hover:bg-[#efece5] hover:text-[#1c1b18] group-focus-within:bg-[#efece5] group-hover:bg-[#efece5] group-hover:text-[#1c1b18]">
        Platform
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden className="transition group-hover:rotate-180 group-focus-within:rotate-180">
          <path d="M2 3.5 5 6.5 8 3.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
        </svg>
      </button>
      {/* the padding bridges the gap so the menu stays open while the pointer moves down to it */}
      <div className="invisible absolute left-1/2 top-full z-40 w-[560px] -translate-x-1/2 pt-3 opacity-0 transition duration-150 group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100">
        <div className="grid grid-cols-2 gap-1 rounded-2xl border border-[#e7e4dc] bg-white p-2 shadow-[0_24px_60px_-24px_rgba(28,27,24,0.35)]">
          {ITEMS.map((it) => (
            <Link key={it.name} href={it.href}
              className="flex items-start gap-3 rounded-xl px-3 py-3 transition hover:bg-[#f6f4ee] focus:bg-[#f6f4ee] focus:outline-none">
              <span className="shrink-0"><Glyph name={it.name} /></span>
              <span>
                <span className="block text-[14px] font-medium text-[#1c1b18]">{it.title}</span>
                <span className="mt-0.5 block text-[13px] leading-snug text-[#7a756a]">{it.body}</span>
              </span>
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}
