"""
Full Raid Night Analyzer: Boss vs Trash Debuff Impact
------------------------------------------------------
Splits your entire log into BOSS encounters and TRASH segments, then for
each bucket computes:

  1. Total raid damage and time spent (how much of the night is trash?)
  2. Damage dealt by casters who benefit from Shadow Weaving / Misery
  3. Real Misery / Shadow Weaving uptime per segment (where available)
  4. Estimated damage currently attributable to those debuffs
  5. A haste-sensitivity view for trash: since Shadow Weaving needs 5
     applications to max, on short-lived trash the ramp time matters.
     This models "what if stacks ramped X% faster" as extra effective
     uptime on trash segments only.

WHY BOSS/TRASH SPLIT MATTERS:
  On bosses, these debuffs are threshold effects — once applied, extra
  haste adds little. On trash, mobs die fast enough that ramp speed and
  multi-target spread directly change how much of each mob's life is
  spent debuffed, and AoE means other casters actually benefit from
  debuffs on secondary targets. Reporting one blended number would bury
  that distinction; this reports both buckets separately.

CAVEATS (same honesty rules as before):
  - Assumes damage is roughly evenly distributed within each segment.
  - Trash segments in WCL are identified by encounterID == 0. Some log
    setups chunk trash differently; the script prints what it finds.
  - The trash ramp-speed model is a SENSITIVITY ESTIMATE (linear
    approximation), not a simulation. Use it to show direction and
    rough magnitude, and label it as such in any writeup.
  - Verify debuff percentages against your server's tooltips.

SETUP: same WCL_CLIENT_ID / WCL_CLIENT_SECRET env vars.
       pip install requests
"""

import os
import sys
import csv
import getpass
import requests

# ── CONFIG ──────────────────────────────────────────────────────────
REPORT_CODE = "PASTE_REPORT_CODE"

SHADOW_WEAVING_BENEFICIARIES = ["Warlock", "Priest"]
MISERY_BENEFICIARIES = ["Warlock", "Priest", "Mage"]

SHADOW_WEAVING_MAX_PCT = 0.10
MISERY_PCT = 0.05

# Trash haste-sensitivity: model stacks ramping faster on trash.
# Example: 0.10 means "assume 10% more effective Shadow Weaving uptime on
# trash from faster ramp + wider spread". Set to None to skip.
TRASH_HASTE_UPTIME_BONUS = 0.10

# Realistic uptime ceiling: minimum overhead (ramp + travel/acquisition) before
# Misery/Shadow Weaving can first be applied to a target, per segment type.
# This is what caps an ELITE player's achievable uptime -- it's a fight-length
# constraint, not a skill constraint. Adjust these if your server's GCD/travel
# reality differs.
BOSS_OVERHEAD_SECONDS = 1.5     # one opening GCD, priest is already in range
TRASH_OVERHEAD_SECONDS = 3.0    # target acquisition + travel + first cast

# Skip trivially short segments (seconds) — filters out log noise.
MIN_SEGMENT_SECONDS = 10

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
          fights { id name difficulty kill encounterID startTime endTime }
        }
      }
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
    query = """
    query($code: String!, $fightIDs: [Int]!) {
      reportData { report(code: $code) { table(fightIDs: $fightIDs, dataType: Debuffs, hostilityType: Enemies) } }
    }
    """
    data = run_query(token, query, {"code": code, "fightIDs": [fight_id]})
    table = data["reportData"]["report"]["table"].get("data", {})
    auras = table.get("auras") or table.get("entries") or []
    uptimes = {}
    for aura in auras:
        name = aura.get("name", "unknown")
        total_uptime_ms = aura.get("totalUptime", 0)
        uptimes[name] = total_uptime_ms / duration_ms if duration_ms else 0
    return uptimes


def find_uptime(uptimes, keyword):
    for name, uptime in uptimes.items():
        if keyword.lower() in name.lower():
            return uptime
    return None


def sum_class_damage(entries, class_list):
    total = 0
    for e in entries:
        cls = e.get("type") or ""
        if any(c.lower() in cls.lower() for c in class_list):
            total += e.get("total", 0)
    return total


def analyze_segment(token, code, fight):
    duration_ms = fight["endTime"] - fight["startTime"]
    duration_s = duration_ms / 1000
    entries = get_damage_entries(token, code, fight["id"])
    uptimes = get_debuff_uptimes(token, code, fight["id"], duration_ms)

    raid_total = sum(e.get("total", 0) for e in entries)
    sw_pool = sum_class_damage(entries, SHADOW_WEAVING_BENEFICIARIES)
    misery_pool = sum_class_damage(entries, MISERY_BENEFICIARIES)
    sw_uptime = find_uptime(uptimes, "shadow weaving")
    misery_uptime = find_uptime(uptimes, "misery")

    is_boss = fight.get("encounterID", 0) != 0
    overhead = BOSS_OVERHEAD_SECONDS if is_boss else TRASH_OVERHEAD_SECONDS
    if duration_s > overhead:
        theoretical_max_uptime = (duration_s - overhead) / duration_s
    else:
        theoretical_max_uptime = 0.0

    def ceiling(measured):
        if measured is None:
            return None
        return min(1.0, max(measured, theoretical_max_uptime))

    return {
        "fight_id": fight["id"],
        "name": fight["name"],
        "is_boss": is_boss,
        "duration_s": duration_s,
        "raid_total": raid_total,
        "sw_pool": sw_pool,
        "misery_pool": misery_pool,
        "sw_uptime": sw_uptime,
        "misery_uptime": misery_uptime,
        "sw_ceiling": ceiling(sw_uptime),
        "misery_ceiling": ceiling(misery_uptime),
    }


def summarize_bucket(rows, label, apply_trash_bonus=False):
    if not rows:
        print(f"\n{label}: no segments found.")
        return

    total_time = sum(r["duration_s"] for r in rows)
    total_damage = sum(r["raid_total"] for r in rows)
    sw_pool = sum(r["sw_pool"] for r in rows)
    misery_pool = sum(r["misery_pool"] for r in rows)

    sw_rows = [r for r in rows if r["sw_uptime"] is not None]
    misery_rows = [r for r in rows if r["misery_uptime"] is not None]

    # Damage-weighted average uptimes
    def weighted_uptime(rs, key, pool_key):
        pool = sum(r[pool_key] for r in rs)
        if not pool:
            return None
        return sum(r[key] * r[pool_key] for r in rs) / pool

    avg_sw_uptime = weighted_uptime(sw_rows, "sw_uptime", "sw_pool")
    avg_misery_uptime = weighted_uptime(misery_rows, "misery_uptime", "misery_pool")

    print(f"\n===== {label} =====")
    print(f"Segments: {len(rows)} | Total time: {total_time/60:.1f} min | Total raid damage: {total_damage:,.0f}")

    if avg_sw_uptime is not None:
        sw_contrib = sw_pool * SHADOW_WEAVING_MAX_PCT * avg_sw_uptime
        print(f"Shadow Weaving: damage-weighted uptime {avg_sw_uptime*100:.1f}% | beneficiary pool {sw_pool:,.0f}")
        print(f"  -> est. damage attributable: {sw_contrib:,.0f}")
        if apply_trash_bonus and TRASH_HASTE_UPTIME_BONUS:
            boosted = min(avg_sw_uptime + TRASH_HASTE_UPTIME_BONUS, 1.0)
            boosted_contrib = sw_pool * SHADOW_WEAVING_MAX_PCT * boosted
            print(f"  -> with +{TRASH_HASTE_UPTIME_BONUS*100:.0f}% effective uptime from faster haste ramp: "
                  f"{boosted_contrib:,.0f} ({boosted_contrib - sw_contrib:+,.0f}) [sensitivity estimate]")
    else:
        print("Shadow Weaving: no uptime data found in these segments.")

    if avg_misery_uptime is not None:
        misery_contrib = misery_pool * MISERY_PCT * avg_misery_uptime
        print(f"Misery: damage-weighted uptime {avg_misery_uptime*100:.1f}% | beneficiary pool {misery_pool:,.0f}")
        print(f"  -> est. damage attributable: {misery_contrib:,.0f}")
        if apply_trash_bonus and TRASH_HASTE_UPTIME_BONUS:
            boosted = min(avg_misery_uptime + TRASH_HASTE_UPTIME_BONUS, 1.0)
            boosted_contrib = misery_pool * MISERY_PCT * boosted
            print(f"  -> with +{TRASH_HASTE_UPTIME_BONUS*100:.0f}% effective uptime from faster haste ramp: "
                  f"{boosted_contrib:,.0f} ({boosted_contrib - misery_contrib:+,.0f}) [sensitivity estimate]")
    else:
        print("Misery: no uptime data found in these segments.")


def bucket_debuff_delta(rows, apply_trash_bonus):
    """
    Returns (current_attributable_damage, boosted_attributable_damage) for a
    bucket, summing Shadow Weaving + Misery. Boosted only differs when the
    trash haste bonus applies. Segments without uptime data contribute 0 to
    both (conservative).
    """
    current = 0.0
    boosted = 0.0
    for r in rows:
        if r["sw_uptime"] is not None:
            cur = r["sw_pool"] * SHADOW_WEAVING_MAX_PCT * r["sw_uptime"]
            current += cur
            if apply_trash_bonus and TRASH_HASTE_UPTIME_BONUS:
                up = min(r["sw_uptime"] + TRASH_HASTE_UPTIME_BONUS, 1.0)
                boosted += r["sw_pool"] * SHADOW_WEAVING_MAX_PCT * up
            else:
                boosted += cur
        if r["misery_uptime"] is not None:
            cur = r["misery_pool"] * MISERY_PCT * r["misery_uptime"]
            current += cur
            if apply_trash_bonus and TRASH_HASTE_UPTIME_BONUS:
                up = min(r["misery_uptime"] + TRASH_HASTE_UPTIME_BONUS, 1.0)
                boosted += r["misery_pool"] * MISERY_PCT * up
            else:
                boosted += cur
    return current, boosted


def bucket_ceiling_delta(rows):
    """
    Real per-segment ceiling: sums (ceiling - current) attributable damage
    across both debuffs, using each segment's actual overhead-based cap
    rather than a flat guessed bonus.
    """
    current = 0.0
    ceiling_total = 0.0
    for r in rows:
        if r["sw_uptime"] is not None and r["sw_ceiling"] is not None:
            current += r["sw_pool"] * SHADOW_WEAVING_MAX_PCT * r["sw_uptime"]
            ceiling_total += r["sw_pool"] * SHADOW_WEAVING_MAX_PCT * r["sw_ceiling"]
        if r["misery_uptime"] is not None and r["misery_ceiling"] is not None:
            current += r["misery_pool"] * MISERY_PCT * r["misery_uptime"]
            ceiling_total += r["misery_pool"] * MISERY_PCT * r["misery_ceiling"]
    return current, ceiling_total


def summarize_whole_night(boss_rows, trash_rows):
    all_rows_combined = boss_rows + trash_rows
    if not all_rows_combined:
        return

    total_time = sum(r["duration_s"] for r in all_rows_combined)
    total_damage = sum(r["raid_total"] for r in all_rows_combined)
    overall_dps = total_damage / total_time if total_time else 0

    # Conservative estimate (existing +10% trash-only sensitivity)
    boss_cur, boss_boost = bucket_debuff_delta(boss_rows, apply_trash_bonus=False)
    trash_cur, trash_boost = bucket_debuff_delta(trash_rows, apply_trash_bonus=True)
    combined_delta_damage = (boss_boost - boss_cur) + (trash_boost - trash_cur)
    delta_dps = combined_delta_damage / total_time if total_time else 0
    new_overall_dps = overall_dps + delta_dps
    pct = (delta_dps / overall_dps * 100) if overall_dps else 0

    # Realistic ceiling estimate (per-segment overhead-based cap)
    ceiling_current, ceiling_max = bucket_ceiling_delta(all_rows_combined)
    ceiling_delta_damage = ceiling_max - ceiling_current
    ceiling_delta_dps = ceiling_delta_damage / total_time if total_time else 0
    ceiling_overall_dps = overall_dps + ceiling_delta_dps
    ceiling_pct = (ceiling_delta_dps / overall_dps * 100) if overall_dps else 0

    boss_time = sum(r["duration_s"] for r in boss_rows)
    trash_time = sum(r["duration_s"] for r in trash_rows)

    print("\n" + "#" * 60)
    print("WHOLE NIGHT - SINGLE COMBINED NUMBER")
    print("#" * 60)
    print(f"Total active combat time: {total_time/60:.1f} min "
          f"(boss {boss_time/60:.1f} min / trash {trash_time/60:.1f} min)")
    print(f"Total raid damage:        {total_damage:,.0f}")
    print(f"OVERALL RAID DPS:         {overall_dps:,.1f}")

    print(f"\n[Conservative] +10% trash-only sensitivity estimate:")
    print(f"  Damage delta: {combined_delta_damage:+,.0f} | DPS delta: {delta_dps:+.2f} "
          f"| {overall_dps:,.1f} -> {new_overall_dps:,.1f} ({pct:+.2f}%)")

    print(f"\n[Realistic ceiling] per-segment achievable uptime "
          f"(boss overhead {BOSS_OVERHEAD_SECONDS}s, trash overhead {TRASH_OVERHEAD_SECONDS}s):")
    print(f"  Damage delta: {ceiling_delta_damage:+,.0f} | DPS delta: {ceiling_delta_dps:+.2f} "
          f"| {overall_dps:,.1f} -> {ceiling_overall_dps:,.1f} ({ceiling_pct:+.2f}%)")

    print("\nNote: these deltas reflect ONLY the debuff-uptime channel")
    print("(Shadow Weaving + Misery). Add the personal DPS delta from your")
    print("WoWSims comparison on top of this for the full weapon-swap picture.")


def main():
    if "PASTE_REPORT_CODE" in REPORT_CODE:
        sys.exit("Edit REPORT_CODE at the top of this script first.")

    token = get_access_token()
    title, fights = get_fights(token, REPORT_CODE)
    print(f"Report: {title}")
    print(f"Total segments in log: {len(fights)}")

    all_rows = []
    for f in fights:
        duration_s = (f["endTime"] - f["startTime"]) / 1000
        if duration_s < MIN_SEGMENT_SECONDS:
            continue
        try:
            row = analyze_segment(token, REPORT_CODE, f)
            all_rows.append(row)
            kind = "BOSS " if row["is_boss"] else "trash"
            print(f"  [{kind}] {row['name']} ({row['duration_s']:.0f}s) raid dmg {row['raid_total']:,.0f}")
        except SystemExit:
            raise
        except Exception as e:
            print(f"  [skip] {f['name']}: {e}")

    boss_rows = [r for r in all_rows if r["is_boss"]]
    trash_rows = [r for r in all_rows if not r["is_boss"]]

    summarize_bucket(boss_rows, "BOSS ENCOUNTERS", apply_trash_bonus=False)
    summarize_bucket(trash_rows, "TRASH SEGMENTS", apply_trash_bonus=True)
    summarize_whole_night(boss_rows, trash_rows)

    # Save per-segment detail for the portfolio writeup
    if all_rows:
        filename = "wcl_raid_night_analysis.csv"
        with open(filename, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(all_rows[0].keys()))
            writer.writeheader()
            for r in all_rows:
                writer.writerow(r)
        print(f"\nSaved per-segment detail to {filename}")

    print(
        "\nInterpretation guide for the writeup:\n"
        "- BOSS bucket: debuffs are near-threshold effects; haste's raid-wide value is\n"
        "  limited to ramp/recovery. Expect small deltas here.\n"
        "- TRASH bucket: short mob lifetimes + AoE mean ramp speed and multi-target\n"
        "  spread genuinely matter. The sensitivity line shows the estimated raid-wide\n"
        "  damage swing if haste improved effective debuff uptime by the configured %.\n"
        "- The uptime bonus itself is an assumption. To firm it up: compare your\n"
        "  Priest's actual time-to-5-stacks on trash (visible in WCL's buff timelines)\n"
        "  against the cast-speed improvement the weapon's haste gives, and set\n"
        "  TRASH_HASTE_UPTIME_BONUS from that."
    )


if __name__ == "__main__":
    main()
