import asyncio
import csv
import os
import aiohttp

BASE_URL = "https://statistikk-data.fhi.no/api/open/v1/"

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SUBFOLDERS = ("04_Klima og ressursforvaltning", "Helse")
CATALOG_FILENAME = "fhi_tables_catalog.csv"


def _pick_first(obj: dict, keys: list[str], default: str = "") -> str:
    for key in keys:
        if key in obj and obj[key] is not None:
            return str(obj[key])
    return default


async def fetch_json(session: aiohttp.ClientSession, url: str) -> dict | list:
    async with session.get(url) as response:
        response.raise_for_status()
        return await response.json()


def build_output_path(subfolders: tuple[str, ...], filename: str) -> str:
    output_folder = os.path.join(REPO_ROOT, *subfolders)
    os.makedirs(output_folder, exist_ok=True)
    return os.path.join(output_folder, filename)


async def collect_catalog_rows(session: aiohttp.ClientSession) -> list[dict[str, str]]:
    sources_payload = await fetch_json(session, f"{BASE_URL}Common/source")
    sources = (
        sources_payload
        if isinstance(sources_payload, list)
        else sources_payload.get("sources") or sources_payload.get("items") or []
    )

    rows: list[dict[str, str]] = []

    for src in sources:
        if not isinstance(src, dict):
            continue

        source_id = _pick_first(src, ["id", "sourceId", "code"])
        source_title = _pick_first(src, ["title", "name", "label"], default=source_id)

        if not source_id:
            continue

        tables_payload = await fetch_json(session, f"{BASE_URL}{source_id}/table")
        tables = (
            tables_payload
            if isinstance(tables_payload, list)
            else tables_payload.get("tables") or tables_payload.get("items") or []
        )

        for tbl in tables:
            if not isinstance(tbl, dict):
                continue

            table_id = _pick_first(tbl, ["tableId", "id", "table_id"])
            title = _pick_first(tbl, ["title", "name", "label"])
            modified_date = _pick_first(
                tbl,
                [
                    "modifiedDate",
                    "lastModified",
                    "updatedDate",
                    "lastUpdated",
                    "modified",
                ],
            )

            rows.append(
                {
                    "source_id": source_id,
                    "source_title": source_title,
                    "table_id": table_id,
                    "title": title,
                    "modified_date": modified_date,
                }
            )

    return rows


def write_catalog_csv(output_path: str, rows: list[dict[str, str]]) -> None:
    fieldnames = [
        "source_id",
        "source_title",
        "table_id",
        "title",
        "modified_date",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


async def main(
    subfolders: tuple[str, ...] = DEFAULT_SUBFOLDERS,
    filename: str = CATALOG_FILENAME,
) -> None:
    output_path = build_output_path(subfolders, filename)
    async with aiohttp.ClientSession() as session:
        try:
            rows = await collect_catalog_rows(session)
            write_catalog_csv(output_path, rows)
            size_kb = os.path.getsize(output_path) / 1024
            print(f"Saved {len(rows)} tables to {output_path} ({size_kb:.1f} KB)")
        except aiohttp.ClientResponseError as e:
            print(f"[ERROR] HTTP {e.status}: {e.message}")
        except aiohttp.ClientError as e:
            print(f"[ERROR] Network error: {e}")


if __name__ == "__main__":
    asyncio.run(main())