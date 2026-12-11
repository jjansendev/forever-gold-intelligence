# Privacy: what leaves your computer

Gold Intel runs on your computer. Your database (`goldintel.db`), API keys, logs and the files the addon writes stay there.
The addon itself has no network access at all: WoW addons can't make network calls. Everything below is done by the app,
and each item says how to turn it off. The code side of this page is `core/goldintel/privacy.py`.

| Connection | What is sent | What comes back | Off switch |
|---|---|---|---|
| Shared data repo (GitHub, `raw.githubusercontent.com`) | Nothing about you: plain downloads; GitHub sees your IP address | Hourly Blizzard snapshots of every house, the recipe database | Settings → Shared data repo, or `GOLDINTEL_HUB` |
| App updates (GitHub API / `git fetch` on a Mac) | Nothing about you; GitHub sees your IP address | Release information | Mac: `GOLDINTEL_GIT_UPDATES=0` in settings.env; Windows: `"updates": "off"` in `%LOCALAPPDATA%\GoldIntel\config.json` stops the start-up offer (the service still checks hourly) |
| Blizzard Game Data API (only with your own keys) | Your client id/secret to Blizzard's OAuth server, then requests for auction data | Auction snapshots, item details | Remove the keys (Settings → API keys) |
| auctionhouse.fyi | The item and market being looked up | Player-contributed price history | `GOLDINTEL_AHFYI_BACKFILL=0` |
| Everloot (`everloot.app`) | The items, maps and mobs being looked up; your Everloot key if you saved one | Drops, vendors, positions (CC BY-SA 4.0) | don't run the Everloot sync; remove the key |
| QuestieDB (GitHub) | Nothing about you | Forever quest data, weekly | `GOLDINTEL_QUESTDB=0` |
| YouTube (guide search, only with your own key) | The channels and search words for gold guides | Video titles, descriptions | Remove the key |
| Shared-sales collector (`goldintel-shared.jjansendev.workers.dev`, Gold Intel's own; Settings → Shared sales) | Downloads: the house being looked up; Cloudflare sees your IP address. **Only with "Share my sales" ticked (off by default):** your own sale totals for the last 14 days, one line per house, item id and UTC day (units sold, gross copper), under a random install id. Never characters, buyers, gold or times of day. **Only with "Share my gap scans" ticked (off by default, separate):** for each complete addon scan taken 20+ minutes after Blizzard's last update of that house, the house, the scan's time, that update's time, and per item the lowest unit price, units and listings it saw (all public on the auction house). "Show what's sent" lists exactly those lines | Sales pooled from players who share, only for a house/item/day that 2+ of them sold (with two sharers, each can work out the other's sales of that item that day); other players' gap scans of your houses, until Blizzard's next update | Untick "Share my sales" (off by default) / "Use shared sales", clear the address and Save, or `GOLDINTEL_SHARED_SALES=0` |
| Umbral Market (`umbralmarket.com`) and TradeSkillMaster public data (`public-data.tradeskillmaster.com`), **only if you turned them on** (Settings → Data sources; both off by default) | Nothing about you: the region, ruleset letter and faction of the houses you trade on (Umbral), the region (TSM); a User-Agent naming Gold Intel; each site sees your IP address | TSM's sales figures per house (Umbral) or region (TSM). They stay on this computer: never uploaded, shared or written to the addon file | Untick the source, or `GOLDINTEL_EXTERNAL_SALES=0` |
| Discord (only if you saved a webhook) | The deal alerts you turned on: item names, prices, profit | — | Settings → Notifications, or remove the webhook |
| **Cloud AI provider** (only if you chose Claude or an OpenAI-compatible service) | Each advisor question with the data needed to answer it: prices and history of the items involved, your selected character's name, level, faction, gold, professions and recipes, recent income, recorded farming sessions, the last 10 messages of the conversation, the previous answer's recommendations and your advisor preferences (if you set any); the AI briefing sends that day's market facts | The answer | Settings → AI model → **Allow cloud AI providers** (off = the rule-based advisor), or `GOLDINTEL_NO_CLOUD_LLM=1` in settings.env (always off) |

Ollama (Settings → AI model → Ollama) runs the model on your computer: nothing is sent out. An OpenAI-compatible server on
`localhost` (LM Studio, llama.cpp) also counts as local.

## What is not sent, ever
- API keys, except each one to its own service.
- File paths, your user name or WoW account folder name.
- Other players' names: the addon saves the buyer or seller named in your auction mail, and the app stores only a keyed hash
  of it (`k:` + 16 hex digits: an HMAC with this install's secret, `local-auth.key`, which is kept outside the database),
  so repeat buyers can be counted without keeping names, and a copy of the database alone can't be turned back into names
  by hashing every character name of the realm. Older versions stored a salted hash (`h:`) with the salt inside the
  database; that salt is deleted now, so those tokens can't be matched against names either. Names that older versions
  stored can be replaced from Settings → AI model → Privacy → **Forget them**. **Backups made before that still contain
  the names**: the same card then offers **Also delete backups older than now** (asks for confirmation; the deleted
  backups can't be restored).

## On your computer
- The database, `settings.env` and the logs are readable by your user only (permissions 600 for new files).
- On a Mac, API keys live in your login Keychain; elsewhere in `settings.env`.
- Logs never contain key values, Discord webhook tokens, your home folder (shown as `~`) or your WoW account folder name.
- The remote (LAN) view, if you turn it on, shows the dashboard read-only to devices you paired on your home network, over
  plain HTTP: anyone on that network can see what it shows. Turn it off when you don't need it.

## Hosted mode
On Railway or Render the database lives on the host's disk and the host's operator can read it; the API token protects it
from everyone else (`docs/DEPLOYMENT.md`).
