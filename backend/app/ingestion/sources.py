"""Fixed-endpoint Wikimedia readers with bounded retries, rate and response sizes."""

import math
import random
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.ingestion.contracts import QID, Deferred, IngestionConfig, SourceFailure

WD_API = "https://www.wikidata.org/w/api.php"
WP_API = "https://en.wikipedia.org/w/api.php"
QUERY_API = "https://query.wikidata.org/sparql"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
CCBYSA = "https://creativecommons.org/licenses/by-sa/4.0/"


def retry_delay(value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        delay = float(value)
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
            delay = (target - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError):
            return default
    return max(default, delay) if math.isfinite(delay) else default


class Wikimedia:
    def __init__(
        self,
        config: IngestionConfig,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        if client is None and not re.search(
            r"https?://[^\s)]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\([^)]*;\s*User:[^)]*\)",
            config.user_agent,
        ):
            raise ValueError(
                "Wikimedia User-Agent must identify an operator contact URL/email/wiki user"
            )
        self.client = client or httpx.Client(
            headers={"User-Agent": config.user_agent, "Accept": "application/json"},
            timeout=httpx.Timeout(30, connect=5),
            follow_redirects=False,
            trust_env=False,
        )
        self.sleep = sleep
        self.last_request = 0.0
        self.next_request = 0.0
        self.bytes = 0
        self.requests = 0
        self.retries = 0
        self.started = time.monotonic()
        self.labels: dict[str, str] = {}

    def close(self) -> None:
        self.client.close()

    def get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        if endpoint not in {WD_API, WP_API, QUERY_API}:
            raise SourceFailure("Endpoint is not approved")
        for attempt in range(3):
            remaining = self.config.max_seconds - (time.monotonic() - self.started)
            if remaining <= 0:
                raise Deferred("Run deadline reached")
            self.sleep(max(0, self.next_request - time.monotonic()))
            self.last_request = time.monotonic()
            self.requests += 1
            wait = 0.0
            reason = "retry"
            try:
                with self.client.stream(
                    "GET", endpoint, params=params, timeout=min(30, remaining)
                ) as response:
                    if response.status_code in {401, 403}:
                        raise SourceFailure(
                            f"Wikimedia access denied (HTTP {response.status_code}); "
                            "stop and review robot policy, operator contact and authentication"
                        )
                    if response.status_code in {429, 503}:
                        reason = f"HTTP {response.status_code}"
                        wait = retry_delay(response.headers.get("Retry-After"), 2)
                        data: dict[str, Any] = {}
                    else:
                        response.raise_for_status()
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            self.bytes += len(chunk)
                            if (
                                self.bytes > self.config.max_bytes
                                or len(body) + len(chunk) > 8_000_000
                            ):
                                raise Deferred("Source response/run byte limit reached")
                            body.extend(chunk)
                        data = httpx.Response(200, content=bytes(body)).json()
                        if not isinstance(data, dict):
                            raise SourceFailure("Expected a source JSON object")
                        if "error" in data:
                            if data["error"].get("code") in {"maxlag", "ratelimited", "readonly"}:
                                reason = str(data["error"]["code"])
                                wait = retry_delay(response.headers.get("Retry-After"), 5)
                            else:
                                raise SourceFailure("Wikimedia API error")
                        elif "errors" not in data:
                            return data
                        else:
                            raise SourceFailure("Wikimedia API errors")
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt == 2:
                    raise SourceFailure("Wikimedia network failure") from exc
                wait = 2**attempt
            except (httpx.HTTPStatusError, ValueError) as exc:
                raise SourceFailure("Invalid Wikimedia response") from exc
            finally:
                # Robot policy asks for a five-second pause after an expensive (>1 s) call.
                pause = 5 if time.monotonic() - self.last_request > 1 else 1
                self.next_request = time.monotonic() + pause
            if attempt == 2 or wait > 30 or wait > remaining:
                raise Deferred(
                    f"Source deferred at {endpoint}: {reason}; resume later; Retry-After respected"
                )
            self.retries += 1
            self.sleep(max(wait, 2**attempt) + random.uniform(0, 0.25))
        raise SourceFailure("Retry budget exhausted")

    def discover_places(self, category: str, after: str = "") -> tuple[list[str], bool]:
        """Keyset pagination of bounded geographic/type groups, never a POI seed list."""
        if category not in self.config.categories or (after and not QID.fullmatch(after)):
            raise ValueError("Invalid reviewed category/cursor")
        west, south, east, north = self.config.bbox
        root = self.config.categories[category]
        heritage = "?item wdt:P1435 ?designation ." if category == "historic_building" else ""
        # Broad building/area hierarchies are deliberately shallow to keep public WDQS bounded.
        path = (
            "wdt:P31/wdt:P279?"
            if category in {"historic_building", "neighborhood"}
            else "wdt:P31/wdt:P279*"
        )
        cursor = f"FILTER(?ordinal > {int(after[1:])})" if after else ""
        query = f"""SELECT DISTINCT ?item WHERE {{
 SERVICE wikibase:box {{ ?item wdt:P625 ?coord .
 bd:serviceParam wikibase:cornerSouthWest "Point({west} {south})"^^geo:wktLiteral ;
 wikibase:cornerNorthEast "Point({east} {north})"^^geo:wktLiteral . }}
 {heritage} FILTER EXISTS {{ ?item {path} wd:{root} . }}
 BIND(xsd:integer(STRAFTER(STR(?item), "/Q")) AS ?ordinal) {cursor}
 }} ORDER BY ?ordinal ?item LIMIT {self.config.per_category + 1}"""
        rows = self.get(QUERY_API, {"query": query, "format": "json"})["results"]["bindings"]
        ids = [row["item"]["value"].rsplit("/", 1)[-1] for row in rows]
        if any(not QID.fullmatch(qid) for qid in ids):
            raise SourceFailure("Discovery returned invalid entity identity")
        return ids[: self.config.per_category], len(ids) > self.config.per_category

    def discover_destinations(self) -> list[str]:
        query = f"""SELECT ?item (MAX(?population) AS ?pop) WHERE {{
 ?item wdt:P31/wdt:P279* wd:Q515 ; wdt:P17 ?country ; wdt:P625 ?coord ; wdt:P1082 ?population .
 ?country wdt:P30 wd:Q46 . ?item wdt:P30 wd:Q46 . FILTER(?population >= 100000)
 ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> .
 }} GROUP BY ?item ORDER BY DESC(?pop) ?item LIMIT {self.config.destinations}"""
        rows = self.get(QUERY_API, {"query": query, "format": "json"})["results"]["bindings"]
        ids = [row["item"]["value"].rsplit("/", 1)[-1] for row in rows]
        if any(not QID.fullmatch(qid) for qid in ids):
            raise SourceFailure("Invalid destination identity")
        # London is a permitted scope identity, not a manually selected POI.
        return ["Q84"] + [qid for qid in ids if qid != "Q84"][: self.config.destinations - 1]

    def entities(self, ids: list[str], *, labels_only: bool = False) -> dict[str, Any]:
        if not ids or len(ids) > 50 or any(not QID.fullmatch(qid) for qid in ids):
            raise ValueError("Entity requests require 1..50 valid IDs")
        # Major-city claim payloads are large. Keep each full-entity response bounded.
        if not labels_only and len(ids) > 5:
            result = {}
            for start in range(0, len(ids), 5):
                result.update(self.entities(ids[start : start + 5]))
            return result
        props = "labels" if labels_only else "labels|aliases|descriptions|claims|sitelinks|info"
        data = self.get(
            WD_API,
            {
                "action": "wbgetentities",
                "ids": "|".join(ids),
                "props": props,
                "languages": "en",
                "format": "json",
                "maxlag": self.config.maxlag,
            },
        )
        entities: dict[str, Any] = data["entities"]
        for qid, entity in entities.items():
            if "en" in entity.get("labels", {}):
                self.labels[qid] = entity["labels"]["en"]["value"]
        return entities

    def resolve_labels(self, entities: dict[str, Any]) -> None:
        refs = set()
        for entity in entities.values():
            for prop in ("P31", "P149", "P135", "P2348", "P101", "P921", "P17"):
                refs.update(entity_ids(entity, prop))
        missing = sorted(refs - self.labels.keys())
        for start in range(0, len(missing), 50):
            self.entities(missing[start : start + 50], labels_only=True)

    def wikipedia_rights(self) -> None:
        data = self.get(
            WP_API,
            {
                "action": "query",
                "meta": "siteinfo",
                "siprop": "rightsinfo",
                "format": "json",
                "maxlag": self.config.maxlag,
            },
        )
        rights_url = data["query"]["rightsinfo"]["url"].replace("http://", "https://")
        if rights_url not in {CCBYSA, CCBYSA.rstrip("/"), CCBYSA + "deed.en"}:
            raise SourceFailure("Unreviewed Wikipedia text licence; disable Wikipedia")

    def wikipedia_pages(self, titles: list[str]) -> dict[str, Any]:
        if not titles or len(titles) > 20:
            raise ValueError("Wikipedia batches must have 1..20 titles")
        data = self.get(
            WP_API,
            {
                "action": "query",
                "titles": "|".join(titles),
                "prop": "extracts|info|revisions|pageprops",
                "exintro": 1,
                "explaintext": 1,
                "exlimit": 20,
                "inprop": "url",
                "rvprop": "ids|timestamp",
                "redirects": 1,
                "format": "json",
                "maxlag": self.config.maxlag,
            },
        )
        query = data["query"]
        pages = {page["title"]: page for page in query["pages"].values()}
        aliases = {
            row["from"]: row["to"]
            for key in ("normalized", "redirects")
            for row in query.get(key, [])
        }
        result = {}
        for title in titles:
            target = title
            for _ in range(5):
                if target not in aliases:
                    break
                target = aliases[target]
            if target in pages:
                result[title] = pages[target]
        return result


def statement_values(entity: dict[str, Any], prop: str) -> list[Any]:
    return [
        s["mainsnak"]["datavalue"]["value"]
        for s in entity.get("claims", {}).get(prop, [])
        if s.get("rank") != "deprecated" and "datavalue" in s.get("mainsnak", {})
    ]


def entity_ids(entity: dict[str, Any], prop: str) -> list[str]:
    return [
        value["id"]
        for value in statement_values(entity, prop)
        if isinstance(value, dict) and "id" in value
    ]


def safe_official_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = urlsplit(value)
    return value if url.scheme == "https" and url.hostname and not url.username else None


def page_revision_url(title: str, revision: str) -> str:
    return f"https://en.wikipedia.org/w/index.php?title={quote(title, safe='')}&oldid={revision}"
