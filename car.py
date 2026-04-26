import re
import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse

BASE = "https://bama.ir"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

def fetch_soup(url: str) -> BeautifulSoup:
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")

def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()

def parse_brand_names(brand_url: str) -> dict:
    """
    Goal:
      - brand_en: usually the slug (e.g. hyundai) from the URL
      - brand_fa: try to extract from the Persian H1/title (e.g. هیوندای)
    """
    soup = fetch_soup(brand_url)

    # brand_en from slug (most reliable)
    path = urlparse(brand_url).path.strip("/")
    # /car-reviews/hyundai
    parts = path.split("/")
    brand_en = parts[-1] if parts else None

    # Try to find Persian brand from H1 like: "مشخصات فنی انواع مدل های هیوندای"
    h1 = soup.find("h1")
    h1_text = normalize_ws(h1.get_text(" ", strip=True)) if h1 else ""

    brand_fa = None
    if h1_text:
        # Heuristic: take last "word" chunk after "مدل"
        # Example: "... هیوندای" => extracts "هیوندای"
        m = re.search(r"(?:مدل(?:‌| )?های|مدل(?:‌| )?هایِ|مدل(?:‌| )?های)\s+(.+)$", h1_text)
        if m:
            brand_fa = normalize_ws(m.group(1))
        else:
            # fallback: grab last token
            tokens = h1_text.split()
            if tokens:
                brand_fa = tokens[-1]

    # Extra fallback: from <title> (usually contains the brand too)
    if not brand_fa:
        title = soup.title.get_text(strip=True) if soup.title else ""
        # Example: "مشخصات فنی انواع مدل های هیوندای | باما"
        m2 = re.search(r"مدل(?:‌| )?های\s+([^|]+)\s*\|", title)
        if m2:
            brand_fa = normalize_ws(m2.group(1))

    return {
        "brand_en": brand_en,
        "brand_fa": brand_fa,
        "brand_url": brand_url,
    }

def parse_car_name(car_url: str, soup: BeautifulSoup) -> str:
    # Your exact requirement: "مشخصات فنی هیوندای آزرا (گرنجور) ..."
    h1 = soup.find("h1")
    if h1:
        return normalize_ws(h1.get_text(" ", strip=True))

    # fallback
    og = soup.select_one('meta[property="og:title"]')
    if og and og.get("content"):
        return normalize_ws(og["content"])

    return car_url

def parse_spec_value(spec_item) -> str:
    """
    Rules:
      - check-icon => YES
      - close-icon => NO
      - span.spec-item__value => text (string/number)
    """
    val = spec_item.select_one(".spec-item__value")
    if val:
        return normalize_ws(val.get_text(" ", strip=True))

    if spec_item.select_one("svg.check-icon"):
        return "YES"

    if spec_item.select_one("svg.close-icon"):
        return "NO"

    # If neither exists, keep empty string (or None). I’ll return "" to be explicit.
    return ""

def parse_car_specs(car_url: str) -> dict:
    soup = fetch_soup(car_url)

    # IMPORTANT: only spec-main/spec-box sections (not ads slider, not tech-report)
    spec_main = soup.select_one("main.spec-main")
    if not spec_main:
        # fallback: if class changes, just use whole doc
        spec_main = soup

    boxes = spec_main.select("div.spec-box")

    specs = {}
    for box in boxes:
        header = box.select_one(".spec-header__title")
        if not header:
            continue

        category = normalize_ws(header.get_text(" ", strip=True))
        items = {}

        for it in box.select(".spec-item"):
            title_el = it.select_one(".spec-item__title")
            if not title_el:
                continue
            key = normalize_ws(title_el.get_text(" ", strip=True))
            value = parse_spec_value(it)
            items[key] = value

        # keep category only if it has items
        if items:
            specs[category] = items

    return {
        "car_url": car_url,
        "car_name": parse_car_name(car_url, soup),
        "specs": specs,
    }

if __name__ == "__main__":
    brand_url = "https://bama.ir/car-reviews/hyundai"
    car_url = "https://bama.ir/car-reviews/hyundai/azera-specs-1253-4cylinder"

    brand = parse_brand_names(brand_url)
    car = parse_car_specs(car_url)

    out = {
        "brand": brand,
        "car": car,
    }

    print(json.dumps(out, ensure_ascii=False, indent=2))
