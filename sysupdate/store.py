"""SQLite store (posts.db): post history, duplicate detection, used sources, run log.

The duplicate engine is carried over from the old post_database.py (multi-signal title similarity
with synonyms, IDF weighting and KB/version matching). The schema is migrated in place; every
existing row is kept.
"""

import hashlib
import json
import math
import re
import shutil
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

SYNONYMS = {
    "win11": "windows 11", "win10": "windows 10", "ms": "microsoft", "msft": "microsoft",
    "google chrome": "chrome", "chromium": "chrome", "mozilla firefox": "firefox",
    "ios": "iphone", "ipados": "ipad", "macos": "mac", "macbook": "mac", "aosp": "android",
    "geforce": "nvidia", "radeon": "amd", "gpu": "graphics", "cpu": "processor",
    "kb": "update", "cumulative": "update", "patch": "update",
    "cve": "vulnerability", "exploit": "vulnerability",
    "samsung galaxy": "galaxy", "pixel": "google pixel", "copilot": "microsoft copilot",
}

STOP_WORDS = frozenset("""
the a an is are was were be been being have has had do does did will would shall should may might
must can could i you he she it we they me him her us my your his its our their this that these those
in on at to for of with by from up about into through during before after and but or nor not so yet
both either what which who whom how when where why all each every any few more most other some such
no only own same than too very update updates new latest released release now available get here
everything need know complete guide full today just fix fixes fixed 2024 2025 2026 2027
""".split())

ADD_COLUMNS = {
    "article_type": "TEXT", "focus_keyword": "TEXT", "sources": "TEXT", "gate_passed": "INTEGER",
    "gate_reasons": "TEXT", "wp_status": "TEXT", "wp_slug": "TEXT", "run_id": "TEXT",
    "post_images": "TEXT", "region": "TEXT DEFAULT 'both'",
}


def _identifiers(text: str) -> set:
    t = text.lower()
    return set(re.findall(r"0x[0-9a-f]{6,8}|kb\d{6,8}|cve-\d{4}-\d{4,7}|\b(?:error|code)\s+\d{2,5}\b|"
                          r"err_[a-z_]+|sec_error_[a-z_]+|status_[a-z_]+", t))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    DUPLICATE_THRESHOLD = 0.50

    def __init__(self, path: Path):
        self.path = Path(path)
        first_migration = self.path.exists() and not self._has_column("posts", "gate_passed")
        if first_migration:
            backup = self.path.with_suffix(".db.bak")
            if not backup.exists():
                shutil.copy2(self.path, backup)
        self._migrate()
        self._idf = None

    # ------------------------------------------------------------------ schema

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _has_column(self, table, column) -> bool:
        with sqlite3.connect(self.path) as c:
            try:
                return column in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            except sqlite3.Error:
                return False

    def _migrate(self):
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT UNIQUE NOT NULL, slug TEXT UNIQUE NOT NULL,
                primary_keyword TEXT NOT NULL, category TEXT, word_count INTEGER, seo_score INTEGER,
                eeat_score INTEGER, status TEXT DEFAULT 'draft', wordpress_id INTEGER, wordpress_url TEXT,
                source TEXT DEFAULT 'ai', platform TEXT, research_data TEXT, created_at TEXT, published_at TEXT,
                updated_at TEXT)""")
            existing = {r[1] for r in c.execute("PRAGMA table_info(posts)")}
            for col, kind in ADD_COLUMNS.items():
                if col not in existing:
                    c.execute(f"ALTER TABLE posts ADD COLUMN {col} {kind}")
            c.execute("UPDATE posts SET region = 'both' WHERE region IS NULL")
            c.execute("""CREATE TABLE IF NOT EXISTS fingerprints (
                id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL, fingerprint TEXT UNIQUE NOT NULL,
                normalized_title TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
            c.execute("""CREATE TABLE IF NOT EXISTS used_sources (
                url TEXT PRIMARY KEY, post_id INTEGER, used_at TEXT)""")
            c.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, mode TEXT, started_at TEXT, finished_at TEXT, summary TEXT)""")
            c.execute("""CREATE TABLE IF NOT EXISTS web_stories (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, slug TEXT, category TEXT,
                meta_desc TEXT, status TEXT DEFAULT 'draft', wordpress_id INTEGER, wordpress_url TEXT,
                article_url TEXT, article_post_id INTEGER, featured_image_url TEXT, featured_image_id INTEGER,
                images TEXT, local_images TEXT, slide_count INTEGER DEFAULT 0, created_at TEXT,
                published_at TEXT, updated_at TEXT)""")
            for idx, col in (("idx_posts_title", "title"), ("idx_posts_slug", "slug"),
                             ("idx_posts_region", "region"), ("idx_posts_wpid", "wordpress_id")):
                c.execute(f"CREATE INDEX IF NOT EXISTS {idx} ON posts({col})")

    # ------------------------------------------------------------------ duplicate engine

    @staticmethod
    def normalize(title: str) -> str:
        text = title.lower().strip()
        for syn, canon in sorted(SYNONYMS.items(), key=lambda x: -len(x[0])):
            text = re.sub(rf"\b{re.escape(syn)}\b", canon, text)
        text = re.sub(r"[^\w\s]", " ", text)
        return " ".join(w for w in text.split() if w not in STOP_WORDS and len(w) > 1)

    @staticmethod
    def _versions(text: str) -> set:
        found = set()
        for p in (r"kb\d{6,8}", r"cve-\d{4}-\d{4,7}", r"0x[0-9a-f]{6,8}", r"v?\d+\.\d+(?:\.\d+)*",
                  r"build\s*\d+", r"android\s*\d+", r"ios\s*\d+", r"windows\s*\d+", r"chrome\s*\d+"):
            found.update(m.replace(" ", "") for m in re.findall(p, text.lower()))
        return found

    def _build_idf(self, titles):
        total = len(titles) + 1
        counts = Counter()
        for t in titles:
            counts.update(set(self.normalize(t).split()))
        return {w: math.log(total / (c + 1)) + 1.0 for w, c in counts.items()}

    def similarity(self, a: str, b: str, idf=None) -> float:
        na, nb = self.normalize(a), self.normalize(b)
        ta, tb = na.split(), nb.split()
        if not ta or not tb:
            return 0.0
        sa, sb = set(ta), set(tb)
        inter, union = sa & sb, sa | sb
        if idf:
            jaccard = sum(idf.get(w, 1) for w in inter) / max(1e-9, sum(idf.get(w, 1) for w in union))
        else:
            jaccard = len(inter) / len(union)
        sequence = SequenceMatcher(None, na, nb).ratio()
        bg = lambda t: {f"{t[i]}_{t[i+1]}" for i in range(len(t) - 1)} or set(t)
        ba, bb = bg(ta), bg(tb)
        bigram = len(ba & bb) / max(1, len(ba | bb))
        if idf:
            va = {w: ta.count(w) * idf.get(w, 1) for w in union}
            vb = {w: tb.count(w) * idf.get(w, 1) for w in union}
            dot = sum(va[w] * vb[w] for w in union)
            mag = math.sqrt(sum(v * v for v in va.values())) * math.sqrt(sum(v * v for v in vb.values()))
            cosine = dot / mag if mag else 0.0
        else:
            cosine = 0.0
        va_, vb_ = self._versions(a), self._versions(b)
        version = 1.0 if (va_ and vb_ and va_ & vb_) else 0.0
        combined = 0.30 * jaccard + 0.20 * sequence + 0.20 * bigram + 0.15 * cosine + 0.15 * version
        if len({w for w in inter if len(w) > 4}) >= 2 and version:
            combined = max(combined, 0.75)
        if jaccard >= 0.8 or sequence >= 0.85 or cosine >= 0.9:
            combined = max(combined, 0.70)
        # Different error codes / KB / CVE numbers are different articles, however similar the words.
        ida, idb = _identifiers(a), _identifiers(b)
        if ida and idb and not ida & idb:
            combined = min(combined, 0.30)
        return round(combined, 4)

    @staticmethod
    def _regions(region):
        return (region, "both", "general") if region in ("usa", "india") else None

    def find_duplicate(self, title: str, region: str = None, threshold: float = None, exclude_ids=()):
        """Return the closest existing post (dict) if it is a duplicate of `title`, else None."""
        if not title or len(title.strip()) < 5:
            return None
        threshold = threshold or self.DUPLICATE_THRESHOLD
        regions = self._regions(region)
        # posts deleted from WordPress no longer block a topic
        where, params = " WHERE COALESCE(status, '') != 'deleted'", ()
        if exclude_ids:
            where += f" AND id NOT IN ({','.join(str(int(i)) for i in exclude_ids)})"
        if regions:
            where += f" AND region IN ({','.join('?' * len(regions))})"
            params = regions
        with self._conn() as c:
            fp = hashlib.sha256(self.normalize(title).encode()).hexdigest()
            row = c.execute(
                "SELECT p.* FROM fingerprints f JOIN posts p ON p.id = f.post_id WHERE f.fingerprint = ?"
                " AND COALESCE(p.status, '') != 'deleted'"
                + (f" AND p.id NOT IN ({','.join(str(int(i)) for i in exclude_ids)})" if exclude_ids else "")
                + (f" AND p.region IN ({','.join('?' * len(regions))})" if regions else ""),
                (fp, *params)).fetchone()
            if row:
                return {**dict(row), "score": 1.0}
            rows = c.execute(f"SELECT * FROM posts{where}", params).fetchall()
        if not rows:
            return None
        if self._idf is None:
            self._idf = self._build_idf([r["title"] for r in rows])
        best, best_score = None, 0.0
        for r in rows:
            s = self.similarity(title, r["title"], self._idf)
            if s > best_score:
                best, best_score = r, s
        return {**dict(best), "score": best_score} if best is not None and best_score >= threshold else None

    # ------------------------------------------------------------------ posts

    def add_post(self, data: dict) -> int:
        """Insert a post. Returns the new id, or -1 if the title/slug already exists."""
        cols = ["title", "slug", "primary_keyword", "category", "word_count", "seo_score", "status",
                "source", "platform", "research_data", "created_at", "region", "article_type",
                "focus_keyword", "sources", "gate_passed", "gate_reasons", "run_id"]
        values = [data.get(k) for k in cols]
        values[cols.index("created_at")] = data.get("created_at") or now_iso()
        for k in ("research_data", "sources", "gate_reasons"):
            i = cols.index(k)
            if values[i] is not None and not isinstance(values[i], str):
                values[i] = json.dumps(values[i])
        try:
            with self._conn() as c:
                cur = c.execute(f"INSERT INTO posts ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                values)
                post_id = cur.lastrowid
                fp = hashlib.sha256(self.normalize(data["title"]).encode()).hexdigest()
                c.execute("INSERT OR IGNORE INTO fingerprints (post_id, fingerprint, normalized_title) "
                          "VALUES (?,?,?)", (post_id, fp, self.normalize(data["title"])))
            self._idf = None
            return post_id
        except sqlite3.IntegrityError:
            return -1

    def update_post(self, post_id: int, data: dict):
        allowed = {"wordpress_id", "wordpress_url", "status", "wp_status", "wp_slug", "published_at",
                   "post_images", "gate_passed", "gate_reasons", "seo_score", "word_count", "sources"}
        sets, params = [], []
        for k, v in data.items():
            if k in allowed:
                sets.append(f"{k} = ?")
                params.append(json.dumps(v) if isinstance(v, (list, dict)) else v)
        sets.append("updated_at = ?")
        params += [now_iso(), post_id]
        with self._conn() as c:
            c.execute(f"UPDATE posts SET {', '.join(sets)} WHERE id = ?", params)

    def get_post(self, post_id: int):
        with self._conn() as c:
            r = c.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        return dict(r) if r else None

    def find_by_focus_keyword(self, focus: str, region: str = None, exclude_wp_id: int = None):
        """A live or draft post that already targets this focus keyword (two posts on one keyword
        compete with each other in Google). Returns the post dict or None."""
        key = " ".join((focus or "").lower().split())
        if len(key) < 5:
            return None
        regions = self._regions(region)
        sql = ("SELECT * FROM posts WHERE LOWER(TRIM(focus_keyword)) = ? AND status IN ('published', 'draft')"
               " AND wordpress_id IS NOT NULL")
        params = [key]
        if exclude_wp_id:
            sql += " AND wordpress_id != ?"
            params.append(exclude_wp_id)
        if regions:
            sql += f" AND region IN ({','.join('?' * len(regions))})"
            params += regions
        with self._conn() as c:
            r = c.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone()
        return dict(r) if r else None

    def published_posts(self, older_than_days: int = 0, limit: int = 50):
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM posts WHERE status = 'published' AND wordpress_id IS NOT NULL "
                "AND COALESCE(updated_at, published_at, created_at) <= datetime('now', ?) "
                "ORDER BY COALESCE(updated_at, published_at, created_at) ASC LIMIT ?",
                (f"-{older_than_days} days", limit)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ sources & runs

    def source_used(self, url: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM used_sources WHERE url = ?", (url,)).fetchone() is not None

    def mark_sources(self, urls, post_id: int):
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO used_sources (url, post_id, used_at) VALUES (?,?,?)",
                          [(u, post_id, now_iso()) for u in urls])

    def record_run(self, run_id: str, mode: str, started: str, summary: dict):
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO runs (id, mode, started_at, finished_at, summary) "
                      "VALUES (?,?,?,?,?)", (run_id, mode, started, now_iso(), json.dumps(summary)))

    def add_webstory(self, data: dict):
        cols = ["title", "slug", "category", "meta_desc", "status", "wordpress_id", "wordpress_url",
                "article_url", "article_post_id", "featured_image_url", "featured_image_id", "images",
                "slide_count", "created_at"]
        vals = [json.dumps(data.get(k)) if k == "images" else data.get(k) for k in cols]
        vals[-1] = now_iso()
        with self._conn() as c:
            c.execute(f"INSERT INTO web_stories ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)

    def stats(self) -> dict:
        with self._conn() as c:
            q = lambda sql: c.execute(sql).fetchall()
            last = c.execute("SELECT * FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
            return {
                "by_status": dict(q("SELECT status, COUNT(*) FROM posts GROUP BY status")),
                "by_type": dict(q("SELECT COALESCE(article_type,'(old)'), COUNT(*) FROM posts "
                                  "WHERE status != 'blocked' GROUP BY 1")),
                "by_region": dict(q("SELECT COALESCE(region,'both'), COUNT(*) FROM posts GROUP BY 1")),
                "web_stories": c.execute("SELECT COUNT(*) FROM web_stories").fetchone()[0],
                "last_run": dict(last) if last else None,
            }
