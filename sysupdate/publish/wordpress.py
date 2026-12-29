"""WordPress REST client: posts, media, tags, search, Rank Math meta."""

import contextlib
import errno
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
import urllib3.util.connection as urllib3_conn
from urllib3.util.retry import Retry

from .. import log


class WordPressError(Exception):
    pass


_GAI_LOCK = threading.Lock()


def _is_ipv6_unreachable(exc: BaseException) -> bool:
    """Return True when a connection error indicates an IPv6/network-unreachable route."""
    text = str(exc).lower()
    if "network is unreachable" in text or "errno 101" in text or "enetunreach" in text:
        return True
    cur: BaseException | None = exc
    while cur is not None:
        if getattr(cur, "errno", None) in (errno.ENETUNREACH, errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


@contextlib.contextmanager
def _ipv4_only():
    """Temporarily restrict urllib3 DNS resolution to IPv4 (AF_INET) without global side effects."""
    with _GAI_LOCK:
        orig_family = urllib3_conn.allowed_gai_family
        urllib3_conn.allowed_gai_family = lambda: socket.AF_INET
        try:
            yield
        finally:
            urllib3_conn.allowed_gai_family = orig_family


def _build_session(user: str, app_password: str) -> requests.Session:
    session = requests.Session()
    session.auth = (user, app_password)
    session.headers.update({"Accept": "application/json", "User-Agent": "SystemUpdate-Publisher/2.0"})
    retry = Retry(
        total=3,
        connect=3,
        read=2,
        status=3,
        backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class WordPress:
    def __init__(self, cfg):
        cfg.require_wordpress()
        self.cfg = cfg
        self.api = cfg.api_url
        self.session = _build_session(cfg.wp_user, cfg.wp_app_password)
        self._force_ipv4 = False
        self.log = log.get()

    # ------------------------------------------------------------------ basics

    def _send(self, method: str, url: str, **kw):
        timeout = kw.pop("timeout", 60)
        if self._force_ipv4:
            with _ipv4_only():
                return self.session.request(method, url, timeout=timeout, **kw)
        return self.session.request(method, url, timeout=timeout, **kw)

    def _req(self, method, path, **kw):
        url = path if path.startswith("http") else f"{self.api}/{path.lstrip('/')}"
        upper_method = method.upper()
        max_attempts = 1 if "files" in kw else 3
        last_exc: requests.RequestException | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                r = self._send(method, url, **kw)
                break
            except requests.RequestException as exc:
                last_exc = exc
                if _is_ipv6_unreachable(exc) and not self._force_ipv4:
                    self._force_ipv4 = True
                    self.log.info("    WordPress IPv6 unreachable; switching session to IPv4 fallback.")
                is_connect_err = isinstance(
                    exc, (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError)
                ) and getattr(exc, "response", None) is None
                can_retry = upper_method in ("GET", "HEAD", "OPTIONS") or is_connect_err
                if attempt >= max_attempts or not can_retry:
                    raise
                time.sleep(min(4.0, 1.0 * attempt))
        else:  # pragma: no cover
            assert last_exc is not None
            raise last_exc
        if r.status_code >= 400:
            raise WordPressError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def whoami(self) -> dict:
        return self._req("GET", "users/me", params={"context": "edit"})

    # ------------------------------------------------------------------ posts

    def create_post(self, payload: dict) -> dict:
        return self._req("POST", "posts", json=payload)

    def update_post(self, post_id: int, payload: dict) -> dict:
        return self._req("POST", f"posts/{post_id}", json=payload)

    def get_post(self, post_id: int, edit: bool = False) -> dict:
        return self._req("GET", f"posts/{post_id}", params={"context": "edit"} if edit else None)

    def search_posts(self, query: str, per_page: int = 10, status: str = "publish"):
        try:
            return self._req("GET", "posts", params={"search": query, "per_page": per_page, "status": status,
                                                     "_fields": "id,link,title,status"})
        except WordPressError:
            return []

    def iter_posts(self, status: str = "publish", fields: str = "id,link,title,excerpt,content,meta,date",
                   limit: int = 0):
        """Yield posts with edit context (raw title/content, registered meta), newest first."""
        page, seen = 1, 0
        while True:
            try:
                batch = self._req("GET", "posts", params={"status": status, "per_page": 50, "page": page,
                                                          "context": "edit", "_fields": fields,
                                                          "orderby": "date", "order": "desc"}, timeout=120)
            except WordPressError as e:
                if "rest_post_invalid_page_number" in str(e):
                    return
                raise
            if not batch:
                return
            for post in batch:
                yield post
                seen += 1
                if limit and seen >= limit:
                    return
            page += 1

    # ------------------------------------------------------------------ taxonomy

    def tag_ids(self, names):
        ids = []
        for name in names:
            name = name.strip()
            if not name:
                continue
            try:
                found = self._req("GET", "tags", params={"search": name, "per_page": 20, "_fields": "id,name"})
                match = next((t["id"] for t in found if t["name"].lower() == name.lower()), None)
                if match is None:
                    match = self._req("POST", "tags", json={"name": name})["id"]
                ids.append(match)
            except WordPressError as e:
                if "term_exists" in str(e):
                    try:
                        import json as _json
                        ids.append(_json.loads(str(e).split(": ", 1)[1])["data"]["term_id"])
                    except Exception:
                        pass
                else:
                    self.log.info(f"    Tag '{name}' skipped: {e}")
        return ids

    # ------------------------------------------------------------------ media

    def upload_media(self, path: str, alt: str, title: str = "", caption: str = "") -> dict:
        path = Path(path)
        upload_path, tmp = _resized_copy(path)
        mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                ".webp": "image/webp"}.get(upload_path.suffix.lower(), "application/octet-stream")
        form_data = {"title": title or alt, "alt_text": alt}
        if caption:
            form_data["caption"] = caption
        try:
            for attempt in (1, 2):
                try:
                    with open(upload_path, "rb") as fh:
                        media = self._req("POST", "media", timeout=180,
                                          files={"file": (path.name, fh, mime)},
                                          data=form_data)
                    break
                except requests.RequestException as exc:
                    if _is_ipv6_unreachable(exc) and not self._force_ipv4:
                        self._force_ipv4 = True
                    if attempt == 2 or not isinstance(
                        exc, (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError)
                    ):
                        raise
                    time.sleep(1.5)
        finally:
            if tmp:
                os.remove(upload_path)
        return {"id": media["id"], "url": media.get("source_url", ""), "alt": alt}

    # ------------------------------------------------------------------ Rank Math

    def set_rank_math(self, post_id: int, title: str, description: str, focus_keyword: str) -> bool:
        """Write SEO meta through Rank Math's headless REST route. Returns True on success."""
        try:
            self._req("POST", f"{self.cfg.site_url}/wp-json/rankmath/v1/updateMeta", json={
                "objectID": post_id, "objectType": "post",
                "meta": {"rank_math_title": title, "rank_math_description": description,
                         "rank_math_focus_keyword": focus_keyword},
            })
            return True
        except WordPressError as e:
            self.log.info(f"    Rank Math meta not saved ({str(e)[:140]}). "
                          "Enable Rank Math > General Settings > Others > Headless CMS Support.")
            return False


def _resized_copy(path: Path, max_width: int = 1600):
    """Return (path_to_upload, is_temp). Large images are resized into a temp file of the same type."""
    try:
        from PIL import Image
        with Image.open(path) as img:
            if img.width <= max_width:
                return path, False
            ratio = max_width / img.width
            resized = img.resize((max_width, int(img.height * ratio)))
            fd, tmp = tempfile.mkstemp(suffix=path.suffix)
            os.close(fd)
            fmt = "JPEG" if path.suffix.lower() in (".jpg", ".jpeg") else "PNG"
            if fmt == "JPEG" and resized.mode != "RGB":
                resized = resized.convert("RGB")
            resized.save(tmp, fmt, optimize=True, **({"quality": 88} if fmt == "JPEG" else {}))
            return Path(tmp), True
    except Exception:
        return path, False
