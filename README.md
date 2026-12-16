# Huddle

Self-hosted fantasy football for you and your friends. Runs in one small container with Docker Compose or Portainer.

- **Leagues** with invite links, 2–20 teams, custom starting lineups (QB, RB, WR, TE, FLEX, SUPERFLEX, K, DEF) and bench size
- **Live snake draft** with a pick clock, autodraft, commissioner undo/pause, and computer teams to fill empty spots
- **Weekly lineups** that lock when each player's game kicks off, plus one-click "best projected lineup"
- **Real NFL scoring**: Standard, Half PPR or PPR presets, every point value editable
- **Matchups, standings and playoffs** (2, 4 or 6 teams), worked out automatically from final results
- **Free agency**: instant add/drop
- **Sign in** with a username and password, or with Plex

NFL data is free and needs no API key: players, weekly stats and projections from the [Sleeper API](https://docs.sleeper.com/), schedule and live game status from ESPN's public scoreboard. Stats refresh every 2 minutes while games are on.

## Run it

### Portainer

Stacks → Add stack → Web editor, paste [`portainer-stack.yml`](portainer-stack.yml), Deploy. Open `http://<docker host>:8460` and create the first account; it becomes the admin.

### Docker Compose

```bash
docker compose up -d
```

`docker-compose.yml` builds from this folder (or pulls `ghcr.io/slinky34/huddle:latest`).

### Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `TZ` | `America/New_York` | Time zone for kickoff times |
| `PUBLIC_URL` | empty | Address people use, e.g. `https://football.example.com`. Used in invite links and the Plex sign-in return trip. Empty = whatever address the browser used |
| `PLEX_SIGNIN` | empty | `true`/`false` forces Sign in with Plex on or off. Empty = a toggle in Admin (on by default) |
| `COOKIE_SECURE` | `false` | Set `true` when served over HTTPS |
| `SECRET_KEY` | generated | Session signing key; generated into the data volume if not set |

Everything (accounts, leagues, stats cache) lives in one SQLite file in the `/data` volume.

## How a season works

1. Create a league, share the invite link, fill empty spots with computer teams if you like.
2. Start the draft. Computer teams and anyone with autodraft on pick by themselves; a missed clock autopicks.
3. When the draft ends the schedule is made. Set lineups each week; players lock at kickoff.
4. A week becomes final a few hours after its last game (so stat corrections land), then standings update. Playoff rounds are set automatically.

Tip: a league can start in an earlier week of the current season, and those weeks score from real results. Handy for trying it out mid-season.

## Development

```bash
pip install -r requirements.txt
HUDDLE_DATA=./data python run.py
python -m unittest discover tests
```

![League page](docs/league.jpg)
![Matchup](docs/matchup.jpg)

## Disclaimer

- **No warranty.** This is a personal hobby project, provided **as is**, without warranty of any kind. You use it at your own risk. I'm not liable for lost data, broken setups, account problems or any other damage that comes from using it (see the license for the full terms). Keep backups.
- **Unofficial.** Huddle is an independent project. It is not affiliated with, endorsed by or sponsored by the NFL, the NFL Players Association, any NFL team, ESPN, Sleeper or Plex. Those names and any related logos and trademarks belong to their owners and are used here only to describe what the app works with.
- **Third-party services.** You are responsible for following the terms of service of anything you connect it to, and the laws where you live. Outside services can change or shut off their APIs at any time, which can break features without notice.
- **Data accuracy.** Player data, stats and projections come from Sleeper's public API and ESPN's public scoreboard. They aren't official, can be late or wrong, and the endpoints can change or stop working at any time. Team and player names are used only to identify them.
- **Just for fun.** Huddle is meant for casual leagues among friends. It isn't built or tested for paid leagues or betting, and if you play for money, it's on you to follow the laws where you live.
- **AI-assisted code.** Much of this project was written with the help of AI coding tools (Anthropic's Claude) and then reviewed and tested by me. It can still contain bugs or security problems that a careful human author would have caught, so read the code before you trust it with anything important.
- **Security.** Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
- **Third-party software.** Open-source components this project uses, and their licenses, are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

MIT. See [LICENSE](LICENSE).
