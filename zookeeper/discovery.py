"""Find camera references without executing page scripts."""
import re
from html import unescape
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


def camera_redirect(parts):
    return (parts.hostname in ("camstreamer.com", "www.camstreamer.com")
            and re.fullmatch(r"/(?:redirect|embed)/[A-Za-z0-9_-]+/?", parts.path))


def source_for(url):
    parts = urlsplit(url)
    if camera_redirect(parts):
        return "youtube"
    host = parts.hostname or ""
    for domain in ("youtube.com", "youtube-nocookie.com", "youtu.be", "ozolio.com"):
        if host == domain or host.endswith("." + domain):
            return "ozolio" if domain == "ozolio.com" else "youtube"
    if parts.path.lower().endswith(".m3u8"):
        return "hls"
    return ""


def camera(url, page, title=""):
    parts = urlsplit(url)
    source = source_for(url)
    if not source or parts.scheme not in ("http", "https") or not parts.hostname:
        return
    query = parse_qs(parts.query)
    item = dict(source=source, url=url, name=title.strip()[:100])
    if source == "youtube":
        path = parts.path.strip("/")
        if camera_redirect(parts):
            # Preserve the camera link across broadcast changes. yt-dlp follows it at tune time.
            item["url"] = parts._replace(path=parts.path.replace("/embed/", "/redirect/")).geturl()
        elif path == "embed/live_stream" and query.get("channel"):
            item["url"] = "https://www.youtube.com/channel/" + query["channel"][0] + "/live"
        elif path.startswith(("embed/", "live/")) or parts.hostname == "youtu.be":
            item["url"] = "https://www.youtube.com/watch?v=" + path.split("/")[-1]
        elif not (query.get("v") or path.endswith("/live")):
            return
    if source == "ozolio":
        oid = query.get("oid", [""])[0]
        if oid.startswith(("CID_", "EMB_")):
            item.update(url=page, object=oid)
        elif not parts.path.startswith("/explore/"):
            return
    return item


def camera_title(tag):
    title = tag.get("title") or tag.get("aria-label") or ""
    if title.strip().casefold() not in ("", "ozolio media player", "youtube video player"):
        return title

    headings = ["h1", "h2", "h3", "h4", "h5"]
    # Some camera cards (Toledo Zoo) put the heading after the player.
    # Never borrow a following heading from a neighbouring camera.
    if tag.name == "iframe":
        for container in tag.parents:
            if container.name in ("body", "main", "article", "html"):
                break
            if len(container.find_all("iframe", limit=2)) > 1:
                break
            nearby = container.find_all(headings, limit=2)
            if len(nearby) == 1:
                return nearby[0].get_text(" ", strip=True)
    heading = tag.find_previous(headings)
    return heading.get_text(" ", strip=True) if heading else ""


def parse_page(page, html):
    found = {}
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["iframe", "video", "source", "a", "script", "embed"]):
        links = [tag.get(key, "") for key in ("src", "data-src", "href", "data-url")]
        if tag.name == "script":
            script = unescape(tag.get_text().replace(r"\/", "/"))
            links += re.findall(r"""["']([^"'\s]+?\.m3u8(?:\?[^"'\s]*)?|(?:https?:)?//[^"'\s]+)["']""", script, re.I)
            for oid in re.findall(r"""["']?(?:object|oid)["']?\s*:\s*["']((?:EMB|CID)_[\w-]+)["']""", script):
                links.append("https://relay.ozolio.com/?oid=" + oid)
        for link in filter(None, links):
            try:
                item = camera(urljoin(page, link), page)
            except ValueError:
                continue
            if item:
                key = item.get("object", item["url"])
                if key not in found or not found[key]["name"]:
                    item["name"] = camera_title(tag).strip()[:100]
                    found[key] = item
    return list(found.values())


def fetch(url, limit):
    with requests.get(url, timeout=(5, 8), stream=True) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("Response too large")
        return response.url, bytes(data)


def discover(url):
    direct = camera(url, url)
    if direct:
        return [direct]
    page, data = fetch(url, 3_000_000)
    return parse_page(page, data.decode("utf-8", "replace"))
