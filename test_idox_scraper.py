"""
Tests for idox_scraper.py using realistic HTML fixtures that mirror
the actual Idox Public Access portal markup.
"""

import csv
import io
import json
import tempfile
from datetime import date
from unittest.mock import MagicMock, patch, call

import pytest
import requests
from bs4 import BeautifulSoup

from idox_scraper import IdoxScraper, PlanningApplication, write_csv, write_json


# ---------------------------------------------------------------------------
# HTML fixtures – mirroring the real Idox portal structure
# ---------------------------------------------------------------------------

SEARCH_FORM_HTML = """<!DOCTYPE html>
<html>
<head><title>Search for planning applications</title></head>
<body>
<form id="advancedSearchForm" action="/online-applications/search.do" method="post">
  <input type="hidden" name="_csrf" value="test-csrf-token-abc123"/>
  <input type="hidden" name="searchType" value="Application"/>
  <input type="text" name="caseAddressName" value=""/>
  <input type="text" name="casePostCode" value=""/>
  <select name="dateType">
    <option value="DC_Received">Date Received</option>
    <option value="DC_Valid">Date Validated</option>
    <option value="DC_Decision">Decision Date</option>
  </select>
  <select name="dateRangeType">
    <option value="DR">Date Range</option>
  </select>
  <input type="text" name="startDateDay" value=""/>
  <input type="text" name="startDateMonth" value=""/>
  <input type="text" name="startDateYear" value=""/>
  <input type="text" name="endDateDay" value=""/>
  <input type="text" name="endDateMonth" value=""/>
  <input type="text" name="endDateYear" value=""/>
  <input type="submit" value="Search"/>
</form>
</body>
</html>"""

# Two results, first page of two
RESULTS_PAGE_1_HTML = """<!DOCTYPE html>
<html>
<body>
<div id="searchresults">
  <p class="resultCount">Applications 1 to 2 of 3</p>
  <ul id="searchresults">
    <li>
      <h2 class="summaryHeader">
        <a href="/online-applications/applicationDetails.do?activeTab=summary&keyVal=QXYZ12AABCD">
          24/00123/FUL
        </a>
      </h2>
      <p class="summaryItem">
        <span class="description">Address:</span>
        <span class="value">10 High Street, Leeds, LS1 1AB</span>
      </p>
      <p class="summaryItem">
        <span class="description">Proposal:</span>
        <span class="value">Erection of a two storey rear extension</span>
      </p>
      <p class="summaryItem">
        <span class="description">Status:</span>
        <span class="value">Decided</span>
      </p>
      <p class="summaryItem">
        <span class="description">Date Received:</span>
        <span class="value">15/01/2024</span>
      </p>
    </li>
    <li>
      <h2 class="summaryHeader">
        <a href="/online-applications/applicationDetails.do?activeTab=summary&keyVal=QXYZ34EEFG">
          24/00456/LBC
        </a>
      </h2>
      <p class="summaryItem">
        <span class="description">Address:</span>
        <span class="value">Civic Hall, Calverley Street, Leeds, LS1 1UR</span>
      </p>
      <p class="summaryItem">
        <span class="description">Proposal:</span>
        <span class="value">Listed building consent for internal alterations</span>
      </p>
      <p class="summaryItem">
        <span class="description">Status:</span>
        <span class="value">Pending Consideration</span>
      </p>
      <p class="summaryItem">
        <span class="description">Date Received:</span>
        <span class="value">22/01/2024</span>
      </p>
    </li>
  </ul>
</div>
<div class="pagination">
  <a href="/online-applications/search.do?action=page&searchCriteria.page=2">Next</a>
</div>
</body>
</html>"""

# Third result on second page, no next link
RESULTS_PAGE_2_HTML = """<!DOCTYPE html>
<html>
<body>
<div id="searchresults">
  <p class="resultCount">Applications 3 to 3 of 3</p>
  <ul id="searchresults">
    <li>
      <h2 class="summaryHeader">
        <a href="/online-applications/applicationDetails.do?activeTab=summary&keyVal=QXYZ56HHIJ">
          24/00789/TPO
        </a>
      </h2>
      <p class="summaryItem">
        <span class="description">Address:</span>
        <span class="value">Roundhay Park, Leeds, LS8 1AB</span>
      </p>
      <p class="summaryItem">
        <span class="description">Proposal:</span>
        <span class="value">Tree preservation order works</span>
      </p>
      <p class="summaryItem">
        <span class="description">Status:</span>
        <span class="value">Approved</span>
      </p>
      <p class="summaryItem">
        <span class="description">Date Received:</span>
        <span class="value">28/01/2024</span>
      </p>
    </li>
  </ul>
</div>
<!-- No pagination link = last page -->
</body>
</html>"""

DETAIL_PAGE_HTML = """<!DOCTYPE html>
<html>
<body>
<div id="applicationDetails">
  <table class="summaryTable">
    <tr><th>Reference</th><td>24/00123/FUL</td></tr>
    <tr><th>Address</th><td>10 High Street, Leeds, LS1 1AB</td></tr>
    <tr><th>Description</th><td>Erection of a two storey rear extension</td></tr>
    <tr><th>Application Type</th><td>Full Planning Permission</td></tr>
    <tr><th>Status</th><td>Decided</td></tr>
    <tr><th>Date Received</th><td>15/01/2024</td></tr>
    <tr><th>Date Valid</th><td>22/01/2024</td></tr>
    <tr><th>Decision</th><td>Grant Permission</td></tr>
    <tr><th>Decision Date</th><td>10/03/2024</td></tr>
    <tr><th>Case Officer</th><td>Jane Smith</td></tr>
    <tr><th>Ward</th><td>City and Hunslet</td></tr>
    <tr><th>Parish</th><td>Unparished</td></tr>
    <tr><th>Applicant Name</th><td>Mr John Doe</td></tr>
    <tr><th>Agent Name</th><td>ABC Architects Ltd</td></tr>
  </table>
</div>
</body>
</html>"""

EMPTY_RESULTS_HTML = """<!DOCTYPE html>
<html>
<body>
<div id="searchresults">
  <p class="resultCount">0 applications found</p>
  <ul id="searchresults">
  </ul>
</div>
</body>
</html>"""

TABLE_RESULTS_HTML = """<!DOCTYPE html>
<html>
<body>
<table id="resultTable">
  <tr>
    <th>Reference</th><th>Address</th><th>Description</th><th>Status</th>
  </tr>
  <tr>
    <td><a href="/online-applications/applicationDetails.do?activeTab=summary&keyVal=TABLE01">
      24/00001/FUL</a></td>
    <td>1 Test Lane, Leeds</td>
    <td>Change of use from A1 to A3</td>
    <td>Pending</td>
  </tr>
</table>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_response(html: str, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.text = html
    resp.raise_for_status = MagicMock()
    return resp


def _make_scraper(session_mock: MagicMock) -> IdoxScraper:
    scraper = IdoxScraper(
        "https://publicaccess.leeds.gov.uk/online-applications",
        delay=0,
        session=session_mock,
    )
    return scraper


# ---------------------------------------------------------------------------
# Tests: initialisation
# ---------------------------------------------------------------------------

class TestIdoxScraperInit:
    def test_base_url_normalised_with_path(self):
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications/search.do?action=advanced", delay=0)
        assert s.base_url == "https://publicaccess.leeds.gov.uk/online-applications"

    def test_base_url_normalised_without_trailing_slash(self):
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications/", delay=0)
        assert s.base_url == "https://publicaccess.leeds.gov.uk/online-applications"

    def test_council_extracted_from_url(self):
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications", delay=0)
        assert s._council == "publicaccess.leeds.gov.uk"


# ---------------------------------------------------------------------------
# Tests: CSRF extraction
# ---------------------------------------------------------------------------

class TestCsrfExtraction:
    def test_extracts_csrf_from_input(self):
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _make_response(SEARCH_FORM_HTML)
        scraper = _make_scraper(session)
        token = scraper._get_csrf_token()
        assert token == "test-csrf-token-abc123"

    def test_extracts_csrf_from_meta_tag(self):
        html = """<html><head>
        <meta name="_csrf" content="meta-csrf-xyz"/>
        </head><body><form></form></body></html>"""
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _make_response(html)
        scraper = _make_scraper(session)
        assert scraper._get_csrf_token() == "meta-csrf-xyz"

    def test_returns_empty_string_when_no_token(self):
        html = "<html><body><form></form></body></html>"
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _make_response(html)
        scraper = _make_scraper(session)
        assert scraper._get_csrf_token() == ""


# ---------------------------------------------------------------------------
# Tests: search payload
# ---------------------------------------------------------------------------

class TestBuildSearchPayload:
    def test_payload_fields(self):
        s = IdoxScraper("https://example.com/online-applications", delay=0)
        payload = s._build_search_payload(
            date(2024, 1, 15), date(2024, 1, 31), "DC_Received", "csrf123"
        )
        assert payload["_csrf"] == "csrf123"
        assert payload["searchType"] == "Application"
        assert payload["dateType"] == "DC_Received"
        assert payload["dateRangeType"] == "DR"
        assert payload["startDateDay"] == "15"
        assert payload["startDateMonth"] == "1"
        assert payload["startDateYear"] == "2024"
        assert payload["endDateDay"] == "31"
        assert payload["endDateMonth"] == "1"
        assert payload["endDateYear"] == "2024"


# ---------------------------------------------------------------------------
# Tests: results page parsing
# ---------------------------------------------------------------------------

class TestParseResultsPage:
    def _scraper(self):
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications", delay=0)
        return s

    def test_parses_two_results_from_first_page(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert len(apps) == 2

    def test_reference_parsed(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].reference == "24/00123/FUL"
        assert apps[1].reference == "24/00456/LBC"

    def test_address_parsed(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].address == "10 High Street, Leeds, LS1 1AB"

    def test_description_parsed(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].description == "Erection of a two storey rear extension"

    def test_status_parsed(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].status == "Decided"
        assert apps[1].status == "Pending Consideration"

    def test_date_received_parsed(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].date_received == "15/01/2024"

    def test_detail_url_built(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert "applicationDetails.do" in apps[0].detail_url
        assert "QXYZ12AABCD" in apps[0].detail_url

    def test_council_set(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps[0].council == "publicaccess.leeds.gov.uk"

    def test_empty_results_returns_empty_list(self):
        soup = BeautifulSoup(EMPTY_RESULTS_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert apps == []

    def test_table_fallback_parser(self):
        soup = BeautifulSoup(TABLE_RESULTS_HTML, "lxml")
        apps = self._scraper()._parse_results_page(soup)
        assert len(apps) == 1
        assert apps[0].reference == "24/00001/FUL"
        assert apps[0].address == "1 Test Lane, Leeds"
        assert apps[0].status == "Pending"


# ---------------------------------------------------------------------------
# Tests: pagination
# ---------------------------------------------------------------------------

class TestPagination:
    def test_finds_next_page_link(self):
        soup = BeautifulSoup(RESULTS_PAGE_1_HTML, "lxml")
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications", delay=0)
        next_url = s._find_next_page(soup)
        assert next_url is not None
        assert "page=2" in next_url

    def test_returns_none_on_last_page(self):
        soup = BeautifulSoup(RESULTS_PAGE_2_HTML, "lxml")
        s = IdoxScraper("https://publicaccess.leeds.gov.uk/online-applications", delay=0)
        assert s._find_next_page(soup) is None


# ---------------------------------------------------------------------------
# Tests: detail page enrichment
# ---------------------------------------------------------------------------

class TestDetailEnrichment:
    def test_enrich_fills_extra_fields(self):
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _make_response(DETAIL_PAGE_HTML)
        scraper = _make_scraper(session)

        app = PlanningApplication(
            reference="24/00123/FUL",
            detail_url="https://publicaccess.leeds.gov.uk/online-applications/applicationDetails.do?activeTab=summary&keyVal=QXYZ12AABCD",
        )
        scraper._enrich_from_detail(app)

        assert app.application_type == "Full Planning Permission"
        assert app.date_valid == "22/01/2024"
        assert app.decision == "Grant Permission"
        assert app.date_decided == "10/03/2024"
        assert app.case_officer == "Jane Smith"
        assert app.ward == "City and Hunslet"
        assert app.applicant_name == "Mr John Doe"
        assert app.agent_name == "ABC Architects Ltd"

    def test_enrich_skips_when_no_detail_url(self):
        session = MagicMock()
        session.headers = {}
        scraper = _make_scraper(session)
        app = PlanningApplication(reference="24/00123/FUL")
        scraper._enrich_from_detail(app)
        session.get.assert_not_called()

    def test_enrich_handles_request_error_gracefully(self):
        session = MagicMock()
        session.headers = {}
        session.get.side_effect = requests.ConnectionError("timeout")
        scraper = _make_scraper(session)
        app = PlanningApplication(
            reference="24/00123/FUL",
            detail_url="https://publicaccess.leeds.gov.uk/online-applications/applicationDetails.do?keyVal=X",
        )
        # Should not raise
        scraper._enrich_from_detail(app)
        assert app.decision == ""  # unchanged


# ---------------------------------------------------------------------------
# Tests: full integration flow (mocked)
# ---------------------------------------------------------------------------

class TestSearchByDate:
    def _run_search(self, fetch_details=False):
        session = MagicMock()
        session.headers = {}
        # GET  → form page (for CSRF)
        # POST → results page 1
        # GET  → results page 2
        session.get.side_effect = [
            _make_response(SEARCH_FORM_HTML),   # CSRF fetch
            _make_response(RESULTS_PAGE_2_HTML), # page 2
        ]
        session.post.return_value = _make_response(RESULTS_PAGE_1_HTML)
        scraper = _make_scraper(session)
        return list(scraper.search_by_date(date(2024, 1, 1), date(2024, 1, 31)))

    def test_returns_all_three_applications_across_two_pages(self):
        apps = self._run_search()
        assert len(apps) == 3

    def test_references_correct(self):
        apps = self._run_search()
        refs = [a.reference for a in apps]
        assert "24/00123/FUL" in refs
        assert "24/00456/LBC" in refs
        assert "24/00789/TPO" in refs

    def test_csrf_token_sent_in_post(self):
        session = MagicMock()
        session.headers = {}
        session.get.side_effect = [
            _make_response(SEARCH_FORM_HTML),
            _make_response(EMPTY_RESULTS_HTML),
        ]
        session.post.return_value = _make_response(EMPTY_RESULTS_HTML)
        scraper = _make_scraper(session)
        list(scraper.search_by_date(date(2024, 1, 1), date(2024, 1, 31)))
        call_args = session.post.call_args
        posted = call_args.kwargs.get("data") or (call_args.args[1] if len(call_args.args) > 1 else {})
        assert posted.get("_csrf") == "test-csrf-token-abc123"

    def test_with_fetch_details(self):
        session = MagicMock()
        session.headers = {}
        # GET: csrf, detail for app1, detail for app2, page2, detail for app3
        session.get.side_effect = [
            _make_response(SEARCH_FORM_HTML),
            _make_response(DETAIL_PAGE_HTML),
            _make_response(DETAIL_PAGE_HTML),
            _make_response(RESULTS_PAGE_2_HTML),
            _make_response(DETAIL_PAGE_HTML),
        ]
        session.post.return_value = _make_response(RESULTS_PAGE_1_HTML)
        scraper = _make_scraper(session)
        apps = list(scraper.search_by_date(
            date(2024, 1, 1), date(2024, 1, 31), fetch_details=True
        ))
        assert len(apps) == 3
        # First app should have detail fields filled
        assert apps[0].decision == "Grant Permission"

    def test_empty_search_returns_empty_list(self):
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _make_response(SEARCH_FORM_HTML)
        session.post.return_value = _make_response(EMPTY_RESULTS_HTML)
        scraper = _make_scraper(session)
        apps = list(scraper.search_by_date(date(2024, 1, 1), date(2024, 1, 31)))
        assert apps == []


# ---------------------------------------------------------------------------
# Tests: output writers
# ---------------------------------------------------------------------------

class TestWriteCsv:
    def _sample_apps(self):
        return [
            PlanningApplication(
                reference="24/00123/FUL",
                address="10 High Street, Leeds",
                description="Rear extension",
                status="Decided",
                decision="Grant Permission",
                council="publicaccess.leeds.gov.uk",
            )
        ]

    def test_csv_has_header(self):
        apps = self._sample_apps()
        with tempfile.NamedTemporaryFile(mode="r", suffix=".csv", delete=False) as f:
            path = f.name
        write_csv(apps, path)
        with open(path) as f:
            reader = csv.DictReader(f)
            assert "reference" in reader.fieldnames
            assert "address" in reader.fieldnames
            assert "council" in reader.fieldnames

    def test_csv_row_values(self):
        apps = self._sample_apps()
        with tempfile.NamedTemporaryFile(mode="r", suffix=".csv", delete=False) as f:
            path = f.name
        write_csv(apps, path)
        with open(path) as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        assert rows[0]["reference"] == "24/00123/FUL"
        assert rows[0]["decision"] == "Grant Permission"

    def test_csv_multiple_rows(self):
        apps = [
            PlanningApplication(reference="24/001/FUL"),
            PlanningApplication(reference="24/002/LBC"),
        ]
        with tempfile.NamedTemporaryFile(mode="r", suffix=".csv", delete=False) as f:
            path = f.name
        write_csv(apps, path)
        with open(path) as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 2


class TestWriteJson:
    def test_json_output_is_list(self):
        apps = [PlanningApplication(reference="24/00123/FUL")]
        with tempfile.NamedTemporaryFile(mode="r", suffix=".json", delete=False) as f:
            path = f.name
        write_json(apps, path)
        with open(path) as f:
            data = json.load(f)
        assert isinstance(data, list)
        assert data[0]["reference"] == "24/00123/FUL"

    def test_json_contains_all_fields(self):
        apps = [PlanningApplication(reference="X", ward="Headingley")]
        with tempfile.NamedTemporaryFile(mode="r", suffix=".json", delete=False) as f:
            path = f.name
        write_json(apps, path)
        with open(path) as f:
            data = json.load(f)
        assert data[0]["ward"] == "Headingley"
        assert "council" in data[0]


# ---------------------------------------------------------------------------
# Tests: field assignment mapping
# ---------------------------------------------------------------------------

class TestAssignField:
    def _scraper(self):
        return IdoxScraper("https://example.com/online-applications", delay=0)

    def test_assigns_address(self):
        app = PlanningApplication()
        self._scraper()._assign_field(app, "address", "10 Test St")
        assert app.address == "10 Test St"

    def test_assigns_proposal_to_description(self):
        app = PlanningApplication()
        self._scraper()._assign_field(app, "proposal", "Build extension")
        assert app.description == "Build extension"

    def test_does_not_overwrite_existing_value(self):
        app = PlanningApplication(address="Original")
        self._scraper()._assign_field(app, "address", "New value")
        assert app.address == "Original"

    def test_ignores_unknown_label(self):
        app = PlanningApplication()
        self._scraper()._assign_field(app, "some unknown field", "value")
        # Should not raise and no field changed
        assert app.reference == ""
