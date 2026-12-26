## Accounts: see how much storage your files use

- The Account page has a Storage section with the full size of your uploaded files and the space they take in storage.
- `GET /api/v1/auth/me/storage` (session or API key) returns `raw_bytes` and `stored_bytes` for the signed-in account.
- The same content uploaded twice by one account counts once. Content that two accounts upload counts in full for each.
  Calculation files are compressed some time after upload, so `stored_bytes` can fall later.
- Display only: no limit applies and no upload is refused.
- No migration and no new environment variable.
