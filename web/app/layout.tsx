import "./globals.css";
import type { Metadata } from "next";
import { Sidebar } from "./components/Sidebar";

export const metadata: Metadata = {
  title: "jobsmith — automated job applications",
  description: "Find jobs at the companies you choose, tailor your resume, and apply automatically, reviewing each application before it is sent.",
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
