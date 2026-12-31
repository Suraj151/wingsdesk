from unittest import TestCase

from wingsdesk.server.due import due_time, promised_times


class DeliveryLimits(TestCase):
    def test_owner_limits(self):
        for text, minutes in [
            ("deliver this in next 15 minute", 15),
            ("I will wait only for 15 minute", 15),
            ("I will give you another 30 minute and finish whatever pending", 30),
            ("finish everything in next 30 minutes", 30),
            ("I'll give you another half an hour", 30),
            ("I can wait for only ten minutes", 10),
            ("you have 5 mins left", 5),
            ("I will give you another hour", 60),
            ("you have 15 minutes", 15),
            ("you have 2 hours to finish", 120),
            ("I will give you 30 minutes", 30),
            ("I'll give you 20 minutes more", 20),
            ("take another 30 minutes", 30),
        ]:
            with self.subTest(text=text):
                self.assertEqual(due_time(text, 1000), 1000 + 60 * minutes)

    def test_unrelated_durations(self):
        for text in ("the test took another 30 minutes", "wait for 5 minutes before retry",
                     "I waited for 15 minutes", "you have 5 minutes of audio",
                     "give me another 3 minutes", "I will give you another file"):
            with self.subTest(text=text):
                self.assertIsNone(due_time(text, 1000))
        self.assertEqual(promised_times("I will wait only for 15 minutes", 1000), [])
