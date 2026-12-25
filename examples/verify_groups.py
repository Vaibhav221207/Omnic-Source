"""Add verifier cases and groups without changing the report.

Run after installing Omnic, or set PYTHONPATH=src in this checkout:
    python examples/verify_groups.py

Requires Node.js. Runs only the small, trusted examples written below.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

from omnic.verify_api import compare_groups, replay_case


def write_module(root, name, source):
    path = root / name
    path.write_text(source, encoding="utf-8")
    return path


def render(rows):
    """No branches for specific modules or functions."""
    for row in rows:
        print(f"{row['group']}/{row['id']}: {row['status']}")
        for reason in row["incomplete"]:
            print(f"  Incomplete: {reason}")


def main():
    with TemporaryDirectory(prefix="omnic-museum-") as folder:
        root = Path(folder)
        labels = {
            "id": "labels",
            "left": write_module(
                root, "labels.py",
                "def format_label(title):\n    return 'Gallery: ' + title.strip()\n",
            ),
            "right": write_module(
                root, "labels.mjs",
                "export function formatLabel(title) { return 'Gallery: ' + title.trim(); }\n",
            ),
            "cases": [{"id": "ordinary", "function": "format_label", "args": ["Vase"]}],
        }

        initial = compare_groups([labels])
        print("Initial:")
        render(initial)

        # Change request: add an input and a pair. Only the registry changes.
        revised_labels = {
            **labels,
            "cases": [
                *labels["cases"],
                {"id": "padding", "function": "format_label", "args": ["  Bronze seal  "]},
            ],
        }
        shelves = {
            "id": "shelves",
            "left": write_module(
                root, "shelves.py",
                "def shelf_band(width):\n    return 'narrow' if width <= 12 else 'wide'\n",
            ),
            "right": write_module(
                root, "shelves.mjs",
                "export function shelfBand(width) { return width < 12 ? 'narrow' : 'wide'; }\n",
            ),
            "cases": [
                {"id": "ordinary", "function": "shelf_band", "args": [10]},
                {"id": "boundary", "function": "shelf_band", "args": [12]},
            ],
        }
        groups = [revised_labels, shelves]
        revised = compare_groups(groups)
        print("Revised:")
        render(revised)

        by_key = {(row["group"], row["id"]): row for row in revised}
        assert by_key["labels", "ordinary"] == initial[0]
        assert by_key["labels", "padding"]["left"]["value"] == "Gallery: Bronze seal"
        assert by_key["shelves", "ordinary"]["status"] == "same"
        boundary = by_key["shelves", "boundary"]
        assert boundary["status"] == "different" and not boundary["incomplete"]
        assert boundary["left"]["value"] == "narrow" and boundary["right"]["value"] == "wide"
        assert replay_case(groups, "shelves", "ordinary") == by_key["shelves", "ordinary"]
        assert replay_case(groups, "shelves", "boundary") == boundary
        print("Original result unchanged; group-qualified replay matched.")


if __name__ == "__main__":
    main()
