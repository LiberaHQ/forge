import type { Metadata } from "next";
import { Geist, Geist_Mono, Newsreader } from "next/font/google";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });
const serif = Newsreader({ variable: "--font-serif", subsets: ["latin"], style: ["normal", "italic"] });

const TITLE = "Ancore | Train, Deploy & Inference Open Models";
const DESCRIPTION =
  "Train, deploy & inference open models on your own data, in your own secure environment. Built for individuals and enterprises, and improving with every run.";

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL ?? "https://ancore.si"),
  title: { default: TITLE, template: "%s | Ancore" },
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
        <script dangerouslySetInnerHTML={{ __html: `try{for(var i=localStorage.length-1;i>=0;i--){var k=localStorage.key(i);if(k&&/^forge[._-]/.test(k)){var n="ancore"+k.slice(5);if(localStorage.getItem(n)===null)localStorage.setItem(n,localStorage.getItem(k));localStorage.removeItem(k)}}}catch{}try{if(localStorage.getItem("ancore.theme")==="dark")document.documentElement.classList.add("dark")}catch{}` }} />
      </head>
      <body className="flex min-h-full flex-col">{children}</body>
    </html>
  );
}
