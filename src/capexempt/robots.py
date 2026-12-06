"""robots.txt, evaluated the way RFC 9309 (and Google, Bing) define it.

Python's `urllib.robotparser` gets three things wrong for real files:

- it takes the *first* matching rule; the standard takes the *longest*
  (so `Disallow: /about` + `Allow: /about/careers` allows /about/careers);
- it treats `*` and `$` literally instead of as wildcards;
- it round-trips each rule through `urlparse`, which drops a bare `?`: Google's
  `Disallow: /?` (the homepage with a query) becomes `Disallow: /`, blocking
  the whole site.

The first two can make it too permissive, the third too strict. This is the
small, standard version: group by user agent (our token, else `*`, merging
repeated groups), longest match wins, Allow wins a tie.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse


class Robots:
    def __init__(self, text: str, agent: str):
        self.token = agent.split("/")[0].strip().lower()
        self.sitemaps: list[str] = []
        groups: list[tuple[list[str], list[tuple[bool, str]], list[float]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        delays: list[float] = []
        in_rules = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, val = (p.strip() for p in line.split(":", 1))
            key = key.lower()
            if key == "sitemap":
                self.sitemaps.append(val)
            elif key == "user-agent":
                if in_rules:
                    groups.append((agents, rules, delays))
                    agents, rules, delays, in_rules = [], [], [], False
                agents.append(val.lower())
            elif key in ("allow", "disallow"):
                in_rules = True
                if val:  # an empty Disallow allows everything: no rule
                    rules.append((key == "allow", val))
            elif key == "crawl-delay":
                in_rules = True
                try:
                    delays.append(float(val))
                except ValueError:
                    pass
        if agents:
            groups.append((agents, rules, delays))

        mine = [g for g in groups if self.token in g[0]]
        chosen = mine or [g for g in groups if "*" in g[0]]
        self.rules = [r for g in chosen for r in g[1]]
        ds = [d for g in chosen for d in g[2]]
        self.crawl_delay = max(ds) if ds else None
        self._compiled = [(allow, len(p), self._regex(p)) for allow, p in self.rules]

    @staticmethod
    def _regex(pattern: str) -> re.Pattern:
        end = pattern.endswith("$")
        body = re.escape(pattern[:-1] if end else pattern).replace(r"\*", ".*")
        return re.compile(body + ("$" if end else ""))

    def allowed(self, url: str) -> bool:
        p = urlparse(url)
        target = (p.path or "/") + (f"?{p.query}" if p.query else "")
        best: tuple[int, bool] | None = None
        for allow, length, rx in self._compiled:
            if rx.match(target):
                if best is None or length > best[0] or (length == best[0] and allow):
                    best = (length, allow)
        return True if best is None else best[1]
