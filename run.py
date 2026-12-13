import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("huddle.main:app", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8460")),
                proxy_headers=True, forwarded_allow_ips="*", log_level=os.environ.get("LOG_LEVEL", "info").lower())
