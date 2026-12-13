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
