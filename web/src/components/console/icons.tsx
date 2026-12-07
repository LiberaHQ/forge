// Small line icons (24px grid, 1.6 stroke) so the console needs no icon package.
import type { SVGProps } from "react";

function I({ d, ...p }: { d: string | string[] } & Omit<SVGProps<SVGSVGElement>, "d">) {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden {...p}>
      {(Array.isArray(d) ? d : [d]).map((x, i) => <path key={i} d={x} />)}
    </svg>
  );
}

export const Icons = {
  gpu: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M6 6h12v12H6z", "M9 9h6v6H9z", "M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"]} />,
  training: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M3 3v18h18", "M7 15l4-5 3 3 5-7"]} />,
  evals: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M12 12h.01"]} />,
  datasets: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z", "M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6", "M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"]} />,
  models: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M12 2l9 5v10l-9 5-9-5V7z", "M3 7l9 5 9-5", "M12 12v10"]} />,
  secrets: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M5 11h14v10H5z", "M8 11V7a4 4 0 1 1 8 0v4"]} />,
  inference: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M3 4h18v7H3z", "M3 13h18v7H3z", "M7 7.5h.01", "M7 16.5h.01"]} />,
  routers: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M6 3v6a3 3 0 0 0 3 3h6a3 3 0 0 1 3 3v6", "M18 3v6", "M3 18l3 3 3-3", "M15 6l3-3 3 3"]} />,
  chat: (p: SVGProps<SVGSVGElement>) => <I {...p} d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" />,
  compare: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M7 3h10l4 4v14H3V3z", "M8 12h8", "M8 16h5", "M8 8h3"]} />,
  docs: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M2 4h7a3 3 0 0 1 3 3v14a2 2 0 0 0-2-2H2z", "M22 4h-7a3 3 0 0 0-3 3v14a2 2 0 0 1 2-2h8z"]} />,
  external: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M14 4h6v6", "M20 4l-9 9", "M18 14v6H4V6h6"]} />,
  huggingface: (p: SVGProps<SVGSVGElement>) => (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden {...p}>
      <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z" />
      <path d="M8.5 9.5v.01M15.5 9.5v.01" strokeWidth="2.2" />
      <path d="M8.5 13.5a3.8 3.8 0 0 0 7 0" />
      <path d="M5 14.5c-1.5 0-2.5 1.2-2.2 2.7.2 1 1 1.8 2 2 1.2.2 2.2-.3 2.7-1.2" />
      <path d="M19 14.5c1.5 0 2.5 1.2 2.2 2.7-.2 1-1 1.8-2 2-1.2.2-2.2-.3-2.7-1.2" />
    </svg>
  ),
  panel: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M3 4h18v16H3z", "M9 4v16"]} />,
  building: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M4 21V5l8-2v18", "M12 9h8v12", "M8 8h.01", "M8 12h.01", "M8 16h.01", "M16 13h.01", "M16 17h.01"]} />,
  folder: (p: SVGProps<SVGSVGElement>) => <I {...p} d="M3 6h6l2 2h10v11H3z" />,
  chevronDown: (p: SVGProps<SVGSVGElement>) => <I {...p} d="M6 9l6 6 6-6" />,
  chevronRight: (p: SVGProps<SVGSVGElement>) => <I {...p} d="M9 6l6 6-6 6" />,
  plus: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M12 5v14", "M5 12h14"]} />,
  lineChart: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M3 3v18h18", "M7 14l4-4 4 3 5-6"]} />,
  barChart: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M6 20V10", "M12 20V4", "M18 20v-7"]} />,
  dots: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M5 17h.01", "M9 9h.01", "M13 13h.01", "M17 6h.01", "M19 15h.01"]} />,
  sun: (p: SVGProps<SVGSVGElement>) => <I {...p} d={["M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M12 2v2", "M12 20v2", "M4.93 4.93l1.41 1.41", "M17.66 17.66l1.41 1.41", "M2 12h2", "M20 12h2", "M6.34 17.66l-1.41 1.41", "M19.07 4.93l-1.41 1.41"]} />,
  moon: (p: SVGProps<SVGSVGElement>) => <I {...p} d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />,
};
