"""Public month-end gold quantities. Only the rolling, rebuildable feed is kept here."""
from __future__ import annotations

import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from urllib.parse import urljoin

from .fed_calendar import Document, Node
from .official_monitor import _fetch_official_channel
from .paths import CACHE_ROOT

BEIJING = timezone(timedelta(hours=8))
SAFE = "https://www.safe.gov.cn"
PBC = "https://www.pbc.gov.cn"
INDEX = {"safe": SAFE + "/safe/whcb/index.html",
         "pbc": PBC + "/diaochatongjisi/116219/116319/index.html"}
HOSTS = frozenset({"www.pbc.gov.cn", "www.safe.gov.cn"})
FEED_PATH = "/api/internal/china-gold-reserves"
UNIT = "万盎司"
TONNES_PER_UNIT = 0.311034768
WINDOW = 120
CACHE_FILE = CACHE_ROOT / "china-gold-reserves.json"


def _month(period: str, offset: int = 0) -> str:
    year, month = map(int, period.split("-"))
    year, month = divmod(year * 12 + month - 1 + offset, 12)
    return f"{year:04d}-{month + 1:02d}"


def _compact(text: str) -> str:
    return "".join(text.split())


def _links(node: Node):
    for a in node.walk():
        if a.tag == "a" and "href" in a.attrs:
            yield _compact(a.text()), a.attrs["href"]


def _rows(node: Node):
    for row in node.walk():
        if row.tag == "tr":
            cells = [c for c in row.children if isinstance(c, Node) and c.tag in ("td", "th")]
            if cells:
                yield cells


def _checked_link(site: str, href: str, pattern: str) -> str:
    url = urljoin(site, href)
    if not re.fullmatch(re.escape(site) + pattern, url):
        raise ValueError("Unexpected official table address")
    return url


def _index(source: str, root: Node) -> dict[int, str]:
    pages = {}
    prefix = r"/diaochatongjisi/116219/116319/"
    year_root = ""
    for title, href in _links(root):
        if source == "safe":
            match = re.fullmatch(r"官方储备资产[（(](20\d\d)年[）)]", title)
            if match:
                pages[int(match[1])] = _checked_link(SAFE, href, r"/safe/\d{4}/\d{4}/\d+\.html")
        elif match := re.fullmatch(r"(20\d\d)年统计数据", title):
            year = int(match[1])
            year_root = _checked_link(PBC, href, prefix + r"[\w-]+/index\.html").removesuffix("index.html")
        elif title.startswith("货币统计概览") and year_root:
            address = _checked_link(PBC, href, prefix + r"[\w-]+/[\w-]+/index\.html")
            if address.startswith(year_root):
                pages[year] = address
                year_root = ""
    if not pages:
        raise ValueError("No annual reports")
    return pages


def _table_link(source: str, root: Node) -> str:
    if source == "safe":
        hrefs = {href for title, href in _links(root) if title.lower() in ("htm", "html")}
        if len(hrefs) == 1:
            return _checked_link(SAFE, hrefs.pop(), r"/safe/\d{4}/\d{4}/\d+\.html")
    else:
        for cells in _rows(root):
            if len(cells) > 1 and _compact(cells[0].text()).lower() in (
                    "官方储备资产", "官方储备资产officialreserveassets"):
                for title, href in _links(cells[1]):
                    if title.lower() in ("htm", "html"):
                        return _checked_link(PBC, href, r"/diaochatongjisi/(?:attachDir|fileDir/resource/cms)/"
                                                     r"\d{4}/\d{2}/\d+\.html?")
    raise ValueError("Official reserve assets table not found")


def parse_reserves(root: Node, year: int) -> dict[str, int]:
    """Validate the period header, then pair the USD/SDR copies of each physical quantity."""
    rows = [[_compact(cell.text()) for cell in row] for row in _rows(root)]
    header = [f"{year}.{i:02d}" for i in range(1, 13)]
    if not any("官方储备资产" in row[0] for row in rows):
        raise ValueError("Unexpected report")
    if not any(row[0].startswith("项目") and row[1:13] == header and not any(row[13:]) for row in rows):
        raise ValueError("Unexpected reference periods")
    gold = [i for i, row in enumerate(rows) if re.fullmatch(r"4[.、．]?黄金(?:Gold)?", row[0], re.I)]
    if len(gold) != 1 or gold[0] + 1 >= len(rows):
        raise ValueError("Missing gold row")
    quantity = rows[gold[0] + 1]
    if quantity[0] or len(quantity) < 25 or any(quantity[25:]):
        raise ValueError("Unexpected quantity columns")
    result = {}
    for i, period in enumerate(header):
        left, right = quantity[2 * i + 1:2 * i + 3]
        if not left and not right:
            continue
        match = re.fullmatch(r"([1-9]\d{0,5})万盎司", left)
        if not match or left != right:
            raise ValueError("Inconsistent physical quantities")
        result[period.replace(".", "-")] = int(match[1])
    if not result:
        raise ValueError("No published quantities")
    return result


def _read(url: str) -> Node:
    response = _fetch_official_channel(url, exact_hosts=HOSTS)
    if response["status"] != 200:
        raise ValueError("Official data unavailable")
    return Document(response["body"]).root


def _year(source: str, year: int, landing: str, read, clock):
    url = _table_link(source, read(landing))
    table = read(url)
    values = parse_reserves(table, year)
    observed = clock().astimezone(UTC).isoformat(timespec="milliseconds")
    # SAFE updates the same annual page. Its PubDate cannot date every historical month.
    stamp = next((tag.attrs.get("content", "") for tag in table.walk()
                  if tag.tag == "meta" and tag.attrs.get("name") == "PubDate"), "")
    return [{"period": month, "reserve": value, "source": source, "url": url,
             "observedAt": observed, "tableDate": stamp if re.fullmatch(r"20\d\d-\d\d-\d\d", stamp) else None}
            for month, value in values.items()]


def _collect_source(source, years, read, clock):
    index = _index(source, read(INDEX[source]))
    observations, failed = [], []
    for year in years:
        if source == "safe" and year < 2018:
            # Older SAFE landing pages list legacy spreadsheets. PBC serves HTML for those years.
            continue
        try:
            observations.extend(_year(source, year, index[year], read, clock))
        except Exception:
            failed.append(year)
    return observations, failed


def _monthly(records, end):
    """Compute on reported integer volumes, then convert once. Never bridge a missing month."""
    points = []
    for offset in range(-WINDOW + 1, 1):
        period = _month(end, offset)
        current = records.get(period, {})
        previous = records.get(_month(period, -1), {})
        value = current.get("reserve")
        base = previous.get("reserve")
        delta = value - base if value is not None and base is not None else None
        if any(month.get("conflict") for month in (current, previous)):
            state = "conflict"
            delta = None
        elif value is None:
            state = "missing"
        elif base is None:
            state = "missing_base"
        else:
            state = "reported"
        points.append({"period": period, "reserve": value, "previous": base,
                       "change": delta, "tonnes": round(delta * TONNES_PER_UNIT, 9) if delta is not None else None,
                       "status": state, "observations": current.get("observations", [])})
    return points


def poll_seconds(now: datetime, status: str) -> int:
    local = now.astimezone(BEIJING)
    # The PBC ARC dates for Dec 2026 through Mar 2027 are the 7th. These are
    # monitoring windows only. Schedule/date metadata never creates observations.
    if local.day == 7:
        return 300
    if 5 <= local.day <= 9 or status in ("partial", "delayed", "conflict", "stale"):
        return 1800
    return 6 * 3600


def collect(previous=None, *, read=_read, clock=lambda: datetime.now(UTC)):
    """Latest tables on every check, history on startup, daily and when incomplete."""
    now = clock().astimezone(BEIJING)
    closed = _month(now.strftime("%Y-%m"), -1)
    first = _month(closed, -WINDOW - 1)
    old = previous or {}
    prior = old.get("byMonth", {})
    prior = {k: v for k, v in prior.items() if first <= k <= closed}
    history = old.get("historyDay") != now.date().isoformat()
    requested = {int(closed[:4])}
    if closed.endswith("-01") and closed not in prior:
        requested.add(int(closed[:4]) - 1)
    for offset in range(-WINDOW - 1, 0):
        period = _month(closed, offset)
        if history or not prior.get(period, {}).get("reserve") or prior[period].get("conflict"):
            requested.add(int(period[:4]))
    years = sorted(requested, reverse=True)
    sources, samples = {}, {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {pool.submit(_collect_source, s, years, read, clock): s for s in INDEX}
        for task in as_completed(tasks):
            source = tasks[task]
            try:
                points, failed = task.result()
            except Exception:
                points, failed = [], years
            relevant = [p for p in points if first <= p["period"] <= closed]
            received = {p["period"] for p in relevant}
            # A revised table may temporarily lose a previously populated cell.
            # Keep its evidence, but don't report that this poll verified it.
            dropped = {int(month[:4]) for month, record in prior.items()
                       if int(month[:4]) in requested and month not in received
                       and any(p["source"] == source for p in record.get("observations", []))}
            sources[source] = {"failedYears": sorted(dropped.union(failed), reverse=True),
                               "latest": max(received, default=None)}
            for p in relevant:
                samples.setdefault(p["period"], []).append(p)

    records = dict(prior)
    for period, obs in samples.items():
        last = prior.get(period, {})
        cached = {x["source"]: x for x in last.get("observations", [])}
        for point in obs:
            past = cached.get(point["source"])
            if past and past["reserve"] == point["reserve"]:
                point["observedAt"] = past["observedAt"]
        values = {p["reserve"] for p in obs}
        # One official source is enough for a new month. A conflicting revision
        # requires both publishers to agree before replacing an accepted value.
        conflict = len(values) != 1 or (len(obs) == 1 and (
            last.get("conflict") or (last.get("reserve") not in (None, obs[0]["reserve"])
                                    and len(cached) > 1)))
        # Keep the other publisher's evidence on short outages, without claiming
        # it was checked now. 'sources' tracks this poll separately.
        for source, point in cached.items():
            if all(new["source"] != source for new in obs) and (conflict or point["reserve"] in values):
                obs.append(point)
        obs.sort(key=lambda p: (p["observedAt"], p["source"]))
        records[period] = {"reserve": last.get("reserve") if conflict else obs[0]["reserve"],
                           "conflict": bool(conflict), "observations": obs}

    end = max(records, default=closed)
    # A missing latest release stays visible in the feed, even on a long outage.
    end = max(end, _month(closed, -1))
    points = _monthly(records, end)
    missing = any(p["change"] is None for p in points)
    if any(p["status"] == "conflict" for p in points):
        state = "conflict"
    elif not samples or not any(s["latest"] and s["latest"] >= end for s in sources.values()):
        state = "stale"
    elif end < closed and not missing:
        state = "delayed" if now.day > 7 else "waiting"
    elif missing or any(s["failedYears"] or s["latest"] != end for s in sources.values()):
        state = "partial"
    else:
        state = "ok"
    at = clock().astimezone(UTC)
    payload = {"contractVersion": 1, "unit": UNIT, "sourceSystem": "instant-ai", "status": state,
               "checkedAt": at.isoformat(timespec="milliseconds"), "expectedPeriod": closed,
               "latestPeriod": max((p["period"] for p in points if p["reserve"] is not None), default=None),
               "sources": sources, "points": points}
    return {"payload": payload, "byMonth": records, "historyDay": now.date().isoformat()}


def _load_cache(path: Path, now: datetime):
    try:
        if path.stat().st_size > 512 * 1024:
            return None
        cached = json.loads(path.read_bytes())
        payload = cached["payload"]
        age = now - datetime.fromisoformat(payload["checkedAt"])
        if not timedelta(0) <= age < timedelta(days=7):
            return None
        if (payload["contractVersion"] != 1 or payload["sourceSystem"] != "instant-ai"
                or not isinstance(cached["byMonth"], dict) or len(payload["points"]) != WINDOW
                or any(not isinstance(row, dict) or not isinstance(row.get("observations"), list)
                       or any(obs["source"] not in INDEX or not isinstance(obs["reserve"], int)
                              or not isinstance(obs["observedAt"], str) for obs in row["observations"])
                       for row in cached["byMonth"].values())):
            return None
        return cached
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _save_cache(path: Path, feed):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with file:
            file.write(json.dumps(feed, ensure_ascii=False).encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        os.replace(file.name, path)
    finally:
        Path(file.name).unlink(missing_ok=True)


def run_monitor(*, stop_event=None, fetch=collect, clock=lambda: datetime.now(UTC), path=CACHE_FILE):
    """Publish a whole immutable snapshot. No network access from a reader request."""
    global _snapshot
    stop = stop_event or Event()
    previous = _load_cache(path, clock())
    if previous is not None:
        _snapshot = {**previous["payload"], "status": "stale"}
    while not stop.is_set():
        started = clock()
        try:
            result = fetch(previous, clock=clock)
            _snapshot = result["payload"]
            previous = result
            if _snapshot["status"] != "stale" and _snapshot["latestPeriod"]:
                try:
                    _save_cache(path, previous)
                except OSError:
                    _snapshot = {**_snapshot, "cacheError": True}
        except Exception:
            _snapshot = {**_snapshot, "status": "stale"}
        now = clock().astimezone(BEIJING)
        next_day = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        interval = poll_seconds(now, _snapshot["status"])
        remaining = max(5, interval - (now - started).total_seconds())
        stop.wait(min(remaining, (next_day - now).total_seconds()))


_snapshot = {"contractVersion": 1, "unit": UNIT, "sourceSystem": "instant-ai",
             "status": "starting", "checkedAt": None, "expectedPeriod": None,
             "latestPeriod": None, "sources": {}, "points": []}


def snapshot():
    return _snapshot
