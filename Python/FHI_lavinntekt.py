import asyncio
import csv
import json
import os
import aiohttp

BASE_URL = "https://statistikk-data.fhi.no/api/open/v1/"

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SUBFOLDERS = ("0_Annet", "Bærekraft")

TABLES = [
    {
        "source_id": "nokkel",
        "table_id": 403,
        "filename": "lavinntekt_baerekraft.csv",
        "subfolders": DEFAULT_SUBFOLDERS,
        "remove_max_row_count": True,
        "vestfold_and_norway": True,
        "last_n_years": 1,
        "filters": {
            "MEASURE_TYPE": ("all", ["*"]),
        },
    },
]


async def request_json(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> dict | list:
    kwargs: dict = {}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
    if headers:
        kwargs["headers"] = headers

    async with session.request(method, url, **kwargs) as response:
        if not response.ok:
            body = await response.text()
            raise RuntimeError(
                f"{method} {url} failed with HTTP {response.status} ({response.reason}):\n{body}"
            )
        return await response.json()


async def request_text(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    kwargs: dict = {}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
    if headers:
        kwargs["headers"] = headers

    async with session.request(method, url, **kwargs) as response:
        if not response.ok:
            body = await response.text()
            raise RuntimeError(
                f"{method} {url} failed with HTTP {response.status} ({response.reason}):\n{body}"
            )
        return await response.text()


def _dedupe_pairs(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for code, label in pairs:
        if code and code not in seen:
            seen.add(code)
            result.append((code, label))
    return result


def get_vestfold_and_norway_geo_codes(
    dimensions_payload: dict | list,
    include_norway: bool = True,
) -> list[tuple[str, str]]:
    """Collect Vestfold (county + municipalities) and optionally national (Norway) GEO codes."""
    dims = (
        dimensions_payload.get("dimensions", [])
        if isinstance(dimensions_payload, dict)
        else dimensions_payload
    )
    geo_dim = next(
        (d for d in dims if isinstance(d, dict) and d.get("code") == "GEO"),
        None,
    )
    if not geo_dim:
        return []

    vestfold_matches: list[tuple[str, str]] = []
    norway_matches: list[tuple[str, str]] = []

    def is_national_node(val: str, lbl: str) -> bool:
        lbl_low = lbl.strip().lower()
        return (
            val.strip() == "0"
            or "hele landet" in lbl_low
            or lbl_low in {"norge", "norway"}
            or lbl_low.startswith("norge ")
        )

    def walk(categories: list[dict] | None, inside_vestfold: bool = False) -> None:
        if not categories:
            return
        for cat in categories:
            if not isinstance(cat, dict):
                continue
            val = str(cat.get("value", "")).strip()
            lbl = str(cat.get("label", "")).strip()
            lbl_low = lbl.lower()

            is_vestfold_node = inside_vestfold or ("vestfold" in lbl_low)
            if is_vestfold_node:
                vestfold_matches.append((val, lbl))
            elif include_norway and is_national_node(val, lbl):
                norway_matches.append((val, lbl))

            # Do not walk into other counties' children unless already inside Vestfold
            children = cat.get("children")
            if is_vestfold_node or not inside_vestfold:
                walk(children, inside_vestfold=is_vestfold_node)

    walk(geo_dim.get("categories"), inside_vestfold=False)
    combined = vestfold_matches + (norway_matches if include_norway else [])
    return _dedupe_pairs(combined)


def get_all_vestfold_geo_codes(dimensions_payload: dict | list) -> list[tuple[str, str]]:
    """Collect all GEO categories (across all hierarchy levels) matching Vestfold."""
    return get_vestfold_and_norway_geo_codes(dimensions_payload, include_norway=False)


def get_last_n_year_codes(
    dimensions_payload: dict | list,
    sample_query: dict,
    n_years: int = 5,
) -> tuple[str | None, list[str]]:
    """Find the time dimension code and the last n_years values available in the table."""
    dims = (
        dimensions_payload.get("dimensions", [])
        if isinstance(dimensions_payload, dict)
        else dimensions_payload
    )
    query_codes = {
        d.get("code")
        for d in sample_query.get("dimensions", [])
        if isinstance(d, dict) and d.get("code")
    }

    preferred_codes = ["YEAR", "TIME"]
    time_dim = None
    for code in preferred_codes:
        time_dim = next(
            (d for d in dims if isinstance(d, dict) and d.get("code") == code),
            None,
        )
        if time_dim:
            break

    if not time_dim:
        time_dim = next(
            (
                d
                for d in dims
                if isinstance(d, dict)
                and any(k in str(d.get("label", "")).lower() for k in ("år", "year", "tid"))
                and d.get("code") in query_codes
            ),
            None,
        )

    if not time_dim:
        return None, []

    time_code = time_dim.get("code")
    raw_values: list[str] = []

    def collect_values(categories: list[dict] | None) -> None:
        if not categories:
            return
        for cat in categories:
            if isinstance(cat, dict):
                if "value" in cat:
                    raw_values.append(str(cat["value"]))
                collect_values(cat.get("children"))

    collect_values(time_dim.get("categories"))
    unique_values = list(dict.fromkeys(raw_values))

    if unique_values and all(v.isdigit() for v in unique_values):
        sorted_values = sorted(unique_values, key=lambda v: int(v))
    else:
        sorted_values = sorted(unique_values)

    return time_code, sorted_values[-n_years:]


def build_query(
    sample_query: dict,
    filters: dict[str, tuple[str, list]],
    remove_max_row_count: bool = True,
) -> dict:
    updated = json.loads(json.dumps(sample_query))
    if remove_max_row_count:
        updated.pop("maxRowCount", None)

    for dimension in updated.get("dimensions", []):
        if not dimension:
            continue
        code = dimension.get("code")
        if code in filters:
            filter_type, values = filters[code]
            dimension["filter"] = filter_type
            dimension["values"] = values

    updated.setdefault("response", {})["format"] = "csv3"
    return updated


async def fetch_table_rows(
    session: aiohttp.ClientSession,
    source_id: str,
    table_id: int,
    query: dict,
) -> list[list[str]]:
    url = f"{BASE_URL}{source_id}/table/{table_id}/data"
    headers = {"Content-Type": "application/json"}
    csv_text = await request_text(session, "POST", url, payload=query, headers=headers)
    return list(csv.reader(csv_text.splitlines()))


def build_output_path(subfolders: tuple[str, ...], filename: str) -> str:
    output_folder = os.path.join(REPO_ROOT, *subfolders)
    os.makedirs(output_folder, exist_ok=True)
    return os.path.join(output_folder, filename)


def write_csv(output_path: str, rows: list[list[str]]) -> None:
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerows(rows)


async def export_single_table(session: aiohttp.ClientSession, config: dict) -> None:
    source_id = config["source_id"]
    table_id = config["table_id"]
    filename = config["filename"]
    subfolders = config.get("subfolders", DEFAULT_SUBFOLDERS)
    filters = dict(config.get("filters", {}))
    remove_max_row_count = config.get("remove_max_row_count", True)

    dim_url = f"{BASE_URL}{source_id}/table/{table_id}/dimension"
    dimensions = await request_json(session, "GET", dim_url)

    query_url = f"{BASE_URL}{source_id}/table/{table_id}/query"
    sample_query = await request_json(session, "GET", query_url)

    if not isinstance(sample_query, dict) or not sample_query:
        print(f"[SKIP] {source_id}/{table_id}: empty sample query returned.")
        return

    if config.get("vestfold_and_norway"):
        geo_matches = get_vestfold_and_norway_geo_codes(dimensions, include_norway=True)
        if not geo_matches:
            raise RuntimeError(
                f"No Vestfold or Norway GEO codes found in {source_id}/{table_id}."
            )
        geo_codes = [code for code, _ in geo_matches]
        print(
            f"Found {len(geo_codes)} GEO codes (Vestfold + Norge): {geo_matches}"
        )
        filters["GEO"] = ("item", geo_codes)
    elif config.get("vestfold_all_levels"):
        vestfold_matches = get_all_vestfold_geo_codes(dimensions)
        if not vestfold_matches:
            raise RuntimeError(f"No Vestfold GEO codes found in {source_id}/{table_id}.")
        geo_codes = [code for code, _ in vestfold_matches]
        print(
            f"Found {len(geo_codes)} Vestfold GEO codes across levels "
            f"(first 5: {vestfold_matches[:5]})"
        )
        filters["GEO"] = ("item", geo_codes)

    n_years = config.get("last_n_years")
    if n_years:
        time_code, recent_years = get_last_n_year_codes(
            dimensions, sample_query, n_years=n_years
        )
        if not time_code or not recent_years:
            raise RuntimeError(
                f"Could not determine last {n_years} years for {source_id}/{table_id}."
            )
        print(f"Using last {len(recent_years)} values for {time_code}: {recent_years}")
        filters[time_code] = ("item", recent_years)

    custom_query = build_query(
        sample_query,
        filters,
        remove_max_row_count=remove_max_row_count,
    )
    rows = await fetch_table_rows(session, source_id, table_id, custom_query)

    output_path = build_output_path(subfolders, filename)
    write_csv(output_path, rows)
    size_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"Data saved to {output_path} ({len(rows)} rows, {size_mb:.2f} MB)")


async def main(tables: list[dict] = TABLES) -> None:
    async with aiohttp.ClientSession() as session:
        for config in tables:
            try:
                await export_single_table(session, config)
            except RuntimeError as e:
                print(f"[ERROR] {e}")
            except aiohttp.ClientError as e:
                print(
                    f"[ERROR] {config.get('source_id')}/{config.get('table_id')} "
                    f"network error: {e}"
                )


if __name__ == "__main__":
    asyncio.run(main())