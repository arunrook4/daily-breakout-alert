#!/usr/bin/env python3
"""Fetch a Screener breakout table and optionally email it.

The script is designed for daily cron use:
- It fetches the configured Screener raw page.
- It parses the visible table rows.
- It prints a compact text report by default.
- It can send the report via SMTP when email settings are provided.
"""

from __future__ import annotations

import argparse
import base64
import csv
import html as html_lib
import io
import json
import os
import re
import smtplib
import sys
import time
import urllib.request
import urllib.parse
from dataclasses import asdict, dataclass
from datetime import date, datetime
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo


DEFAULT_URL = (
    "https://www.screener.in/screen/raw/?sort=market+capitalization&order=desc&source_id=3890222"
    "&query=Return+on+equity+%3E15%25%0D%0AAND%0D%0AReturn+on+capital+employed+%3E+15%25"
    "%0D%0AAND%0AAverage+return+on+equity+3Years+%3E+15%25%0D%0AAND%0AAverage+return+on+capital+employed+3Years+%3E+15%25"
    "%0D%0AAND%0ADebt+to+equity+%3C+1%0D%0AAND%0APledged+percentage+%3C+10%25%0D%0AAND%0AMarket+Capitalization++%3E+500"
    "%0D%0AAND%0AReturn+over+1day+%3E+4"
)
DEFAULT_TZ = "Asia/Kolkata"
DEFAULT_SUBJECT_PREFIX = "Daily Breakout Alert"
DEFAULT_WHATSAPP_FROM = "whatsapp:+14155238886"
DEFAULT_WHATSAPP_CHUNK_SIZE = 3200
DEFAULT_CHROME_USER_DATA_DIR = str(Path.home() / "Library/Application Support/Google/Chrome")
DEFAULT_CHROME_PROFILE_DIRECTORY = "Default"


@dataclass(frozen=True)
class ScreenerRow:
    sno: str
    name: str
    company_url: str = ""
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScreenerTable:
    headers: tuple[str, ...]
    rows: tuple[ScreenerRow, ...]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch a Screener raw table and print or email the rows."
    )
    parser.add_argument("--url", default=DEFAULT_URL, help="Screener raw URL to fetch.")
    parser.add_argument("--tz", default=DEFAULT_TZ, help="Timezone used for run date labeling.")
    parser.add_argument(
        "--date",
        help="Override the run date in YYYY-MM-DD format for testing/backfills.",
    )
    parser.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format for stdout.",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="For JSON output, include only company name, symbol, market cap, and 1-day return.",
    )
    parser.add_argument(
        "--message-output-dir",
        default=os.getenv("BREAKOUT_ALERT_MESSAGE_OUTPUT_DIR", "messages"),
        help="Directory for the WhatsApp-ready text message. Defaults to messages.",
    )
    parser.add_argument(
        "--gmail-to",
        default=os.getenv("BREAKOUT_ALERT_GMAIL_TO", ""),
        help="Recipient email for Gmail browser delivery. Defaults to BREAKOUT_ALERT_GMAIL_TO.",
    )
    parser.add_argument(
        "--gmail-subject",
        default=os.getenv("BREAKOUT_ALERT_GMAIL_SUBJECT", "Daily Breakout Alert"),
        help="Subject for Gmail browser delivery.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="HTTP timeout in seconds.",
    )
    parser.add_argument(
        "--cookie",
        default=os.getenv("BREAKOUT_ALERT_COOKIE", ""),
        help="Optional Cookie header value for authenticated Screener access. Defaults to BREAKOUT_ALERT_COOKIE.",
    )
    parser.add_argument(
        "--selenium",
        action="store_true",
        help="Fetch the page with Selenium and Chrome instead of direct HTTP.",
    )
    parser.add_argument(
        "--chrome-user-data-dir",
        default=os.getenv("BREAKOUT_ALERT_CHROME_USER_DATA_DIR", DEFAULT_CHROME_USER_DATA_DIR),
        help="Chrome user data directory for Selenium login reuse. Defaults to BREAKOUT_ALERT_CHROME_USER_DATA_DIR or the macOS Chrome profile path.",
    )
    parser.add_argument(
        "--chrome-profile-directory",
        default=os.getenv("BREAKOUT_ALERT_CHROME_PROFILE_DIRECTORY", DEFAULT_CHROME_PROFILE_DIRECTORY),
        help="Chrome profile directory name, such as Default or Profile 1.",
    )
    parser.add_argument(
        "--chrome-debugger-address",
        default=os.getenv("BREAKOUT_ALERT_CHROME_DEBUGGER_ADDRESS", ""),
        help="Attach Selenium to a running Chrome instance, for example localhost:9222.",
    )
    parser.add_argument(
        "--chrome-binary",
        default=os.getenv("BREAKOUT_ALERT_CHROME_BINARY", ""),
        help="Optional path to the Chrome binary.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run Chrome in headless mode when using Selenium.",
    )
    parser.add_argument(
        "--input-file",
        default="",
        help="Optional local HTML file to parse instead of fetching the URL.",
    )
    parser.add_argument(
        "--email-to",
        default=os.getenv("BREAKOUT_ALERT_EMAIL_TO", ""),
        help="Comma-separated recipient list. Defaults to BREAKOUT_ALERT_EMAIL_TO.",
    )
    parser.add_argument(
        "--email-from",
        default=os.getenv("BREAKOUT_ALERT_EMAIL_FROM", ""),
        help="Sender address. Defaults to BREAKOUT_ALERT_EMAIL_FROM.",
    )
    parser.add_argument(
        "--smtp-host",
        default=os.getenv("BREAKOUT_ALERT_SMTP_HOST", ""),
        help="SMTP host. Defaults to BREAKOUT_ALERT_SMTP_HOST.",
    )
    parser.add_argument(
        "--smtp-port",
        type=int,
        default=int(os.getenv("BREAKOUT_ALERT_SMTP_PORT", "587")),
        help="SMTP port. Defaults to BREAKOUT_ALERT_SMTP_PORT or 587.",
    )
    parser.add_argument(
        "--smtp-user",
        default=os.getenv("BREAKOUT_ALERT_SMTP_USER", ""),
        help="SMTP username. Defaults to BREAKOUT_ALERT_SMTP_USER.",
    )
    parser.add_argument(
        "--smtp-password",
        default=os.getenv("BREAKOUT_ALERT_SMTP_PASSWORD", ""),
        help="SMTP password or app password. Defaults to BREAKOUT_ALERT_SMTP_PASSWORD.",
    )
    parser.add_argument(
        "--smtp-security",
        choices=("starttls", "ssl", "none"),
        default=os.getenv("BREAKOUT_ALERT_SMTP_SECURITY", "starttls"),
        help="SMTP transport security. Defaults to BREAKOUT_ALERT_SMTP_SECURITY or starttls.",
    )
    parser.add_argument(
        "--subject-prefix",
        default=os.getenv("BREAKOUT_ALERT_SUBJECT_PREFIX", DEFAULT_SUBJECT_PREFIX),
        help="Email subject prefix. Defaults to BREAKOUT_ALERT_SUBJECT_PREFIX or a built-in value.",
    )
    parser.add_argument(
        "--whatsapp-to",
        default=os.getenv("BREAKOUT_ALERT_WHATSAPP_TO", ""),
        help="Recipient phone number in whatsapp:+E164 format. Defaults to BREAKOUT_ALERT_WHATSAPP_TO.",
    )
    parser.add_argument(
        "--whatsapp-from",
        default=os.getenv("BREAKOUT_ALERT_WHATSAPP_FROM", DEFAULT_WHATSAPP_FROM),
        help="Sender phone number in whatsapp:+E164 format. Defaults to BREAKOUT_ALERT_WHATSAPP_FROM or the Twilio sandbox number.",
    )
    parser.add_argument(
        "--twilio-account-sid",
        default=os.getenv("BREAKOUT_ALERT_TWILIO_ACCOUNT_SID", os.getenv("TWILIO_ACCOUNT_SID", "")),
        help="Twilio Account SID. Defaults to BREAKOUT_ALERT_TWILIO_ACCOUNT_SID or TWILIO_ACCOUNT_SID.",
    )
    parser.add_argument(
        "--twilio-auth-token",
        default=os.getenv("BREAKOUT_ALERT_TWILIO_AUTH_TOKEN", os.getenv("TWILIO_AUTH_TOKEN", "")),
        help="Twilio Auth Token. Defaults to BREAKOUT_ALERT_TWILIO_AUTH_TOKEN or TWILIO_AUTH_TOKEN.",
    )
    return parser.parse_args()


def fetch_text(url: str, timeout: int, cookie: str = "") -> str:
    return fetch_url_text(url, timeout, cookie=cookie)


def fetch_text_selenium(
    url: str,
    timeout: int,
    *,
    chrome_user_data_dir: str,
    chrome_profile_directory: str,
    chrome_debugger_address: str,
    chrome_binary: str,
    headless: bool,
) -> str:
    try:
        from selenium import webdriver
        from selenium.common.exceptions import SessionNotCreatedException, TimeoutException
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError as exc:
        raise RuntimeError(
            "Selenium is not installed. Install it with `pip install selenium` before using --selenium."
        ) from exc

    options = Options()
    if chrome_binary:
        options.binary_location = chrome_binary
    if headless:
        options.add_argument("--headless=new")
    if chrome_debugger_address:
        options.debugger_address = chrome_debugger_address
    else:
        if chrome_user_data_dir:
            options.add_argument(f"--user-data-dir={chrome_user_data_dir}")
        if chrome_profile_directory:
            options.add_argument(f"--profile-directory={chrome_profile_directory}")

    options.add_argument("--window-size=1400,1000")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--disable-notifications")

    try:
        driver = webdriver.Chrome(service=Service(), options=options)
    except SessionNotCreatedException as exc:
        if chrome_debugger_address:
            raise RuntimeError(
                f"Could not attach to Chrome at {chrome_debugger_address}. "
                "Start Chrome with --remote-debugging-port=9222 and a separate "
                "--user-data-dir, then log in to Screener in that Chrome window."
            ) from exc
        raise
    try:
        driver.set_page_load_timeout(timeout)
        driver.get(url)

        wait = WebDriverWait(driver, timeout)
        try:
            wait.until(lambda d: d.execute_script("return document.readyState") == "complete")
        except TimeoutException:
            pass

        end_time = time.monotonic() + timeout
        last_page_source = ""
        while time.monotonic() < end_time:
            page_source = driver.page_source
            if "<table" in page_source.lower():
                return page_source
            last_page_source = page_source
            time.sleep(0.5)
        return last_page_source or driver.page_source
    finally:
        # Keep an externally managed debugging session available for later steps,
        # such as opening Gmail after reading Screener.
        if not chrome_debugger_address:
            driver.quit()


def fetch_url_text(
    url: str,
    timeout: int,
    method: str = "GET",
    data: Optional[bytes] = None,
    cookie: str = "",
) -> str:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
        )
    }
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers=headers,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "ignore")


def build_export_url(url: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    path = parts.path
    if path.endswith("/screen/raw/"):
        path = path[:-len("/screen/raw/")] + "/api/export/screen/"
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["url_name"] = "raw_query"
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), parts.fragment))


def parse_run_date(raw: Optional[str], tz_name: str) -> date:
    tz = ZoneInfo(tz_name)
    if raw:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    return datetime.now(tz).date()


def clean_cell(value: str) -> str:
    text = html_lib.unescape(value).replace("\xa0", " ").strip()
    return re.sub(r"\s+", " ", text)


class ScreenerHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[dict[str, Any]] = []
        self._in_table = False
        self._in_thead = False
        self._in_tbody = False
        self._in_tr = False
        self._in_cell = False
        self._current_table: Optional[dict[str, Any]] = None
        self._current_row: list[str] = []
        self._current_cell_parts: list[str] = []
        self._current_cell_href: str = ""
        self._current_row_href: str = ""
        self._cell_tag = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        attr_map = {key: (value or "") for key, value in attrs}
        if tag == "table":
            self._in_table = True
            self._current_table = {"headers": [], "rows": []}
            self.tables.append(self._current_table)
            return
        if not self._in_table:
            return
        if tag == "thead":
            self._in_thead = True
            return
        if tag == "tbody":
            self._in_tbody = True
            return
        if tag == "tr":
            self._in_tr = True
            self._current_row = []
            self._current_row_href = ""
            return
        if tag in {"th", "td"} and self._in_tr:
            self._in_cell = True
            self._cell_tag = tag
            self._current_cell_parts = []
            self._current_cell_href = ""
            if tag == "td" and self._current_row_href == "" and attr_map.get("href"):
                self._current_row_href = attr_map["href"]
            return
        if tag == "a" and self._in_cell and not self._current_cell_href and attr_map.get("href"):
            self._current_cell_href = attr_map["href"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._in_table:
            self._in_table = False
            self._in_thead = False
            self._in_tbody = False
            self._in_tr = False
            self._in_cell = False
            self._current_table = None
            return
        if not self._in_table:
            return
        if tag == "thead":
            self._in_thead = False
            return
        if tag == "tbody":
            self._in_tbody = False
            return
        if tag in {"th", "td"} and self._in_cell:
            cell_text = clean_cell("".join(self._current_cell_parts))
            self._current_row.append(cell_text)
            self._in_cell = False
            if self._cell_tag == "td" and len(self._current_row) == 2 and self._current_cell_href:
                self._current_row_href = self._current_cell_href
            return
        if tag == "tr" and self._in_tr:
            if self._current_table is not None and self._current_row:
                headers = self._current_table.setdefault("headers", [])
                rows = self._current_table.setdefault("rows", [])
                header_like = (
                    len(self._current_row) >= 2
                    and self._current_row[0].strip().lower().rstrip(".") in {"s.no", "sno"}
                    and self._current_row[1].strip().lower() == "name"
                )
                if not headers and header_like:
                    headers.extend(self._current_row)
                elif self._in_tbody and not header_like:
                    rows.append((tuple(self._current_row), self._current_row_href))
            self._in_tr = False
            self._current_row = []
            self._current_row_href = ""

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_cell_parts.append(data)


def extract_table(raw_html: str) -> ScreenerTable:
    parser = ScreenerHTMLParser()
    parser.feed(raw_html)

    best_headers: tuple[str, ...] = ()
    best_rows: tuple[ScreenerRow, ...] = ()

    for table in parser.tables:
        headers = tuple(str(item) for item in table.get("headers", []))
        if not headers:
            continue
        header_text = " ".join(headers).lower()
        if "s.no." not in header_text or "name" not in header_text:
            continue

        parsed_rows: list[ScreenerRow] = []
        for cells, href in table.get("rows", []):
            if not cells:
                continue
            first = clean_cell(cells[0]).rstrip(".")
            if not re.fullmatch(r"\d+", first):
                continue
            values = tuple(clean_cell(cell) for cell in cells[1:])
            name = values[0] if values else ""
            remaining_values = values[1:] if len(values) > 1 else ()
            parsed_rows.append(
                ScreenerRow(
                    sno=first,
                    name=name,
                    company_url=html_lib.unescape(href).strip(),
                    values=remaining_values,
                )
            )

        if len(parsed_rows) > len(best_rows):
            best_headers = headers
            best_rows = tuple(parsed_rows)

    return ScreenerTable(headers=best_headers, rows=best_rows)


def extract_table_from_delimited_text(raw_text: str) -> ScreenerTable:
    lines = [line for line in raw_text.splitlines() if line.strip()]
    if not lines:
        return ScreenerTable(headers=(), rows=())

    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t|;")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(io.StringIO(raw_text), dialect)
    rows = [[clean_cell(cell) for cell in row] for row in reader if any(clean_cell(cell) for cell in row)]
    if not rows:
        return ScreenerTable(headers=(), rows=())

    headers = tuple(rows[0])
    body = rows[1:]
    parsed_rows: list[ScreenerRow] = []
    for row in body:
        if len(row) < 2:
            continue
        first = clean_cell(row[0]).rstrip(".")
        if not re.fullmatch(r"\d+", first):
            continue
        name = row[1]
        parsed_rows.append(
            ScreenerRow(
                sno=first,
                name=name,
                company_url="",
                values=tuple(row[2:]),
            )
        )

    return ScreenerTable(headers=headers, rows=tuple(parsed_rows))


def build_report_text(table: ScreenerTable, run_date: date, source_url: str) -> str:
    if not table.rows:
        return f"No rows parsed from Screener page on {run_date.isoformat()}.\nSource: {source_url}"

    headers = list(table.headers)
    data = [[row.sno, row.name, *row.values] for row in table.rows]
    widths = [len(header) for header in headers]
    for row in data:
        for idx, value in enumerate(row):
            if idx < len(widths):
                widths[idx] = max(widths[idx], len(value))
            else:
                widths.append(len(value))

    lines = [
        f"Daily Breakout Alert - {run_date.isoformat()}",
        f"Source: {source_url}",
        f"Rows: {len(table.rows)}",
        "",
        " | ".join(header.ljust(widths[idx]) for idx, header in enumerate(headers)),
        "-+-".join("-" * width for width in widths),
    ]
    for row in data:
        lines.append(
            " | ".join(
                value.ljust(widths[idx]) if idx < len(widths) else value
                for idx, value in enumerate(row)
            )
        )
    return "\n".join(lines)


def build_report_json(table: ScreenerTable, run_date: date, source_url: str) -> str:
    payload = {
        "run_date": run_date.isoformat(),
        "source_url": source_url,
        "count": len(table.rows),
        "headers": list(table.headers),
        "items": [asdict(row) for row in table.rows],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def build_summary_json(table: ScreenerTable) -> str:
    header_indexes = {
        clean_cell(header).lower(): index for index, header in enumerate(table.headers)
    }
    market_cap_index = next(
        (index for header, index in header_indexes.items() if "mar cap" in header),
        None,
    )
    return_index = next(
        (index for header, index in header_indexes.items() if header == "1day return %"),
        None,
    )

    items: list[dict[str, str]] = []
    for row in table.rows:
        all_values = (row.sno, row.name, *row.values)
        symbol_match = re.search(r"/company/([^/]+)/", row.company_url)
        items.append(
            {
                "company_name": row.name,
                "symbol": symbol_match.group(1) if symbol_match else "",
                "market_cap": (
                    all_values[market_cap_index]
                    if market_cap_index is not None and market_cap_index < len(all_values)
                    else ""
                ),
                "return_1day_percent": (
                    all_values[return_index]
                    if return_index is not None and return_index < len(all_values)
                    else ""
                ),
            }
        )
    return json.dumps(items, ensure_ascii=False, indent=2)


def build_summary_text(table: ScreenerTable, run_date: date, source_url: str) -> str:
    header_indexes = {
        clean_cell(header).lower(): index for index, header in enumerate(table.headers)
    }
    market_cap_index = next(
        (index for header, index in header_indexes.items() if "mar cap" in header),
        None,
    )
    return_index = next(
        (index for header, index in header_indexes.items() if header == "1day return %"),
        None,
    )

    lines = [f"Daily Breakout Alert - {run_date.isoformat()}", ""]
    for row in table.rows:
        all_values = (row.sno, row.name, *row.values)
        symbol_match = re.search(r"/company/([^/]+)/", row.company_url)
        symbol = symbol_match.group(1) if symbol_match else ""
        market_cap = (
            all_values[market_cap_index]
            if market_cap_index is not None and market_cap_index < len(all_values)
            else "N/A"
        )
        return_1day = (
            all_values[return_index]
            if return_index is not None and return_index < len(all_values)
            else "N/A"
        )
        lines.append(
            f"{row.name} ({symbol}) | Market Cap: {market_cap} Cr | 1D Return: {return_1day}%"
        )

    if not table.rows:
        lines.append("No matching companies found.")
    return "\n".join(lines)


def format_indian_number(value: float) -> str:
    rounded = str(int(round(value)))
    if len(rounded) <= 3:
        return rounded
    last_three = rounded[-3:]
    remaining = rounded[:-3]
    groups: list[str] = []
    while remaining:
        groups.insert(0, remaining[-2:])
        remaining = remaining[:-2]
    return ",".join(groups + [last_three])


def build_alert_message_text(table: ScreenerTable, run_date: date) -> str:
    header_indexes = {
        clean_cell(header).lower(): index for index, header in enumerate(table.headers)
    }
    market_cap_index = next(
        (index for header, index in header_indexes.items() if "mar cap" in header),
        None,
    )
    return_index = next(
        (index for header, index in header_indexes.items() if header == "1day return %"),
        None,
    )

    records: list[tuple[ScreenerRow, float, float]] = []
    for row in table.rows:
        values = (row.sno, row.name, *row.values)
        try:
            market_cap = float(values[market_cap_index]) if market_cap_index is not None else 0.0
        except (IndexError, ValueError):
            market_cap = 0.0
        try:
            return_1day = float(values[return_index]) if return_index is not None else 0.0
        except (IndexError, ValueError):
            return_1day = 0.0
        records.append((row, market_cap, return_1day))

    records.sort(key=lambda item: item[1], reverse=True)
    date_display = run_date.strftime("%d %b %Y")
    lines = [
        "🚨 DAILY BREAKOUT ALERT",
        date_display,
        "",
        f"{len(records)} stocks crossed the breakout criteria",
        "",
        "RANK  STOCK                  MKT CAP           1D",
        "────────────────────────────────────────────────────",
    ]

    for rank, (row, market_cap, return_1day) in enumerate(records[:10], start=1):
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, str(rank))
        market_cap_display = f"₹{format_indian_number(market_cap)} Cr"
        lines.append(
            f"{medal:<5} {row.name[:21]:<21} {market_cap_display:>16} "
            f"{return_1day:+.2f}%"
        )

    lines.extend(
        [
            "",
            "────────────────────────────────────────────────────",
            "",
            "📈 OTHER BREAKOUTS",
            "",
        ]
    )
    for row, market_cap, return_1day in records[10:]:
        market_cap_display = f"₹{format_indian_number(market_cap)} Cr"
        lines.append(
            f"{row.name[:21]:<21} {market_cap_display:>16} "
            f"{return_1day:+.2f}%"
        )

    returns = [return_1day for _, _, return_1day in records]
    highest = max(returns, default=0.0)
    lowest = min(returns, default=0.0)
    lines.extend(
        [
            "",
            "────────────────────────────────────────────────────",
            "",
            "⚡ Quick Stats",
            "",
            f"Highest Gain       {highest:+.2f}%",
            f"Lowest Gain        {lowest:+.2f}%",
            f"Stocks Found       {len(records):>5}",
            "",
            "⚠️ Informational only — not investment advice.",
        ]
    )
    return "\n".join(lines)


def save_message(text: str, output_dir: str, run_date: date) -> Path:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"breakout-alert-{run_date.isoformat()}.txt"
    path.write_text(text + "\n", encoding="utf-8")
    return path


def save_message_html(html: str, output_dir: str, run_date: date) -> Path:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"breakout-alert-{run_date.isoformat()}.html"
    path.write_text(html, encoding="utf-8")
    return path


def build_template_email_html(table: ScreenerTable, run_date: date, source_url: str) -> str:
    header_indexes = {
        clean_cell(header).lower(): index for index, header in enumerate(table.headers)
    }
    market_cap_index = next(
        (index for header, index in header_indexes.items() if "mar cap" in header),
        None,
    )
    return_index = next(
        (index for header, index in header_indexes.items() if header == "1day return %"),
        None,
    )

    rows: list[str] = []
    for row in table.rows:
        all_values = (row.sno, row.name, *row.values)
        symbol_match = re.search(r"/company/([^/]+)/", row.company_url)
        symbol = symbol_match.group(1) if symbol_match else ""
        market_cap = (
            all_values[market_cap_index]
            if market_cap_index is not None and market_cap_index < len(all_values)
            else "N/A"
        )
        return_1day = (
            all_values[return_index]
            if return_index is not None and return_index < len(all_values)
            else "N/A"
        )
        try:
            market_cap_display = f"{float(market_cap):,.2f} Cr"
        except ValueError:
            market_cap_display = f"{market_cap} Cr"
        try:
            return_value = float(return_1day)
            return_display = f"{return_value:+.2f}%"
            return_color = "#059669" if return_value >= 0 else "#dc2626"
        except ValueError:
            return_display = html_lib.escape(return_1day)
            return_color = "#6b7280"

        rows.append(
            f"""\
                <tr>
                  <td style="padding:14px 10px; border-bottom:1px solid #e5e7eb;">
                    <div style="font-weight:bold; color:#111827;">{html_lib.escape(row.name)}</div>
                    <div style="margin-top:3px; font-size:12px; color:#9ca3af;">{html_lib.escape(symbol)}</div>
                  </td>
                  <td align="right" style="padding:14px 10px; border-bottom:1px solid #e5e7eb;">
                    {html_lib.escape(market_cap_display)}
                  </td>
                  <td align="right" style="padding:14px 10px; border-bottom:1px solid #e5e7eb; color:{return_color}; font-weight:bold;">
                    {return_display}
                  </td>
                </tr>"""
        )

    if not rows:
        rows.append(
            '<tr><td colspan="3" style="padding:14px 10px;">No matching companies found.</td></tr>'
        )

    date_display = run_date.strftime("%d %B %Y")
    return f"""\
<!DOCTYPE html>
<html lang="en">
<body style="margin:0; padding:0; background:#f4f6f8; font-family:Arial, Helvetica, sans-serif; color:#1f2937;">
  <table width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#f4f6f8;">
    <tr><td align="center" style="padding:30px 15px;">
      <table width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:720px; background:#ffffff; border-radius:12px; overflow:hidden;">
        <tr><td style="padding:28px 30px; background:#111827;">
          <div style="font-size:24px; font-weight:bold; color:#ffffff;">Daily Breakout Alert</div>
          <div style="margin-top:6px; font-size:14px; color:#9ca3af;">{date_display}</div>
        </td></tr>
        <tr><td style="padding:24px 30px 12px 30px;">
          <div style="font-size:14px; color:#6b7280;">Stocks showing strong 1-day momentum</div>
          <div style="margin-top:6px; font-size:28px; font-weight:bold; color:#111827;">{len(table.rows)} Breakouts</div>
        </td></tr>
        <tr><td style="padding:12px 20px 25px 20px;">
          <table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse; font-size:13px;">
            <tr style="background:#f3f4f6;">
              <th align="left" style="padding:12px 10px; color:#6b7280; font-weight:bold;">Company</th>
              <th align="right" style="padding:12px 10px; color:#6b7280; font-weight:bold;">Market Cap</th>
              <th align="right" style="padding:12px 10px; color:#6b7280; font-weight:bold;">1D Return</th>
            </tr>
            {''.join(rows)}
          </table>
          <p style="margin-top:18px; font-size:12px; color:#9ca3af;">Source: {html_lib.escape(source_url)}</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>
"""


def send_gmail_selenium(
    *,
    recipient: str,
    subject: str,
    body_text: str,
    timeout: int,
    chrome_debugger_address: str,
    chrome_binary: str,
) -> None:
    try:
        from selenium import webdriver
        from selenium.common.exceptions import TimeoutException
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError as exc:
        raise RuntimeError("Selenium is required for Gmail browser delivery.") from exc

    if not chrome_debugger_address:
        raise RuntimeError(
            "Gmail browser delivery requires --chrome-debugger-address, "
            "because it reuses the logged-in Chrome session."
        )

    options = Options()
    if chrome_binary:
        options.binary_location = chrome_binary
    options.debugger_address = chrome_debugger_address
    driver = webdriver.Chrome(service=Service(), options=options)
    wait = WebDriverWait(driver, timeout)

    def wait_for_visible(selectors: tuple[str, ...], root: Any = None) -> Any:
        def find_element(current_driver: Any) -> Any:
            search_root = root or current_driver
            for selector in selectors:
                for element in search_root.find_elements(By.CSS_SELECTOR, selector):
                    if element.is_displayed() and element.is_enabled():
                        return element
            return False

        return wait.until(find_element)

    try:
        driver.set_page_load_timeout(timeout)
        gmail_handle = None
        for handle in driver.window_handles:
            driver.switch_to.window(handle)
            if driver.current_url.startswith("https://mail.google.com/"):
                gmail_handle = handle
                break
        if gmail_handle is None:
            driver.switch_to.window(driver.window_handles[0])
            driver.get("https://mail.google.com/mail/u/0/#inbox")
        else:
            driver.switch_to.window(gmail_handle)
            if not driver.current_url.startswith("https://mail.google.com/"):
                driver.get("https://mail.google.com/mail/u/0/#inbox")
        compose = wait_for_visible(
            (
                'div[role="button"][gh="cm"]',
                'button[gh="cm"]',
                'div[role="button"][data-tooltip="Compose"]',
                '[command="create"]',
            )
        )
        driver.execute_script("arguments[0].click();", compose)

        compose_dialog = wait.until(
            lambda current_driver: next(
                (
                    dialog
                    for dialog in current_driver.find_elements(By.CSS_SELECTOR, '[role="dialog"]')
                    if dialog.is_displayed()
                ),
                False,
            )
        )

        recipient_input = wait_for_visible(
            (
                'input[aria-label="To recipients"]',
                'textarea[name="to"]',
                'input[name="to"]',
            ),
            compose_dialog,
        )
        recipient_input.send_keys(recipient)
        recipient_input.send_keys("\n")

        subject_input = wait_for_visible(
            ('input[name="subjectbox"]',),
            compose_dialog,
        )
        subject_input.send_keys(subject)

        body_input = wait_for_visible(
            (
                'div[contenteditable="true"][aria-label="Message Body"]',
                'div[contenteditable="true"][role="textbox"]',
                'textarea[aria-label="Message Body"]',
            ),
            compose_dialog,
        )
        body_input.click()
        try:
            from selenium.webdriver.common.keys import Keys
            body_input.send_keys(Keys.CONTROL + "a")
            body_input.send_keys(Keys.BACKSPACE)
            body_input.send_keys(Keys.COMMAND + "a")
            body_input.send_keys(Keys.BACKSPACE)
        except Exception:
            pass

        try:
            body_input.send_keys(body_text)
        except Exception:
            body_html = html_lib.escape(body_text).replace("\n", "<br>")
            driver.execute_script(
                "if (arguments[0].tagName.toLowerCase() === 'textarea') { "
                "  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set; "
                "  setter.call(arguments[0], arguments[1]); "
                "} else { arguments[0].innerHTML = arguments[2]; } "
                "arguments[0].dispatchEvent(new InputEvent('input', "
                "{bubbles: true, inputType: 'insertText', data: null})); "
                "arguments[0].dispatchEvent(new Event('change', {bubbles: true}));",
                body_input,
                body_text,
                body_html,
            )

        send_button = wait_for_visible(
            (
                'div[role="button"][aria-label^="Send"]',
                'div[role="button"][data-tooltip^="Send"]',
                'div[role="button"][aria-label*="Send"]',
                'div[role="button"][data-tooltip*="Send"]',
                '.T-I.J-J5-Ji.aoO.v7.T-I-atl.L3',
            ),
            compose_dialog,
        )
        driver.execute_script("arguments[0].click();", send_button)
        wait.until(
            lambda current_driver: any(
                "message sent" in (element.text or "").lower()
                for element in current_driver.find_elements(By.CSS_SELECTOR, '[role="alert"]')
            )
            or not any(
                dialog.is_displayed()
                for dialog in current_driver.find_elements(By.CSS_SELECTOR, '[role="dialog"]')
            )
        )
    except TimeoutException as exc:
        raise RuntimeError(
            "Gmail did not expose the expected compose controls "
            f"(URL: {driver.current_url}, title: {driver.title}). "
            "Make sure Gmail is logged in in the Chrome debugging profile "
            "and that the inbox is visible."
        ) from exc
    finally:
        driver.quit()


def build_report_html(table: ScreenerTable, run_date: date, source_url: str) -> str:
    title = f"Daily Breakout Alert - {run_date.isoformat()}"
    if not table.rows:
        return f"""\
<html>
  <body style="font-family: Arial, sans-serif; color: #0f172a; line-height: 1.5;">
    <h2 style="margin: 0 0 12px 0;">{html_lib.escape(title)}</h2>
    <p>No rows were parsed from the Screener page.</p>
    <p style="font-size: 12px; color: #475569;">Source: {html_lib.escape(source_url)}</p>
  </body>
    </html>
"""


def build_whatsapp_text(table: ScreenerTable, run_date: date, source_url: str) -> str:
    return build_report_text(table, run_date, source_url)


def chunk_text(text: str, limit: int) -> list[str]:
    lines = text.splitlines()
    chunks: list[str] = []
    current = ""

    for line in lines:
        addition = line if not current else f"{current}\n{line}"
        if len(addition) <= limit:
            current = addition
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(line) <= limit:
            current = line
            continue
        start = 0
        while start < len(line):
            chunks.append(line[start : start + limit])
            start += limit

    if current:
        chunks.append(current)
    return chunks


def send_whatsapp_text(
    *,
    account_sid: str,
    auth_token: str,
    sender: str,
    recipient: str,
    body: str,
    timeout: int = 20,
) -> None:
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    data = urllib.parse.urlencode({"From": sender, "To": recipient, "Body": body}).encode("utf-8")
    credentials = f"{account_sid}:{auth_token}".encode("utf-8")
    token = base64.b64encode(credentials).decode("ascii")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Basic {token}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read()


def send_whatsapp_report(
    *,
    account_sid: str,
    auth_token: str,
    sender: str,
    recipient: str,
    text: str,
    timeout: int = 20,
) -> int:
    chunks = chunk_text(text, DEFAULT_WHATSAPP_CHUNK_SIZE)
    for chunk in chunks:
        send_whatsapp_text(
            account_sid=account_sid,
            auth_token=auth_token,
            sender=sender,
            recipient=recipient,
            body=chunk,
            timeout=timeout,
        )
    return len(chunks)

    def cell(value: str, tag: str = "td") -> str:
        style = "padding:10px 12px;border-bottom:1px solid #e2e8f0;"
        return f"<{tag} style=\"{style}\">{html_lib.escape(value)}</{tag}>"

    rows_html = []
    for row in table.rows:
        row_cells = [cell(row.sno), cell(row.name)]
        row_cells.extend(cell(value) for value in row.values)
        rows_html.append("<tr>" + "".join(row_cells) + "</tr>")

    header_html = "".join(cell(header, "th") for header in table.headers)

    return f"""\
<html>
  <body style="font-family: Arial, sans-serif; color: #0f172a; line-height: 1.5;">
    <h2 style="margin: 0 0 12px 0;">{html_lib.escape(title)}</h2>
    <p style="margin: 0 0 10px 0;">Rows: {len(table.rows)}</p>
    <table cellpadding="0" cellspacing="0" style="border-collapse: collapse; width: 100%; max-width: 1200px; font-size: 13px;">
      <thead>
        <tr style="background: #111827; color: #ffffff;">
          {header_html}
        </tr>
      </thead>
      <tbody>
        {''.join(rows_html)}
      </tbody>
    </table>
    <p style="margin-top: 12px; font-size: 12px; color: #475569;">Source: {html_lib.escape(source_url)}</p>
  </body>
</html>
"""


def build_email_message(
    *,
    subject: str,
    text_body: str,
    html_body: str,
    sender: str,
    recipients: list[str],
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.set_content(text_body)
    message.add_alternative(html_body, subtype="html")
    return message


def send_email(
    *,
    subject: str,
    text_body: str,
    html_body: str,
    sender: str,
    recipients: list[str],
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    smtp_security: str,
) -> None:
    message = build_email_message(
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        sender=sender,
        recipients=recipients,
    )

    if smtp_security == "ssl":
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as client:
            if smtp_user:
                client.login(smtp_user, smtp_password)
            client.send_message(message)
        return

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as client:
        if smtp_security == "starttls":
            client.starttls()
        if smtp_user:
            client.login(smtp_user, smtp_password)
        client.send_message(message)


def main() -> int:
    args = parse_args()
    run_date = parse_run_date(args.date, args.tz)
    if args.input_file:
        with open(args.input_file, "r", encoding="utf-8", errors="ignore") as handle:
            raw_text = handle.read()
        table = extract_table(raw_text)
        source_used = args.input_file
    else:
        if args.selenium:
            raw_text = fetch_text_selenium(
                args.url,
                args.timeout,
                chrome_user_data_dir=args.chrome_user_data_dir,
                chrome_profile_directory=args.chrome_profile_directory,
                chrome_debugger_address=args.chrome_debugger_address,
                chrome_binary=args.chrome_binary,
                headless=args.headless,
            )
        else:
            raw_text = fetch_text(args.url, args.timeout, cookie=args.cookie)
        table = extract_table(raw_text)
        source_used = args.url
        if not table.rows and not args.selenium:
            export_url = build_export_url(args.url)
            export_text = fetch_url_text(
                export_url,
                args.timeout,
                method="POST",
                data=urllib.parse.urlencode({"url_name": "raw_query"}).encode("utf-8"),
                cookie=args.cookie,
            )
            export_table = extract_table_from_delimited_text(export_text)
            if export_table.rows:
                table = export_table
                source_used = export_url
        elif not table.rows and args.selenium:
            print(
                "No table was parsed from the Selenium page source. "
                "This usually means Chrome opened without an authenticated Screener session.",
                file=sys.stderr,
            )
            return 1

    report_text = build_report_text(table, run_date, source_used)
    report_html = build_report_html(table, run_date, source_used)
    message_text = build_summary_text(table, run_date, source_used)
    message_html = build_template_email_html(table, run_date, source_used)
    message_path = save_message(message_text, args.message_output_dir, run_date)
    message_html_path = save_message_html(message_html, args.message_output_dir, run_date)
    print(f"Message saved: {message_path}", file=sys.stderr)
    print(f"HTML message saved: {message_html_path}", file=sys.stderr)
    subject = f"{args.subject_prefix} - {run_date.isoformat()}"

    if args.format == "json":
        if args.summary:
            print(build_summary_json(table))
        else:
            print(build_report_json(table, run_date, source_used))
    else:
        print(report_text)

    email_to = [item.strip() for item in args.email_to.split(",") if item.strip()]
    if email_to:
        if not args.email_from:
            print("Email skipped: BREAKOUT_ALERT_EMAIL_FROM is not set.", file=sys.stderr)
        elif not args.smtp_host:
            print("Email skipped: BREAKOUT_ALERT_SMTP_HOST is not set.", file=sys.stderr)
        else:
            send_email(
                subject=subject,
                text_body=report_text,
                html_body=report_html,
                sender=args.email_from,
                recipients=email_to,
                smtp_host=args.smtp_host,
                smtp_port=args.smtp_port,
                smtp_user=args.smtp_user,
                smtp_password=args.smtp_password,
                smtp_security=args.smtp_security,
            )

    if args.whatsapp_to:
        if not args.twilio_account_sid:
            print("WhatsApp skipped: BREAKOUT_ALERT_TWILIO_ACCOUNT_SID is not set.", file=sys.stderr)
            return 1
        if not args.twilio_auth_token:
            print("WhatsApp skipped: BREAKOUT_ALERT_TWILIO_AUTH_TOKEN is not set.", file=sys.stderr)
            return 1
        whatsapp_text = message_text
        try:
            sent_count = send_whatsapp_report(
                account_sid=args.twilio_account_sid,
                auth_token=args.twilio_auth_token,
                sender=args.whatsapp_from,
                recipient=args.whatsapp_to,
                text=whatsapp_text,
                timeout=args.timeout,
            )
            print(f"WhatsApp sent: {sent_count} message(s) to {args.whatsapp_to}", file=sys.stderr)
        except Exception as exc:
            print(f"WhatsApp send failed: {exc}", file=sys.stderr)
            return 1

    if args.gmail_to:
        try:
            send_gmail_selenium(
                recipient=args.gmail_to,
                subject=args.gmail_subject,
                body_text=message_text,
                timeout=args.timeout,
                chrome_debugger_address=args.chrome_debugger_address,
                chrome_binary=args.chrome_binary,
            )
            print(f"Gmail sent to {args.gmail_to}", file=sys.stderr)
        except Exception as exc:
            print(f"Gmail send failed: {exc}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
