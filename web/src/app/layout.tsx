import type { Metadata } from "next";
import { Geist, Geist_Mono, Newsreader } from "next/font/google";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });
const serif = Newsreader({ variable: "--font-serif", subsets: ["latin"], style: ["normal", "italic"] });

const TITLE = "Ancore: create, train and deploy custom AI models";
const DESCRIPTION =
  "Fine-tune open models on your data, score them with your own evals, and serve them behind an OpenAI-compatible endpoint. Datasets, training, evaluation, inference and production in one place.";

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL ?? "https://ancore.si"),
  title: { default: TITLE, template: "%s · Ancore" },
  description: DESCRIPTION,
  applicationName: "Ancore",
  keywords: ["fine-tuning", "LoRA", "GRPO", "evals", "open models", "model training", "AI inference", "Qwen", "OpenAI-compatible"],
  openGraph: { type: "website", siteName: "Ancore", title: TITLE, description: DESCRIPTION, url: "/" },
  twitter: { card: "summary_large_image", site: "@Ancore_si", creator: "@Ancore_si", title: TITLE, description: DESCRIPTION },
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" suppressHydrationWarning className={`${geistSans.variable} ${geistMono.variable} ${serif.variable} h-full antialiased`}>
      <head>
        <script dangerouslySetInnerHTML={{ __html: `try{if(localStorage.getItem("forge.theme")==="dark")document.documentElement.classList.add("dark")}catch{}` }} />
      </head>
      <body className="flex min-h-full flex-col">{children}</body>
    </html>
  );
}
