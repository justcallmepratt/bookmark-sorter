#!/usr/bin/env python3
"""Sort, dedupe and rebuild a browser bookmarks export (Netscape HTML).

Standard library only. Subcommands:
  profile     summarise an export: folders, duplicates, catch-alls, risky links
  batches     write review batches + folder list for classification agents
  pin         record a sticky rule (a URL or a whole host always goes to a folder)
  build       apply moves, pins, merges, dedupe and link cleanup; write new export
  verify      prove no original link was lost and the output is well formed
  checklinks  optional dead-link check (needs open network; run on your own machine)

Design rules (see references/design-notes.md):
  * The stored URL is never used as the dedupe key and the key is never stored as the URL.
  * Nothing is deleted. Duplicates go to a review folder inside the output file.
  * "Zones" (by default the bookmarks toolbar) are fenced: links move within a zone only.
  * Every decision is cached by URL key so re-runs only look at new bookmarks.
"""
from __future__ import annotations

import argparse
import csv
import glob
import html
import json
import os
import re
import sys
import time
from collections import Counter, OrderedDict, defaultdict
from html.entities import html5 as _HTML5_ENTITIES
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SEP = " / "
REVIEW_DEFAULT = "99 Review - safe to delete"
CATCHALL = re.compile(r"(^|/ )(misc|unsorted|other|uncategori[sz]ed|misc & videos|google searches|imported)$", re.I)

# ----------------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------------

_CHARREF = re.compile(r"&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[A-Za-z][A-Za-z0-9]*;?)")
_HREF_RAW = re.compile(r"""\shref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)


def _unescape_attr(value):
    """Decode character references in an attribute value the way browsers do.

    html.unescape also decodes legacy named references that lack a semicolon,
    so "&currency=USD" becomes "\u00a4cy=USD". In attribute values the HTML
    standard leaves such a reference alone when the next character is a letter,
    a digit or "=", which keeps query strings intact.
    """
    def repl(m):
        ref = m.group(1)
        if ref.startswith("#") or ref.endswith(";"):
            return html.unescape(m.group(0))
        for end in range(len(ref), 0, -1):
            name = ref[:end]
            if name in _HTML5_ENTITIES:
                rest = ref[end:]
                after = rest[:1] or m.string[m.end():m.end() + 1]
                if after and (after.isalnum() or after == "="):
                    return m.group(0)
                return _HTML5_ENTITIES[name] + rest
        return m.group(0)
    return _CHARREF.sub(repl, value)


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.path, self.pending, self.items, self.folders = [], None, [], OrderedDict()
        self.mode, self.buf, self.cur, self.balance = None, "", None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h3":
            self.mode, self.buf, self.cur = "h3", "", a
        elif tag == "a":
            # HTMLParser decodes "&curren" in "&currency=" to a currency sign; re-read href raw.
            raw = _HREF_RAW.search(self.get_starttag_text() or "")
            if raw:
                a["href"] = _unescape_attr(next(g for g in raw.groups() if g is not None))
            self.mode, self.buf, self.cur = "a", "", a
        elif tag == "dl":
            self.path.append(self.pending)
            self.pending = None
            self.balance += 1

    def handle_endtag(self, tag):
        if tag == "h3":
            self.pending = self.buf.strip() or "Untitled folder"
            full = SEP.join([p for p in self.path if p] + [self.pending])
            self.folders.setdefault(full, dict(self.cur or {}))
            self.mode = None
        elif tag == "a":
            a = self.cur or {}
            self.items.append({
                "id": len(self.items),
                "folder": SEP.join(p for p in self.path if p),
                "title": self.buf.strip(),
                "url": a.get("href", ""),
                "attrs": {k: v for k, v in a.items() if k != "href"},
            })
            self.mode = None
        elif tag == "dl" and self.path:
            self.path.pop()
            self.balance -= 1

    def handle_data(self, data):
        if self.mode:
            self.buf += data


def parse(path):
    """Return (items, folders, dl_balance). folders maps full path -> H3 attributes."""
    p = _Parser()
    with open(path, encoding="utf-8", errors="replace") as fh:
        p.feed(fh.read())
    p.close()
    return p.items, p.folders, p.balance


# ----------------------------------------------------------------------------
# URL keys
# ----------------------------------------------------------------------------

TRACKING = re.compile(
    r"^(utm_[a-z0-9_]+|fbclid|gclid|gclsrc|dclid|gbraid|wbraid|msclkid|yclid|twclid|ttclid|igshid|"
    r"mc_cid|mc_eid|_hsenc|_hsmi|hsctatracking|mkt_tok|oly_anon_id|oly_enc_id|vero_id|srsltid|"
    r"s_kwcid|ef_id|irclickid|irgwc|rb_clickid|_branch_match_id|_ga|_gl|ga_source|ga_medium|"
    r"ga_campaign|ascsubtag|itm_source|itm_medium|itm_campaign|spm|scm|pk_campaign|pk_kwd|"
    r"piwik_campaign|wt_mc|trk|trkcampaign|cmpid|ncid|ocid|icid|icid2|om_mmc)$", re.I)
# Parameters that are tracking noise only on specific hosts (never stripped globally).
HOST_TRACKING = {
    "youtube.com": {"si", "feature", "pp", "ab_channel"},
    "youtu.be": {"si", "feature"},
    "reddit.com": {"share_id", "rdt", "ref", "ref_source", "context"},
    "ebay.com": {"mkevt", "mkcid", "mkrid", "campid", "toolid", "customid", "_trkparms", "_trksid", "hash"},
    "etsy.com": {"click_key", "click_sum", "ref", "sts", "ga_order", "ga_search_type", "ga_view_type", "organic_search_click"},
    "walmart.com": {"athcpid", "athpgid", "athcgid", "athznid", "athieid", "athstid", "athguid", "athancid", "athena"},
    "bestbuy.com": {"intl", "acampid", "irclickid", "loc", "ref"},
    "aliexpress.com": {"spm", "algo_pvid", "algo_exp_id", "pdp_ext_f", "gps-id", "scm_id", "scm-url", "pvid"},
    "twitter.com": {"s", "t", "ref_src", "ref_url"},
    "x.com": {"s", "t", "ref_src", "ref_url"},
    "linkedin.com": {"trackingid", "refid", "trk", "lipi"},
    "medium.com": {"source", "sk"},
    "github.com": {"tab"},
}
_AMAZON = re.compile(r"^(?:www\.|smile\.|m\.)?amazon\.([a-z.]{2,6})$")
_ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d|exec/obidos/asin)/([A-Z0-9]{10})(?:[/?]|$)")


def _host(netloc):
    host = netloc.rsplit("@", 1)[-1].lower().rstrip(".")
    if host.endswith(":80") or host.endswith(":443"):
        host = host.rsplit(":", 1)[0]
    return host


def _bare(host):
    return host[4:] if host.startswith("www.") else host


def _site_key(host, path, query):
    """Canonical identity for sites whose URLs vary wildly for the same thing."""
    bare = _bare(host)
    m = _AMAZON.match(host)
    if m:
        asin = _ASIN.search(path + "?")
        if asin:
            return f"amazon.{m.group(1)}:{asin.group(1)}"
    q = dict(parse_qsl(query))
    if bare in ("youtube.com", "m.youtube.com", "music.youtube.com"):
        if path == "/watch" and q.get("v"):
            return "yt:" + q["v"]
        m = re.match(r"^/(?:shorts|embed|live)/([\w-]{6,})", path)
        if m:
            return "yt:" + m.group(1)
        if path == "/playlist" and q.get("list"):
            return "ytlist:" + q["list"]
    if bare == "youtu.be" and len(path) > 1:
        return "yt:" + path.strip("/").split("/")[0]
    if bare in ("reddit.com", "old.reddit.com", "new.reddit.com"):
        m = re.match(r"^/r/([^/]+)/comments/([a-z0-9]+)", path, re.I)
        if m:
            return f"reddit:{m.group(1).lower()}/{m.group(2).lower()}"
    if bare == "github.com":
        parts = [p for p in path.split("/") if p]
        if len(parts) == 2:
            return "gh:" + "/".join(parts).lower().removesuffix(".git")
    if re.match(r"^google\.[a-z.]+$", bare) and path == "/search" and q.get("q"):
        extra = "&tbm=" + q["tbm"] if q.get("tbm") else ""
        return "gsearch:" + " ".join(q["q"].lower().split()) + extra
    return None


def url_key(url, loose=False):
    """Identity key for dedupe. loose=True adds riskier folds used for review-only matches."""
    u = (url or "").strip()
    try:
        s = urlsplit(u)
    except ValueError:
        return u
    if s.scheme.lower() not in ("http", "https"):
        return u  # file:, chrome:, javascript:, data: are compared verbatim
    host = _host(s.netloc)
    site = _site_key(host, s.path, s.query)
    if site:
        return site
    bare = _bare(host)
    extra = HOST_TRACKING.get(bare, set()) | HOST_TRACKING.get(bare.split(".", 1)[-1] if bare.count(".") > 1 else bare, set())
    q = [(k, v) for k, v in parse_qsl(s.query, keep_blank_values=True)
         if not TRACKING.match(k) and k.lower() not in extra]
    path = re.sub(r"/{2,}", "/", s.path).rstrip("/")
    frag = s.fragment if s.fragment.startswith(("!", "/")) else ""  # keep SPA routes only
    if loose:
        bare = re.sub(r"^(m|mobile|amp)\.", "", bare)
        path = re.sub(r"/(index|default)\.(html?|php|aspx?)$", "", path.lower())
        path = re.sub(r"/amp$", "", path)
    key = bare + path
    if q:
        key += "?" + urlencode(sorted(q))
    if frag:
        key += "#" + frag
    return key


def clean_url(url):
    """Shorter, tracker-free URL that still opens the same page. Conservative."""
    try:
        s = urlsplit(url)
    except ValueError:
        return url
    if s.scheme.lower() not in ("http", "https"):
        return url
    host = _host(s.netloc)
    m = _AMAZON.match(host)
    if m:
        asin = _ASIN.search(s.path + "?")
        if asin:
            return f"https://www.amazon.{m.group(1)}/dp/{asin.group(1)}"
    if not s.query or re.match(r"^(www\.)?google\.", host):
        return url
    q = parse_qsl(s.query, keep_blank_values=True)
    kept = [(k, v) for k, v in q if not TRACKING.match(k)]
    if len(kept) == len(q):
        return url
    return urlunsplit((s.scheme, s.netloc, s.path, urlencode(kept), s.fragment))


def site(url):
    try:
        return _bare(_host(urlsplit(url).netloc))
    except ValueError:
        return ""


SECRET = re.compile(r"://[^/@\s]+:[^/@\s]+@|[?&](password|passwd|pwd|api[_-]?key|access[_-]?token|secret|auth[_-]?token|session[_-]?id)=[^&]{6,}", re.I)


# ----------------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------------

def is_catchall(folder):
    return bool(CATCHALL.search(folder)) or folder == ""


def default_zones(folders):
    return [f for f, a in folders.items() if SEP not in f and str(a.get("personal_toolbar_folder", "")).lower() == "true"]


def zone_of(folder, zones):
    for z in zones:
        if folder == z or folder.startswith(z + SEP):
            return z
    return ""


def under(folder, prefixes):
    return any(folder == p or folder.startswith(p + SEP) for p in prefixes)


def load_cache(path):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data.setdefault("urls", {})
        data.setdefault("hosts", {})
        return data
    return {"version": 1, "urls": {}, "hosts": {}}


def save_cache(path, cache):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


def clusters(items, zones, loose=False):
    """Groups of items sharing a key inside the same zone (toolbar copies are intentional shortcuts)."""
    groups = defaultdict(list)
    for it in items:
        groups[(zone_of(it["folder"], zones), url_key(it["url"], loose))].append(it)
    return [g for g in groups.values() if len(g) > 1]


# ----------------------------------------------------------------------------
# profile
# ----------------------------------------------------------------------------

def cmd_profile(a):
    items, folders, bal = parse(a.export)
    zones = a.zone or default_zones(folders)
    count = Counter(it["folder"] for it in items)
    exact = clusters(items, zones)
    exact_ids = {id(it) for g in exact for it in g}
    loose = [g for g in clusters(items, zones, loose=True) if not all(id(it) in exact_ids for it in g)]
    catch = {f: n for f, n in count.items() if is_catchall(f)}
    by_host = defaultdict(Counter)
    for it in items:
        by_host[site(it["url"])][it["folder"]] += 1
    outliers = 0
    for h, c in by_host.items():
        total = sum(c.values())
        top, n = c.most_common(1)[0]
        if total >= 8 and n / total >= 0.85:
            outliers += total - n
    risky = [it for it in items if SECRET.search(it["url"])]
    odd = Counter(urlsplit(it["url"]).scheme.lower() for it in items if not it["url"].lower().startswith("http"))
    report = {
        "links": len(items), "folders": len(folders), "folders_with_links": len(count),
        "zones": zones, "dl_balance": bal,
        "duplicate_clusters": len(exact), "duplicate_extra_copies": sum(len(g) - 1 for g in exact),
        "possible_duplicate_clusters_review_only": len(loose),
        "catchall_folders": catch, "catchall_links": sum(catch.values()),
        "host_outliers": outliers, "links_with_possible_secrets": [(it["id"], it["folder"], it["url"][:120]) for it in risky],
        "non_web_links": dict(odd),
        "largest_folders": count.most_common(15),
        "empty_titles": sum(1 for it in items if not it["title"]),
    }
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, ensure_ascii=False)
    print(f"{report['links']} links in {report['folders_with_links']} folders (zones: {zones or 'none'})")
    print(f"duplicates: {report['duplicate_extra_copies']} extra copies in {report['duplicate_clusters']} clusters; "
          f"{len(loose)} more clusters are possible duplicates (review only)")
    print(f"catch-all folders hold {report['catchall_links']} links: " + ", ".join(f"{f or '(root)'}={n}" for f, n in sorted(catch.items(), key=lambda x: -x[1])[:12]))
    print(f"host outliers (links away from where that site's links normally live): {outliers}")
    print(f"links that may embed a password or token: {len(risky)}; non-web links: {dict(odd)}")
    return 0


# ----------------------------------------------------------------------------
# batches
# ----------------------------------------------------------------------------

def _line(it):
    try:
        s = urlsplit(it["url"])
        where = _bare(_host(s.netloc)) + re.sub(r"[?#].*", "", s.path)[:40]
        if re.match(r"^google\.", _bare(_host(s.netloc))):
            where = "google search"
    except ValueError:
        where = it["url"][:50]
    title = re.sub(r"\s+", " ", re.sub(r"^Amazon\.c\w+\s*:\s*", "", it["title"]))[:85] or "(no title)"
    return f"{it['id']} | {title.replace('|', '/')} | {where}"


def cmd_batches(a):
    items, folders, _ = parse(a.export)
    zones = a.zone or default_zones(folders)
    cache = load_cache(a.cache)
    os.makedirs(a.out, exist_ok=True)
    count = Counter(it["folder"] for it in items)
    with open(os.path.join(a.out, "FOLDERS.txt"), "w", encoding="utf-8") as fh:
        for f in folders:
            lock = "  [LOCKED: do not move links in or out]" if under(f, a.lock) else ""
            z = zone_of(f, zones)
            fence = f"  [zone: {z}]" if z else ""
            fh.write(f"{f}  ({count.get(f, 0)}){fence}{lock}\n")

    def wanted(it):
        if under(it["folder"], a.lock):
            return False
        k = url_key(it["url"])
        if k in cache["urls"] and a.scope != "all":
            return False  # already decided on an earlier run
        if a.scope == "catchall":
            return is_catchall(it["folder"])
        return True

    todo = [it for it in items if wanted(it)]
    by_folder = OrderedDict()
    for it in todo:
        by_folder.setdefault(it["folder"], []).append(it)
    batches, cur, n = [], [], 0
    for f, v in by_folder.items():
        for k in range(0, len(v), a.size):
            part = v[k:k + a.size]
            if cur and n + len(part) > a.size:
                batches.append(cur)
                cur, n = [], 0
            cur.append((f, part))
            n += len(part)
    if cur:
        batches.append(cur)
    for old in glob.glob(os.path.join(a.out, "batch_*.md")):
        os.remove(old)
    for i, b in enumerate(batches, 1):
        with open(os.path.join(a.out, f"batch_{i:02d}.md"), "w", encoding="utf-8") as fh:
            for f, part in b:
                fh.write(f"\n## {f or '(root)'} ({len(part)})\n" + "\n".join(_line(it) for it in part) + "\n")
    print(f"{len(todo)} of {len(items)} links need review ({len(items) - len(todo)} locked or already decided)")
    print(f"wrote {len(batches)} batch files and FOLDERS.txt to {a.out}")
    for i, b in enumerate(batches, 1):
        print(f"  batch_{i:02d}.md  {sum(len(p) for _, p in b)} links  {b[0][0][:50]} ...")
    return 0


# ----------------------------------------------------------------------------
# pin
# ----------------------------------------------------------------------------

def cmd_pin(a):
    cache = load_cache(a.cache)
    today = time.strftime("%Y-%m-%d")
    if a.host:
        cache["hosts"][_bare(a.host.lower())] = {"folder": a.folder, "date": today}
        print(f"pinned host {a.host} -> {a.folder}")
    if a.url:
        cache["urls"][url_key(a.url)] = {"folder": a.folder, "source": "user", "date": today}
        print(f"pinned url -> {a.folder}")
    save_cache(a.cache, cache)
    return 0


# ----------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------

def _norm_folder(to):
    to = re.sub(r"\s+\(\d+\)\s*(\[.*\])?\s*$", "", str(to).strip())
    return SEP.join(p.strip() for p in to.split("/") if p.strip())


def _load_moves(patterns):
    moves, problems = [], []
    files = []
    for p in patterns:
        files += sorted(glob.glob(os.path.join(p, "*.json"))) if os.path.isdir(p) else sorted(glob.glob(p))
    for fn in files:
        try:
            with open(fn, encoding="utf-8") as fh:
                data = json.load(fh)
        except (ValueError, OSError) as e:
            problems.append((fn, "", f"unreadable JSON: {e}"))
            continue
        for m in data if isinstance(data, list) else []:
            try:
                moves.append((fn, int(m["id"]), str(m["to"]), str(m.get("why", ""))[:120]))
            except (KeyError, TypeError, ValueError):
                problems.append((fn, str(m)[:80], "malformed entry"))
    return moves, problems


def _esc(s):
    return html.escape(s, quote=True)


def _write(dst, items, folder_attrs, order, zones, now):
    used = Counter(it["folder"] for it in items)
    seq, seen = [], set()

    def add(f):
        parts = f.split(SEP)
        for i in range(1, len(parts) + 1):
            p = SEP.join(parts[:i])
            if p and p not in seen:
                seen.add(p)
                seq.append(p)

    def subtree(f):
        return sum(c for g, c in used.items() if g == f or g.startswith(f + SEP))

    for f in list(order) + sorted(set(used) - set(order)):
        if f and subtree(f):
            add(f)
    children = defaultdict(list)
    for f in seq:
        if SEP in f:
            children[f.rsplit(SEP, 1)[0]].append(f)
    for p in children:  # catch-all subfolders sink to the bottom of their parent
        children[p].sort(key=lambda f: is_catchall(f))
    top = [f for f in seq if SEP not in f]
    first = {f: i for i, f in enumerate(top)}
    # zones (the toolbar) first in their original order, then the library A-Z, review folder last
    top.sort(key=lambda f: (f not in zones, first[f] if f in zones else 0, f.lower() if f not in zones else ""))
    byf = defaultdict(list)
    for it in items:
        byf[it["folder"]].append(it)
    out = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>", "<!-- This is an automatically generated file.",
           "     It will be read and overwritten.", "     DO NOT EDIT! -->",
           '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
           "<TITLE>Bookmarks</TITLE>", "<H1>Bookmarks</H1>", "<DL><p>"]

    def link(it, d):
        attrs = "".join(f' {k.upper()}="{_esc(v)}"' for k, v in it["attrs"].items() if v is not None)
        out.append(f'{"    " * d}<DT><A HREF="{_esc(it["url"])}"{attrs}>{html.escape(it["title"], quote=False)}</A>')

    def emit(f, d):
        ind = "    " * d
        fa = folder_attrs.get(f) or {"add_date": now, "last_modified": now}
        attrs = "".join(f' {k.upper()}="{_esc(v)}"' for k, v in fa.items() if v is not None)
        out.append(f"{ind}<DT><H3{attrs}>{html.escape(f.rsplit(SEP, 1)[-1], quote=False)}</H3>")
        out.append(f"{ind}<DL><p>")
        for it in byf.get(f, []):
            link(it, d + 1)
        for c in children.get(f, []):
            emit(c, d + 1)
        out.append(f"{ind}</DL><p>")

    for it in byf.get("", []):
        link(it, 1)
    for f in top:
        emit(f, 1)
    out.append("</DL><p>")
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = dst + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    os.replace(tmp, dst)


def cmd_build(a):
    now = str(int(time.time()))
    items, folders, _ = parse(a.export)
    zones = a.zone or default_zones(folders)
    cache = load_cache(a.cache)
    review = a.review_folder
    for it in items:
        it["orig"] = it["folder"]
        it["origin"] = "export"
    byid = {it["id"]: it for it in items}
    known = set(folders) | {it["folder"] for it in items}
    renames = dict(r.split("=>", 1) for r in a.rename)
    renames = {_norm_folder(k): _norm_folder(v) for k, v in renames.items()}

    def renamed(f):
        for old, new in renames.items():
            if f == old or f.startswith(old + SEP):
                return new + f[len(old):]
        return f

    log, rejected = [], []

    def allowed(it, to, who):
        if under(it["orig"], a.lock) or under(to, a.lock):
            return f"{who}: locked folder"
        if zone_of(it["orig"], zones) != zone_of(to, zones):
            return f"{who}: would cross zone boundary ({to})"
        if to == review or to.startswith(review + SEP):
            return f"{who}: review folder is reserved"
        return None

    # 1. sticky rules from earlier runs: user URL pins, then host pins (catch-all items only)
    pinned = set()
    for it in items:
        entry = cache["urls"].get(url_key(it["url"]))
        to = None
        if entry and entry.get("source") == "user":
            to = entry["folder"]
        elif is_catchall(it["folder"]) and site(it["url"]) in cache["hosts"]:
            to = cache["hosts"][site(it["url"])]["folder"]
        if not to or allowed(it, to, "pin"):
            continue
        pinned.add(it["id"])  # a pin also protects a link that is already in the right place
        known.add(to)
        if to != it["folder"]:
            log.append(("Moved (pinned rule)", it["title"], it["folder"], to, ""))
            it["folder"] = to

    # 2. agent moves
    moves, problems = _load_moves(a.moves)
    rejected += problems
    new_count = Counter()
    proposed = []
    for fn, i, to, why in moves:
        it = byid.get(i)
        if it is None:
            rejected.append((fn, i, "no such id"))
            continue
        if it["id"] in pinned:
            continue  # a user pin outranks an agent
        is_new = to.strip().upper().startswith("NEW:")
        to = _norm_folder(to.strip()[4:] if is_new else to)
        if to not in known and renamed(to) not in known:
            parent = SEP.join(to.split(SEP)[:-1])
            if not (is_new and (parent in known or parent == "")):
                rejected.append((fn, i, f"unknown folder: {to}"))
                continue
            new_count[to] += 1
        bad = allowed(it, to, "move")
        if bad:
            rejected.append((fn, i, bad))
            continue
        proposed.append((it, to, why))
    small_new = {f for f, n in new_count.items() if n < a.min_new_folder}
    for it, to, why in proposed:
        if to in small_new:
            rejected.append(("", it["id"], f"new folder too small (<{a.min_new_folder} links): {to}"))
            continue
        if to != it["folder"]:
            log.append(("Moved", it["title"], it["folder"], to, why))
            it["folder"] = to

    # 3. renames
    for it in items:
        it["folder"] = renamed(it["folder"])
    folder_attrs = {renamed(f): v for f, v in folders.items()}
    order = [renamed(f) for f in folders]

    # 4. merge other exports (e.g. a hand-built folder) under a parent
    for spec in a.merge:
        src, _, into = spec.partition("=>")
        into = _norm_folder(into) if into else ""
        extra, efolders, _ = parse(src)
        have = defaultdict(list)
        for it in items:
            have[url_key(it["url"])].append(it)
        for f, v in efolders.items():
            full = SEP.join(x for x in (into, f) if x)
            folder_attrs.setdefault(full, v)
            order.append(full)
        seen_keys = set()
        for x in extra:
            k = url_key(x["url"])
            if k in seen_keys:
                continue
            seen_keys.add(k)
            target = SEP.join(p for p in (into, x["folder"]) if p)
            twins = [it for it in have.get(k, []) if zone_of(it["folder"], zones) == zone_of(target, zones)]
            free = [it for it in twins if not under(it["orig"], a.lock)]
            if free:  # the link already exists: move it (keeps its icon and date) instead of adding a copy
                keep = free[0]
                if keep["folder"] != target:
                    log.append(("Moved (merge)", keep["title"], keep["folder"], target, os.path.basename(src)))
                keep["folder"], keep["title"] = target, x["title"] or keep["title"]
            elif twins:  # only a locked copy exists; leave it where the owner put it
                log.append(("Already saved (locked folder)", x["title"], twins[0]["folder"], twins[0]["folder"], os.path.basename(src)))
            else:
                x.update(id=f"m{len(items)}", folder=target, orig="", origin=os.path.basename(src))
                x["attrs"].setdefault("add_date", now)
                items.append(x)
                log.append(("Added (merge)", x["title"], "", target, x["url"]))

    # 5. link cleanup (URL shown to the user; never the dedupe key)
    cleaned = 0
    if a.clean_urls:
        for it in items:
            new = clean_url(it["url"])
            if new != it["url"]:
                it["url"], cleaned = new, cleaned + 1
            t = re.sub(r"^Amazon\.c\w+\s*:\s*", "", it["title"])
            if t.strip():
                it["title"] = t

    # 6. dedupe inside each zone; keeper = best home, then richest, then oldest
    def rank(it):
        return (not under(it["orig"], a.lock), is_catchall(it["folder"]), -len(it["folder"].split(SEP)),
                "icon" not in it["attrs"], int(it["attrs"].get("add_date") or 0) or 9e12)

    dup_folder = review + SEP + "Duplicates (kept elsewhere)"
    dups = 0
    live = [it for it in items if not it["folder"].startswith(review)]  # copies already set aside stay as they are
    for g in clusters(live, zones):
        g.sort(key=rank)
        for d in g[1:]:
            if under(d["orig"], a.lock):
                continue  # two locked copies: the owner's call, leave both
            log.append(("Duplicate set aside", d["title"], d["folder"], dup_folder, "Kept copy in: " + g[0]["folder"]))
            d["folder"] = dup_folder
            dups += 1
    maybe = [g for g in clusters([it for it in items if not it["folder"].startswith(review)], zones, loose=True)]
    for g in maybe:
        if len({url_key(it["url"]) for it in g}) > 1:
            log.append(("Possible duplicate (not changed)", g[0]["title"], g[0]["folder"], g[1]["folder"], g[1]["url"]))

    # 7. write output, log, cache
    _write(a.out, items, folder_attrs, order, zones, now)
    if a.log:
        with open(a.log, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["Change", "Bookmark", "From folder", "To folder", "Note"])
            w.writerows([c, t[:150], f, to, n] for c, t, f, to, n in log)
            w.writerows(["Rejected proposal", str(i), "", "", f"{why} [{os.path.basename(str(fn))}]"] for fn, i, why in rejected)
    if a.cache:
        today = time.strftime("%Y-%m-%d")
        for it in items:
            if it["folder"].startswith(review):
                continue
            k = url_key(it["url"])
            prev = cache["urls"].get(k)
            if prev and prev.get("source") == "user":
                continue
            cache["urls"][k] = {"folder": it["folder"], "source": "run", "date": today}
        save_cache(a.cache, cache)
    kinds = Counter(c for c, *_ in log)
    print(f"wrote {a.out}: {len(items)} links")
    print("changes: " + ", ".join(f"{k}={n}" for k, n in kinds.most_common()) + f"; links cleaned={cleaned}")
    print(f"rejected proposals: {len(rejected)} " + str(dict(Counter(r[2].split(':')[0] for r in rejected))))
    return 0


# ----------------------------------------------------------------------------
# verify
# ----------------------------------------------------------------------------

def cmd_verify(a):
    src, _, _ = parse(a.original)
    out, ofolders, bal = parse(a.output)
    zones = default_zones(ofolders)
    have = {url_key(it["url"]) for it in out}
    missing = [it for it in src if url_key(it["url"]) not in have]
    for extra in a.merged:
        missing += [it for it in parse(extra)[0] if url_key(it["url"]) not in have]
    live = [it for it in out if not it["folder"].startswith(a.review_folder)]
    left = clusters(live, zones)
    empties = [f for f in ofolders if not any(it["folder"] == f or it["folder"].startswith(f + SEP) for it in out)]
    icons_in, icons_out = sum("icon" in it["attrs"] for it in src), sum("icon" in it["attrs"] for it in out)
    ok = not missing and bal == 0 and not left and not empties
    print(f"original links: {len(src)}  output links: {len(out)}  folders: {len(ofolders)}")
    print(f"original links missing from output: {len(missing)}")
    for it in missing[:15]:
        print(f"  MISSING [{it['folder']}] {it['title'][:70]} {it['url'][:80]}")
    print(f"folder nesting balanced: {bal == 0}  empty folders: {len(empties)}  duplicates left outside review folder: {sum(len(g) - 1 for g in left)}")
    print(f"icons: {icons_in} in, {icons_out} out  empty titles: {sum(1 for it in out if not it['title'])}")
    print("RESULT: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


# ----------------------------------------------------------------------------
# checklinks (optional; needs unrestricted network)
# ----------------------------------------------------------------------------

def classify_status(code, error=""):
    """Conservative: only a clear 'gone' answer counts as dead. Blocks and timeouts are unknown."""
    if error:
        e = error.lower()
        if "name or service not known" in e or "nodename nor servname" in e or "getaddrinfo failed" in e or "no address associated" in e:
            return "dead-domain"
        return "unknown"
    if code in (404, 410):
        return "dead"
    if code in (401, 403, 405, 406, 429, 451, 999) or code >= 500:
        return "blocked-or-busy"
    if 200 <= code < 400:
        return "ok"
    return "unknown"


def cmd_checklinks(a):
    import concurrent.futures
    import threading
    import urllib.error
    import urllib.request

    items, _, _ = parse(a.export)
    todo = [it for it in items if it["url"].lower().startswith("http")]
    if a.folder:
        todo = [it for it in todo if under(it["folder"], a.folder)]
    if a.limit:
        todo = todo[:a.limit]
    locks, last = defaultdict(threading.Lock), defaultdict(float)
    ua = {"User-Agent": "Mozilla/5.0 (bookmark link check; personal use)", "Accept": "text/html,*/*;q=0.8"}

    def fetch(url, method):
        req = urllib.request.Request(url, method=method, headers=ua)
        with urllib.request.urlopen(req, timeout=a.timeout) as r:
            return r.status, r.geturl()

    def check(it):
        h = site(it["url"])
        with locks[h]:  # one request per host at a time, spaced out
            wait = a.delay - (time.time() - last[h])
            if wait > 0:
                time.sleep(wait)
            code, final, err = 0, "", ""
            for method in ("HEAD", "GET"):
                try:
                    code, final = fetch(it["url"], method)
                    err = ""
                    break
                except urllib.error.HTTPError as e:
                    code, err = e.code, ""
                    if method == "HEAD" and code in (403, 405, 501, 400, 404):
                        continue  # many servers mishandle HEAD; confirm with GET
                    break
                except Exception as e:  # noqa: BLE001 - network errors come in many types
                    code, err = 0, str(getattr(e, "reason", e))
            last[h] = time.time()
        status = classify_status(code, err)
        moved = final if final and url_key(final) != url_key(it["url"]) else ""
        return [status, code or "", it["folder"], it["title"][:120], it["url"], moved, err[:120]]

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
        for n, row in enumerate(ex.map(check, todo), 1):
            rows.append(row)
            if n % 200 == 0:
                print(f"  checked {n}/{len(todo)}", file=sys.stderr)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Status", "HTTP code", "Folder", "Bookmark", "URL", "Redirects to", "Error"])
        w.writerows(sorted(rows, key=lambda r: (r[0] == "ok", r[0])))
    print(dict(Counter(r[0] for r in rows)))
    print("Only 'dead' and 'dead-domain' are candidates for removal. Re-run on another day before removing anything.")
    return 0


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    zone = dict(action="append", default=[], help="top-level folder fenced as a zone (default: the bookmarks toolbar)")
    lock = dict(action="append", default=[], help="folder whose links never move (hand-curated); repeatable")

    p = sub.add_parser("profile"); p.add_argument("export"); p.add_argument("--out"); p.add_argument("--zone", **zone)
    p.set_defaults(fn=cmd_profile)

    p = sub.add_parser("batches"); p.add_argument("export"); p.add_argument("--out", required=True)
    p.add_argument("--scope", choices=["new", "all", "catchall"], default="new",
                   help="new: links with no cached decision (everything on a first run); all: ignore cache; catchall: only Misc-type folders")
    p.add_argument("--cache"); p.add_argument("--size", type=int, default=1500)
    p.add_argument("--zone", **zone); p.add_argument("--lock", **lock)
    p.set_defaults(fn=cmd_batches)

    p = sub.add_parser("pin"); p.add_argument("--cache", required=True); p.add_argument("--folder", required=True)
    p.add_argument("--url"); p.add_argument("--host")
    p.set_defaults(fn=cmd_pin)

    p = sub.add_parser("build"); p.add_argument("export"); p.add_argument("--out", required=True)
    p.add_argument("--moves", action="append", default=[], help="JSON file, glob or directory of agent move files")
    p.add_argument("--merge", action="append", default=[], help='other export to merge: "file.html=>Parent / Folder"')
    p.add_argument("--rename", action="append", default=[], help='"Old / Path=>New / Path"')
    p.add_argument("--cache"); p.add_argument("--log")
    p.add_argument("--clean-urls", action="store_true", help="shorten Amazon links and strip tracking parameters")
    p.add_argument("--review-folder", default=REVIEW_DEFAULT)
    p.add_argument("--min-new-folder", type=int, default=3)
    p.add_argument("--zone", **zone); p.add_argument("--lock", **lock)
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("verify"); p.add_argument("original"); p.add_argument("output")
    p.add_argument("--merged", action="append", default=[], help="merged export whose links must also be present")
    p.add_argument("--review-folder", default=REVIEW_DEFAULT)
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("checklinks"); p.add_argument("export"); p.add_argument("--out", required=True)
    p.add_argument("--folder", action="append", default=[]); p.add_argument("--limit", type=int, default=0)
    p.add_argument("--workers", type=int, default=16); p.add_argument("--delay", type=float, default=1.0)
    p.add_argument("--timeout", type=float, default=15)
    p.set_defaults(fn=cmd_checklinks)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
