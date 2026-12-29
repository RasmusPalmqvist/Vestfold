import asyncio
import csv
import os
import aiohttp

BASE_URL = "https://statistikk-data.fhi.no/api/open/v1/"

# Change only these settings at the top:
SOURCE_ID = "nokkel"
TABLE_ID = 181
LOOKUP_CODE_EXAMPLE = ("LANDBAK", "456")  # Optional console check if present in this table

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SUBFOLDERS = ("04_Klima og ressursforvaltning", "Helse")


async def fetch_json(session: aiohttp.ClientSession, url: str) -> dict | list:
    async with session.get(url) as response:
        if not response.ok:
            body = await response.text()
            raise RuntimeError(
                f"GET {url} failed with HTTP {response.status} ({response.reason}):\n{body}"
            )
        return await response.json()


def build_output_path(subfolders: tuple[str, ...], filename: str) -> str:
    output_folder = os.path.join(REPO_ROOT, *subfolders)
    os.makedirs(output_folder, exist_ok=True)
    return os.path.join(output_folder, filename)


def flatten_dimension_meanings(dimensions_payload: dict | list) -> list[dict[str, str]]:
    """Flatten all dimension codes and hierarchical category values into lookup rows."""
    dims = (
        dimensions_payload.get("dimensions", [])
        if isinstance(dimensions_payload, dict)
        else dimensions_payload
    )
    rows: list[dict[str, str]] = []

    for dim in dims:
        if not isinstance(dim, dict):
            continue

        dim_code = str(dim.get("code", ""))
        dim_label = str(dim.get("label", ""))

        def walk_categories(
            categories: list[dict] | None,
            parent_value: str = "",
            parent_label: str = "",
            level: int = 0,
        ) -> None:
            if not categories:
                return
            for cat in categories:
                if not isinstance(cat, dict):
                    continue
                val = str(cat.get("value", ""))
                lbl = str(cat.get("label", ""))
                rows.append(
                    {
                        "dimension_code": dim_code,
                        "dimension_label": dim_label,
                        "category_value": val,
                        "category_label": lbl,
                        "parent_value": parent_value,
                        "parent_label": parent_label,
                        "level": str(level),
                    }
                )
                walk_categories(
                    cat.get("children"),
                    parent_value=val,
                    parent_label=lbl,
                    level=level + 1,
                )

        walk_categories(dim.get("categories"))

    return rows


def write_codebook_csv(output_path: str, rows: list[dict[str, str]]) -> None:
    fieldnames = [
        "dimension_code",
        "dimension_label",
        "category_value",
        "category_label",
        "parent_value",
        "parent_label",
        "level",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


async def export_variable_meanings_csv(
    source_id: str = SOURCE_ID,
    table_id: int = TABLE_ID,
    subfolders: tuple[str, ...] = DEFAULT_SUBFOLDERS,
    filename: str | None = None,
) -> None:
    resolved_filename = filename or f"{source_id}_{table_id}_variable_meanings.csv"
    dim_url = f"{BASE_URL}{source_id}/table/{table_id}/dimension"
    output_path = build_output_path(subfolders, resolved_filename)

    async with aiohttp.ClientSession() as session:
        dimensions = await fetch_json(session, dim_url)

    rows = flatten_dimension_meanings(dimensions)
    write_codebook_csv(output_path, rows)

    example_dim, example_val = LOOKUP_CODE_EXAMPLE
    matches = [
        r
        for r in rows
        if r["dimension_code"] == example_dim and r["category_value"] == example_val
    ]
    for m in matches:
        print(
            f"Lookup match in {source_id}/{table_id}: "
            f"{example_dim} = {example_val} -> {m['category_label']}"
        )

    size_kb = os.path.getsize(output_path) / 1024
    print(f"Variable meanings saved to {output_path} ({len(rows)} rows, {size_kb:.1f} KB)")


async def main() -> None:
    try:
        await export_variable_meanings_csv(source_id=SOURCE_ID, table_id=TABLE_ID)
    except RuntimeError as e:
        print(f"[ERROR] {e}")
    except aiohttp.ClientError as e:
        print(f"[ERROR] Network error: {e}")


if __name__ == "__main__":
    asyncio.run(main())