# Daily Breakout Alert

This repo contains a cron-friendly script that fetches the Screener raw page and prints the rows from the breakout screen.

Default source:

- `https://www.screener.in/screen/raw/?sort=market+capitalization&order=desc&source_id=3890222&query=Return+on+equity+%3E15%25%0D%0AAND%0D%0AReturn+on+capital+employed+%3E+15%25%0D%0AAND%0AAverage+return+on+equity+3Years+%3E+15%25%0D%0AAND%0AAverage+return+on+capital+employed+3Years+%3E+15%25%0D%0AAND%0ADebt+to+equity+%3C+1%0D%0AAND%0APledged+percentage+%3C+10%25%0D%0AAND%0AMarket+Capitalization++%3E+500%0D%0AAND%0AReturn+over+1day+%3E+4`

## Run locally

```bash
python3 scripts/daily_breakout_alert.py
```

To parse the saved Screener page instead of fetching live data:

```bash
python3 scripts/daily_breakout_alert.py --input-file "sample-html/Query Results - Screener.html"
```

## JSON output

```bash
python3 scripts/daily_breakout_alert.py --format json
```

To output only company name, symbol, market capitalization, and 1-day return:

```bash
python3 scripts/daily_breakout_alert.py --selenium \
  --chrome-debugger-address localhost:9222 \
  --format json --summary
```

Every run also saves the WhatsApp-ready plain-text message in `messages/`:

```text
messages/breakout-alert-YYYY-MM-DD.txt
```

Use `--message-output-dir path/to/folder` to choose another folder.

The same folder also receives an HTML email version:

```text
messages/breakout-alert-YYYY-MM-DD.html
```

## Gmail delivery

Gmail can be automated through the same logged-in Chrome debugging profile. Log
in to Gmail in that Chrome window, then run:

```bash
python3 scripts/daily_breakout_alert.py \
  --selenium \
  --chrome-debugger-address localhost:9222 \
  --gmail-to your-email@gmail.com
```

The script saves both message versions locally before attempting delivery. Gmail
browser automation sends the plain-text alert format above; the HTML file is
kept for local preview. Gmail SMTP with an app password is more reliable for
scheduled production runs.

## Cron example

Run it every day at 5:00 PM IST:

```cron
0 17 * * * /usr/bin/env python3 /path/to/daily-breakout-alert/scripts/daily_breakout_alert.py >> /path/to/daily-breakout-alert/logs/breakout-alert.log 2>&1
```

## Email delivery

Set these environment variables before the cron run:

- `BREAKOUT_ALERT_EMAIL_TO`
- `BREAKOUT_ALERT_EMAIL_FROM`
- `BREAKOUT_ALERT_SMTP_HOST`
- `BREAKOUT_ALERT_SMTP_PORT`
- `BREAKOUT_ALERT_SMTP_USER`
- `BREAKOUT_ALERT_SMTP_PASSWORD`
- `BREAKOUT_ALERT_SMTP_SECURITY` (`starttls`, `ssl`, or `none`)

Example cron entry:

```cron
0 17 * * * BREAKOUT_ALERT_EMAIL_TO=you@example.com BREAKOUT_ALERT_EMAIL_FROM=alerts@example.com BREAKOUT_ALERT_SMTP_HOST=smtp.example.com BREAKOUT_ALERT_SMTP_PORT=587 BREAKOUT_ALERT_SMTP_USER=alerts@example.com BREAKOUT_ALERT_SMTP_PASSWORD=your-app-password BREAKOUT_ALERT_SMTP_SECURITY=starttls /usr/bin/env python3 /path/to/daily-breakout-alert/scripts/daily_breakout_alert.py >> /path/to/daily-breakout-alert/logs/breakout-alert.log 2>&1
```

## WhatsApp delivery

Set these environment variables before the cron run:

- `BREAKOUT_ALERT_WHATSAPP_TO` in `whatsapp:+E164` format
- `BREAKOUT_ALERT_WHATSAPP_FROM` in `whatsapp:+E164` format
- `BREAKOUT_ALERT_TWILIO_ACCOUNT_SID`
- `BREAKOUT_ALERT_TWILIO_AUTH_TOKEN`

By default, the sender falls back to the Twilio Sandbox number `whatsapp:+14155238886`.

Example cron entry:

```cron
0 17 * * * BREAKOUT_ALERT_WHATSAPP_TO=whatsapp:+91XXXXXXXXXX BREAKOUT_ALERT_TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx BREAKOUT_ALERT_TWILIO_AUTH_TOKEN=your-auth-token /usr/bin/env python3 /path/to/daily-breakout-alert/scripts/daily_breakout_alert.py >> /path/to/daily-breakout-alert/logs/breakout-alert.log 2>&1
```

Notes:

- The script scrapes the complete table, but sends a compact plain-text WhatsApp message containing company name, symbol, market cap, and 1-day return.
- Twilio/WhatsApp may require an approved template for business-initiated messages outside the 24-hour customer service window. See Twilio’s WhatsApp docs for the current rules.

## Screener login

If the screen requires your logged-in Screener session, set the `BREAKOUT_ALERT_COOKIE` environment variable to the `Cookie` header value from your browser session.

Example:

```bash
BREAKOUT_ALERT_COOKIE='sessionid=...; csrftoken=...' python3 scripts/daily_breakout_alert.py
```

If you prefer Selenium with a logged-in Chrome profile, install Selenium first:

```bash
python3 -m pip install selenium
```

Then either launch Chrome with your profile or attach to an already running Chrome instance:

```bash
python3 scripts/daily_breakout_alert.py \
  --selenium \
  --chrome-user-data-dir "$HOME/Library/Application Support/Google/Chrome" \
  --chrome-profile-directory "Default"
```

For current Chrome versions, start a separate debugging profile. This avoids the
existing Chrome profile lock and the restriction on remote debugging the default
profile:

```bash
open -na "Google Chrome" --args \
  --remote-debugging-port=9222 \
  --user-data-dir="/tmp/screener-selenium-profile"
python3 scripts/daily_breakout_alert.py --selenium --chrome-debugger-address localhost:9222
```

Log in to Screener in the new Chrome window before running the scraper. The
dedicated profile preserves that login for future runs.

Notes:

- The profile-based approach only works if Chrome can open that profile without an active lock.
- The debugger-address approach is the most reliable way to reuse an already logged-in session.
- You can still use `BREAKOUT_ALERT_COOKIE` instead of Selenium if you want a pure HTTP workflow.

## Notes

- The script defaults to `Asia/Kolkata`.
- If the Screener layout changes, update the parser in `scripts/daily_breakout_alert.py`.
