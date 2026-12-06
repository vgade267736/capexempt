"use client";

// A stable color per company from the categorical palette, so the same
// sender always gets the same avatar. The initials carry the identity.
export function Avatar({ name, size = 36 }: { name: string; size?: number }) {
  const words = name.replace(/[^A-Za-z0-9 ]/g, " ").split(/\s+/).filter(Boolean);
  const initials = (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "?").slice(0, 2)).toUpperCase();
  let h = 0;
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return (
    <span className="avatar" aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.36, ["--av" as string]: `var(--s${(h % 8) + 1})` }}>
      {initials}
    </span>
  );
}
