"""
Idox Public Access planning portal scraper.

Usage:
    python idox_scraper.py --url https://publicaccess.leeds.gov.uk/online-applications \
                           --start 2024-01-01 --end 2024-01-31 \
                           --output results.csv

The scraper:
  1. Loads the advanced search form and extracts the CSRF token.
  2. POSTs a date-range search (by date received).
  3. Paginates through all result pages.
  4. Optionally fetches each application's detail page.
  5. Writes results to CSV or JSON.
"""

import argparse
import csv
import json
import logging
import re
import sys
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime, date
from typing import Iterator, Optional
from urllib.parse import urljoin, urlparse, urlencode

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.5",
}


@dataclass
class PlanningApplication:
    reference: str = ""
    address: str = ""
    description: str = ""
    status: str = ""
    date_received: str = ""
    date_valid: str = ""
    date_decided: str = ""
    decision: str = ""
    applicant_name: str = ""
    agent_name: str = ""
    case_officer: str = ""
    ward: str = ""
    parish: str = ""
    application_type: str = ""
    detail_url: str = ""
    council: str = ""


class IdoxScraper:
    SEARCH_PATH = "/online-applications/search.do"
    DETAIL_PATH = "/online-applications/applicationDetails.do"

    def __init__(
        self,
        base_url: str,
        delay: float = 1.0,
        session: Optional[requests.Session] = None,
    ):
        """
        base_url: root of the Idox installation, e.g.
                  https://publicaccess.leeds.gov.uk/online-applications
                  (with or without trailing slash; the path part is stripped if
                  it already contains /online-applications)
        delay:    seconds to wait between requests (be polite)
        """
        self.base_url = base_url.rstrip("/")
        # Normalise: keep only scheme+host if caller passed the full search URL
        if "/online-applications" in self.base_url:
            parsed = urlparse(self.base_url)
            self.base_url = f"{parsed.scheme}://{parsed.netloc}/online-applications"
        self.delay = delay
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)
        self._council = urlparse(self.base_url).netloc

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def search_by_date(
        self,
        start: date,
        end: date,
        date_type: str = "DC_Received",
        fetch_details: bool = False,
    ) -> Iterator[PlanningApplication]:
        """
        Yield PlanningApplication objects for every application whose
        `date_type` falls in [start, end].

        date_type options (Idox standard):
          DC_Received  – date received
          DC_Valid     – date validated
          DC_Decision  – date decided
        """
        csrf = self._get_csrf_token()
        payload = self._build_search_payload(start, end, date_type, csrf)
        log.info("Searching %s from %s to %s", self._council, start, end)

        page_url = self.SEARCH_PATH + "?action=advanced"
        soup = self._post(page_url, payload)
        yield from self._iter_pages(soup, fetch_details)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_csrf_token(self) -> str:
        url = self.SEARCH_PATH + "?action=advanced"
        soup = self._get(url)
        token_input = soup.find("input", {"name": "_csrf"})
        if token_input:
            return token_input.get("value", "")
        # Some versions embed it in a meta tag
        meta = soup.find("meta", {"name": "_csrf"})
        if meta:
            return meta.get("content", "")
        return ""

    def _build_search_payload(
        self, start: date, end: date, date_type: str, csrf: str
    ) -> dict:
        return {
            "_csrf": csrf,
            "searchType": "Application",
            "action": "advanced",
            "dateType": date_type,
            "dateRangeType": "DR",
            "startDateDay": str(start.day),
            "startDateMonth": str(start.month),
            "startDateYear": str(start.year),
            "endDateDay": str(end.day),
            "endDateMonth": str(end.month),
            "endDateYear": str(end.year),
        }

    def _iter_pages(
        self, soup: BeautifulSoup, fetch_details: bool
    ) -> Iterator[PlanningApplication]:
        while True:
            apps = self._parse_results_page(soup)
            if not apps:
                break
            for app in apps:
                if fetch_details and app.detail_url:
                    self._enrich_from_detail(app)
                yield app

            next_url = self._find_next_page(soup)
            if not next_url:
                break
            log.info("Following next page: %s", next_url)
            soup = self._get(next_url)

    def _parse_results_page(self, soup: BeautifulSoup) -> list[PlanningApplication]:
        apps = []
        # Results are in <li> elements inside <ul id="searchresults">
        result_list = soup.find("ul", id="searchresults")
        if not result_list:
            # Fallback: some versions use a table
            return self._parse_results_table(soup)

        for li in result_list.find_all("li", recursive=False):
            app = PlanningApplication(council=self._council)

            # Reference number – in the <a> heading
            heading = li.find(class_="summaryHeader") or li.find("h2") or li.find("h3")
            if heading:
                a = heading.find("a")
                if a:
                    app.reference = a.get_text(strip=True)
                    href = a.get("href", "")
                    app.detail_url = urljoin(self.base_url + "/", href.lstrip("/"))

            # Address and description sit in <p class="summaryItem"> or similar
            items = li.find_all(class_="summaryItem")
            for item in items:
                label_tag = item.find(class_="description")
                value_tag = item.find(class_="value")
                if not label_tag or not value_tag:
                    continue
                label = label_tag.get_text(strip=True).rstrip(":").lower()
                value = value_tag.get_text(strip=True)
                self._assign_field(app, label, value)

            if app.reference:
                apps.append(app)

        return apps

    def _parse_results_table(self, soup: BeautifulSoup) -> list[PlanningApplication]:
        """Fallback parser for Idox versions that render a <table>."""
        apps = []
        table = soup.find("table", id="resultTable") or soup.find("table")
        if not table:
            return apps
        rows = table.find_all("tr")[1:]  # skip header
        for row in rows:
            cells = row.find_all("td")
            if not cells:
                continue
            app = PlanningApplication(council=self._council)
            a = cells[0].find("a") if cells else None
            if a:
                app.reference = a.get_text(strip=True)
                app.detail_url = urljoin(
                    self.base_url + "/", a.get("href", "").lstrip("/")
                )
            if len(cells) > 1:
                app.address = cells[1].get_text(strip=True)
            if len(cells) > 2:
                app.description = cells[2].get_text(strip=True)
            if len(cells) > 3:
                app.status = cells[3].get_text(strip=True)
            if app.reference:
                apps.append(app)
        return apps

    def _enrich_from_detail(self, app: PlanningApplication) -> None:
        """Fetch the application detail page and fill in extra fields."""
        if not app.detail_url:
            return
        path = app.detail_url.replace(self.base_url, "")
        try:
            soup = self._get(path)
        except Exception as exc:
            log.warning("Could not fetch detail for %s: %s", app.reference, exc)
            return

        # Summary tab: key/value pairs in a definition list
        for row in soup.find_all("tr"):
            cells = row.find_all(["th", "td"])
            if len(cells) < 2:
                continue
            label = cells[0].get_text(strip=True).rstrip(":").lower()
            value = cells[1].get_text(strip=True)
            self._assign_field(app, label, value)

    def _assign_field(self, app: PlanningApplication, label: str, value: str) -> None:
        mapping = {
            "address": "address",
            "proposal": "description",
            "description": "description",
            "status": "status",
            "date received": "date_received",
            "date valid": "date_valid",
            "date validated": "date_valid",
            "decision": "decision",
            "decision date": "date_decided",
            "date decided": "date_decided",
            "applicant name": "applicant_name",
            "agent name": "agent_name",
            "case officer": "case_officer",
            "ward": "ward",
            "parish": "parish",
            "application type": "application_type",
            "type": "application_type",
        }
        attr = mapping.get(label)
        if attr and not getattr(app, attr):
            setattr(app, attr, value)

    def _find_next_page(self, soup: BeautifulSoup) -> Optional[str]:
        # Idox paginates with a link containing "next" text or aria-label
        for a in soup.find_all("a"):
            text = a.get_text(strip=True).lower()
            aria = (a.get("aria-label") or "").lower()
            if text in ("next", "next page", ">") or "next" in aria:
                href = a.get("href", "")
                if href and href != "#":
                    return href
        return None

    def _get(self, path: str) -> BeautifulSoup:
        url = path if path.startswith("http") else self.base_url + "/" + path.lstrip("/")
        time.sleep(self.delay)
        r = self.session.get(url, timeout=20)
        r.raise_for_status()
        return BeautifulSoup(r.text, "lxml")

    def _post(self, path: str, data: dict) -> BeautifulSoup:
        url = self.base_url + "/" + path.lstrip("/")
        time.sleep(self.delay)
        r = self.session.post(url, data=data, timeout=20)
        r.raise_for_status()
        return BeautifulSoup(r.text, "lxml")


# ------------------------------------------------------------------
# Output helpers
# ------------------------------------------------------------------

def write_csv(apps: list[PlanningApplication], path: str) -> None:
    if not apps:
        log.warning("No applications to write.")
        return
    fields = list(asdict(apps[0]).keys())
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for app in apps:
            writer.writerow(asdict(app))
    log.info("Wrote %d applications to %s", len(apps), path)


def write_json(apps: list[PlanningApplication], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump([asdict(a) for a in apps], f, indent=2, ensure_ascii=False)
    log.info("Wrote %d applications to %s", len(apps), path)


# ------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(description="Scrape an Idox planning portal")
    p.add_argument(
        "--url",
        required=True,
        help="Base URL, e.g. https://publicaccess.leeds.gov.uk/online-applications",
    )
    p.add_argument("--start", required=True, help="Start date YYYY-MM-DD")
    p.add_argument("--end", required=True, help="End date YYYY-MM-DD")
    p.add_argument(
        "--date-type",
        default="DC_Received",
        choices=["DC_Received", "DC_Valid", "DC_Decision"],
        help="Which date field to filter on (default: DC_Received)",
    )
    p.add_argument(
        "--details",
        action="store_true",
        help="Fetch each application's detail page for extra fields",
    )
    p.add_argument("--output", default="planning_applications.csv", help="Output file")
    p.add_argument(
        "--format",
        default="csv",
        choices=["csv", "json"],
        help="Output format (default: csv)",
    )
    p.add_argument("--delay", type=float, default=1.0, help="Delay between requests (s)")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args()


def main():
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date()

    scraper = IdoxScraper(args.url, delay=args.delay)
    apps = list(scraper.search_by_date(start, end, args.date_type, args.details))
    log.info("Found %d applications", len(apps))

    if args.format == "json":
        write_json(apps, args.output)
    else:
        write_csv(apps, args.output)


if __name__ == "__main__":
    main()
