"""The rules of haggling: directly on the arithmetic, and through whole conversations."""
import itertools
import unittest

from helpers import ToolCase

from mocher_lib.pricing import haggle, round_down, round_near, round_up


def step(value):
    return 5 if value < 100 else 10 if value < 300 else 25 if value < 2000 else 50


class Rounding(unittest.TestCase):
    def test_steps(self):
        self.assertEqual([round_near(v) for v in (52, 53, 97, 98, 104, 106, 296, 311, 313)],
                         [50, 55, 95, 100, 100, 110, 300, 300, 325])
        self.assertEqual([round_down(v) for v in (99, 109, 324, 1999, 2049)],
                         [95, 100, 300, 1975, 2000])
        self.assertEqual([round_up(v) for v in (96, 101, 291, 301, 1980, 2001)],
                         [100, 110, 300, 325, 2000, 2050])


class Decisions(unittest.TestCase):
    def test_worked_example(self):
        for offer, price in ((200, 575), (350, 575), (500, 550)):
            self.assertEqual(haggle(600, 500, offer), ("propose", price))
        self.assertEqual(haggle(600, 500, 550, last=550, rounds=1), ("accept", 550))

    def test_offer_at_or_above_the_price(self):
        self.assertEqual(haggle(600, 500, 600), ("accept", 600))
        self.assertEqual(haggle(600, 500, 650), ("accept", 650))

    def test_second_answer_meets_in_the_middle(self):
        self.assertEqual(haggle(1000, 700, 750, last=900, rounds=1), ("propose", 825))
        self.assertEqual(haggle(1000, 700, 300, last=900, rounds=1), ("propose", 800))

    def test_after_two_proposals(self):
        self.assertEqual(haggle(600, 500, 500, last=550, rounds=2), ("accept", 500))
        self.assertEqual(haggle(600, 500, 450, last=550, rounds=2), ("final", 500))
        self.assertEqual(haggle(600, 500, 450, last=500, rounds=3, final_sent=True),
                         ("stop", None))
        self.assertEqual(haggle(600, 500, 500, last=500, rounds=3, final_sent=True),
                         ("accept", 500))

    def test_accepts_when_no_round_price_is_left(self):
        self.assertEqual(haggle(600, 500, 540, last=549, rounds=1), ("accept", 540))

    def test_firm_price_never_moves(self):
        last, rounds, final_sent, seen = None, 0, False, []
        for _ in range(4):
            move = haggle(500, 500, 400, last, rounds, final_sent)
            seen.append(move)
            last, rounds, final_sent = move.price, rounds + 1, move.kind == "final"
        self.assertEqual(seen[:3], [("propose", 500), ("final", 500), ("stop", None)])

    def test_floor_raised_after_a_lower_price_was_named(self):
        self.assertEqual(haggle(600, 580, 500, last=550, rounds=1), ("ask", None))
        self.assertEqual(haggle(600, 580, 560, last=550, rounds=1), ("ask", None))
        self.assertEqual(haggle(600, 580, 590, last=550, rounds=1), ("accept", 590))

    def test_sweep_of_offers_and_histories(self):
        """Walk every sequence of offers and check the promises that protect the seller."""
        pairs = [(20, 10), (37, 22), (95, 60), (105, 97), (290, 210), (315, 280), (600, 500),
                 (610, 505), (510, 505), (999, 999), (2100, 1500), (12345, 9001)]
        checked = 0
        for price, floor in pairs:
            ladder = sorted({1, floor // 2, floor - 1, floor, floor + 1, (floor + price) // 2,
                             price - 1, price, price + 50} - {0})
            for offers in itertools.product(ladder, repeat=4):
                last, rounds, final_sent = None, 0, False
                for offer in offers:
                    move = haggle(price, floor, offer, last, rounds, final_sent)
                    checked += 1
                    standing = price if last is None else last
                    if move.kind == "accept":
                        self.assertEqual(move.price, offer)
                        self.assertGreaterEqual(offer, floor)
                        break
                    if move.kind == "stop":
                        self.assertTrue(final_sent and offer < floor)
                        break
                    self.assertIn(move.kind, ("propose", "final"))
                    self.assertGreaterEqual(move.price, floor)
                    self.assertGreater(move.price, offer)
                    self.assertLessEqual(move.price, standing)
                    if move.price != standing:
                        self.assertEqual(move.price % step(move.price), 0)
                    last, rounds = move.price, rounds + 1
                    final_sent = final_sent or move.kind == "final"
        self.assertGreater(checked, 50_000)


class Conversations(ToolCase):
    def test_every_proposal_in_a_conversation_passes_the_check(self):
        self.full_setup()
        number = 0
        for price, floor in ((40, 25), (260, 195), (600, 500), (1450, 1210), (5200, 4000)):
            for shares in ((30, 60, 80, 90, 95), (90, 92, 94), (85, 70, 50, 40, 30, 20),
                           (99,), (10, 10, 10, 10, 10)):
                number += 1
                name = self.product("פריט {}".format(number), price, floor)
                previous = price
                for share in shares:
                    offer = max(1, price * share // 100)
                    answer = self.talk(name, "דנה", "הצעה", offer=offer)
                    if not answer["draft"]:
                        self.assertEqual(answer["action"], "לא-לענות")
                        break
                    self.assertNotIn(str(floor), answer["reason"])
                    self.assertEqual(self.json("talk-check", answer["id"], stdin=answer["draft"]),
                                     {"ok": True, "problems": []})
                    self.json("talk-sent", answer["id"])
                    if answer["price"] is not None:
                        self.assertGreaterEqual(answer["price"], floor)
                        self.assertEqual(answer["allowed_prices"], [answer["price"]])
                    if answer["action"] == "לקבל":
                        break
                    if answer["action"] == "להציע":
                        self.assertLessEqual(answer["price"], previous)
                        self.assertGreater(answer["price"], offer)
                        previous = answer["price"]

    def test_worked_example_as_a_conversation(self):
        name = self.product()
        self.assertEqual(self.offer(name, "דנה", 500)["price"], 550)
        answer = self.offer(name, "דנה", 550, send=False)
        self.assertEqual((answer["action"], answer["price"]), ("לקבל", 550))

    def test_final_then_polite_stop_then_silence(self):
        name = self.product()
        prices = [self.offer(name, "דנה", 300)["price"] for _ in range(3)]
        self.assertEqual(prices, [575, 550, 500])
        goodbye = self.offer(name, "דנה", 300)
        self.assertEqual((goodbye["action"], goodbye["price"]), ("לענות", None))
        self.assertTrue(goodbye["draft"])
        silent = self.offer(name, "דנה", 300)
        self.assertEqual((silent["action"], silent["draft"]), ("לא-לענות", ""))
        self.assertEqual(self.offer(name, "דנה", 510)["action"], "לקבל")

    def test_same_message_twice_is_not_another_round(self):
        name = self.product()
        first = self.talk(name, "דנה", "הצעה", offer=300, text="אפשר 300?")
        for _ in range(4):
            self.assertEqual(self.talk(name, "דנה", "הצעה", offer=300, text="אפשר 300?"), first)
        self.send(first)
        self.assertEqual(self.offer(name, "דנה", 300)["price"], 550)

    def test_unsent_draft_is_never_exceeded(self):
        name = self.product()
        self.assertEqual(self.offer(name, "דנה", 500, send=False)["price"], 550)
        self.assertEqual(self.offer(name, "דנה", 200, send=False)["price"], 550)
        answer = self.offer(name, "דנה", 550, send=False)
        self.assertEqual((answer["action"], answer["price"]), ("לקבל", 550))

    def test_price_cut_by_the_seller_reaches_ongoing_talks(self):
        name = self.product()
        self.offer(name, "דנה", 200)
        self.text("product", "save", name, "--price", "540")
        self.assertEqual(self.offer(name, "דנה", 540, send=False)["action"], "לקבל")

    def test_no_minimum_means_firm(self):
        name = self.product(floor=None)
        self.assertEqual(self.offer(name, "דנה", 550)["price"], 600)


if __name__ == "__main__":
    unittest.main()
