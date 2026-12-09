import type { Metadata } from "next";
import type { ReactNode } from "react";
import { THEME_STORAGE_KEY } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = {
  title: "ai-fullstack · AI Workspace",
  description: "Next.js + FastAPI + pgvector + Redis AI 对话与知识库工作台",
};

const themeInitScript = `try{var v=localStorage.getItem(${JSON.stringify(THEME_STORAGE_KEY)});document.documentElement.dataset.colorScheme=(v==="light"||v==="dark"||v==="system")?v:"system";}catch{document.documentElement.dataset.colorScheme="system";}`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
