## CI: give the frontend job 20 minutes

- The frontend lint, test and build job is allowed 20 minutes instead of 10. The test step now takes about 9 minutes on hosted runners, so the build step was being cancelled at the limit.
