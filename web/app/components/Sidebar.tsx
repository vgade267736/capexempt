"use client";
import { usePathname } from "next/navigation";
import Link from "next/link";
import { useEffect, useState } from "react";

const NAV = [
  { href: "/", label: "Overview", ic: "◧" },
  { href: "/jobs", label: "Jobs", ic: "▤" },
  { href: "/map", label: "Map", ic: "◎" },
  { href: "/employers", label: "Companies", ic: "▣" },
  { href: "/profile", label: "Profile", ic: "✎" },
  { href: "/tailor", label: "Tailor to JD", ic: "✦" },
  { href: "/queue", label: "Applications", ic: "◈" },
  { href: "/inbox", label: "Inbox", ic: "✉" },
  { href: "/settings", label: "Settings", ic: "⚙" },
];

export function Sidebar() {
  const path = usePathname();
  const [theme, setTheme] = useState<string>("");
  const [unread, setUnread] = useState(0);

  // Unread mail count for the Inbox item; the watcher fills the inbox in the background.
  useEffect(() => {
    const load = () => fetch("/api/inbox?limit=1", { cache: "no-store" }).then((r) => r.ok ? r.json() : null)
      .then((d) => d && setUnread(d.unread?.all || 0)).catch(() => {});
    load();
    const t = setInterval(load, 60_000);
    // The Inbox page announces read-state changes so the count updates at once.
    window.addEventListener("inbox-changed", load);
    return () => { clearInterval(t); window.removeEventListener("inbox-changed", load); };
  }, [path]);

  useEffect(() => {
    setTheme(document.documentElement.getAttribute("data-theme") || "");
  }, []);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("theme", next);
    setTheme(next);
  }

  return (
    <aside className="sidebar">
      <div className="brand"><span className="dot" />jobsmith</div>
      <p className="brand-sub">Automated job applications</p>
      <nav className="nav">
        {NAV.map((n) => (
          <Link key={n.href} href={n.href} className={path === n.href || (n.href !== "/" && path.startsWith(n.href + "/")) ? "on" : ""}>
            <span className="ic">{n.ic}</span>
            {n.label}
            {n.href === "/inbox" && unread > 0 && <span className="badge nav-badge" aria-label={`${unread} unread`}>{unread}</span>}
          </Link>
        ))}
      </nav>
      <div className="sidebar-foot">
        <button className="theme-btn" onClick={toggle} style={{ width: "100%" }}>
          {theme === "dark" ? "☀ Light" : "☾ Dark"} theme
        </button>
      </div>
    </aside>
  );
}
