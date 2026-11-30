import { ImageResponse } from "next/og";
import { LOGO_PATH } from "@/components/Logo";

export const alt = "ancore: train, evaluate and serve your own AI models";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "center", padding: "0 96px", background: "#faf9f6", color: "#1c1b18" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
          <svg width="120" height="120" viewBox="0 0 492 490">
            <defs>
              <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0" stopColor="#D23C00" />
                <stop offset="1" stopColor="#FF5F4C" />
              </linearGradient>
            </defs>
            <path d={LOGO_PATH} fill="url(#g)" />
          </svg>
          <div style={{ fontSize: 96, fontWeight: 600, letterSpacing: -2 }}>ancore</div>
        </div>
        <div style={{ marginTop: 48, fontSize: 48, lineHeight: 1.2, maxWidth: 960 }}>
          Create, train, and deploy custom AI models.
        </div>
        <div style={{ marginTop: 20, fontSize: 30, color: "#6b675d" }}>
          Datasets, fine-tuning, evals, inference and production on your own GPUs.
        </div>
      </div>
    ),
    size,
  );
}
