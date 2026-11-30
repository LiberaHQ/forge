import { useId } from "react";

/** The ancore mark: a folder that is also an "a". */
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
