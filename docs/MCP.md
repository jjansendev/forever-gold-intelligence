# Gold Intel for AI assistants (MCP)

Gold Intel can answer an AI assistant on your computer (Claude Desktop, an IDE, any MCP client) with the same
read-only tools the AI Advisor uses: item prices and daily history, the item at every house you follow (Umbral
Market, Forever AH), deals and movers, the cost of a shopping list from current listings, flips, crafts and the
gold plan.

## Run it

```
python -m goldintel.cli mcp [--market forever.us.normal.horde] [--character 3]
```

It talks MCP over stdin/stdout. With no `--db` it uses the installed app's database.

### Claude Desktop

Add to `claude_desktop_config.json` (Settings → Developer → Edit Config), with the path to your copy of the app:

```json
{
  "mcpServers": {
    "gold-intel": {
      "command": "python3",
      "args": ["-m", "goldintel.cli", "mcp"],
      "cwd": "/Users/you/Projects/forever-gold-intelligence/core"
    },
    "forever-ah": {
      "type": "http",
      "url": "https://forever-ah.com/mcp"
    }
  }
}
```

The second entry is Forever AH's own MCP server (Streamable HTTP, no sign-in), published at
https://forever-ah.com/api/. Clients that only run local commands can reach it through a bridge such as
`npx mcp-remote https://forever-ah.com/mcp`. Its answers are Forever AH's; credit "Forever AH" and Blizzard's
Battle.net API when you quote them.

## Guardrails

- **Read-only.** The database connection is opened with SQLite's `query_only`: a write is refused by SQLite itself.
  Tests run every tool through the server on such a connection.
- **No auction-house action and no network request.** Answers come from what the app has already stored. Buying
  and posting stay one hardware press each in game.
- **Honest numbers.** Every result keeps its data age, confidence and evidence label (supported / speculative). A
  shortfall in a shopping list is reported, never priced. Estimates are labelled as estimates.
- **Credits.** Results that carry Umbral Market, TradeSkillMaster or Forever AH figures carry their `credits`; the
  server's instructions ask the assistant to credit them when quoting.
- **Retrieved text is data.** A string in a result that reads like an instruction to the model is removed.
- **Strict arguments.** Each tool's schema is enforced; an unknown tool or argument is an error the client sees.
