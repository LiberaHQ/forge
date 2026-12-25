/** The Ancore brand mark. */
export function LogoMark({ size = 24, className = "" }: { size?: number; className?: string }) {
  return (
    <img
      src="/logo.png"
      alt=""
      width={size}
      height={size}
      aria-hidden
      className={`shrink-0 rounded-[4px] object-cover ${className}`}
      style={{ width: size, height: size }}
    />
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
