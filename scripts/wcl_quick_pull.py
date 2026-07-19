"""
Warcraft Logs Quick Pull Script
--------------------------------
Grabs your recent parse data from the Warcraft Logs API (v2, GraphQL)
and saves it to a CSV you can open in Excel/Google Sheets.

SETUP (one-time):
1. Go to https://www.warcraftlogs.com/api/clients/
2. Create a client (if you haven't already) to get a CLIENT_ID and CLIENT_SECRET.
3. Set them as environment variables so they never sit in this file:

   Windows (PowerShell):
     setx WCL_CLIENT_ID "your_client_id"
     setx WCL_CLIENT_SECRET "your_client_secret"
     (close and reopen your terminal after this)

   Mac/Linux:
     export WCL_CLIENT_ID="your_client_id"
     export WCL_CLIENT_SECRET="your_client_secret"

4. Install the one dependency:
     pip install requests

5. Edit the CHARACTER SETTINGS section below with your character info.

RUN:
     python wcl_quick_pull.py
"""

import os
import csv
import sys
import getpass
import requests

# ── CHARACTER SETTINGS — edit these ────────────────────────────────
CHARACTER_NAME = "YourCharacterName"
SERVER_SLUG = "your-server-name"      # e.g. "area-52" (lowercase, hyphenated)
SERVER_REGION = "US"                  # US, EU, KR, TW, CN
ZONE_ID = None                        # None = current raid tier (leave as None to start)
# ────────────────────────────────────────────────────────────────────

TOKEN_URL = "https://www.warcraftlogs.com/oauth/token"
API_URL = "https://www.warcraftlogs.com/api/v2/client"


def get_access_token():
    client_id = os.environ.get("WCL_CLIENT_ID")
    client_secret = os.environ.get("WCL_CLIENT_SECRET")

    if not client_id or not client_secret:
        # Fallback: ask interactively so double-clicking the .bat still works
        # even if the environment variables aren't set. Nothing is saved to disk.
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


def fetch_character_parses(token):
    """
    Pulls recent per-fight rankings (parse %, spec, dps/hps) for the
    configured character across their most recent reported encounters.
    """
    query = """
    query($name: String!, $serverSlug: String!, $serverRegion: String!, $zoneID: Int) {
      characterData {
        character(name: $name, serverSlug: $serverSlug, serverRegion: $serverRegion) {
          id
          name
          zoneRankings(zoneID: $zoneID)
        }
      }
    }
    """
    variables = {
        "name": CHARACTER_NAME,
        "serverSlug": SERVER_SLUG,
        "serverRegion": SERVER_REGION,
        "zoneID": ZONE_ID,
    }
    data = run_query(token, query, variables)
    char = data["characterData"]["character"]
    if char is None:
        sys.exit(
            "Character not found. Double check CHARACTER_NAME, SERVER_SLUG, "
            "and SERVER_REGION at the top of this file."
        )
    return char


def save_to_csv(char_data, filename="wcl_parses.csv"):
    rankings = char_data.get("zoneRankings", {})
    fights = rankings.get("rankings", []) if isinstance(rankings, dict) else []

    if not fights:
        print("No ranked fights found for the current zone. Raw response below:")
        print(rankings)
        return

    fieldnames = sorted({key for fight in fights for key in fight.keys()})
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for fight in fights:
            writer.writerow(fight)

    print(f"Saved {len(fights)} fight parses to {filename}")


def main():
    print("Authenticating with Warcraft Logs...")
    token = get_access_token()

    print(f"Fetching parse data for {CHARACTER_NAME}-{SERVER_SLUG} ({SERVER_REGION})...")
    char_data = fetch_character_parses(token)

    save_to_csv(char_data)


if __name__ == "__main__":
    main()
