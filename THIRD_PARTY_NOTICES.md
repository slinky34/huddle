# Third-party notices

Huddle is released under the license in [LICENSE](LICENSE). Its Docker image also contains the open-source software below, which keeps its own license. The image is based on the official `python:3.12-slim` (Debian) image, whose packages carry their own licenses.

## Python packages

| Component | License | Project |
|---|---|---|
| FastAPI | MIT | <https://github.com/fastapi/fastapi> |
| Uvicorn | BSD-3-Clause | <https://github.com/encode/uvicorn> |
| Jinja2 | BSD-3-Clause | <https://github.com/pallets/jinja> |
| python-multipart | Apache-2.0 | <https://github.com/Kludex/python-multipart> |
| itsdangerous | BSD-3-Clause | <https://github.com/pallets/itsdangerous> |
| Requests | Apache-2.0 | <https://github.com/psf/requests> |

## Data sources

Player, stats and projection data is fetched at runtime from the [Sleeper API](https://docs.sleeper.com/), and schedules and live game status from ESPN's public scoreboard. That data belongs to its providers and is not part of this repository; Huddle uses it under each provider's own terms.

Each component is the property of its authors and is distributed under its own license. Full license texts come with each package (in `site-packages`, `node_modules` or the image's `/usr/share/licenses` and `/usr/share/doc` folders) and are available from each project's website. If you notice a missing or wrong entry, please open an issue.
