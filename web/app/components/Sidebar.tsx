"use client";
import { usePathname } from "next/navigation";
import Link from "next/link";
import { useEffect, useState } from "react";

const NAV = [
  { href: "/", label: "Overview", ic: "◧" },
  { href: "/jobs", label: "Jobs", ic: "▤" },
  { href: "/map", label: "Map", ic: "◎" },
  { href: "/employers", label: "Employers", ic: "▣" },
  { href: "/queue", label: "Apply queue", ic: "◈" },
];

export function Sidebar() {
  const path = usePathname();
  const [theme, setTheme] = useState<string>("");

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
      <div className="brand"><span className="dot" />capexempt</div>
      <p className="brand-sub">cap-exempt H-1B jobs</p>
      <nav className="nav">
        {NAV.map((n) => (
          <Link key={n.href} href={n.href} className={path === n.href ? "on" : ""}>
            <span className="ic">{n.ic}</span>
            {n.label}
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
