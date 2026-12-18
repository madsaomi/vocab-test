from django.test import SimpleTestCase
from django.template.loader import render_to_string

from apps.learning.views import _listening_audio


class ListeningTests(SimpleTestCase):
    def test_packaged_word_and_phrase(self):
        for word in ("apple", "a bottle of"):
            audio = _listening_audio(word, None)
            self.assertIn("/static/beginner/", audio)
            self.assertEqual(audio, _listening_audio(" " + word.upper() + " ", "https://example.org/a.mp3"))
            page = render_to_string("partials/answer_feedback.html", {
                "state": {"expected": word}, "feedback_audio": audio,
            })
            self.assertIn(audio, page)
            self.assertIn('data-audio-play="feedback-audio" data-rate="0.7"', page)

    def test_outside_list_keeps_only_a_safe_dictionary_recording(self):
        source = "https://example.org/audio.mp3"
        self.assertEqual(_listening_audio("xylophone", source), source)
        self.assertIsNone(_listening_audio("xylophone", "javascript:alert(1)"))
        self.assertIsNone(_listening_audio(None, None))
