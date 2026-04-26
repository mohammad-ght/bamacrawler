#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Bama car specs crawler (brands → cars → car detail page)
Outputs JSONL: one JSON object per car per line (easy to resume and stream-process)

Run:
  python3 -m venv .venv
  source .venv/bin/activate
  pip install requests beautifulsoup4 lxml tqdm

Quick test:
  python bama_crawler.py --out test.jsonl --max-brands 1 --max-cars 5

Full crawl:
  python bama_crawler.py --out cars.jsonl
"""

import argparse
import json
import random
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from tqdm import tqdm

BASE = "https://bama.ir"
START = "https://bama.ir/car-reviews"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
}

YES_ICON = "svg.check-icon"
NO_ICON = "svg.close-icon"


@dataclass(frozen=True)
class Cfg:
    out_jsonl: Path
    timeout: int = 30
    sleep_min: float = 0.6
    sleep_max: float = 1.4
    max_brands: Optional[int] = None
    max_cars: Optional[int] = None
    resume: bool = True


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)

    retry = Retry(
        total=6,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def sleep_polite(cfg: Cfg) -> None:
    time.sleep(random.uniform(cfg.sleep_min, cfg.sleep_max))


def fetch_soup(sess: requests.Session, url: str, cfg: Cfg) -> BeautifulSoup:
    r = sess.get(url, timeout=cfg.timeout)
    r.raise_for_status()
    return BeautifulSoup(r.text, "lxml")


def normalize_ws(s: str) -> str:
    s = (s or "").replace("\u200c", "‌")  # normalize ZWNJ
    s = re.sub(r"\s+", " ", s).strip()
    return s


def absolute_url(href: str) -> str:
    return urljoin(BASE, href)


def read_done_urls(jsonl_path: Path) -> Set[str]:
    done: Set[str] = set()
    if not jsonl_path.exists():
        return done
    with jsonl_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                u = obj.get("source_url")
                if isinstance(u, str) and u:
                    done.add(u)
            except Exception:
                continue
    return done


# ----------------------------
# Step 1: brands
# ----------------------------
def extract_brand_paths(soup: BeautifulSoup) -> List[str]:
    """
    Brands are links exactly like: /car-reviews/<brand>
    (one segment after /car-reviews)
    """
    out: List[str] = []
    seen: Set[str] = set()

    for a in soup.select('a[href^="/car-reviews/"]'):
        href = (a.get("href") or "").strip()
        if not href:
            continue
        parts = [p for p in href.split("/") if p]
        if len(parts) == 2 and parts[0] == "car-reviews":
            if href not in seen:
                seen.add(href)
                out.append(href)

    return out


def parse_brand_names(brand_url: str, soup: BeautifulSoup) -> Dict[str, Optional[str]]:
    """
    brand_en: slug from URL
    brand_fa: extracted from page <h1> or <title>
    """
    path = urlparse(brand_url).path.strip("/")
    parts = path.split("/")
    brand_en = parts[-1] if parts else None

    brand_fa = None

    h1 = soup.find("h1")
    h1_text = normalize_ws(h1.get_text(" ", strip=True)) if h1 else ""
    if h1_text:
        # Common format: "مشخصات فنی انواع مدل های هیوندای"
        m = re.search(r"مدل(?:‌| )?های\s+(.+)$", h1_text)
        if m:
            brand_fa = normalize_ws(m.group(1))
        else:
            tokens = h1_text.split()
            if tokens:
                brand_fa = tokens[-1]

    if not brand_fa and soup.title:
        title = normalize_ws(soup.title.get_text(strip=True))
        m2 = re.search(r"مدل(?:‌| )?های\s+([^|]+)\s*\|", title)
        if m2:
            brand_fa = normalize_ws(m2.group(1))

    return {"brand_en": brand_en, "brand_fa": brand_fa}


# ----------------------------
# Step 2: cars inside a brand
# ----------------------------
def extract_car_paths_from_brand(soup: BeautifulSoup) -> List[str]:
    """
    Car spec links are: /car-reviews/<brand>/<car-slug...>
    On the brand page, these are usually <a class="model" ...>.
    """
    out: List[str] = []
    seen: Set[str] = set()

    for a in soup.select('a.model[href^="/car-reviews/"]'):
        href = (a.get("href") or "").strip()
        if not href:
            continue
        parts = [p for p in href.split("/") if p]
        if len(parts) >= 3 and parts[0] == "car-reviews":
            if href not in seen:
                seen.add(href)
                out.append(href)

    return out


# ----------------------------
# Step 3: car page parsing
# ----------------------------
def normalize_car_name(raw_h1: str) -> str:
    """
    Input example:
      "مشخصات فنی هیوندای آزرا (گرنجور) 4 سیلندر سال 2018 - 2019"
    Output:
      "هیوندای آزرا (گرنجور) 4 سیلندر"

    Rules:
      - remove leading "مشخصات فنی"
      - remove everything from "سال" onward
    """
    s = normalize_ws(raw_h1)
    s = re.sub(r"^\s*مشخصات\s+فنی\s+", "", s)
    s = re.split(r"\s+سال\s+", s, maxsplit=1)[0]
    return normalize_ws(s)


def parse_car_name(soup: BeautifulSoup) -> str:
    h1 = soup.find("h1")
    if h1:
        return normalize_car_name(h1.get_text(" ", strip=True))

    og = soup.select_one('meta[property="og:title"]')
    if og and og.get("content"):
        return normalize_car_name(og["content"])

    return ""


def parse_car_description(soup: BeautifulSoup) -> str:
    """
    Extract the long description text from:
      div.car-reviews-base__description-holder span.text
    """
    el = soup.select_one(".car-reviews-base__description-holder .description .text")
    if not el:
        return ""
    return normalize_ws(el.get_text(" ", strip=True))


def parse_spec_value(spec_item) -> str:
    """
    Rules:
      - check-icon => YES
      - close-icon => NO
      - span.spec-item__value => text (string/number)
    """
    val = spec_item.select_one("span.spec-item__value")
    if val:
        return normalize_ws(val.get_text(" ", strip=True))

    if spec_item.select_one(YES_ICON):
        return "YES"

    if spec_item.select_one(NO_ICON):
        return "NO"

    return ""


def parse_car_specs(soup: BeautifulSoup) -> Dict[str, Dict[str, str]]:
    """
    ONLY parse spec-box under <main class="spec-main ..."> and ignore:
      - ads slider
      - tech-report
    """
    main = soup.select_one("main.spec-main")
    if not main:
        # fallback if class name changes
        main = soup

    specs: Dict[str, Dict[str, str]] = {}

    for box in main.select("div.spec-box"):
        header = box.select_one("h2.spec-header__title")
        if not header:
            continue

        category = normalize_ws(header.get_text(" ", strip=True))
        items: Dict[str, str] = {}

        for it in box.select("div.spec-item"):
            t = it.select_one("h3.spec-item__title")
            if not t:
                continue
            key = normalize_ws(t.get_text(" ", strip=True))
            items[key] = parse_spec_value(it)

        if items:
            specs[category] = items

    return specs


# ----------------------------
# Crawl
# ----------------------------
def crawl(cfg: Cfg) -> None:
    sess = make_session()

    done = read_done_urls(cfg.out_jsonl) if cfg.resume else set()
    if done:
        print(f"[resume] loaded {len(done):,} completed car URLs from {cfg.out_jsonl}")

    # 1) brands list
    print("[1/3] Fetching brands…")
    start_soup = fetch_soup(sess, START, cfg)
    brand_paths = extract_brand_paths(start_soup)

    if cfg.max_brands is not None:
        brand_paths = brand_paths[: cfg.max_brands]

    print(f"Found {len(brand_paths):,} brands")

    # 2) collect cars
    print("[2/3] Collecting car links from brand pages…")
    cars: List[Dict[str, str]] = []

    for bp in tqdm(brand_paths, desc="Brands"):
        brand_url = absolute_url(bp)
        try:
            brand_soup = fetch_soup(sess, brand_url, cfg)
        except Exception as e:
            print(f"\n[warn] brand page failed: {brand_url} ({e})", file=sys.stderr)
            continue

        brand_info = parse_brand_names(brand_url, brand_soup)
        car_paths = extract_car_paths_from_brand(brand_soup)

        for cp in car_paths:
            cars.append({
                "brand_url": brand_url,
                "brand_en": brand_info.get("brand_en") or "",
                "brand_fa": brand_info.get("brand_fa") or "",
                "car_url": absolute_url(cp),
            })

        sleep_polite(cfg)

    # de-dup car_url
    seen: Set[str] = set()
    uniq_cars: List[Dict[str, str]] = []
    for c in cars:
        u = c["car_url"]
        if u not in seen:
            seen.add(u)
            uniq_cars.append(c)

    if cfg.max_cars is not None:
        uniq_cars = uniq_cars[: cfg.max_cars]

    print(f"Total unique car pages: {len(uniq_cars):,}")

    # 3) crawl each car, write JSONL
    print("[3/3] Crawling car pages → writing JSONL…")
    cfg.out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    written = 0
    with cfg.out_jsonl.open("a", encoding="utf-8") as f:
        for meta in tqdm(uniq_cars, desc="Cars"):
            car_url = meta["car_url"]
            if cfg.resume and car_url in done:
                continue

            try:
                car_soup = fetch_soup(sess, car_url, cfg)

                obj = {
                    "source_url": car_url,
                    "scraped_at": datetime.now(timezone.utc).isoformat(),
                    "brand": {
                        "brand_en": meta["brand_en"],
                        "brand_fa": meta["brand_fa"],
                        "brand_url": meta["brand_url"],
                    },
                    "car": {
                        "car_url": car_url,
                        "car_name": parse_car_name(car_soup),
                        "car_description": parse_car_description(car_soup),
                        "specs": parse_car_specs(car_soup),
                    },
                }

                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
                f.flush()
                written += 1

            except Exception as e:
                print(f"\n[warn] car page failed: {car_url} ({e})", file=sys.stderr)

            sleep_polite(cfg)

    print(f"Done. Wrote {written:,} new cars to: {cfg.out_jsonl}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Bama car crawler (brands → cars → spec JSONL)")
    ap.add_argument("--out", default="cars.jsonl", help="Output JSONL file (one car per line)")
    ap.add_argument("--sleep-min", type=float, default=0.6)
    ap.add_argument("--sleep-max", type=float, default=1.4)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--max-brands", type=int, default=None)
    ap.add_argument("--max-cars", type=int, default=None)
    ap.add_argument("--no-resume", action="store_true", help="Disable resume mode")
    args = ap.parse_args()

    cfg = Cfg(
        out_jsonl=Path(args.out),
        timeout=args.timeout,
        sleep_min=args.sleep_min,
        sleep_max=args.sleep_max,
        max_brands=args.max_brands,
        max_cars=args.max_cars,
        resume=not args.no_resume,
    )
    crawl(cfg)


if __name__ == "__main__":
    main()
