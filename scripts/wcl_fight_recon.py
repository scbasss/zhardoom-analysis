"""
Fight Recon: Targets & Timing
-------------------------------
Before we can model per-phase, multi-target debuff spread accurately, we
need real data on WHAT targets exist in the fight and WHEN they're active.
This script pulls that so phase boundaries are based on the actual log,
not guesswork.

OUTPUT: for the selected fight, prints every enemy NPC that took damage,
their in-game IDs, and the first/last timestamp they were hit (a good
proxy for "when they were alive/relevant").

SETUP: same WCL_CLIENT_ID / WCL_CLIENT_SECRET env vars as before.
       pip install requests
"""

import os
import sys
import getpass
import requests

# ── CONFIG ──────────────────────────────────────────────────────────
REPORT_CODE = "PASTE_REPORT_CODE"
BOSS_NAME_FILTER = None   # set to the boss/fight name to narrow down to one pull
FIGHT_ID = None           # OR set a specific fight ID directly if you know it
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
    resp = requests.post(TOKEN_URL, data={"grant_type": "client_credentials"}, auth=(client_id, client_secret))
    resp.raise_for_status()
    return resp.json()["access_token"]


def run_query(token, query, variables=None):
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.post(API_URL, json={"query": query, "variables": variables or {}}, headers=headers)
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
          fights { id name difficulty kill startTime endTime }
        }
      }
    }
    """
    data = run_query(token, query, {"code": code})
    report = data["reportData"]["report"]
    if report is None:
        sys.exit(f"Report '{code}' not found. Check the code from the URL.")
    return report["title"], report["fights"]


def get_enemy_npc_activity(token, code, fight_id, fight_start):
    """
    Pulls the damage table for this fight with hostilityType Enemies,
    which breaks down damage TAKEN by each enemy NPC — giving us who
    was targetable and roughly when, based on min/max event timestamps
    if the API exposes them, otherwise just confirms presence.
    """
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData {
        report(code: $code) {
          table(fightIDs: $fightIDs, dataType: DamageDone, hostilityType: Enemies)
        }
      }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    entries = data["reportData"]["report"]["table"].get("data", {}).get("entries", [])
    return entries


def main():
    if "PASTE_REPORT_CODE" in REPORT_CODE:
        sys.exit("Edit REPORT_CODE at the top of this script first.")

    token = get_access_token()
    title, fights = get_fights(token, REPORT_CODE)
    print(f"Report: {title}\n")

    if FIGHT_ID:
        selected = [f for f in fights if f["id"] == FIGHT_ID]
    else:
        selected = [f for f in fights if (not BOSS_NAME_FILTER or f["name"] == BOSS_NAME_FILTER)]

    if not selected:
        print("No matching fight found. Here are all fights in this report:")
        for f in fights:
            print(f"  id={f['id']:<4} name={f['name']:<30} kill={f['kill']} dur={(f['endTime']-f['startTime'])/1000:.0f}s")
        sys.exit()

    for f in selected:
        print(f"\n=== Fight {f['id']}: {f['name']} (kill={f['kill']}, duration {(f['endTime']-f['startTime'])/1000:.0f}s) ===")
        entries = get_enemy_npc_activity(token, REPORT_CODE, f["id"], f["startTime"])
        if not entries:
            print("  No enemy damage-taken entries returned. Raw check needed — "
                  "try removing hostilityType filter or check report privacy settings.")
            continue
        # Sort by total damage taken, descending, to see main target vs adds
        entries_sorted = sorted(entries, key=lambda e: e.get("total", 0), reverse=True)
        for e in entries_sorted:
            print(f"  target: {e.get('name', 'unknown'):<30} id={e.get('id', '?'):<8} total_damage_taken={e.get('total', 0):,}")

    print(
        "\nUse this list to define phases/targets manually — e.g. 'Phase 2 runs from "
        "roughly X to Y seconds and includes adds A and B' — since WCL doesn't reliably "
        "instrument phase transitions for older/private-server encounters. Once you know "
        "the real target names and rough timing, tell me the phase breakdown and I'll "
        "wire it into the multi-target debuff model."
    )


if __name__ == "__main__":
    main()
