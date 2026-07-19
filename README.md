# Zhar'doom Loot Analysis: Warlock vs. Shadow Priest

A data-driven answer to a World of Warcraft (TBC Classic) loot council question:
**should a Warlock or a Shadow Priest receive Zhar'doom, Greatstaff of the
Devourer?**

Rather than argue from theorycrafting intuition, this project pulls real combat
log data via the [Warcraft Logs API](https://www.warcraftlogs.com/api/docs),
combines it with [WoWSims](https://wowsims.com/tbc) TBC simulator output, and
computes the actual raid-wide damage impact of each option — including a
model for how much of that impact depends on execution quality (debuff uptime).

**Read the results first:**
- [Simple summary](docs/zhardoom_simple_summary.md) — plain-language version
- [Full analysis](docs/zhardoom_loot_analysis.md) — methodology, caveats, all numbers
- Infographics: [`docs/images/`](docs/images/)

---

## The Short Version

| Scenario | Total raid damage impact (per raid night) |
|---|---|
| Warlock holds Zhar'doom | 434,031 |
| Shadow Priest holds Zhar'doom | **798,755** |

The Shadow Priest's smaller personal DPS gain is more than offset by the
raid-wide buff uptime (Misery + Shadow Weaving) it enables for every other
caster in the raid — a channel a Warlock holding the same weapon doesn't
provide at all.

---

## How the Analysis Works

Two independent data channels, combined:

1. **Personal DPS delta** — simulated in [WoWSims](https://wowsims.com/tbc),
   comparing each class with and without Zhar'doom, matched gear/buffs, at
   both single-target and multi-target (AoE) settings.
2. **Raid-wide buff delta** — pulled directly from real combat logs via the
   Warcraft Logs API: actual Misery/Shadow Weaving uptime, and the damage
   totals of every class that benefits from those debuffs, split into boss
   and trash buckets (they behave very differently — see the full writeup).

A **realistic uptime ceiling** model (`scripts/wcl_full_night_analysis.py`)
replaces guesswork about "how much would more haste help" with a calculation
grounded in each fight's actual duration and the minimum time needed to apply
a debuff — so short trash pulls are correctly capped at what's physically
achievable, not assumed to hit 100%.

---

## Recreating This Yourself

### 1. Get Warcraft Logs API credentials

1. Go to <https://www.warcraftlogs.com/api/clients/>
2. Click **Create a Client**, give it a name (redirect URL can be
   `http://localhost`), leave "Public Client" **unchecked**.
3. Save the Client ID and Client Secret it gives you — the secret is shown
   only once.

### 2. Set up the project

```bash
git clone https://github.com/<your-username>/zhardoom-analysis.git
cd zhardoom-analysis
pip install -r requirements.txt
```

Set your credentials as environment variables (don't hardcode them anywhere):

```bash
# macOS/Linux
export WCL_CLIENT_ID="your_client_id"
export WCL_CLIENT_SECRET="your_client_secret"

# Windows (PowerShell)
$env:WCL_CLIENT_ID="your_client_id"
$env:WCL_CLIENT_SECRET="your_client_secret"

# Windows (cmd)
set WCL_CLIENT_ID=your_client_id
set WCL_CLIENT_SECRET=your_client_secret
```

If you skip this step, each script will just prompt you for them interactively.

### 3. Get a report code

Open your raid's report on Warcraft Logs — the code is the string in the URL
after `/reports/`:
```
https://www.warcraftlogs.com/reports/AbCdEfGh12345678
                                       ^^^^^^^^^^^^^^^^ this part
```

### 4. Run the scripts

| Script | What it does |
|---|---|
| `wcl_quick_pull.py` | Pulls one character's recent ranked parses to CSV |
| `wcl_fight_recon.py` | Lists every enemy target in a fight + damage taken — useful for identifying phases/adds |
| `wcl_raid_compare.py` | Compares whole-raid DPS across multiple reports/pulls |
| `wcl_weapon_theory.py` | Theoretical single-swap DPS model using stat coefficients |
| `wcl_raid_buff_impact.py` | Real Misery/Shadow Weaving uptime + damage attribution for one fight |
| `wcl_full_night_analysis.py` | **The main analysis** — full boss/trash split, real uptime, realistic ceiling model, whole-night combined number |

Edit the config constants at the top of whichever script you're running
(`REPORT_CODE`, character/class names, etc.), then:

```bash
python scripts/wcl_full_night_analysis.py
```

---

## Project Structure

```
zhardoom-analysis/
├── README.md                     <- you are here
├── requirements.txt
├── scripts/                      <- all analysis scripts
│   ├── wcl_quick_pull.py
│   ├── wcl_fight_recon.py
│   ├── wcl_raid_compare.py
│   ├── wcl_weapon_theory.py
│   ├── wcl_raid_buff_impact.py
│   └── wcl_full_night_analysis.py
├── docs/
│   ├── zhardoom_loot_analysis.md    <- full writeup
│   ├── zhardoom_simple_summary.md   <- plain-language writeup
│   └── images/                      <- infographics
└── sample_output/                <- example CSV output (sanitized)
```

---

## Methodology Notes & Known Limitations

- Personal DPS deltas come from WoWSims, a community-maintained TBC combat
  simulator — not from this codebase. Verify the sim's talent/gear
  assumptions match what you're modeling before trusting the numbers.
- The "realistic ceiling" uptime model uses configurable overhead constants
  (`BOSS_OVERHEAD_SECONDS`, `TRASH_OVERHEAD_SECONDS`) representing minimum
  ramp/travel time — tune these to your own server's GCD/mechanics reality.
- This does not model stack-by-stack Shadow Weaving scaling, threat, mana
  efficiency (Vampiric Touch's raid-wide mana return), or non-DPS value.
  Those are directionally relevant but not quantified here.
- Two real bugs were caught and fixed during development — see the full
  writeup's Methodology Notes section for what they were and how they were
  caught. Worth reading if you're adapting this for your own analysis.

## License

MIT — do whatever you want with this, including adapting it for your own
raid's loot arguments.
