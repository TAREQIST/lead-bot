# Review Funnel - Phase 1 MVP

Single-client star-rating landing page for an NFC card / QR code. 4-5 stars
redirect the customer to the business's Google review page; 3 stars or fewer
show a private feedback form, stored locally instead of going public.

## Run it

```
pip install -r requirements.txt
python app.py
```

Open http://localhost:5000

## Configure your client

Edit `config.py`:

- `google_review_url` - build from the business's Google Business Profile
  place ID: `https://search.google.com/local/writereview?placeid=<PLACE_ID>`
- `name` / `brand_color` - shown on the landing page
- `redirect_threshold` - minimum star rating that redirects to Google (default 4)

Point your NFC tag / QR code at whatever URL this app is deployed on.

Low-rating feedback is appended to `data/feedback.csv` (created on first run,
git-ignored).

## What's next (not built yet)

- Multi-client support (DB-backed config keyed by URL slug, instead of one
  hardcoded client)
- Admin page to add clients / generate their QR code
- Email or Telegram notification when low-rating feedback comes in
