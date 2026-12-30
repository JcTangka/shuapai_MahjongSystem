"""Recommendation rule pools; all writes use an isolated in-memory database."""
import unittest
from datetime import datetime, timedelta

from sqlmodel import SQLModel, Session, create_engine, select
from database import (Customer, GameRecord, RecommendationPoolSnapshot,
                      rebuild_recommendation_pool_snapshot)


class RecommendationPoolTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        SQLModel.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.now = datetime(2026, 12, 30, 23)
        self.session.add(Customer(nickname='A', wechat_id='wx_pool_a'))
        self.session.flush()
        self.serial = 0

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def games(self, stakes, game_type, count, **overrides):
        for _ in range(count):
            self.serial += 1
            fields = dict(store_name='A店', serial_number=self.serial,
                          record_date=self.now.date(), start_time='14:00',
                          stakes=stakes, game_type=game_type, status='formed',
                          player_1='A', player_1_wechat='wx_pool_a',
                          who_did='测试', record_source='normal')
            fields.update(overrides)
            self.session.add(GameRecord(**fields))
        self.session.flush()

    def pools(self, store='A店'):
        rebuild_recommendation_pool_snapshot(self.session, as_of=self.now)
        return self.session.exec(select(RecommendationPoolSnapshot).where(
            RecommendationPoolSnapshot.store_name == store)).all()

    def test_user_example_only_most_played_combination(self):
        for stakes, kind, count in [('2-32', '换三', 10), ('2-32', '定缺', 8),
                                    ('5-80', '定缺', 30), ('1-32', '素鸡', 5)]:
            self.games(stakes, kind, count)
        rows = self.pools()
        self.assertEqual({r.play_label for r in rows}, {'5-80定缺'})
        self.assertTrue(all(r.play_count == 30 and r.visit_count_30d == 53 for r in rows))
        self.assertTrue(all(r.huansan_count == 10 and r.dingque_count == 38 for r in rows))

    def test_combination_beats_aggregated_game_type(self):
        self.games('2-32', '换三', 10)
        self.games('2-32', '定缺', 8)
        self.games('5-80', '定缺', 9)
        self.assertEqual({r.play_label for r in self.pools()}, {'2-32换三'})

    def test_ties_and_other_game_types(self):
        self.games('2-32', '换三', 5)
        self.games('1-32', '素鸡', 5)
        self.games('5-80', '定缺', 4)
        self.assertEqual({r.play_label for r in self.pools()}, {'2-32换三', '1-32素鸡'})

    def test_existing_scope_and_self_arrival_unchanged(self):
        self.games('2-32', '定缺', 2)
        self.games('5-80', '定缺', 4, store_name='B店')
        self.games('5-80', '定缺', 4, record_date=self.now.date() - timedelta(days=30))
        self.games('5-80', '定缺', 4, status='unformed')
        self.games('5-80', '定缺', 4, record_source='self_arrival')
        rows = self.pools()
        self.assertEqual({r.play_label for r in rows}, {'2-32定缺'})
        self.assertTrue(all(r.visit_count_30d == 6 and r.play_count == 2 for r in rows))
        self.assertEqual({r.play_label for r in self.pools('B店')}, {'5-80定缺'})

    def test_empty_preferences_and_rebuild_replace_old_pool(self):
        self.games('2-32', '定缺', 2, record_source='self_arrival')
        self.assertEqual(self.pools(), [])
        self.games('2-32', '定缺', 2)
        self.assertEqual({r.play_label for r in self.pools()}, {'2-32定缺'})
        self.games('5-80', '换三', 3)
        self.assertEqual({r.play_label for r in self.pools()}, {'5-80换三'})


if __name__ == '__main__':
    unittest.main()
