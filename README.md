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

This software is provided "as is", without warranty of any kind, as set out in the [license](LICENSE). Use it at your own risk and keep backups of your data.

Huddle is an independent project. It is not affiliated with, endorsed by or sponsored by the NFL, the NFL Players Association, any NFL team, ESPN, Sleeper or Plex. All product names and trademarks are the property of their respective owners and are used only to identify the services Huddle works with.

You are responsible for complying with the terms of service of any service you connect, and with the laws that apply to you. Third-party APIs can change or stop working without notice.

Player data, stats and projections come from Sleeper's public API and ESPN's public scoreboard. They aren't official, can be late or wrong, and the endpoints can change or stop working at any time. Team and player names are used only to identify them.

Huddle is meant for casual leagues among friends. It isn't designed or tested for paid leagues or betting. If you play for money, you are responsible for following the laws that apply to you.

Parts of this project were written with the help of AI coding tools and reviewed by the maintainer.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE). Third-party components and their licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
