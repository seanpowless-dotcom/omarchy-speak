"""Interjections: the reading must come back, whole and in order.

Runs the real Player with real processes. The "engine" is cat and the "player"
is a small script that ticks through its text and writes down when, so a
suspended clip is one whose ticks stop.

    python3 -m unittest discover tests
"""

import importlib.machinery
import importlib.util
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SRC = Path(__file__).resolve().parent.parent / "bin" / "omarchy-speak"
loader = importlib.machinery.SourceFileLoader("omarchy_speak", str(SRC))
mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("omarchy_speak", loader))
loader.exec_module(mod)
mod.log = lambda msg: None

TICKS = 8
PLAY = """
import sys, time
name = sys.stdin.read()
for i in range(%d):
    with open(sys.argv[1], "a") as f: f.write(f"{name}{i}\\n")
    time.sleep(0.05)
""" % TICKS


class Interject(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.out = Path(self.dir.name) / "ticks"
        self.out.touch()
        player = Path(self.dir.name) / "player.py"
        player.write_text(PLAY)
        self.spec = {"speak": ["cat"], "play": [sys.executable, "-S", str(player), str(self.out)]}
        self.p = mod.Player()

    def tearDown(self):
        self.p.stop()
        self.dir.cleanup()

    def clip(self, name):
        return mod.Clip(name, "fake", self.spec)

    def ticks(self):
        return self.out.read_text().split()

    def until(self, test, what, limit=8):
        end = time.time() + limit
        while not test():
            self.assertLess(time.time(), end, f"never: {what}; heard {self.ticks()}")
            time.sleep(0.01)

    def heard(self, name, at_least=2):
        self.until(lambda: sum(t.startswith(name) for t in self.ticks()) >= at_least, f"{name} sounding")

    def quiet(self):
        self.until(lambda: not self.p.busy and not self.p._queue and not self.p._held, "silence")

    def whole(self, *names):
        """Every tick of each, once, in order."""
        for n in names:
            self.assertEqual([t for t in self.ticks() if t.startswith(n)], [f"{n}{i}" for i in range(TICKS)])

    def order(self):
        seen = []
        for t in self.ticks():
            if not seen or seen[-1] != t[0]:
                seen.append(t[0])
        return "".join(seen)

    def test_reading_and_its_queue_come_back(self):
        self.p.speak("a", "fake", self.spec)
        self.p.enqueue(self.clip("b"))
        self.heard("a")
        self.assertEqual(self.p.interject(self.clip("x")), {"waiting": False, "held": True})
        self.heard("x")
        self.assertEqual((self.p.status()["current"], self.p.status()["held"]), ("x", "a"))
        self.p.enqueue(self.clip("c"))  # queued meanwhile: belongs to the reading
        self.quiet()
        self.assertEqual(self.order(), "axabc")
        self.whole("a", "b", "c", "x")

    def test_interjections_wait_for_each_other(self):
        self.p.speak("a", "fake", self.spec)
        self.heard("a")
        self.p.interject(self.clip("x"))
        self.heard("x")
        self.assertTrue(self.p.interject(self.clip("y"))["waiting"])
        self.quiet()
        self.assertEqual(self.order(), "axya")
        self.whole("a", "x", "y")

    def test_urgent_goes_first_and_all_come_back(self):
        self.p.speak("a", "fake", self.spec)
        self.heard("a")
        self.p.interject(self.clip("x"))
        self.heard("x")
        self.assertFalse(self.p.interject(self.clip("u"), urgent=True)["waiting"])
        self.quiet()
        self.assertEqual(self.order(), "axuxa")
        self.whole("a", "x", "u")

    def test_idle_then_a_queued_reading(self):
        self.assertFalse(self.p.interject(self.clip("x"))["held"])
        self.heard("x")
        self.p.enqueue(self.clip("a"))
        self.p.interject(self.clip("y"))
        self.quiet()
        self.assertEqual(self.order(), "xya")

    def test_a_paused_reading_stays_paused(self):
        self.p.speak("a", "fake", self.spec)
        self.heard("a")
        self.p.pause()
        self.p.interject(self.clip("x"))
        self.until(lambda: not self.p._held, "the reading back")
        before = self.ticks()
        self.assertTrue(self.p.status()["paused"])
        time.sleep(0.3)
        self.assertEqual(self.ticks(), before)
        self.p.resume()
        self.quiet()
        self.whole("a", "x")

    def test_a_paused_interjection_does_not_silence_the_next(self):
        self.p.interject(self.clip("x"))
        self.heard("x")
        self.p.pause()
        self.assertFalse(self.p.interject(self.clip("y"))["waiting"])
        self.until(lambda: not self.p._held, "y done")
        self.whole("y")
        self.assertTrue(self.p.status()["paused"])

    def test_next_goes_back_to_the_reading(self):
        self.p.speak("a", "fake", self.spec)
        self.heard("a")
        self.p.interject(self.clip("x"))
        self.heard("x")
        self.assertTrue(self.p.next())
        self.quiet()
        self.whole("a")
        self.assertLess(sum(t[0] == "x" for t in self.ticks()), TICKS)

    def test_stop_and_a_new_reading_end_everything(self):
        for end in (self.p.stop, lambda: self.p.speak("n", "fake", self.spec)):
            self.p.speak("a", "fake", self.spec)
            self.heard("a")
            procs = list(self.p._procs)
            self.p.interject(self.clip("x"))
            self.heard("x")
            end()
            self.assertEqual(self.p._held, [])
            self.assertTrue(all(q.poll() is not None for q in procs), "a suspended process was left behind")
            self.quiet()
            self.out.write_text("")

    def test_a_failed_interjection_gives_the_reading_back(self):
        self.p.speak("a", "fake", self.spec)
        self.heard("a")
        with self.assertRaises(OSError):
            self.p.interject(mod.Clip("x", "fake", {"speak": ["/no/such/engine"], "play": ["true"]}))
        self.quiet()
        self.whole("a")

    def test_interrupted_at_any_moment(self):
        """Including the instants between clips and before the first sound."""
        for step in range(24):
            self.out.write_text("")
            self.p.speak("a", "fake", self.spec)
            self.p.enqueue(self.clip("b"))
            time.sleep(step * 0.045)
            self.p.interject(self.clip("x"))
            self.quiet()
            self.whole("x", "b", "a")


if __name__ == "__main__":
    unittest.main()
