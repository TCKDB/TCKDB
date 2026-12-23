## Accounts: change or reset a password

- The Account page has a Password section: give the current password and a new one. Every other session of the account ends and the browser that made the change stays signed in. API keys keep working.
- New route `POST /api/v1/auth/password` (session only). A wrong current password is 403 `current_password_incorrect`; attempts share the sign-in rate limit.
- `./tckdb reset-password USER` sets a new password for an account whose password is lost and ends its sessions; `--revoke-api-keys` also revokes its keys. From source it is `backend/scripts/reset_password.py`.
- No schema change, no migration and no new environment variable.
- A login or API key request already under way when a password is changed or reset is checked again, so it cannot keep the old password or an ended session working.
