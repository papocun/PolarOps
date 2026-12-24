"""python -m polarops.api"""

import uvicorn

from polarops.api import api

uvicorn.run(api, host="127.0.0.1", port=8000, log_level="warning")
