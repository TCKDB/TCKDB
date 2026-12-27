# TCKDB agent skill

Instructions that teach an AI assistant to use a TCKDB instance: finding records, filtering, asking the server which
record to use, and reporting the answer with its source. It works with the [MCP tools](../mcp/README.md) and with the
plain HTTP API.

Copy the `tckdb` folder into your assistant's skills folder. For Claude Code:

```bash
git clone --depth 1 https://github.com/TCKDB/TCKDB
mkdir -p ~/.claude/skills
cp -r TCKDB/integrations/skill/tckdb ~/.claude/skills/
```

An assistant without skills can be given `tckdb/SKILL.md` as instructions.

Then connect the tools, as in [Use TCKDB from an AI assistant](../../docs/guides/assistant_mcp.md), and ask in plain
words: "Which enthalpy of formation should I use for the methyl radical, coupled cluster only?"

The assistant does not rank records. The server does, by a published rule list, so two people who ask the same question of the
same data get the same answer.
