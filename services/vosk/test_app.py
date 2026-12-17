import unittest

import app


class PaddingTests(unittest.TestCase):
    def test_keep_quiet_last_sample_and_quarter_second_of_padding(self):
        speech = bytes(2000) + b"\x01\x00"
        self.assertEqual(app.trim_padding(speech + bytes(24000)), speech + bytes(8000))

    def test_preserve_internal_silence_and_short_tail(self):
        speech = b"\x01\x00" + bytes(32000) + b"\x00\x01" + bytes(500)
        self.assertEqual(app.trim_padding(speech), speech)

    def test_skip_completely_silent_recording(self):
        self.assertEqual(app.decode(None, bytes(32000)), [])

    def test_probabilities_share_one_and_start_with_the_best(self):
        heard = app.probabilities([
            {"text": "to", "confidence": 199.0}, {"text": "two", "confidence": 200.0},
        ])
        self.assertEqual([item["words"] for item in heard], [["two"], ["to"]])
        self.assertAlmostEqual(sum(item["conf"] for item in heard), 1, places=3)
