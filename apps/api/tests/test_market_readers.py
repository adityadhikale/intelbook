"""Readers of the published market-data files, with made-up rows (PLAN.md §13)."""

from __future__ import annotations

import http.client
import io
import urllib.error
import urllib.request
import uuid
import zipfile
from datetime import date
from decimal import Decimal
from email.message import Message
from typing import Any

import pytest

from app.services.marketdata import download
from app.services.marketdata import readers as r
from app.services.marketdata.service import Known, match_prices

D = Decimal
DAY = date(2026, 12, 24)
HEAD = "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,ClsPric,TtlTradgVol\n"


def bhav(*rows: tuple[str, str, str, str, str, str], day: str = "2026-12-24") -> str:
    """(code, isin, symbol, series, close, volume) per row."""
    return HEAD + "".join(
        f"{day},{day},CM,NSE,STK,{code},{isin},{symbol},{series},{close},{volume}\n"
        for code, isin, symbol, series, close, volume in rows
    )


ONE, TWO = "INE000A01011", "INE000B01019"


def test_bhavcopy_takes_the_normal_market() -> None:
    text = bhav(
        ("1", ONE, "alpha", "BL", "90", "999999"), ("1", ONE, "alpha", "BE", "99", "500"),
        ("1", ONE, "alpha", "EQ", "100.05", "10"), ("2", TWO, "BETA", "X", "7", "5"),
        ("2", TWO, "BETA", "T", "8", "50"),
    )  # fmt: skip
    got = {row.isins[0]: row for row in r.read_bhavcopy(text, "nse")}
    assert got[ONE] == r.PriceRow(DAY, D("100.05"), (ONE,), "ALPHA")
    assert got[TWO].close == 8  # the group that traded most
    assert got[TWO].code == ""  # outside the normal market a symbol identifies nothing
    assert {row.code for row in r.read_bhavcopy(text, "bse")} == {"1", "2"}


def test_bhavcopy_leaves_out_what_is_no_price() -> None:
    text = bhav(("1", ONE, "A", "EQ", "0", "0"), ("2", "", "B", "EQ", "5", "1"),
                ("3", TWO, "C", "EQ", "-", "1"))  # fmt: skip
    assert r.read_bhavcopy(text, "nse") == []
    futures = bhav(("1", ONE, "A", "EQ", "5", "1")).replace(",STK,", ",STF,")
    assert r.read_bhavcopy(futures, "nse") == []


def test_a_renamed_column_refuses_the_file() -> None:
    with pytest.raises(r.MarketFileError, match="ClsPric"):
        r.read_bhavcopy(bhav().replace("ClsPric", "Close"), "nse")
    with pytest.raises(r.MarketFileError, match="no line"):
        r.read_bhavcopy("", "nse")


@pytest.mark.parametrize("space", ["", " "])
def test_amfi_navs(space: str) -> None:
    text = (
        f"Scheme Code;ISIN Div Payout/{space}ISIN Growth;ISIN Div Reinvestment;Scheme Name;"
        "Net Asset Value;Date\n\nOpen Ended Schemes(Equity Scheme - Large Cap Fund)\n\n"
        "Alpha Mutual Fund\n\n"
        "100001;INF000A01011;INF000A01029;Alpha Fund - IDCW;12.3456;24-Dec-2026\n"
        "100002;INF000A01037;-;Alpha Fund - Growth;1,012.5;24-Dec-2026\n"
        "100003;-;-;Old Fund;N.A.;24-Dec-2026\n"
        '100005;-;-;"Quoted Fund;11;24-Dec-2026\n'
        "100004;-;-;Very Old Fund;10;01-Jan-2009\n"
    )
    got = r.read_amfi(text)
    assert got[0] == r.PriceRow(DAY, D("12.3456"), ("INF000A01011", "INF000A01029"), "100001")
    assert (got[1].close, got[1].isins) == (D("1012.5"), ("INF000A01037",))
    assert got[2].code == "100005"
    assert (got[3].day, got[3].isins) == (date(2009, 1, 1), ())
    assert len(got) == 4


def test_rates_and_benchmark_values() -> None:
    got = r.read_rates("Date,Currency,Rate\n2026-12-24,usd,90.1234\n24/12/2026,EUR,101\n\n")
    assert got == [r.NamedValue(DAY, "USD", D("90.1234")), r.NamedValue(DAY, "EUR", D(101))]
    values = r.read_benchmark_values('Date,Benchmark,Value\n24-Dec-2026,Nifty 50 TRI,"38,000.5"\n')
    assert values == [r.NamedValue(DAY, "Nifty 50 TRI", D("38000.5"))]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("2026-12-24,INR,1", "foreign currency"),
        ("2026-12-24,USD,", "above 0"),
        ("2026-12-24,USD,-1", "above 0"),
        ("2026-12-24,USD,NaN", "above 0"),
        ("12/24/2026,USD,90", "not a date"),
        ("2026-12-24,USD,90\n24-12-2026,usd,91", "two rows"),
        ("2026-12-24,JPY,1,012.5", "Line 2 does not have 3 cells"),
        ("2026-12-24,USD,90\n2026-12-24,EUR", "Line 3 does not have 3 cells"),
    ],
)
def test_a_wrong_row_refuses_a_file_made_by_hand(row: str, message: str) -> None:
    with pytest.raises(r.MarketFileError, match=message):
        r.read_rates(f"Date,Currency,Rate\n{row}\n")


def test_a_spare_column_cannot_hide_a_split_number() -> None:
    with pytest.raises(r.MarketFileError, match="Line 2"):
        r.read_benchmark_values("Date,Benchmark,Value,\n2026-12-24,Nifty 50 TRI,38,000.5\n")
    with pytest.raises(r.MarketFileError, match="only the columns"):
        r.read_rates("Date,Currency,Rate,Note\n2026-12-24,JPY,1,012.5\n")
    assert r.read_rates("Date,Currency,Rate,\n2026-12-24,USD,90,\n")[0].value == 90


def test_holidays() -> None:
    got = r.read_holidays("Date,Description\n26-Jan-2027,Republic Day\n2027-01-26,Republic Day\n")
    assert got == [r.Holiday(date(2027, 1, 26), "Republic Day")]


def _zip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def test_a_zip_holds_one_file_of_a_sane_size(monkeypatch: pytest.MonkeyPatch) -> None:
    assert r.file_text(_zip({"a.csv": b"\xef\xbb\xbfDate"})) == "Date"
    assert r.file_text(b"caf\xe9") == "caf\u00e9"
    for bad in (_zip({}), _zip({"a": b"1", "b": b"2"}), b"PK\x03\x04 broken"):
        with pytest.raises(r.MarketFileError, match="exactly one"):
            r.file_text(bad)
    monkeypatch.setattr(r, "MAX_UNPACKED", 10)
    for big in (_zip({"a": b"0" * 11}), b"0" * 11):
        with pytest.raises(r.MarketFileError, match="too large"):
            r.file_text(big)


def _known(isin: str | None = None, code: str | None = None, **values: Any) -> Known:
    row = {"asset_class": "equity", "currency": "INR", "merged_into": None, **values}
    return Known(uuid.uuid4(), isin, code, **row)


def _price(close: int, isin: str, code: str = "") -> r.PriceRow:
    return r.PriceRow(DAY, D(close), (isin,), code)


def test_a_price_goes_to_the_right_instrument() -> None:
    share, no_isin = _known(ONE, "ABC"), _known(None, "abc")
    twin, bond = _known(None, "ABC"), _known(TWO, asset_class="bond")
    text = bhav(("1", "INE000A07011", "ABC", "N1", "1010", "9"),
                ("2", "INE000C01017", "ABC", "EQ", "100", "1"),
                ("3", TWO, "XYZ", "EQ", "5", "1"))  # fmt: skip
    got = match_prices([share, no_isin, twin, bond], r.read_bhavcopy(text, "nse"))
    # The share has another ISIN; the bond is valued as entered; the twins are one security.
    assert got == {(no_isin.id, DAY): D(100), (twin.id, DAY): D(100)}
    two = [_price(1, "INE000C01017", "ABC"), _price(2, "INE000D01015", "ABC")]
    assert match_prices([no_isin], two) == {}


def test_prices_follow_a_merge() -> None:
    heir = _known()
    middle = _known(None, None, merged_into=heir.id)
    first = _known(ONE, None, merged_into=middle.id)
    assert match_prices([first, middle, heir], [_price(7, ONE)]) == {(heir.id, DAY): D(7)}
    other = _known(TWO, None, merged_into=heir.id)
    both = [_price(7, ONE), _price(8, TWO)]
    assert match_prices([first, middle, other, heir], both) == {}
    own = _known("INE000C01017")
    old = _known(ONE, None, merged_into=own.id)
    assert match_prices([old, own], both) == {}


def test_download_says_what_went_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    class Answer(io.BytesIO):
        length = 0  # what is still to come

    def answers(request: urllib.request.Request, timeout: float) -> Answer:
        seen.append(request.full_url)
        return Answer(b"text")

    monkeypatch.setattr(urllib.request, "urlopen", answers)
    assert download.fetch("nse", DAY) == b"text"
    assert seen[0].endswith("BhavCopy_NSE_CM_0_0_0_20261224_F_0000.csv.zip")
    monkeypatch.setattr(Answer, "length", 96)
    with pytest.raises(r.MarketFileError, match="cut off"):
        download.fetch("amfi", DAY)
    for error, message in (
        (urllib.error.HTTPError("u", 403, "x", Message(), io.BytesIO()), "answered 403"),
        (TimeoutError(), "could not be reached"),
        (http.client.IncompleteRead(b""), "could not be reached"),
    ):

        def fails(*_: object, error: Exception = error, **__: object) -> Answer:
            raise error

        monkeypatch.setattr(urllib.request, "urlopen", fails)
        with pytest.raises(r.MarketFileError, match=message):
            download.fetch("bse", DAY)
