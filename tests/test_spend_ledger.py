"""The running total of what extraction cost (extraction_spend) says what
adding up every item says, whatever happens to the items."""

import random
import unittest
from decimal import Decimal

import pgtest

import extract_v6 as X


class SpendLedger(pgtest.PgCase):
    def do(self, sql, *args):
        with self.conn.cursor() as cur:
            cur.execute(sql, args or None)
        self.conn.commit()

    def items(self, ids, cost, version="v6"):
        self.do("""insert into extraction_state (item_id, version, kind, cost_usd)
                   select i, %s, 'comment', %s from unnest(%s::text[]) i
                   on conflict (item_id, version) do update set cost_usd = excluded.cost_usd""",
                version, cost, [f"t1_{i}" for i in ids])

    def added_up(self):
        return self.q("select coalesce(sum(cost_usd), 0) from extraction_state where version = 'v6'")[0][0]

    def recorded(self):
        with self.conn.cursor() as cur:
            got = X.spend_on_record(cur)
        self.conn.commit()
        return got[0]

    def kept(self):
        return self.q("select sum(usd) from extraction_spend where version = 'v6'")[0][0]

    def test_it_counts_what_was_there_before_the_triggers(self):
        self.do("alter table extraction_state disable trigger user")
        self.items(range(20), "0.01234567")
        self.do("alter table extraction_state enable trigger user")
        self.items(range(15, 25), "0.5")
        # Not whole yet: the total comes from the items, not from half a ledger.
        self.assertAlmostEqual(self.recorded(), float(self.added_up()), places=9)
        X.keep_spend(self.conn)
        self.assertEqual(self.kept(), self.added_up())
        self.assertAlmostEqual(self.recorded(), 15 * 0.01234567 + 5, places=9)

    def test_it_follows_every_change_and_is_folded(self):
        X.keep_spend(self.conn)
        r = random.Random(5)
        for i in range(150):
            ids = r.sample(range(60), r.randint(1, 9))
            what = r.random()
            if what < .6:
                self.items(ids, r.choice([None, "0", str(Decimal(r.randint(1, 10 ** 7)) / 10 ** 8)]))
            elif what < .8:
                self.do("delete from extraction_state where item_id = any(%s)", [f"t1_{i}" for i in ids])
            else:
                self.items(ids, "3", version="v7")            # another version's is not ours
            if i == 120:
                X.keep_spend(self.conn)
        self.assertEqual(self.kept(), self.added_up())
        rows = self.q("select count(*) from extraction_spend where version = 'v6'")[0][0]
        self.do("insert into extraction_spend select 'v6', 0 from generate_series(1, 101)")
        X.keep_spend(self.conn)
        self.assertEqual(self.q("select count(*), bool_and(whole) from extraction_spend where version = 'v6'"), [(1, True)])
        self.assertGreater(rows, 1)
        self.assertEqual(self.kept(), self.added_up())
        self.assertAlmostEqual(self.recorded(), float(self.added_up()), places=9)

    def test_asking_does_not_read_the_items(self):
        X.keep_spend(self.conn)
        self.do("alter table extraction_state rename to elsewhere")
        self.assertEqual(self.recorded(), 0)

    def test_a_statement_that_changes_no_cost_leaves_no_row(self):
        self.items(range(5), "0.1")
        n = self.q("select count(*) from extraction_spend")
        self.do("update extraction_state set updated_at = now(), batch_id = 'b'")
        self.assertEqual(self.q("select sum(usd) from extraction_spend"), [(Decimal("0.50000000"),)])
        self.assertEqual(self.q("select count(*) from extraction_spend"), n)


if __name__ == "__main__":
    unittest.main()
