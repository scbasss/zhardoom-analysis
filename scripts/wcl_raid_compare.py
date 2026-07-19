"""
Warcraft Logs Raid Weapon Comparison
-------------------------------------
Compares whole-raid damage between two (or more) logs, so you can isolate
the effect of one weapon being held by different classes (e.g. Zin'rokh /
"Zhardoom" on a Warlock vs a Spriest).

For each report code you list below, this pulls every boss KILL, gets the
FULL RAID damage table for that pull, and computes:
  - Total raid damage and raid DPS for that pull
  - The weapon-holder's own damage/DPS and % of raid total

Then it averages across all pulls per log and prints/saves a comparison.

SETUP:
  Uses the same WCL_CLIENT_ID / WCL_CLIENT_SECRET env vars as before.
  pip install requests

EDIT THE CONFIG BELOW, then run:
  python wcl_raid_compare.py
"""

import os
import sys
import csv
import getpass
import requests

# ── CONFIG — edit this ──────────────────────────────────────────────
# Add one entry per log you want to include. "player_name" is the exact
# in-game name of the character holding the weapon in THAT log.
REPORTS = [
    {"code": "PASTE_REPORT_CODE_1", "label": "Warlock holds weapon", "player_name": "WarlockCharName"},
    {"code": "PASTE_REPORT_CODE_2", "label": "Priest holds weapon", "player_name": "PriestCharName"},
]

# Optional: restrict to a specific boss so you're comparing like-for-like
# pulls (recommended). Set to None to include every kill in each report.
BOSS_NAME_FILTER = None  # e.g. "Garrosh Hellscream"

# Only include actual kills (not wipes) for a fair comparison.
KILLS_ONLY = True
# ─────────────────────────────────────────────────────────────────────

TOKEN_URL = "https://www.warcraftlogs.com/oauth/token"
API_URL = "https://www.warcraftlogs.com/api/v2/client"


def get_access_token():
    client_id = os.environ.get("WCL_CLIENT_ID")
    client_secret = os.environ.get("WCL_CLIENT_SECRET")

    if not client_id or not client_secret:
        print("WCL_CLIENT_ID / WCL_CLIENT_SECRET not found in environment.")
        client_id = input("Enter your Warcraft Logs Client ID: ").strip()
        client_secret = getpass.getpass("Enter your Warcraft Logs Client Secret: ").strip()

    if not client_id or not client_secret:
        sys.exit("No credentials provided. Exiting.")

    resp = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"},
        auth=(client_id, client_secret),
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def run_query(token, query, variables=None):
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.post(
        API_URL,
        json={"query": query, "variables": variables or {}},
        headers=headers,
    )
    resp.raise_for_status()
    data = resp.json()
    if "errors" in data:
        sys.exit(f"API error: {data['errors']}")
    return data["data"]


def get_fights(token, code):
    query = """
    query($code: String!) {
      reportData {
        report(code: $code) {
          title
          fights {
            id
            name
            difficulty
            kill
            startTime
            endTime
          }
        }
      }
    }
    """
    data = run_query(token, query, {"code": code})
    report = data["reportData"]["report"]
    if report is None:
        sys.exit(f"Report '{code}' not found. Double check the code from the URL.")
    return report["title"], report["fights"]


def get_damage_table(token, code, fight_id):
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData {
        report(code: $code) {
          table(fightIDs: $fightIDs, dataType: DamageDone)
        }
      }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    table = data["reportData"]["report"]["table"]
    # table is already-parsed JSON from the API
    return table.get("data", {}).get("entries", [])


def analyze_report(token, entry_config):
    code = entry_config["code"]
    player_name = entry_config["player_name"]
    label = entry_config["label"]

    title, fights = get_fights(token, code)
    print(f"\n[{label}] Report: {title} ({code})")

    selected = []
    for f in fights:
        if KILLS_ONLY and not f["kill"]:
            continue
        if BOSS_NAME_FILTER and f["name"] != BOSS_NAME_FILTER:
            continue
        selected.append(f)

    if not selected:
        print("  No matching pulls found (check BOSS_NAME_FILTER / KILLS_ONLY).")
        return []

    rows = []
    for f in selected:
        duration_sec = (f["endTime"] - f["startTime"]) / 1000
        entries = get_damage_table(token, code, f["id"])

        raid_total = sum(e.get("total", 0) for e in entries)
        raid_dps = raid_total / duration_sec if duration_sec else 0

        player_entry = next(
            (e for e in entries if e.get("name", "").lower() == player_name.lower()), None
        )
        player_total = player_entry["total"] if player_entry else None
        player_dps = (player_total / duration_sec) if (player_total and duration_sec) else None
        player_pct = (player_total / raid_total * 100) if (player_total and raid_total) else None

        row = {
            "label": label,
            "report_code": code,
            "fight_name": f["name"],
            "difficulty": f["difficulty"],
            "duration_sec": round(duration_sec, 1),
            "raid_total_damage": raid_total,
            "raid_dps": round(raid_dps, 1),
            "player_name": player_name,
            "player_total_damage": player_total,
            "player_dps": round(player_dps, 1) if player_dps else None,
            "player_pct_of_raid": round(player_pct, 2) if player_pct else None,
        }
        rows.append(row)

        found = "found" if player_entry else "NOT FOUND in this pull"
        print(f"  {f['name']} (dur {row['duration_sec']}s): raid DPS {row['raid_dps']:,} | {player_name} {found}")

    return rows


def print_summary(all_rows):
    labels = {}
    for row in all_rows:
        labels.setdefault(row["label"], []).append(row)

    print("\n" + "=" * 60)
    print("SUMMARY (averaged across pulls)")
    print("=" * 60)
    for label, rows in labels.items():
        n = len(rows)
        avg_raid_dps = sum(r["raid_dps"] for r in rows) / n
        pct_vals = [r["player_pct_of_raid"] for r in rows if r["player_pct_of_raid"] is not None]
        avg_pct = sum(pct_vals) / len(pct_vals) if pct_vals else None

        print(f"\n{label}  ({n} pull(s))")
        print(f"  Avg raid DPS: {avg_raid_dps:,.0f}")
        if avg_pct is not None:
            print(f"  Avg weapon-holder % of raid damage: {avg_pct:.2f}%")


def save_csv(all_rows, filename="wcl_raid_compare.csv"):
    if not all_rows:
        print("No data to save.")
        return
    fieldnames = list(all_rows[0].keys())
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in all_rows:
            writer.writerow(row)
    print(f"\nSaved {len(all_rows)} rows to {filename}")


def main():
    token = get_access_token()
    all_rows = []
    for entry in REPORTS:
        if "PASTE_REPORT_CODE" in entry["code"]:
            sys.exit(
                "Edit the REPORTS list at the top of this script with your real "
                "report codes and character names before running."
            )
        all_rows.extend(analyze_report(token, entry))

    print_summary(all_rows)
    save_csv(all_rows)


if __name__ == "__main__":
    main()
