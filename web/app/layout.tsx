import "./globals.css";
import type { Metadata } from "next";
import { Sidebar } from "./components/Sidebar";

export const metadata: Metadata = {
  title: "capexempt — cap-exempt H-1B job dashboard",
  description: "Find and apply to jobs at cap-exempt H-1B employers.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Apply saved theme before paint to avoid a flash. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `try{var t=localStorage.getItem('theme');if(t)document.documentElement.setAttribute('data-theme',t);}catch(e){}`,
          }}
        />
      </head>
      <body>
        <div className="shell">
          <Sidebar />
          <main>{children}</main>
        </div>
      </body>
    </html>
  );
}
