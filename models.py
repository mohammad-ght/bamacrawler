import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BASE = "https://bama.ir"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

def get_brand_cars(brand_url: str):
    html = requests.get(brand_url, headers=HEADERS, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")

    car_paths = set()

    # Car cards are simple <a> links under car-reviews
    for a in soup.select("a[href]"):
        href = a.get("href", "").strip()

        # We only want:
        # /car-reviews/<brand>/<car-slug>
        if href.startswith("/car-reviews/") and href.count("/") == 3:
            car_paths.add(href)

    car_urls = sorted(urljoin(BASE, p) for p in car_paths)
    return car_urls


if __name__ == "__main__":
    brand_url = "https://bama.ir/car-reviews/hyundai"
    cars = get_brand_cars(brand_url)

    for c in cars:
        print(c)

    print("\nTOTAL CARS:", len(cars))
