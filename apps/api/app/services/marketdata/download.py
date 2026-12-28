"""Fetches the daily files of NSE, BSE and AMFI (PLAN.md §13).

Off unless IB_MARKET_DOWNLOADS is true: CREST first confirms that each publisher's terms allow
automatic downloads (§31 item 3). The request says who it is and tries once; when a site refuses
it, the run fails and says so.
"""

from __future__ import annotations

import http.client
import logging
import urllib.error
import urllib.request
from datetime import date

from app.services.marketdata.readers import MAX_UNPACKED, MarketFileError

logger = logging.getLogger("intelbook.marketdata")

TIMEOUT_SECONDS = 60
URLS = {
    "nse": "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip",
    "bse": "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV",
    "amfi": "https://portal.amfiindia.com/spages/NAVAll.txt",
}


def fetch(source: str, day: date) -> bytes:
    request = urllib.request.Request(  # noqa: S310 - fixed https addresses
        URLS[source].format(day=day), headers={"User-Agent": "intelbook-api"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            data: bytes = response.read(MAX_UNPACKED + 1)
            # read(n) does not complain when the connection ends early.
            cut_off = bool(response.length) and len(data) <= MAX_UNPACKED
    except urllib.error.HTTPError as exc:
        exc.close()
        raise MarketFileError(f"The website answered {exc.code}.") from None
    except (OSError, http.client.HTTPException) as exc:
        logger.warning("market data not fetched (%s)", type(exc).__name__)
        raise MarketFileError("The website could not be reached.") from None
    if cut_off:
        raise MarketFileError("The download was cut off.")
    return data
