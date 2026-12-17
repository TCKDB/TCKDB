## Deployment: Mount read-only operator files into the API container

- `tckdb_deploy.sh` takes `TCKDB_READONLY_MOUNTS`, space- or comma-separated `HOST_PATH:CONTAINER_PATH` pairs bind-mounted read-only into the API container. It is for an operator-supplied file the app reads from a configured path, such as the reference enthalpy table.
- Unset changes nothing. Each pair is checked before the backup, the pull or the migration: both paths absolute, the host path readable, no container path named twice. The one-off migration container gets no mounts.
