import { useId } from "react";

/** The Ancore mark: a folder that is also an "a". */
export const LOGO_PATH = "M0 0H168L212 51H439V279L492 323V490H0V334A116 117 0 0 1 113 217H272V311H120A31 31 0 0 0 89 342V389H350V140H0Z";

export function LogoMark({ size = 24, className = "" }: { size?: number; className?: string }) {
  const id = useId();
  return (
    <svg width={size} height={size} viewBox="0 0 492 490" aria-hidden className={className}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#D23C00" />
          <stop offset="1" stopColor="#FF5F4C" />
        </linearGradient>
      </defs>
      <path d={LOGO_PATH} fill={`url(#${id})`} />
    </svg>
  );
}

export const X_URL = "https://x.com/Ancore_si";

export function XIcon({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden fill="currentColor">
      <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
    </svg>
  );
}

/** The X (Twitter) mark, linking to Ancore's account. */
export function XLink({ className = "", size = 16 }: { className?: string; size?: number }) {
  return (
    <a href={X_URL} target="_blank" rel="noopener noreferrer" aria-label="Ancore on X" title="@Ancore_si on X" className={className}>
      <XIcon size={size} />
    </a>
  );
}
