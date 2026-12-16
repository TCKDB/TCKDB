## CI: draft pull requests use fewer runners

- CodeQL no longer scans a draft pull request. It scans the pull request when it is marked ready for review, and every
  push to `main` as before.
- Frontend CI and Python Client CI cancel a pull request's run when a newer commit is pushed to it, as Backend CI already
  does. Merge-queue and `main` runs are never cancelled.
