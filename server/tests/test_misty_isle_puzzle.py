import unittest

from wakfu_server import misty_isle_puzzle as puzzle


class MistyIslePuzzleTest(unittest.TestCase):
    def test_original_solution_requires_six_accepted_moves_and_can_resume(self):
        path = [
            puzzle.ENTRANCE,
            puzzle.START,
            (-50, -154, 0),
            (-51, -154, 0),
            (-51, -155, 0),
            (-50, -155, 0),
            (-50, -154, 0),
            puzzle.START,
        ]
        self.assertIn(puzzle.ENTRANCE, puzzle.footprint())
        halfway = puzzle.play(path[:5], None)
        self.assertEqual((halfway["stage"], halfway["moves"]), ("active", 3))
        outcome = puzzle.play(path[4:], halfway)
        self.assertEqual((outcome["stage"], outcome["moves"]), ("success", 6))
        self.assertEqual(outcome["tiles"], puzzle.BOARD["goal"])

    def test_crossing_entering_or_leaving_does_not_solve_the_board(self):
        self.assertIsNone(puzzle.play([(-47, -154, 0), puzzle.ENTRANCE], None))
        self.assertIsNone(puzzle.play([puzzle.START, (-50, -154, 0)], None))
        started = puzzle.play([puzzle.ENTRANCE, puzzle.START], None)
        self.assertEqual((started["stage"], started["moves"]), ("active", 0))
        abandoned = puzzle.play([puzzle.START, puzzle.ENTRANCE], started)
        self.assertEqual(abandoned["stage"], "declined")
        restarted = puzzle.play([puzzle.ENTRANCE, puzzle.START], abandoned)
        self.assertEqual((restarted["stage"], restarted["attempt"]), ("active", 2))
