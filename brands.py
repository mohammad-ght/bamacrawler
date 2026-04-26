import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BASE = "https://bama.ir"

def get_brand_urls():
    url = urljoin(BASE, "/car-reviews")
    html = requests.get(
        url,
        timeout=30,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
        },
    ).text

    soup = BeautifulSoup(html, "html.parser")

    brand_paths = set()
    for a in soup.select("a[href]"):
        href = a.get("href", "").strip()
        # Brand links look like: /car-reviews/<brand>
        # (exactly one segment after /car-reviews)
        if re.fullmatch(r"/car-reviews/[^/]+", href):
            brand_paths.add(href)

    brand_urls = sorted(urljoin(BASE, p) for p in brand_paths)
    return brand_urls

if __name__ == "__main__":
    brands = get_brand_urls()
    for u in brands:
        print(u)
    print("\nTOTAL:", len(brands))
