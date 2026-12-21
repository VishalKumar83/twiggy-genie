"""Starts the server on this computer: python -m twiggy"""

import uvicorn

from .config import config

uvicorn.run("twiggy.app:app", host="127.0.0.1", port=config.port)
