import os
import tempfile
import unittest

os.environ["HUDDLE_DATA"] = tempfile.mkdtemp()

from huddle import league, scoring  # noqa: E402


class ScoringTests(unittest.TestCase):
    def test_qb_line(self):
        rules = scoring.PRESETS["half"]
        line = {"pass_yd": 315, "pass_int": 2, "pass_2pt": 1, "rush_yd": 26}
        self.assertAlmostEqual(scoring.points(line, rules, "QB"), 12.6 - 4 + 2 + 2.6)

    def test_receptions_by_preset(self):
        line = {"rec": 10, "rec_yd": 100}
        self.assertEqual(scoring.points(line, scoring.PRESETS["standard"], "WR"), 10)
        self.assertEqual(scoring.points(line, scoring.PRESETS["half"], "WR"), 15)
        self.assertEqual(scoring.points(line, scoring.PRESETS["ppr"], "WR"), 20)

    def test_defense_points_allowed_tier(self):
        line = {"gp": 1, "sack": 3, "int": 1, "pts_allow": 10, "td": 1}
        # "td" in Sleeper team-defense lines is touchdowns allowed and must not score.
        self.assertEqual(scoring.points(line, scoring.PRESETS["half"], "DEF"), 3 + 2 + 4)
        self.assertEqual(scoring.points({"gp": 1, "pts_allow": 0}, scoring.PRESETS["half"], "DEF"), 10)
        self.assertEqual(scoring.points({"gp": 1, "pts_allow": 38}, scoring.PRESETS["half"], "DEF"), -4)


class ScheduleTests(unittest.TestCase):
    def test_round_robin_even(self):
        weeks = league.round_robin(list(range(1, 11)), 14)
        self.assertEqual(len(weeks), 14)
        for pairs in weeks:
            ids = [t for p in pairs for t in p]
            self.assertEqual(sorted(ids), list(range(1, 11)))
        first9 = {frozenset(p) for w in weeks[:9] for p in w}
        self.assertEqual(len(first9), 45)   # everyone plays everyone once

    def test_round_robin_odd_has_byes(self):
        weeks = league.round_robin([1, 2, 3], 3)
        for pairs in weeks:
            self.assertEqual(sum(1 for p in pairs if None in p), 1)

    def test_snake_order(self):
        lg = {"draft_order": [10, 20, 30]}
        self.assertEqual([league.pick_team(lg, n) for n in range(1, 10)], [10, 20, 30, 30, 20, 10, 10, 20, 30])


class LineupTests(unittest.TestCase):
    def test_best_lineup_fills_flex_last(self):
        lg = {"roster_slots": ["QB", "RB", "WR", "FLEX"]}
        ps = [{"id": "q", "position": "QB", "rank": 1}, {"id": "r1", "position": "RB", "rank": 2},
              {"id": "r2", "position": "RB", "rank": 3}, {"id": "w", "position": "WR", "rank": 4},
              {"id": "t", "position": "TE", "rank": 5}]
        out = league.best_lineup(lg, ps, {"q": 20, "r1": 15, "r2": 14, "w": 9, "t": 10})
        self.assertEqual(out, ["q", "r1", "w", "r2"])

    def test_locked_players_stay(self):
        lg = {"roster_slots": ["RB", "FLEX"]}
        ps = [{"id": "a", "position": "RB", "rank": 1}, {"id": "b", "position": "RB", "rank": 2}]
        out = league.best_lineup(lg, ps, {"a": 1, "b": 20}, locked={"a": True}, fixed=["a", None])
        self.assertEqual(out, ["a", "b"])


class WeekTests(unittest.TestCase):
    def test_postseason_names(self):
        from huddle import nfl
        self.assertEqual(nfl.week_name(22), "Super Bowl")
        self.assertEqual(nfl.week_short(19), "WC")
        self.assertEqual(nfl.week_name(7), "Week 7")
        self.assertEqual(nfl.ESPN_POST_WEEK[22], 5)


if __name__ == "__main__":
    unittest.main()
