# Synthetic site fixtures

Hand-written HTML for 04-enrich.md section 13: invented businesses, one behaviour per file.
The domains in them are never contacted; tests serve them through `httpx.MockTransport`, fake
resolvers, fake renderers or Playwright request fulfilment.

Notes:

- `cf_email/home.html`: `data-cfemail` encodes `service@harborautorepair.com` (key 0x42); the
  protection-link fragment encodes `office@harborautorepair.com` (key 0x13).
- `charset/cp1252.bin` is windows-1252 without a meta charset; `utf8_with_latin1_header.bin` is
  UTF-8 meant to be served with `charset=ISO-8859-1`.
- `csr_empty/home.html` is over 20 KB of scripts with no visible text.
- Never edit a fixture to make a test pass; add a new one.
