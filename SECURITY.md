# Security policy

## Supported versions

Only the latest release gets security fixes. Please update to it and check the problem still happens before you report it.

## Reporting a vulnerability

Please **don't open a public issue** for a security problem.

Report it privately through GitHub instead: open the [Security tab](https://github.com/slinky34/huddle/security) and click **Report a vulnerability** (or go straight to <https://github.com/slinky34/huddle/security/advisories/new>). Please include:

- what's affected and what an attacker could do with it
- steps to reproduce, or a proof of concept
- the version you tested, and how you run it (Docker Compose, Portainer, etc.)

Huddle is maintained by one person as a hobby project. There is no bug bounty and no guaranteed response time, but every report is read and answered as soon as possible. Reporters can be credited in the changelog on request.

## Running it safely

- Put it behind HTTPS (a reverse proxy such as Caddy, Traefik or Nginx Proxy Manager) before you open it to friends outside your network.
- Keep the data volume private. It holds the database and the generated `SECRET_KEY` that signs everyone's login sessions.
- Back up the data volume (it's one SQLite file) before you update.
