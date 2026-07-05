# Single hardcoded client for the phase-1 MVP.
# Phase 2 will replace this with a per-client database record keyed by slug.

CLIENT = {
    "name": "Demo Restaurant",
    "brand_color": "#2563eb",
    # Build this from the client's Google Business Profile place ID:
    # https://search.google.com/local/writereview?placeid=<PLACE_ID>
    "google_review_url": "https://search.google.com/local/writereview?placeid=REPLACE_WITH_PLACE_ID",
    # Rating threshold at/above which the customer is sent to Google.
    "redirect_threshold": 4,
}
