#!/usr/bin/env python3
"""Smoke-test generated routes, assets, and source-key redaction."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
BASE = ""


class TextExtractor(HTMLParser):
    def __init__(self, content_only=False):
        super().__init__(convert_charrefs=True)
        self.content_only = content_only
        self.started = not content_only
        self.depth = 0
        self.blocked = False
        self.parts = []
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in {"script", "style"}:
            self.blocked = True
            return
        if self.content_only and not self.started and tag == "div" and "content-body" in (values.get("class") or "").split():
            self.started = True
            self.depth = 1
            return
        if self.content_only and self.started:
            if tag not in {"img", "br", "hr", "source"}:
                self.depth += 1
    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.blocked = False
            return
        if self.content_only and self.started and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self.started = False
    def handle_data(self, data):
        if not self.blocked and (self.started or not self.content_only):
            self.parts.append(data)
    def text(self):
        return " ".join(" ".join(self.parts).split())


class RefParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        for key in ("href", "src", "poster"):
            if values.get(key):
                self.refs.append(values[key])


class NavParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_desktop_nav = False
        self.group = None
        self.capture = None
        self.groups = []
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "nav" and "desktop-nav" in classes:
            self.in_desktop_nav = True
        elif self.in_desktop_nav and tag == "details":
            self.group = {"label": "", "links": []}
            self.groups.append(self.group)
        elif self.group is not None and tag == "summary":
            self.capture = "label"
        elif self.group is not None and tag == "a":
            self.group["links"].append("")
            self.capture = "link"
    def handle_endtag(self, tag):
        if tag in {"summary", "a"}:
            self.capture = None
        elif tag == "details":
            self.group = None
        elif tag == "nav":
            self.in_desktop_nav = False
    def handle_data(self, data):
        if self.group is None or self.capture is None:
            return
        if self.capture == "label":
            self.group["label"] += data
        else:
            self.group["links"][-1] += data


def file_for_url(value: str) -> Path | None:
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        return None
    path = unquote(parsed.path)
    if BASE:
        if path == BASE:
            path = "/"
        elif path.startswith(BASE + "/"):
            path = path[len(BASE):]
        else:
            return None
    if path.endswith("/") or not Path(path).suffix:
        return DOCS / path.strip("/") / "index.html" if path.strip("/") else DOCS / "index.html"
    return DOCS / path.lstrip("/")


def main():
    data = json.loads((ROOT / "content" / "wordpress-export.json").read_text(encoding="utf-8"))
    expected = {x["path"] for x in data["pages"] + data["posts"]}
    article_paths = sorted((ROOT / "content").glob("*-article.json"))
    article_records = [json.loads(path.read_text(encoding="utf-8")) for path in article_paths]
    published_articles = [article for article in article_records if article.get("status") == "published"]
    editorial_paths = [article["path"] for article in article_records]
    preview_paths = {article["path"] for article in article_records if article.get("status") == "preview"}
    indexed_expected = expected - preview_paths
    expected.update(editorial_paths)
    missing_routes = [p for p in sorted(expected) if not (DOCS / p.strip("/") / "index.html").is_file()]
    public_post_slugs = {article.get("slug") for article in published_articles}
    data["posts"] = [p for p in data["posts"] if p.get("slug") not in public_post_slugs]
    public_records = data["pages"] + data["posts"] + published_articles
    missing_content = []
    for record in public_records:
        source_parser = TextExtractor()
        source_parser.feed(record.get("content_html", ""))
        source_text = source_parser.text()
        output_path = DOCS / record["path"].strip("/") / "index.html"
        rendered_parser = TextExtractor(content_only=True)
        rendered_parser.feed(output_path.read_text(encoding="utf-8"))
        rendered_text = rendered_parser.text().replace("Kartenmodul der Originalseite hier wieder einbinden", "").replace("Bild der Originalseite ist nicht verfügbar", "")
        rendered_text = " ".join(rendered_text.split())
        if source_text and source_text not in rendered_text:
            missing_content.append({"path": record["path"], "source_sample": source_text[:100], "rendered_sample": rendered_text[:100]})
    html_files = list(DOCS.rglob("*.html"))
    analytics_snippet = "<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{\"token\": \"32126d2761b747b98820b8e23abaa5e7\"}'></script><!-- End Cloudflare Web Analytics -->"
    analytics_missing = []
    for page in html_files:
        rendered = page.read_text(encoding="utf-8")
        if rendered.count(analytics_snippet) != 1 or rendered.index(analytics_snippet) > rendered.index("</body>"):
            analytics_missing.append(page.relative_to(DOCS).as_posix())
    missing_local = []
    duplicate_menu_entries = []
    for page in html_files:
        parser = RefParser()
        parser.feed(page.read_text(encoding="utf-8"))
        nav_parser = NavParser()
        nav_parser.feed(page.read_text(encoding="utf-8"))
        for group in nav_parser.groups:
            if group["label"].strip() in {link.strip() for link in group["links"]}:
                duplicate_menu_entries.append({"page": page.relative_to(DOCS).as_posix(), "label": group["label"].strip()})
        for ref in parser.refs:
            local = file_for_url(ref)
            if local and not local.is_file():
                missing_local.append((page.relative_to(DOCS).as_posix(), ref))
    text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in html_files)
    home_html = (DOCS / "index.html").read_text(encoding="utf-8")
    paper_icon_path = DOCS / "assets" / "bergstrasse-icon-v1-salbei-paper.svg"
    pine_icon_path = DOCS / "assets" / "bergstrasse-icon-v1-salbei-pine.svg"
    paper_logo_path = DOCS / "assets" / "bergstrasse-logo-v1-salbei-paper.svg"
    pine_logo_path = DOCS / "assets" / "bergstrasse-logo-v1-salbei-pine.svg"
    original_image_url = "https://harsche.com/wp-content/uploads/2023/01/cropped-iStock-1353080098-e1672999846998-1-e1673000401406.jpg"
    original_image_path = data["media"].get(original_image_url, "")
    expected_home_image = ((BASE + "/" + original_image_path.lstrip("/")) if BASE else ("/" + original_image_path.lstrip("/"))) if original_image_path else ""
    article_paths = sorted((ROOT / "content").glob("*-article.json"))
    article_records = [json.loads(path.read_text(encoding="utf-8")) for path in article_paths]
    published_articles = [article for article in article_records if article.get("status") == "published"]
    public_post_slugs = {article.get("slug") for article in published_articles}
    data["posts"] = [p for p in data["posts"] if p.get("slug") not in public_post_slugs]
    search_data = json.loads((DOCS / "assets" / "search-index.json").read_text(encoding="utf-8"))
    indexed_expected = expected - preview_paths
    carbon_page = (DOCS / "aufruestung-des-rose-backroad-mit-carbonfelgen" / "index.html").read_text(encoding="utf-8")
    rose_page = (DOCS / "rose-new-bike-day" / "index.html").read_text(encoding="utf-8")
    privacy_page = (DOCS / "datenschutzerklaerung" / "index.html").read_text(encoding="utf-8")
    remark42_post_pages = [
        (post, (DOCS / post["path"].strip("/") / "index.html").read_text(encoding="utf-8"))
        for post in data["posts"]
    ]
    remark42_page_pages = [
        (page, (DOCS / page["path"].strip("/") / "index.html").read_text(encoding="utf-8"))
        for page in data["pages"]
    ]
    strava_map_tags = re.findall(r'<img\b(?=[^>]*class="strava-map")[^>]*>', home_html)
    html_without_strava_map_tags = re.sub(r'<img\b(?=[^>]*class="strava-map")[^>]*>', "", text)
    recovered_media_markers = [
        "Video-Project-40.mp4", "Unbenanntes-Video-8.mp4", "Unbenanntes-Video-9.mp4",
        "Unbenanntes-Video-10.mp4", "Unbenanntes-Video-37.mp4",
        "20240804_180928-1024x576.jpg", "20240804_180937-1024x576.jpg",
        "20240804_180944-1024x576.jpg", "20240805_193256-576x1024.jpg",
        "20240805_193306-1024x576.jpg", "20240805_193325-1024x576.jpg",
        "20250109_111511-1-420x1024.jpg", "20250113_184336-419x1024.jpg",
        "20250216_171137-1024x419.jpg", "20250216_171506-419x1024.jpg",
        "Screenshot-2025-02-16-183959.png",
    ]
    recovered_media_keys = [url for url in data["media"] if any(marker in url for marker in recovered_media_markers)]
    missing_recovered_media = [url for url in recovered_media_keys if not (DOCS / data["media"][url]).is_file()]
    external_wordpress_media = re.findall(r'(?:src|poster)="(https?://(?:harsche\.com|www\.harsche\.com|i[012]\.wp\.com)/[^\"]*wp-content/uploads/[^\"]+)"', text)
    video_sources = re.findall(r'<video\b[^>]*\bsrc="([^\"]+)"', text)
    local_video_sources = [src for src in video_sources if src.startswith(BASE + "/assets/wp-media/") and (local_path := file_for_url(src)) is not None and local_path.is_file()]
    product_widget_present = any(
        "Der ultimative Powerriegel:" in page.read_text(encoding="utf-8")
        or "eb6141d4ecbde6f24662.jpg" in page.read_text(encoding="utf-8")
        or "baea8df56e338a263190.jpeg" in page.read_text(encoding="utf-8")
        for page in html_files
    )
    strava_embed_src = "https://www.strava.com/athletes/500308/latest-rides/b12910bb2fadb69d01036aac890778836d05b2e8"
    sidebar_pages = [page.read_text(encoding="utf-8") for page in html_files if 'class="sidebar"' in page.read_text(encoding="utf-8")]
    has_profile_embed = lambda page: page.count(f'src="{strava_embed_src}"') == 1 and 'title="Guenter H – aktuelle Aktivitäten auf Strava"' in page
    legacy_strava_widgets_present = any(marker in text for marker in ('class="strava-brand"', 'class="activity-list"', 'class="strava-map-link"', 'class="strava-map"', 'Meine letzten Ausfahrten', 'Letzte Aktivität auf der Karte'))
    results = {
        "strava_profile_embed_on_all_sidebar_routes": bool(sidebar_pages) and all(has_profile_embed(page) for page in sidebar_pages),
        "strava_embed_has_accessible_profile_fallback": all('href="https://www.strava.com/athletes/500308"' in page for page in sidebar_pages),
        "strava_embed_loads_without_an_extra_button": all('<iframe class="strava-profile-embed"' in page for page in sidebar_pages),
        "strava_notice_names_provider_and_direct_load": all('Deine persönlichen Aktivitäten werden direkt von Strava geladen.' in page for page in sidebar_pages),
        "legacy_strava_activity_and_map_widgets_removed": not legacy_strava_widgets_present,
        "strava_profile_link_fallback_present": 'href="https://www.strava.com/athletes/500308"' in home_html,
        "unwanted_powerbar_widget_absent": not product_widget_present,
        "google_ads_txt_present_and_correct": (DOCS / "ads.txt").is_file() and (DOCS / "ads.txt").read_text(encoding="utf-8").splitlines() == ["google.com, pub-6223604626427195, DIRECT, f08c47fec0942fa0"],
        "remark42_consent_box_on_every_post": bool(remark42_post_pages) and all('class="remark42-consent"' in page and '▶ Kommentare laden' in page and 'Mit Klick auf „Kommentare laden“ willigen Sie ein, dass das Kommentar-Widget geladen wird.' in page for _, page in remark42_post_pages),
        "remark42_moderation_notice_is_accurate": all('Neue Kommentare können öffentlich sichtbar werden. Administratoren können unangemessene Kommentare nachträglich löschen.' in page and 'Kommentare erscheinen erst nach manueller Freischaltung (Moderation).' not in page for _, page in remark42_post_pages),
        "remark42_mount_target_matches_embed": all('id="remark42"' in page and 'data-remark42-site-id="remark42"' in page and 'aria-controls="remark42"' in page for _, page in remark42_post_pages),
        "remark42_embed_deferred_until_click": all('addEventListener("click"' in page and 'script.src = `${REMARK42_HOST}/web/embed.mjs`' in page and not re.search(r'<script\\b[^>]*\\bsrc="https://remark42\\.cycling\\.harsche\\.com/web/embed\\.mjs"', page) for _, page in remark42_post_pages),
        "remark42_widget_absent_from_non_posts": all('class="remark42-consent"' not in page for _, page in remark42_page_pages),
        "source_pages": len(data["pages"]),
        "source_posts": len(data["posts"]),
        "source_urls_generated": len(expected),
        "html_files": len(html_files),
        "cloudflare_web_analytics_on_every_route_once_before_body_end": not analytics_missing,
        "cloudflare_web_analytics_missing_routes": analytics_missing[:20],
        "search_records": len(search_data),
        "category_archives": sum(1 for c in data["categories"] if (DOCS / "category" / c["slug"] / "index.html").is_file()),
        "missing_source_routes": missing_routes,
        "content_text_missing": missing_content[:10],
        "content_text_missing_count": len(missing_content),
        "missing_local_references": missing_local[:25],
        "missing_local_reference_count": len(missing_local),
        "duplicate_menu_entries": duplicate_menu_entries[:25],
        "duplicate_menu_entry_count": len(duplicate_menu_entries),
        "google_key_marker_outside_strava_map_html": "AIza" in html_without_strava_map_tags,
        "privacy_discloses_google_map": "Google Maps Static API" in privacy_page and "maps.googleapis.com" in privacy_page,
        "privacy_discloses_strava_profile_feed": all(term in privacy_page for term in ("Strava-Profil-Aktivitätsfeed", "strava.com/athletes/500308/latest-rides/", "IP-Adresse", "Strava Ireland Limited", "https://www.strava.com/legal/privacy")),
        "hero_image_exists": (DOCS / "assets" / "bergstrasse-cycling.png").is_file(),
        "homepage_original_image_used": bool(expected_home_image and expected_home_image in home_html),
        "carbon_tile_uses_full_artwork_layout": '<section class="hero artwork-hero">' in carbon_page and 'class="visually-hidden">Aufrüstung des Rose Backroad mit Carbonfelgen</h1>' in carbon_page,
        "recovered_media_count": len(recovered_media_keys),
        "recovered_media_files_exist": len(recovered_media_keys) == len(recovered_media_markers) and not missing_recovered_media,
        "external_wordpress_media_reference_count": len(external_wordpress_media),
        "video_source_count": len(video_sources),
        "all_video_sources_local": len(video_sources) == 5 and len(local_video_sources) == 5,
        "rose_video_source_local": bool(re.search(r'<video\b(?=[^>]*\bsrc="/assets/wp-media/461997f54f15f8dd079c\.mp4")[^>]*>', rose_page)),
        "hero_headings_keep_words_intact": ".hero-copy h1{font-size:clamp(32px,4.2vw,56px);overflow-wrap:normal;word-break:normal;hyphens:none}" in (DOCS / "assets" / "site.css").read_text(encoding="utf-8"),
        "brand_logo_and_favicon_referenced": 'class="brand-logo" src="/assets/bergstrasse-logo-v1-salbei-paper.svg" alt=""' in home_html and 'rel="icon" type="image/svg+xml" href="/assets/bergstrasse-icon-v1-salbei-paper.svg"' in home_html,
        "brand_logo_assets_present_with_expected_palettes": all(p.is_file() for p in (paper_logo_path, pine_logo_path, paper_icon_path, pine_icon_path)) and all(color in p.read_text(encoding="utf-8") for p in (paper_logo_path, paper_icon_path) for color in ("#173F35", "#4C7566")) and all(color in p.read_text(encoding="utf-8") for p in (pine_logo_path, pine_icon_path) for color in ("#F5F7F1", "#D7EC75")),
    }
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if product_widget_present or missing_routes or missing_content or missing_local or duplicate_menu_entries or results["external_wordpress_media_reference_count"] or results["google_key_marker_outside_strava_map_html"] or not results["google_ads_txt_present_and_correct"] or not results["remark42_consent_box_on_every_post"] or not results["remark42_mount_target_matches_embed"] or not results["remark42_embed_deferred_until_click"] or not results["remark42_widget_absent_from_non_posts"] or not results["privacy_discloses_google_map"] or not results["privacy_discloses_strava_profile_feed"] or not results["hero_image_exists"] or not results["homepage_original_image_used"] or not results["carbon_tile_uses_full_artwork_layout"] or results["recovered_media_count"] != 16 or not results["recovered_media_files_exist"] or not results["all_video_sources_local"] or not results["rose_video_source_local"] or not results["hero_headings_keep_words_intact"] or not results["brand_logo_and_favicon_referenced"] or not results["brand_logo_assets_present_with_expected_palettes"] or not results["cloudflare_web_analytics_on_every_route_once_before_body_end"] or len(search_data) != len(indexed_expected):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
