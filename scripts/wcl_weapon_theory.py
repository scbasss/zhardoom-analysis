"""
Theoretical Weapon Swap Calculator
-----------------------------------
Uses ONE real log (the current weapon holder) as a baseline, then models
what would change if the SAME weapon were instead held by a different
class/spec, based on each class's stat-to-DPS conversion rates.

This does NOT require a second log. It isolates the weapon's own marginal
contribution using known item stats, then re-applies that contribution
using the other class's scaling instead.

IMPORTANT — READ THIS:
The STAT_COEFFICIENTS below are PLACEHOLDER EXAMPLES, not verified TBC
theorycrafting values. Stat-to-DPS conversion depends heavily on talent
build, rotation, and gear level, and gets updated as sims are re-run.
For a number you can defend in a portfolio piece, get real coefficients
from either:
  - A SimulationCraft (or TBC equivalent, e.g. a raidbots-style sim) stat
    weight report for the exact spec/talents/gear you're modeling, or
  - A trusted current TBC Classic theorycrafting guide's stat weight
    section for that spec.
Then replace the placeholder numbers below with those real values.

SETUP: same WCL_CLIENT_ID / WCL_CLIENT_SECRET env vars as before.
       pip install requests
"""

import os
import sys
import getpass
import requests

# ── CONFIG — edit this ──────────────────────────────────────────────
REPORT_CODE = "PASTE_REPORT_CODE"
CURRENT_PLAYER_NAME = "WarlockCharName"     # who ACTUALLY holds the weapon in this log
CURRENT_CLASS_LABEL = "Affliction Warlock"
HYPOTHETICAL_CLASS_LABEL = "Shadow Priest"

BOSS_NAME_FILTER = None   # e.g. "Illidan Stormrage" to restrict to specific pulls
KILLS_ONLY = True

# Zhar'doom, Greatstaff of the Devourer — sourced from Wowhead/Warcraft Wiki.
WEAPON_SPELL_POWER = 259
WEAPON_CRIT_RATING = 36
WEAPON_HASTE_RATING = 55

# PLACEHOLDER stat-to-DPS coefficients — REPLACE WITH REAL SIM DATA.
# Format: DPS gained per 1 point of that rating, for a raid-geared TBC caster.
STAT_COEFFICIENTS = {
    "Affliction Warlock": {"spell_power": 0.95, "crit_rating": 0.30, "haste_rating": 0.55},
    "Shadow Priest":       {"spell_power": 0.90, "crit_rating": 0.28, "haste_rating": 0.60},
}

# Optional: model the Shadow Priest's Vampiric Touch mana-return ripple effect
# on the rest of the caster group. This is a rough sensitivity estimate, not
# a simulated value — see the printed caveat when the script runs.
MODEL_VT_RAID_RIPPLE = True
VT_MANA_RETURN_PCT = 0.05          # VT returns 5% of Priest's shadow damage as raid mana
ASSUMED_MANA_TO_DPS_CONVERSION = 0.15  # rough: fraction of returned mana converted to extra raid damage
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


def get_damage_table(token, code, fight_id):
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData { report(code: $code) { table(fightIDs: $fightIDs, dataType: DamageDone) } }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    return data["reportData"]["report"]["table"].get("data", {}).get("entries", [])


def weapon_contribution(class_label):
    c = STAT_COEFFICIENTS[class_label]
    return (
        WEAPON_SPELL_POWER * c["spell_power"]
        + WEAPON_CRIT_RATING * c["crit_rating"]
        + WEAPON_HASTE_RATING * c["haste_rating"]
    )


def main():
    if "PASTE_REPORT_CODE" in REPORT_CODE:
        sys.exit("Edit REPORT_CODE and CURRENT_PLAYER_NAME at the top of this script first.")

    token = get_access_token()
    title, fights = get_fights(token, REPORT_CODE)
    print(f"\nReport: {title}")

    selected = [f for f in fights if (not KILLS_ONLY or f["kill"]) and (not BOSS_NAME_FILTER or f["name"] == BOSS_NAME_FILTER)]
    if not selected:
        sys.exit("No matching pulls found — check BOSS_NAME_FILTER / KILLS_ONLY.")

    warlock_contrib = weapon_contribution(CURRENT_CLASS_LABEL)
    priest_contrib = weapon_contribution(HYPOTHETICAL_CLASS_LABEL)
    delta_dps = priest_contrib - warlock_contrib

    print(f"\nEstimated weapon-only DPS contribution:")
    print(f"  {CURRENT_CLASS_LABEL}: {warlock_contrib:.1f} DPS")
    print(f"  {HYPOTHETICAL_CLASS_LABEL}: {priest_contrib:.1f} DPS")
    print(f"  Difference if swapped: {delta_dps:+.1f} raid DPS (direct effect only)\n")

    for f in selected:
        duration = (f["endTime"] - f["startTime"]) / 1000
        entries = get_damage_table(token, REPORT_CODE, f["id"])
        raid_total = sum(e.get("total", 0) for e in entries)
        raid_dps = raid_total / duration if duration else 0

        player_entry = next((e for e in entries if e.get("name", "").lower() == CURRENT_PLAYER_NAME.lower()), None)
        player_dps = (player_entry["total"] / duration) if player_entry else None

        new_raid_dps = raid_dps + delta_dps
        pct_change = (delta_dps / raid_dps * 100) if raid_dps else 0

        print(f"{f['name']}: actual raid DPS {raid_dps:,.0f} -> theoretical {new_raid_dps:,.0f} ({pct_change:+.2f}%)")

        if MODEL_VT_RAID_RIPPLE and HYPOTHETICAL_CLASS_LABEL == "Shadow Priest" and player_dps:
            priest_dmg_from_weapon = warlock_contrib and priest_contrib  # placeholder scale
            extra_priest_dmg = priest_contrib * duration
            extra_mana_returned = extra_priest_dmg * VT_MANA_RETURN_PCT
            extra_ripple_dps = (extra_mana_returned * ASSUMED_MANA_TO_DPS_CONVERSION) / duration
            print(f"    + est. Vampiric Touch mana-ripple effect on raid: {extra_ripple_dps:+.1f} DPS (rough sensitivity estimate, not simulated)")

    print(
        "\nReminder: the direct DPS numbers only use the weapon's own stat contribution, "
        "scaled by the STAT_COEFFICIENTS you provide. Replace the placeholder coefficients "
        "with real sim/theorycrafting numbers for your build before treating this as a "
        "defensible result. The Vampiric Touch ripple line is a rough sensitivity estimate "
        "meant to illustrate the mechanic, not a precise simulation."
    )


if __name__ == "__main__":
    main()
