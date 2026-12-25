import { readFileSync } from "node:fs";
import { join } from "node:path";
import { ImageResponse } from "next/og";

export const alt = "Ancore: train, evaluate and serve your own AI models";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpengraphImage() {
  const logoBase64 = readFileSync(join(process.cwd(), "public", "logo.png")).toString("base64");
  const logoSrc = `data:image/png;base64,${logoBase64}`;

  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "center", padding: "0 96px", background: "#faf9f6", color: "#1c1b18" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
          <img src={logoSrc} width={120} height={120} alt="" style={{ borderRadius: 16 }} />
          <div style={{ fontSize: 96, fontWeight: 600, letterSpacing: -2 }}>Ancore</div>
        </div>
        <div style={{ marginTop: 48, fontSize: 48, lineHeight: 1.2, maxWidth: 960 }}>
          Train, deploy & inference open models.
        </div>
        <div style={{ marginTop: 20, fontSize: 30, color: "#6b675d" }}>
          Datasets, fine-tuning, evals, inference and production on your own GPUs.
        </div>
      </div>
    ),
    size,
  );
}
