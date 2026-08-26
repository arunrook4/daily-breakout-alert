# Screener Scraper Status

Updated: 2026-08-26

## Completed

- Added a Python scraper for the configured Screener breakout screen.
- Added parsing for Screener HTML tables, including company names, links, headers, and row values.
- Added table and JSON output formats.
- Added a compact JSON summary containing company name, symbol, market cap, and 1-day return.
- Added automatic saving of the WhatsApp-ready message to `messages/breakout-alert-YYYY-MM-DD.txt` on every run.
- Added optional Gmail browser delivery through the same logged-in Chrome debugging profile.
- Changed the Gmail body to a market-cap-sorted plain-text alert with top 10, other breakouts, and quick stats.
- Added support for reading a saved HTML file for parser testing.
- Added authenticated HTTP support through the `BREAKOUT_ALERT_COOKIE` environment variable.
- Added optional email delivery through SMTP.
- Added optional WhatsApp delivery through Twilio.
- Added Selenium support with Chrome.
- Added Selenium options for:
  - Reusing a Chrome user-data directory and profile.
  - Attaching to an already running Chrome instance through a debugger address.
  - Selecting the Chrome binary.
  - Running headless.
- Added a clear error when Selenium receives a page without a Screener results table.
- Installed Selenium version `4.36.0`.
- Confirmed the installed Chrome binary at:
  `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`
- Confirmed that Selenium can start Chrome and load Screener.
- Confirmed that the parser compiles successfully with `python3 -B -m py_compile`.

## Current Result

Selenium currently loads Screener successfully, but the test used a fresh or unauthenticated browser session. Screener returned its register/login page instead of the requested results table.

The remaining issue is therefore authentication/session reuse, not Selenium installation or the HTML parser.

## Still To Do

- Open Chrome with the Screener account already logged in and expose a remote debugging port.
- Attach the scraper to that Chrome instance.
- Confirm that the requested screen returns a table and rows.
- Verify that all expected columns and company links are parsed correctly.
- Decide whether the production workflow should use:
  - Selenium with a persistent authenticated Chrome session, or
  - HTTP with a browser `Cookie` header.
- Configure the desired notification channel, if needed:
  - Email SMTP settings.
  - Twilio WhatsApp settings.
- Run the authenticated scraper manually and then configure cron.
- Add a scheduled-run health check or log monitoring after cron is enabled.

## Next Authentication Test

Close the normal Chrome windows, then launch a dedicated Chrome profile with remote debugging enabled:

```bash
open -na "Google Chrome" --args \
  --remote-debugging-port=9222 \
  --user-data-dir="/tmp/screener-selenium-profile"
```

In that Chrome window, log in to Screener and open the requested screen. Then run:

```bash
python3 scripts/daily_breakout_alert.py \
  --selenium \
  --chrome-binary "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --chrome-debugger-address localhost:9222 \
  --format json
```

Expected result: JSON containing the Screener headers and matching company rows. If the output says that no table was parsed, the Chrome instance is not authenticated, the screen URL did not load correctly, or Screener presented a login/register page.

## Security Notes

- Do not commit browser cookies, session IDs, passwords, or Twilio tokens.
- Do not paste the `BREAKOUT_ALERT_COOKIE` value into source files or this status document.
- A remote debugging port gives local processes access to the open Chrome session. Keep it bound to the local machine and close Chrome or disable the debugging instance when finished.
