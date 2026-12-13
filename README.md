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
