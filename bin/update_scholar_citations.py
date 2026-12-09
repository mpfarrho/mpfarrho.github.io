#!/usr/bin/env python3
"""Refresh Google Scholar citation counts for the Research page.

Usage (from the repository root):
    python3 bin/update_scholar_citations.py            # refresh _data/citations.yml
    python3 bin/update_scholar_citations.py --add-ids  # also add google_scholar_id to new bib entries

Reads `scholar_userid` from _data/socials.yml and scrapes the public Google Scholar
profile 100 entries per page into _data/citations.yml. Each entry in
_bibliography/papers.bib carries `google_scholar_id = {<paper id>}`; _layouts/bib.liquid
looks up the count under `<user id>:<paper id>`. New bib entries without an ID are
matched to the profile by normalized title (exact, then close matches); unmatched
entries are listed and simply show no count. If Scholar returns a CAPTCHA page, the
script exits without modifying any files.
"""

import datetime
import difflib
import html
import re
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict

BIB = "_bibliography/papers.bib"
OUT = "_data/citations.yml"
SOCIALS = "_data/socials.yml"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = re.sub(r"\\[a-zA-Z]+|[{}]", "", s)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fetch_profile(user: str) -> list[dict]:
    rows = []
    for start in range(0, 1000, 100):
        url = f"https://scholar.google.com/citations?user={user}&hl=en&cstart={start}&pagesize=100"
        page = subprocess.run(
            ["curl", "-sL", "-A", UA, url], capture_output=True, text=True, check=False
        ).stdout
        if re.search(r"captcha|unusual traffic", page, re.I):
            sys.exit("Google Scholar returned a CAPTCHA page; nothing changed. Try again later.")
        found = 0
        for tr in re.findall(r'<tr class="gsc_a_tr">(.*?)</tr>', page, re.S):
            m = re.search(r'citation_for_view=([^"&]+)"[^>]*class="gsc_a_at">(.*?)</a>', tr)
            if not m:
                continue
            c = re.search(r'class="gsc_a_ac gs_ibl">(\d*)<', tr)
            y = re.search(r'class="gsc_a_h gsc_a_hc gs_ibl">(\d*)<', tr)
            rows.append(
                {
                    "id": m.group(1),
                    "title": html.unescape(re.sub("<[^>]+>", "", m.group(2))),
                    "cites": int(c.group(1)) if c and c.group(1) else 0,
                    "year": y.group(1) if y else "",
                }
            )
            found += 1
        if found < 100:
            break
        time.sleep(4)
    return rows


def yq(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def main() -> None:
    socials_text = open(SOCIALS, encoding="utf-8").read()
    m_user = re.search(r"^scholar_userid:\s*(\S+)", socials_text, re.M)
    if not m_user:
        sys.exit(f"No scholar_userid found in {SOCIALS}.")
    user = m_user.group(1)

    rows = fetch_profile(user)
    if not rows:
        sys.exit("No publications parsed from the Scholar profile; nothing changed.")

    today = datetime.date.today().isoformat()
    lines = [
        "# Google Scholar citation counts, written by bin/update_scholar_citations.py.",
        "metadata:",
        f"  last_updated: {yq(today)}",
        "papers:",
    ]
    for r in sorted(rows, key=lambda r: r["id"]):
        lines += [
            f"  {yq(r['id'])}:",
            f"    title: {yq(r['title'])}",
            f"    year: {yq(r['year'])}",
            f"    citations: {r['cites']}",
        ]
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{OUT}: {len(rows)} papers, {sum(r['cites'] for r in rows)} citations, as of {today}")

    with open(BIB, encoding="utf-8") as f:
        bib = f.read()
    chunks = re.split(r"\n(?=@)", bib)
    by_title = defaultdict(list)
    for r in rows:
        by_title[norm(r["title"])].append(r)

    missing = []
    changed = False
    for i, chunk in enumerate(chunks):
        head = re.match(r"\s*@\w+\{([^,]+),", chunk)
        if not head or "google_scholar_id" in chunk:
            continue
        t = re.search(r"\btitle\s*=\s*\{((?:[^{}]|\{[^{}]*\})*)\}", chunk)
        y = re.search(r"\byear\s*=\s*\{(\d+)\+?\}", chunk)
        n = norm(t.group(1)) if t else ""
        cands = by_title.get(n, [])
        if not cands and n:
            scores = {k: difflib.SequenceMatcher(None, n, k).ratio() for k in by_title}
            best = max(scores, key=scores.get)
            if scores[best] > 0.85:
                cands = by_title[best]
        if not cands:
            missing.append(head.group(1))
            continue
        r = sorted(
            cands,
            key=lambda r: (y is not None and r["year"] == y.group(1), r["cites"]),
            reverse=True,
        )[0]
        print(f"  {head.group(1)} -> {r['id']} ({r['cites']} citations): {r['title'][:70]}")
        if "--add-ids" in sys.argv:
            first, rest = chunk.split("\n", 1)
            paper_id = r["id"].split(":", 1)[1]
            chunks[i] = f"{first}\n  google_scholar_id = {{{paper_id}}},\n{rest}"
            changed = True

    if changed:
        with open(BIB, "w", encoding="utf-8") as f:
            f.write("\n".join(chunks))
        print(f"{BIB}: google_scholar_id added to the entries listed above")
    if missing:
        print("No Scholar match (no count shown):", ", ".join(missing))


if __name__ == "__main__":
    main()
