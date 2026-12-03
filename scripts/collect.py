"""ECHO-DATA: official data collectors, with period and provenance.

Never substitute an estimate for a missing reading. Run from repository root.
"""
import json
import re
import sys
import time
import unicodedata
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from bs4 import BeautifulSoup
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
TODAY = date.today()
START_YEAR = 2015
CPI_PAGE = "https://publikacje.new.stat.gov.pl/portal-publikacje/miesieczne-wskazniki-cen-towarow-i-uslug-konsumpcyjnych-od-1982-r"
CPI_TABLE = "https://stat.gov.pl/obszary-tematyczne/ceny-handel/wskazniki-cen/wskazniki-cen-towarow-i-uslug-konsumpcyjnych-pot-inflacja-/miesieczne-wskazniki-cen-towarow-i-uslug-konsumpcyjnych-od-1982-roku/"
GUS_PUBLICATIONS = "https://publikacje.new.stat.gov.pl/portal-publikacje/"
UNEMPLOYMENT = "https://stat.gov.pl/obszary-tematyczne/rynek-pracy/bezrobocie-rejestrowane/stopa-bezrobocia-rejestrowanego-w-latach-1990-{},4,1.html"
NBP = "https://api.nbp.pl/api/exchangerates/tables/a/?format=json"
MONTHS = ["styczniu", "lutym", "marcu", "kwietniu", "maju", "czerwcu",
          "lipcu", "sierpniu", "wrzesniu", "pazdzierniku", "listopadzie", "grudniu"]
MAX_BYTES = 25 * 1024 * 1024


def norm(s):
    s = str(s or "").lower().replace("ł", "l")
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", s)
                            if not unicodedata.combining(c)).split())


def get(url):
    if urlsplit(url).scheme != "https":
        raise ValueError("HTTPS required")
    req = Request(url, headers={"User-Agent": "ECHO-DATA/0.1 (public statistics collector)",
                                "Accept": "*/*"})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=25) as response:
                body = response.read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES:
                    raise ValueError("response too large")
                return body, response.url
        except HTTPError as exc:
            if exc.code in (403, 404) or attempt == 2:
                raise
        except OSError:
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def html(url):
    body, resolved = get(url)
    return BeautifulSoup(body, "html.parser"), resolved


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == data:
        return
    temp = path.with_suffix(".tmp")
    temp.write_text(data, encoding="utf-8")
    temp.replace(path)


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def number(value):
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    s = s.replace(",", ".").rstrip("*")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", s):
        return None
    return Decimal(s)


def year_index(row):
    for i, cell in enumerate(row[:5]):
        n = number(cell)
        if n is not None and n == int(n) and 1982 <= n <= TODAY.year:
            return i, int(n)
    return None


def period(year, month):
    return f"{year:04d}-{month:02d}"


def previous(p, months=1):
    y, m = map(int, p.split("-"))
    t = y * 12 + m - 1 - months
    return period(t // 12, t % 12 + 1)


def html_tables(soup):
    for table in soup.find_all("table"):
        yield [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)]
               for tr in table.find_all("tr")]


def cpi_section(text):
    t = norm(text)
    if "analogiczny miesiac poprzedniego roku" in t:
        return "yoy"
    if "poprzedni miesiac" in t or "miesiac poprzedni" in t:
        return "mom"
    if ("grudzien poprzedniego roku" in t or "analogiczny okres" in t
            or "rok poprzedni" in t):
        return "other"
    return None


def parse_cpi(tables):
    out = {"yoy": {}, "mom": {}}
    for rows in tables:
        section = None
        for row in rows:
            found = cpi_section(" ".join(str(x or "") for x in row[:4]))
            if found:
                section = found
            yi = year_index(row)
            if section not in out or not yi:
                continue
            idx, y = yi
            if y < START_YEAR or len(row) < idx + 13:
                continue
            for m, raw in enumerate(row[idx+1:idx+13], 1):
                n = number(raw)
                p = period(y, m)
                if n is None or not 50 <= n <= 200 or p > TODAY.strftime("%Y-%m"):
                    continue
                v = float(n - 100)
                if p in out[section] and out[section][p] != v:
                    raise ValueError(f"Conflicting CPI {section} values for {p}")
                out[section][p] = v
    both = sorted(out["yoy"].keys() & out["mom"].keys())
    if len(both) < 24:
        raise ValueError("CPI: could not validate 24 paired monthly observations")
    if both[-1] != max(out["yoy"]) or both[-1] != max(out["mom"]):
        raise ValueError("CPI: newest period differs between bases")
    return both, out


def cpi_rows():
    # The publication page is stable; never hard-code a month-specific file URL.
    errors = []
    try:
        soup, page = html(CPI_PAGE)
        links = []
        for a in soup.find_all("a", href=True):
            desc = norm(a.get_text(" ", strip=True) + " " + a["href"])
            if "xlsx" in desc and "miesieczne wskazniki cen" in desc.replace("_", " "):
                links.append(urljoin(page, a["href"]))
        if not links:
            raise ValueError("current CPI XLSX link not found")
        body, actual = get(links[0])
        wb = load_workbook(BytesIO(body), read_only=True, data_only=True)
        tables = []
        for ws in wb:
            tables.append([[ws.title]] + [list(row) for row in ws.iter_rows(values_only=True)])
        periods, values = parse_cpi(tables)
        source = CPI_PAGE
    except Exception as exc:
        errors.append(str(exc))
        soup, source = html(CPI_TABLE)
        try:
            periods, values = parse_cpi(html_tables(soup))
        except Exception as second:
            raise ValueError(f"CPI XLSX: {errors[0]}; HTML: {second}") from second
    return [{"period": p, "cpi_yoy_pct": values["yoy"][p],
             "cpi_mom_pct": values["mom"][p], "release_type": "historical_table",
             "source": source, "institution": "GUS"} for p in periods]


def parse_unemployment(tables):
    records = {}
    for rows in tables:
        # Distinguish the monthly rate table from unrelated layout tables.
        top = norm(" ".join(str(x or "") for row in rows[:8] for x in row))
        if not (("styczen" in top and "grudzien" in top) or
                ("rok/miesiac" in top and "xii" in top)):
            continue
        for row in rows:
            yi = year_index(row)
            if not yi:
                continue
            idx, y = yi
            if y < START_YEAR or len(row) < idx + 13:
                continue
            for m, raw in enumerate(row[idx+1:idx+13], 1):
                p = period(y, m)
                n = number(raw)
                if n is None or not 0 <= n <= 40 or p > TODAY.strftime("%Y-%m"):
                    continue
                v = float(n)
                if p in records and records[p] != v:
                    raise ValueError(f"Conflicting registered unemployment values: {p}")
                records[p] = v
    if len(records) < 24:
        raise ValueError("Registered unemployment: monthly table not recognized")
    return records


def unemployment_rows():
    errors = []
    for year in (TODAY.year, TODAY.year-1):
        try:
            soup, source = html(UNEMPLOYMENT.format(year))
            values = parse_unemployment(html_tables(soup))
            return [{"period": p, "rate_pct": v, "institution": "GUS",
                     "source": source} for p, v in sorted(values.items())]
        except Exception as exc:
            errors.append(str(exc))
    raise RuntimeError("; ".join(errors))


def median_from_text(text, p):
    y, m = map(int, p.split("-"))
    t = norm(text)
    pattern = (r"mediana wynagrodzen w gospodarce narodowej w " + MONTHS[m-1]
               + r" " + str(y) + r" (?:r\.|roku)\s+wyniosla\s+"
               + r"(\d[\d ]*[,.]\d{2}|\d[\d ]*)\s*zl")
    match = re.search(pattern, t)
    if not match:
        raise ValueError(f"Median: total for {p} not found")
    amount = number(match.group(1))
    if amount is None or not 1000 <= amount <= 50000:
        raise ValueError("Median outside expected validation range")
    return float(amount)


def median_rows():
    current = TODAY.strftime("%Y-%m")
    existing = read_json(DATA / "series" / "median_wage.json", [])
    candidates = [previous(current, i) for i in range(3, 10)]
    # Include the matching month a year earlier on first collection.
    candidates += [previous(p, 12) for p in candidates[:4]]
    rows = []
    existing_periods = {r["period"] for r in existing}
    for p in candidates:
        y, m = map(int, p.split("-"))
        if p in existing_periods and p < previous(current, 7):
            continue
        base = f"rozklad-wynagrodzen-w-gospodarce-narodowej-w-{MONTHS[m-1]}-{y}-"
        for suffix in ("r", "roku"):
            url = GUS_PUBLICATIONS + base + suffix
            try:
                soup, source = html(url)
                text = soup.get_text(" ", strip=True)
                amount = median_from_text(text, p)
                rows.append({"period": p, "median_gross_pln": amount,
                             "institution": "GUS", "source": source})
                break
            except HTTPError as exc:
                if exc.code != 404:
                    raise
            except ValueError:
                continue
    if not rows and not existing:
        raise ValueError("No verified GUS wage median publication")
    if not rows:
        raise ValueError("No median publication could be revalidated")
    return rows


def fx_rows():
    url = "https://api.nbp.pl/api/exchangerates/tables/a/last/2/?format=json"
    body, source = get(url)
    rows = []
    for table in json.loads(body):
        if table["table"] != "A":
            raise ValueError("NBP returned a different table")
        p = date.fromisoformat(table["effectiveDate"]).isoformat()
        rates = {r["code"]: float(r["mid"]) for r in table["rates"]}
        if not all(c in rates and rates[c] > 0 for c in ("EUR", "USD")):
            raise ValueError("NBP rate missing")
        rows.append({"period": p, "rates_pln": rates, "table_no": table["no"],
                     "institution": "NBP", "source": source})
    if len({r["period"] for r in rows}) != 2:
        raise ValueError("Need two distinct NBP tables")
    return rows


def merge_series(name, incoming):
    if not incoming:
        raise ValueError("No observations")
    path = DATA / "series" / (name + ".json")
    old = read_json(path, [])
    by_period = {r["period"]: r for r in old}
    for row in incoming:
        p = row["period"]
        if p in by_period and row["source"] != by_period[p]["source"]:
            # The source may change after a migration; preserve every commit in Git.
            pass
        by_period[p] = row
    if old and max(r["period"] for r in incoming) < old[-1]["period"]:
        raise ValueError("Source returned a series older than the stored latest reading")
    rows = [by_period[p] for p in sorted(by_period)]
    write_json(path, rows)
    return rows


def change(series, field, months):
    latest = series[-1]
    prior = next((r for r in series if r["period"] == previous(latest["period"], months)), None)
    if prior is None:
        return None
    return round(latest[field] - prior[field], 4)



REGIONS = dict(zip(
    ("dolnoslaskie", "kujawsko-pomorskie", "lubelskie", "lubuskie",
     "lodzkie", "malopolskie", "mazowieckie", "opolskie", "podkarpackie",
     "podlaskie", "pomorskie", "slaskie", "swietokrzyskie",
     "warminsko-mazurskie", "wielkopolskie", "zachodniopomorskie"),
    ("02", "04", "06", "08", "10", "12", "14", "16", "18",
     "20", "22", "24", "26", "28", "30", "32")))
MONTH_NOM = ["styczen", "luty", "marzec", "kwiecien", "maj", "czerwiec",
             "lipiec", "sierpien", "wrzesien", "pazdziernik", "listopad", "grudzien"]
REGION_URL = "https://ssgk.stat.gov.pl/Rynek_pracy.html"
FLASH_INDEX = "https://new.stat.gov.pl/aktualnosci/biezace-informacje-o-inflacji"


def parse_flash(text, p):
    y, m = map(int, p.split("-"))
    t = norm(text)
    pattern = (r"wedlug szybkiego szacunku\s+w(?:e)? " + MONTHS[m-1]
               + r" " + str(y) + r" r\.\s+(?:wzrosly|spadly|nie zmienily sie)"
               + r"[^.]*?\(wskaznik cen\s+(\d+[,.]\d+|\d+)\)"
               + r".{0,180}?w porownaniu z poprzednim miesiacem"
               + r".{0,130}?\(wskaznik cen\s+(\d+[,.]\d+|\d+)\)")
    match = re.search(pattern, t)
    if not match:
        raise ValueError(f"Flash CPI: paired index values for {p} not found")
    values = [number(x) for x in match.groups()]
    if any(v is None or not 50 <= v <= 200 for v in values):
        raise ValueError("Flash CPI outside validation range")
    return {"period": p, "cpi_yoy_pct": float(values[0]-100),
            "cpi_mom_pct": float(values[1]-100), "release_type": "flash_estimate",
            "institution": "GUS"}


def flash_rows():
    current = TODAY.strftime("%Y-%m")
    rows = []
    errors = []
    for p in (current, previous(current), previous(current, 2)):
        y, m = map(int, p.split("-"))
        preposition = "we" if m == 9 else "w"
        slug = f"szybki-szacunek-wskaznika-cen-towarow-i-uslug-konsumpcyjnych-{preposition}-{MONTHS[m-1]}-{y}-r"
        url = GUS_PUBLICATIONS + slug
        try:
            soup, source = html(url)
            row = parse_flash(soup.get_text(" ", strip=True), p)
            rows.append(dict(row, source=source))
        except (HTTPError, ValueError, OSError) as exc:
            errors.append(f"{p}: {exc}")
    if not rows:
        raise ValueError("Flash CPI: " + "; ".join(errors))
    return rows


def parse_regions(tables):
    for rows in tables:
        header = norm(" ".join(str(x or "") for row in rows[:4] for x in row))
        p = None
        for m, month in enumerate(MONTH_NOM, 1):
            match = re.search(r"\b" + month + r"\s+(20\d{2})\b", header)
            if match:
                p = period(int(match.group(1)), m)
                break
        if not p or "zmiana r/r" not in header:
            continue
        if p > TODAY.strftime("%Y-%m"):
            continue
        regions = {}
        poland = None
        for row in rows:
            if len(row) < 3:
                continue
            name = norm(row[0])
            rate, trend = number(row[1]), number(row[2])
            if name not in REGIONS and name != "polska":
                continue
            if rate is None or trend is None or not 0 <= rate <= 40 or abs(trend) > 20:
                raise ValueError(f"Invalid regional unemployment row: {name}")
            if name == "polska":
                poland = float(rate)
            else:
                code = REGIONS[name]
                if code in regions:
                    raise ValueError(f"Duplicate regional code: {code}")
                regions[code] = {"teryt": code, "name": str(row[0]).strip(),
                                 "rate_pct": float(rate), "change_yoy_pp": float(trend)}
        if len(regions) == 16 and poland is not None:
            return {"period": p, "national_rate_pct": poland,
                    "regions": regions, "institution": "GUS"}
    raise ValueError("Regional table: all 16 voivodeships and period not found")


def region_rows():
    soup, source = html(REGION_URL)
    row = parse_regions(html_tables(soup))
    # Cross-check the national figure with the independent GUS historical table.
    national = read_json(DATA / "series" / "registered_unemployment.json", [])
    same = next((r for r in national if r["period"] == row["period"]), None)
    if same is None or abs(same["rate_pct"] - row["national_rate_pct"]) > 0.0001:
        raise ValueError("Regional table: national rate/period not confirmed in national series")
    return [dict(row, source=source)]



BAEL_SSGK = "https://ssgk.stat.gov.pl/"
BAEL_INDEX = "https://stat.gov.pl/obszary-tematyczne/rynek-pracy/pracujacy-bezrobotni-bierni-zawodowo-wg-bael"
BAEL_NUM = r"(\d[\d ]*(?:[,.]\d+)?)"


def bael_value(text, pattern):
    m = re.search(pattern, text)
    if not m:
        return None
    n = number(m.group(1))
    return float(n) if n is not None else None


def bael_quarter(text):
    m = re.search(r"\bdane za\s+([1-4])\s+kwartal\s+(20\d{2})", text)
    if not m:
        m = re.search(r"liczba aktywnych zawodowo w\s+([1-4])\s+kwartale\s+(20\d{2})", text)
    if not m:
        return None
    q, y = map(int, m.groups())
    return f"{y}-Q{q}"


def parse_bael(text, source):
    t = norm(text).replace("–", "-").replace("−", "-")
    p = bael_quarter(t)
    if not p:
        raise ValueError("BAEL quarter not recognized")
    active = bael_value(t, r"liczba aktywnych zawodowo w.{0,75}?wyniosla\s+" + BAEL_NUM + r"\s*tys")
    unemployed = bael_value(t, r"liczba bezrobotnych wedlug kryteriow bael w.{0,80}?wyniosla\s+" + BAEL_NUM + r"\s*tys")
    if unemployed is None:
        unemployed = bael_value(t, r"liczba bezrobotnych.{0,85}?wyniosla\s+" + BAEL_NUM + r"\s*tys")
    if active is None or unemployed is None or not 10000 < active < 25000 or not 0 < unemployed < 5000:
        raise ValueError("BAEL counts not recognized")
    rate = bael_value(t, r"stopa bezrobocia wedlug bael w.{0,100}?(?:ukształtowala sie na poziomie|uksztaltowala sie na poziomie|wyniosla)\s+" + BAEL_NUM + r"\s*%")
    calculated = round(unemployed / active * 100, 1)
    if rate is not None and abs(rate - calculated) > 0.1:
        raise ValueError("BAEL rate inconsistent with counts")
    # GUS changes sentence order and sometimes inserts "one" after "stanowiły".
    # Require the denominator explicitly; do not capture another percentage.
    share = bael_value(t, r"dlugotrwal[ei] bezrobotn[^.]{0,230}?stanowil[ay]\s+(?:one\s+)?" + BAEL_NUM + r"\s*%\s*ogolu bezrobotnych")
    if share is None:
        share = bael_value(t, r"(?:odsetek|udzial)\s+(?:osob\s+)?dlugotrwal[ei] bezrobotn[^.]{0,150}?(?:wyniosl|wynosil|do)\s+" + BAEL_NUM + r"\s*%")
    # Prefer the source's explicit annual comparison when an archived edition is unavailable.
    annual = None
    comparison = re.search(r"stopa bezrobocia wedlug bael w.{0,100}?(?:uksztaltowala sie na poziomie|wyniosla)\s+" + BAEL_NUM + r"\s*%[^.]{0,110}?\bo\s+" + BAEL_NUM + r"\s*p\.\s*(?:proc\.?|p\.)\s*(wyzsza|nizsza)\s+niz\s+(?:rok wczesniej|przed rokiem|w analogicznym okresie)", t)
    if comparison:
        n = number(comparison.group(2))
        if n is not None and 0 <= n <= 10:
            annual = float(n) * (1 if comparison.group(3) == "wyzsza" else -1)
    mean = bael_value(t, r"(?:przecietny czas poszukiwania pracy|czas poszukiwania pracy).{0,140}?\bdo\s+" + BAEL_NUM + r"\s*miesiac")
    if mean is None:
        mean = bael_value(t, r"przecietny czas poszukiwania pracy.{0,70}?wyniosl\s+" + BAEL_NUM + r"\s*miesiac")
    if share is not None and not 0 <= share <= 100:
        share = None
    if mean is not None and not 0 < mean < 120:
        mean = None
    return {"period": p, "institution": "GUS", "source": source,
            "rate_pct": rate if rate is not None else calculated,
            "rate_method": "published" if rate is not None else "calculated_from_rounded_counts",
            "change_yoy_pp": annual,
            "unemployed_count": int(round(unemployed * 1000)),
            "labour_force_count": int(round(active * 1000)),
            "long_term_share_pct": share,
            "long_term_unemployed_count": int(round(unemployed * share / 100) * 1000) if share is not None else None,
            "long_term_count_method": "estimated from published share and rounded count; rounded to thousands",
            "long_term_definition": "13 miesięcy lub dłużej",
            "mean_search_months": mean,
            "working_age_population": None, "working_age_period": p,
            "working_age_definition": "BAEL: ludność rezydująca w mieszkaniach; K 18–59, M 18–64",
            "release_type": "BAEL quarterly"}


def bael_working_age(row):
    # Find the exact quarterly official release; its DOCX contains the population totals.
    from zipfile import ZipFile
    from xml.etree import ElementTree as ET
    y, q = row["period"].split("-Q")
    url = f"{BAEL_INDEX}/"
    soup, actual = html(url)
    release = None
    for a in soup.find_all("a", href=True):
        t = norm(a.get_text(" ", strip=True))
        href = a["href"]
        if "wyniki wstepne" in t and f"w {q} kwartale {y}" in t and "archiwum" not in t:
            release = urljoin(actual, href)
            break
    if not release:
        # New GUS publication portal, stable title.
        release = GUS_PUBLICATIONS + f"pracujacy-bezrobotni-i-bierni-zawodowo-wyniki-wstepne-badania-aktywnosci-ekonomicznej-ludnosci-w-{q}-kwartale-{y}-r"
    soup, actual = html(release)
    texts = [soup.get_text(" ", strip=True)]
    for a in soup.find_all("a", href=True):
        href = urljoin(actual, a["href"])
        if ".docx" not in href.lower() or not (urlsplit(href).hostname or "").endswith(".stat.gov.pl"):
            continue
        try:
            body, _ = get(href)
            with ZipFile(BytesIO(body)) as z:
                xml = ET.fromstring(z.read("word/document.xml"))
                ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
                texts.append(" ".join("".join(n.text or "" for n in p.iter(ns+"t")) for p in xml.iter(ns+"p")))
                break
        except Exception:
            continue
    for raw in texts:
        t = norm(raw).replace("–","-")
        if not re.search(rf"\b{q}\s+kwartale\s+{y}\b", t):
            continue
        a = bael_value(t, r"wsrod osob w wieku produkcyjnym.{0,30}?liczba aktywnych zawodowo wyniosla\s+" + BAEL_NUM + r"\s*tys")
        b = bael_value(t, r"liczba biernych zawodowo w wieku produkcyjnym wyniosla\s+" + BAEL_NUM + r"\s*tys")
        if a is not None and b is not None and 10000<a<20000 and 1000<b<8000:
            row["working_age_population"] = int(round((a+b)*1000))
            row["working_age_source"] = actual
            row["working_age_method"] = "sum of published active and inactive working-age residents (rounded thousands)"
            return


def bael_rows():
    # Current SSGK and the official archived editions for previous quarters.
    urls = [BAEL_SSGK + "Rynek_pracy_BAEL.html"]
    current = TODAY.strftime("%Y-%m")
    for i in range(1, 16):
        ym = previous(current, i)
        y, m = ym.split("-")
        if int(m) in (2, 3, 5, 6, 8, 9, 11, 12, 1):
            urls.append(BAEL_SSGK + f"{m}.{y}/Rynek_pracy_BAEL.html")
    rows = {}
    errors = []
    for url in urls:
        try:
            soup, source = html(url)
            for tag in soup.find_all(["sup","script","style"]):
                tag.decompose()
            row = parse_bael(soup.get_text(" ", strip=True), source)
            rows.setdefault(row["period"], row)
        except Exception as exc:
            errors.append(str(exc))
    if not rows:
        raise ValueError("BAEL: " + "; ".join(errors))
    latest_period = max(rows)
    latest = rows[latest_period]
    try:
        bael_working_age(latest)
    except Exception as exc:
        print(f"BAEL working-age source: {exc}", file=sys.stderr)
    y,q = map(int, latest_period.split("-Q"))
    prior = f"{y if q>1 else y-1}-Q{q-1 if q>1 else 4}"
    annual = f"{y-1}-Q{q}"
    for key, p in (("change_qoq_pp",prior),("change_yoy_pp",annual)):
        latest[key] = round(latest["rate_pct"]-rows[p]["rate_pct"],1) if p in rows else latest.get(key)
    return list(rows.values())



def minimum_wage_rows():
    # Versioned statutory amounts, checked against published regulations.
    # No extrapolation beyond the last year covered by an enacted regulation.
    schedule = read_json(ROOT / "config" / "minimum_wage_schedule.json", [])
    current = TODAY.strftime("%Y-%m")
    rows = []
    for entry in schedule:
        p = entry["from"]
        while p <= entry["through"] and p <= current:
            amount = entry["minimum_gross_pln"]
            if not isinstance(amount, (int, float)) or not 1000 <= amount <= 30000:
                raise ValueError("Invalid statutory minimum wage")
            rows.append({"period": p, "minimum_gross_pln": amount,
                         "institution": "Rada Ministrów", "source": entry["source"],
                         "effective_from": entry["from"],
                         "effective_through": entry["through"],
                         "method": "enacted statutory schedule, verified official regulation"})
            y, m = map(int, p.split("-"))
            p = period(y + (m == 12), m % 12 + 1)
    if len({r["period"] for r in rows}) != len(rows):
        raise ValueError("Overlapping statutory minimum wage periods")
    if not any(r["period"] == current for r in rows):
        raise ValueError("No verified statutory minimum wage for current month; update legal schedule")
    return rows


def wage_relation_rows():
    median = read_json(DATA / "series" / "median_wage.json", [])
    minimum = {r["period"]: r for r in read_json(DATA / "series" / "minimum_wage.json", [])}
    rows = []
    for med in median:
        floor = minimum.get(med["period"])
        if not floor:
            continue
        a, b = med["median_gross_pln"], floor["minimum_gross_pln"]
        if a <= 0 or b <= 0:
            raise ValueError("Nonpositive wage")
        rows.append({"period": med["period"], "median_gross_pln": a,
                     "minimum_gross_pln": b,
                     "median_to_minimum_pct": round(a / b * 100, 4),
                     "median_above_minimum_pct": round((a / b - 1) * 100, 4),
                     "minimum_to_median_pct": round(b / a * 100, 4),
                     "difference_pln": round(a - b, 2),
                     "institution": "GUS / Rada Ministrów",
                     "source": med["source"], "minimum_source": floor["source"]})
    if not rows or rows[-1]["period"] != median[-1]["period"]:
        raise ValueError("Latest wage median lacks matching statutory minimum")
    return rows



NBP_RATE_NOW = "https://static.nbp.pl/dane/stopy/stopy_procentowe.xml"
NBP_RATE_HISTORY = "https://static.nbp.pl/dane/stopy/stopy_procentowe_archiwum.xml"
BRENT = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU"
BRENT_SOURCE = "https://fred.stlouisfed.org/series/DCOILBRENTEU"


def parse_nbp_reference(body, source):
    from xml.etree import ElementTree as ET
    root = ET.fromstring(body)
    rows = {}
    def visit(node, inherited_date=None, ref_context=False):
        a = {norm(k): v for k,v in node.attrib.items()}
        tag = norm(node.tag.split("}")[-1])
        date_text = a.get("obowiazuje_od") or a.get("data") or a.get("date") or inherited_date
        ref = ref_context or a.get("id") == "ref" or "referencyjn" in norm(a.get("nazwa")) or "referencyjn" in tag
        value = a.get("ref") or a.get("referencyjna") or a.get("stopa_referencyjna")
        if value is None and ref:
            value = a.get("oprocentowanie") or a.get("wartosc") or a.get("value") or (node.text or "").strip()
        if date_text and value:
            try:
                p = date.fromisoformat(date_text).isoformat()
                v = number(value)
                if v is not None and 0 <= v <= 40 and p <= TODAY.isoformat():
                    rows[p] = {"period": p, "reference_rate_pct": float(v), "institution": "NBP", "source": source}
            except ValueError:
                pass
        for child in node:
            visit(child, date_text, ref)
    visit(root)
    if not rows:
        raise ValueError("No reference rates recognized in NBP XML")
    return list(rows.values())


def nbp_rate_rows():
    body, source = get(NBP_RATE_NOW)
    current = sorted(parse_nbp_reference(body, source), key=lambda r:r["period"])[-1]
    body, source = get(NBP_RATE_HISTORY)
    history = parse_nbp_reference(body, source)
    if len(history) < 3 or max(r["period"] for r in history) != current["period"]:
        raise ValueError("NBP history/current coverage mismatch")
    last = next(r for r in history if r["period"] == current["period"])
    if last["reference_rate_pct"] != current["reference_rate_pct"]:
        raise ValueError("NBP history/current value mismatch")
    return history


EIA_BRENT = "https://www.eia.gov/dnav/pet/hist/rbrted.htm"


def parse_eia_brent(soup):
    rows = {}
    months = {m.lower(): i for i,m in enumerate(
        ("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"),1)}
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td","th"], recursive=False)
        if len(cells) < 6:
            continue
        label = " ".join(cells[0].get_text(" ",strip=True).split())
        match = re.fullmatch(r"(\d{4})\s+([A-Za-z]{3})\s*-\s*(\d{1,2})\s+to\s+([A-Za-z]{3})\s*-\s*(\d{1,2})", label)
        if not match:
            continue
        y,month,day,endmonth,endday = match.groups()
        if month.lower() not in months or endmonth.lower() not in months:
            continue
        monday = date(int(y),months[month.lower()],int(day))
        friday = monday + timedelta(days=4)
        if monday.weekday()!=0 or friday.month!=months[endmonth.lower()] or friday.day!=int(endday):
            continue
        for offset,cell in enumerate(cells[1:6]):
            p = monday + timedelta(days=offset)
            v = number(cell.get_text(" ",strip=True))
            if p <= TODAY and v is not None and 0 < v < 1000:
                rows[p.isoformat()] = {"period":p.isoformat(),"usd_per_barrel":float(v),
                                       "institution":"EIA","source":EIA_BRENT,
                                       "benchmark":"Europe Brent spot FOB"}
    return [rows[p] for p in sorted(rows)][-370:]


def brent_rows():
    import csv
    errors = []
    saved = read_json(DATA / "series" / "brent_oil.json", [])
    for source in (EIA_BRENT, BRENT_SOURCE):
        try:
            if source == EIA_BRENT:
                soup, _ = html(source)
                rows = parse_eia_brent(soup)
            else:
                start = (TODAY-timedelta(days=45)).isoformat()
                body, _ = get(BRENT+"&cosd="+start)
                rows = []
                for row in csv.DictReader(body.decode("utf-8-sig").splitlines()):
                    p = date.fromisoformat(row.get("observation_date") or row["DATE"])
                    v = number(row.get("DCOILBRENTEU"))
                    if p <= TODAY and v is not None and 0 < v < 1000:
                        rows.append({"period":p.isoformat(),"usd_per_barrel":float(v),
                                     "institution":"EIA / FRED","source":BRENT_SOURCE,
                                     "benchmark":"Europe Brent spot FOB"})
                rows.sort(key=lambda r:r["period"])
            if len(rows)<2 or len({r["period"] for r in rows})<2:
                raise ValueError("Insufficient Brent observations")
            if saved and rows[-1]["period"]<saved[-1]["period"]:
                raise ValueError("Source older than stored Brent observation")
            return rows
        except Exception as exc:
            errors.append(source+": "+str(exc))
    raise ValueError("; ".join(errors))


def add_market_metrics(latest):
    series = latest["series"]
    fx = series.get("nbp_fx")
    if fx:
        rows = read_json(DATA / "series" / "nbp_fx.json", [])
        prev = rows[-2] if len(rows) >= 2 else None
        fx["previous_period"] = prev["period"] if prev else None
        fx["change_pln"] = {code: round(fx["rates_pln"][code]-prev["rates_pln"][code],4)
                            for code in ("EUR","USD") if prev and code in prev["rates_pln"]}
    oil = series.get("brent_oil")
    if oil:
        rows = read_json(DATA / "series" / "brent_oil.json", [])
        prev = rows[-2] if len(rows) >= 2 else None
        oil["previous_period"] = prev["period"] if prev else None
        oil["change_usd"] = round(oil["usd_per_barrel"]-prev["usd_per_barrel"],2) if prev else None
    r = series.get("nbp_rates")
    if r:
        history = read_json(DATA / "series" / "nbp_rates.json", [])
        now = r["reference_rate_pct"]
        prev = next((v for v in reversed(history[:-1]) if v["reference_rate_pct"] != now), None)
        r["last_change_pp"] = round(now-prev["reference_rate_pct"],4) if prev else None
        try:
            year_ago = TODAY.replace(year=TODAY.year-1)
        except ValueError:
            year_ago = TODAY.replace(year=TODAY.year-1,day=28)
        prior = next((v for v in reversed(history) if v["period"] <= year_ago.isoformat()),None)
        r["change_yoy_pp"] = round(now-prior["reference_rate_pct"],4) if prior else None
        cpi = series.get("cpi_current")
        r["real_rate_approx_pct"] = round(now-cpi["cpi_yoy_pct"],4) if cpi else None
        r["cpi_period"] = cpi["period"] if cpi else None
        import calendar
        cpis = read_json(DATA / "series" / "cpi.json", [])
        if cpi:
            cpis = [v for v in cpis if v["period"] != cpi["period"]] + [cpi]
        points = []
        for v in sorted(cpis,key=lambda v:v["period"])[-36:]:
            y,m = map(int,v["period"].split("-"))
            end = min(TODAY,date(y,m,calendar.monthrange(y,m)[1])).isoformat()
            rate = next((h for h in reversed(history) if h["period"] <= end),None)
            if rate:
                points.append({"period": v["period"],"cpi_yoy_pct":v["cpi_yoy_pct"],"reference_rate_pct":rate["reference_rate_pct"]})
        r["history_monthly"] = points


def run():
    collectors = {"cpi": cpi_rows, "registered_unemployment": unemployment_rows,
                  "median_wage": median_rows, "nbp_fx": fx_rows,
                  "cpi_flash": flash_rows, "registered_unemployment_regions": region_rows,
                  "bael": bael_rows, "minimum_wage": minimum_wage_rows,
                  "wage_relation": wage_relation_rows, "nbp_rates": nbp_rate_rows,
                  "brent_oil": brent_rows}
    latest = {"schema_version": 1, "series": {}}
    status = {}
    for name, collector in collectors.items():
        try:
            rows = merge_series(name, collector())
            status[name] = {"ok": True, "latest_period": rows[-1]["period"]}
        except Exception as exc:
            print(f"{name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            rows = read_json(DATA / "series" / (name + ".json"), [])
            status[name] = {"ok": False, "error": str(exc)[:500],
                            "latest_period": rows[-1]["period"] if rows else None}
        if not rows:
            latest["series"][name] = None
            continue
        item = dict(rows[-1], collection_ok=status[name]["ok"])
        if name == "cpi":
            item["yoy_change_mom_pp"] = change(rows, "cpi_yoy_pct", 1)
            item["yoy_change_yoy_pp"] = change(rows, "cpi_yoy_pct", 12)
        elif name == "registered_unemployment":
            item["change_mom_pp"] = change(rows, "rate_pct", 1)
            item["change_yoy_pp"] = change(rows, "rate_pct", 12)
        elif name == "median_wage":
            item["change_mom_pln"] = change(rows, "median_gross_pln", 1)
            item["change_yoy_pln"] = change(rows, "median_gross_pln", 12)
        if name == "minimum_wage":
            item["by_period"] = {r["period"]: {"minimum_gross_pln": r["minimum_gross_pln"],
                                              "source": r["source"]} for r in rows}
        if name == "wage_relation":
            item["ratio_change_mom_pp"] = change(rows, "median_to_minimum_pct", 1)
            item["ratio_change_yoy_pp"] = change(rows, "median_to_minimum_pct", 12)
            if not status.get("median_wage", {}).get("ok") or not status.get("minimum_wage", {}).get("ok"):
                status[name]["ok"] = False
                item["collection_ok"] = False
        if name == "bael":
            required = ("long_term_share_pct", "long_term_unemployed_count", "working_age_population", "mean_search_months", "change_qoq_pp", "change_yoy_pp")
            missing = [k for k in required if item.get(k) is None]
            item["missing_fields"] = missing
            if missing:
                status[name]["missing_fields"] = missing
                status[name]["ok"] = False
                item["collection_ok"] = False
        latest["series"][name] = item
    final = latest["series"].get("cpi")
    flash = latest["series"].get("cpi_flash")
    chosen = flash if flash and (not final or flash["period"] > final["period"]) else final
    if chosen:
        current_cpi = dict(chosen)
        history = read_json(DATA / "series" / "cpi.json", [])
        prior = next((r for r in history if r["period"] == previous(chosen["period"])), None)
        current_cpi["yoy_change_mom_pp"] = round(chosen["cpi_yoy_pct"] - prior["cpi_yoy_pct"], 4) if prior else None
        current_cpi["collection_ok"] = bool(status["cpi"]["ok"] and status["cpi_flash"]["ok"])
        latest["series"]["cpi_current"] = current_cpi
    else:
        latest["series"]["cpi_current"] = None
    add_market_metrics(latest)
    write_json(DATA / "latest.json", latest)
    write_json(DATA / "status.json", {"checked_utc_date": datetime.now(timezone.utc).date().isoformat(),
                                     "sources": status})
    return 0 if all(s["ok"] for s in status.values()) else 1


if __name__ == "__main__":
    sys.exit(run())
