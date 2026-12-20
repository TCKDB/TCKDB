# syntax=docker/dockerfile:1

# The read-only MCP server over streamable HTTP, as its own service beside the
# API. The build context is integrations/mcp, so the package installs from its
# own pyproject; the image holds no tests and no secrets. It runs without root
# and listens on 8020. The frontend's nginx proxies /mcp to it; nothing else
# should reach this port.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /src
COPY pyproject.toml README.md LICENSE MANIFEST.in ./
COPY src ./src
RUN pip install . && rm -rf /src

RUN useradd --system --uid 10001 --no-create-home tckdb
USER 10001

# The API is reached over the compose network by its service name.
ENV TCKDB_BASE_URL=http://tckdb-api:8010/api/v1

EXPOSE 8020
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8020/healthz', timeout=4)"]

CMD ["tckdb-mcp", "--http", "--host", "0.0.0.0", "--port", "8020"]
