"""Fantasy points from a player's stat line (Sleeper stat keys)."""
from __future__ import annotations

# Base rules shared by every preset. Values are points per unit.
BASE = {
    # passing
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -2, "pass_2pt": 2,
    # rushing / receiving
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec": 0.5, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
    "fum_lost": -2,
    # return / misc touchdowns by an offensive player
    "st_td": 6, "fum_rec_td": 6,
    # kicking
    "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50p": 5,
    "xpm": 1, "fgmiss": -1, "xpmiss": -1,
    # team defense / special teams
    "sack": 1, "int": 2, "fum_rec": 2, "def_td": 6, "def_st_td": 6, "safe": 2,
    "blk_kick": 2, "def_st_fum_rec": 1,
    "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4, "pts_allow_14_20": 1,
    "pts_allow_21_27": 0, "pts_allow_28_34": -1, "pts_allow_35p": -4,
}

PRESETS = {
    "standard": {**BASE, "rec": 0},
    "half": {**BASE, "rec": 0.5},
    "ppr": {**BASE, "rec": 1},
}

LABELS = {
    "pass_yd": "Passing yard", "pass_td": "Passing TD", "pass_int": "Interception thrown",
    "pass_2pt": "Passing 2-pt", "rush_yd": "Rushing yard", "rush_td": "Rushing TD",
    "rush_2pt": "Rushing 2-pt", "rec": "Reception", "rec_yd": "Receiving yard",
    "rec_td": "Receiving TD", "rec_2pt": "Receiving 2-pt", "fum_lost": "Fumble lost",
    "st_td": "Return TD", "fum_rec_td": "Fumble recovery TD",
    "fgm_0_19": "FG made 0-19", "fgm_20_29": "FG made 20-29", "fgm_30_39": "FG made 30-39",
    "fgm_40_49": "FG made 40-49", "fgm_50p": "FG made 50+", "xpm": "Extra point made",
    "fgmiss": "FG missed", "xpmiss": "Extra point missed",
    "sack": "Sack", "int": "Interception", "fum_rec": "Fumble recovery", "def_td": "Defensive TD",
    "def_st_td": "Special teams TD", "safe": "Safety", "blk_kick": "Blocked kick",
    "def_st_fum_rec": "Special teams fumble recovery",
    "pts_allow_0": "0 points allowed", "pts_allow_1_6": "1-6 points allowed",
    "pts_allow_7_13": "7-13 points allowed", "pts_allow_14_20": "14-20 points allowed",
    "pts_allow_21_27": "21-27 points allowed", "pts_allow_28_34": "28-34 points allowed",
    "pts_allow_35p": "35+ points allowed",
}

_PA_TIERS = ["pts_allow_0", "pts_allow_1_6", "pts_allow_7_13", "pts_allow_14_20",
             "pts_allow_21_27", "pts_allow_28_34", "pts_allow_35p"]


def _pa_tier(points_allowed: float) -> str:
    pa = points_allowed
    if pa <= 0:
        return "pts_allow_0"
    if pa <= 6:
        return "pts_allow_1_6"
    if pa <= 13:
        return "pts_allow_7_13"
    if pa <= 20:
        return "pts_allow_14_20"
    if pa <= 27:
        return "pts_allow_21_27"
    if pa <= 34:
        return "pts_allow_28_34"
    return "pts_allow_35p"


def points(stats: dict | None, rules: dict, position: str | None = None) -> float:
    """Fantasy points for one stat line. Points-allowed tiers apply to team defenses only."""
    if not stats:
        return 0.0
    total = 0.0
    for key, value in rules.items():
        if key in _PA_TIERS:
            continue
        v = stats.get(key)
        if v:
            total += float(v) * float(value)
    if position == "DEF" and stats.get("gp") and "pts_allow" in stats:
        total += float(rules.get(_pa_tier(float(stats["pts_allow"])), 0))
    return round(total, 2)


def merged(rules: dict | None, preset: str = "half") -> dict:
    """League rules over the preset, so a newly added stat key still scores."""
    return {**PRESETS.get(preset, PRESETS["half"]), **(rules or {})}
