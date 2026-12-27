# Use TCKDB from an AI assistant

An instance that serves MCP over HTTP can be added to an assistant by its URL
alone. There is nothing to install and no repository to clone. The assistant
gets the same read-only tools as the `tckdb-mcp` package: it can search and
read species, reactions, thermo, kinetics, statmech and networks, and it can
change nothing.

## The URL

The MCP endpoint is the instance's own address followed by `/mcp`:

```text
https://<instance>/mcp
```

Ask the instance's operator for the address, or check its pages. An instance
whose operator has not turned the service on answers `502` at that path.

## Add it to an assistant

Most assistants take an MCP server as a URL, with optional headers. The
generic form:

```json
{
  "mcpServers": {
    "tckdb": {
      "type": "http",
      "url": "https://<instance>/mcp"
    }
  }
}
```

To read as yourself, add your API key as a bearer token:

```json
{
  "mcpServers": {
    "tckdb": {
      "type": "http",
      "url": "https://<instance>/mcp",
      "headers": { "Authorization": "Bearer tck_..." }
    }
  }
}
```

In Claude Code:

```bash
claude mcp add --transport http tckdb https://<instance>/mcp
# with your key
claude mcp add --transport http tckdb https://<instance>/mcp \
    --header "Authorization: Bearer tck_..."
```

Then ask the assistant to call `tckdb_health`. A reply of `{"status": "ok"}`
means the assistant, the MCP service and the API are connected.

## Teach the assistant to use it well

The tools say what each call does. The
[TCKDB skill](https://github.com/TCKDB/TCKDB/tree/main/integrations/skill) adds how to work with them: when to browse
and when to select, how to filter, and what to report with a value. In Claude Code, copy its `tckdb` folder into
`~/.claude/skills/`. For another assistant, give it `SKILL.md` as instructions.

## With and without a key

- **No key.** The assistant reads exactly what the API allows anyone to read
  anonymously. This is the right choice for public data.
- **Your key.** Each call is made with your key, as if you had called the API
  yourself: it sees what your account may see, and it counts against your
  rate limit rather than the shared anonymous one. The key is sent to the
  instance on every call, so give it only to an assistant and an instance you
  trust, and use a key you can revoke. The MCP service does not store it.
- **A key the API refuses.** The tool returns the API's own error (for
  example `auth_required`), not a login prompt. Fix the key and retry.

An assistant that cannot send custom headers can still use the URL; its calls
are anonymous.

## What is different from the `tckdb-mcp` package

The tools, their inputs and their results are the same, and so is the default
ordering the server applies when a tool such as
`tckdb_select_species_entry_thermo` is called without an `ordering`. The
package runs on your own machine and talks to an API you point it at; the URL
form talks to one instance's service. To use the package instead, see the
[MCP server README](https://github.com/TCKDB/TCKDB/blob/main/integrations/mcp/README.md).

Operators: [Serve MCP over HTTP](../deployment/mcp_over_http.md).
