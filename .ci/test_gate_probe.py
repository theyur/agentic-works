"""Temporary negative control for branch rule verification. Never merge."""
import unittest


class GateProbe(unittest.TestCase):
    def test_gate_rejects_failure(self):
        self.fail("Intentional failure for CI Gate branch rule verification")
