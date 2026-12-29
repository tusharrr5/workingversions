"""Tell IndexNow search engines (Bing, Yandex and others) which pages changed since yesterday."""

import json
import re
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

brand = json.loads(Path("src/compatlab/brand.json").read_text())
home = brand["origin"] + brand["base"] + "/"
with urllib.request.urlopen(home + "sitemap-0.xml", timeout=30) as page:
    sitemap = page.read().decode()

since = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
entries = re.findall(r"<loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?", sitemap)
urls = [url for url, day in entries if day[:10] >= since]
if urls:
    body = {
        "host": urlsplit(home).netloc,
        "key": brand["indexnow"],
        "keyLocation": f"{home}{brand['indexnow']}.txt",
        "urlList": urls,
    }
    request = urllib.request.Request(
        "https://api.indexnow.org/indexnow",
        json.dumps(body).encode(),
        {"Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        print(answer.status, "for", len(urls), "pages")
