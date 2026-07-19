"""
Raid-Wide Debuff Uplift Calculator
------------------------------------
Extends the weapon theory calculator to account for Misery and Shadow
Weaving — raid-wide debuffs a Shadow Priest applies that boost OTHER
casters' damage. These are threshold/uptime effects, not something that
scales continuously with haste, so instead of guessing a haste
coefficient, this pulls REAL debuff uptime data from your existing log
(since it already has a Shadow Priest in it) and uses that as the
grounded baseline.

WHAT THIS DOES:
  1. Pulls real damage totals for "affected" casters in your raid
     (Warlocks + Priests for Shadow Weaving, all caster classes for Misery).
  2. Pulls the ACTUAL uptime % of Misery / Shadow Weaving from your log.
  3. Estimates the raid damage currently attributable to those debuffs.
  4. Lets you model a HYPOTHETICAL higher uptime (from more haste) and
     see the raid-wide delta.

IMPORTANT CAVEATS (read before trusting the output):
  - This assumes damage-during-debuff scales roughly proportional to
    uptime %, which is a simplification (real damage isn't perfectly
    even across a fight — burn phases, downtime, etc. skew it).
  - Ability names/IDs can differ by server ruleset. If the debuff table
    comes back empty, this script prints the raw response so you can
    check the actual ability name your server uses.
  - Verify the 5%/10% values and stack counts against your own server's
    in-game tooltips — private servers sometimes retune these.
  - NOTE: the debuff query below uses hostilityType: Enemies to make sure
    it reads debuffs YOUR RAID applies TO enemies (Misery, Shadow Weaving),
    not debuffs applied to your own raid members. An earlier version of
    this script was missing that filter and silently returned the wrong
    side of the fight — worth knowing if you're adapting this code.

SETUP: same WCL_CLIENT_ID / WCL_CLIENT_SECRET env vars as before.
       pip install requests
"""

import os
import sys
import getpass
import requests

# ── CONFIG — edit this ──────────────────────────────────────────────
REPORT_CODE = "PASTE_REPORT_CODE"
BOSS_NAME_FILTER = None     # e.g. "Illidan Stormrage" — recommended to set this
KILLS_ONLY = True

# Which classes benefit from each debuff (case-insensitive match against
# the "type"/class field returned by the API for each damage entry).
SHADOW_WEAVING_BENEFICIARIES = ["Warlock", "Priest"]
MISERY_BENEFICIARIES = ["Warlock", "Priest", "Mage"]  # all magic damage casters

SHADOW_WEAVING_MAX_PCT = 0.10   # 10% shadow damage taken at max stacks
MISERY_PCT = 0.05                # 5% magic damage taken

# Your hypothetical: what uptime % do you THINK more haste would achieve?
# Set to None to skip the hypothetical comparison and just report real uptime.
HYPOTHETICAL_SHADOW_WEAVING_UPTIME = None   # e.g. 0.95 for 95%
HYPOTHETICAL_MISERY_UPTIME = None           # e.g. 0.98 for 98%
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
      reportData { report(code: $code) { title fights { id name difficulty kill startTime endTime } } }
    }
    """
    data = run_query(token, query, {"code": code})
    report = data["reportData"]["report"]
    if report is None:
        sys.exit(f"Report '{code}' not found. Check the code from the URL.")
    return report["title"], report["fights"]


def get_damage_entries(token, code, fight_id):
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData { report(code: $code) { table(fightIDs: $fightIDs, dataType: DamageDone) } }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    return data["reportData"]["report"]["table"].get("data", {}).get("entries", [])


def get_debuff_uptimes(token, code, fight_id, duration_ms):
    """
    Returns a dict of {ability_name: uptime_fraction} for debuffs found on
    the target during this fight. Prints raw data if the expected shape
    isn't found, so you can adjust ability name matching.

    Uses hostilityType: Enemies so this reads debuffs applied TO enemies
    (Misery, Shadow Weaving), not debuffs sitting on your own raid members.
    """
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData { report(code: $code) { table(fightIDs: $fightIDs, dataType: Debuffs, hostilityType: Enemies) } }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    table = data["reportData"]["report"]["table"].get("data", {})

    auras = table.get("auras") or table.get("entries") or []
    if not auras:
        print("  (No debuff aura data returned — raw table below for inspection:)")
        print(" ", table)
        return {}

    uptimes = {}
    for aura in auras:
        name = aura.get("name", "unknown")
        total_uptime_ms = aura.get("totalUptime", 0)
        uptimes[name] = total_uptime_ms / duration_ms if duration_ms else 0
    return uptimes


def find_matching_uptime(uptimes, keyword):
    for name, uptime in uptimes.items():
        if keyword.lower() in name.lower():
            return uptime
    return None


def sum_affected_damage(entries, class_list):
    total = 0
    for e in entries:
        cls = e.get("type") or e.get("icon") or ""
        if any(c.lower() in cls.lower() for c in class_list):
            total += e.get("total", 0)
    return total


def analyze_fight(token, code, fight):
    duration_ms = fight["endTime"] - fight["startTime"]
    entries = get_damage_entries(token, code, fight["id"])
    uptimes = get_debuff_uptimes(token, code, fight["id"], duration_ms)

    sw_uptime = find_matching_uptime(uptimes, "shadow weaving")
    misery_uptime = find_matching_uptime(uptimes, "misery")

    sw_damage_pool = sum_affected_damage(entries, SHADOW_WEAVING_BENEFICIARIES)
    misery_damage_pool = sum_affected_damage(entries, MISERY_BENEFICIARIES)

    print(f"\n{fight['name']} (duration {duration_ms/1000:.0f}s):")

    if sw_uptime is not None:
        current_sw_contribution = sw_damage_pool * SHADOW_WEAVING_MAX_PCT * sw_uptime
        print(f"  Shadow Weaving uptime: {sw_uptime*100:.1f}% | affected-caster damage pool: {sw_damage_pool:,.0f}")
        print(f"    -> est. damage currently attributable to Shadow Weaving: {current_sw_contribution:,.0f}")
        if HYPOTHETICAL_SHADOW_WEAVING_UPTIME:
            hypothetical = sw_damage_pool * SHADOW_WEAVING_MAX_PCT * HYPOTHETICAL_SHADOW_WEAVING_UPTIME
            print(f"    -> at hypothetical {HYPOTHETICAL_SHADOW_WEAVING_UPTIME*100:.0f}% uptime: {hypothetical:,.0f} ({hypothetical - current_sw_contribution:+,.0f})")
    else:
        print("  Shadow Weaving uptime not found in this log's debuff table.")

    if misery_uptime is not None:
        current_misery_contribution = misery_damage_pool * MISERY_PCT * misery_uptime
        print(f"  Misery uptime: {misery_uptime*100:.1f}% | affected-caster damage pool: {misery_damage_pool:,.0f}")
        print(f"    -> est. damage currently attributable to Misery: {current_misery_contribution:,.0f}")
        if HYPOTHETICAL_MISERY_UPTIME:
            hypothetical = misery_damage_pool * MISERY_PCT * HYPOTHETICAL_MISERY_UPTIME
            print(f"    -> at hypothetical {HYPOTHETICAL_MISERY_UPTIME*100:.0f}% uptime: {hypothetical:,.0f} ({hypothetical - current_misery_contribution:+,.0f})")
    else:
        print("  Misery uptime not found in this log's debuff table.")


def main():
    if "PASTE_REPORT_CODE" in REPORT_CODE:
        sys.exit("Edit REPORT_CODE at the top of this script first.")

    token = get_access_token()
    title, fights = get_fights(token, REPORT_CODE)
    print(f"Report: {title}")

    selected = [f for f in fights if (not KILLS_ONLY or f["kill"]) and (not BOSS_NAME_FILTER or f["name"] == BOSS_NAME_FILTER)]
    if not selected:
        sys.exit("No matching pulls found — check BOSS_NAME_FILTER / KILLS_ONLY.")

    for f in selected:
        analyze_fight(token, REPORT_CODE, f)

    print(
        "\nReminder: this treats damage as evenly distributed across the fight, which "
        "is a simplification. It's meant to show the SHAPE of the raid-wide effect using "
        "your log's real uptime numbers, not a lab-precise prediction."
    )


if __name__ == "__main__":
    main()
