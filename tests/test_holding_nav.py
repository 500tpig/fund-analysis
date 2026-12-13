from __future__ import annotations

import contextlib
import json
import os
import threading
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from fund_analysis.fund_data import EastmoneyFundDataProvider, FundDataFetchError
from fund_analysis.holding_nav import calculate_nav_updates, money, number
from fund_analysis.web.api_payloads import build_holdings_api_payload
from fund_analysis.web.storage import HoldingConflictError, LocalStorage
from fund_analysis.web.app import create_app
from test_web_api import FakeCurveProvider, FakeEstimateProvider, FakeMarketQuoteProvider
from test_web_storage import market_data


def nav(day, value, rate='0', **extra):
    return {'FSRQ': day, 'DWJZ': value, 'LJJZ': value, 'JZZZL': rate, 'FHSP': '', **extra}


FRIDAY = nav('2026-10-30', '2')
MONDAY = nav('2026-11-02', '2.02', '1')
TUESDAY = nav('2026-11-03', '2.04', '0.99')


class HoldingNavTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'main.db'
        self.storage = LocalStorage(self.path)
        self.id = self.storage.add_holding({'code': '009860', 'name': '测试C', 'amount': 1000, 'shares': '123.45', 'cost': 1234})
        self.doc = {'expected_holdings_sha256': self.storage.holdings_fingerprint(self.storage.get_all_holdings()),
            'items': [{'code': '009860', 'name': '测试C', 'amount': '1000.00', 'holding_profit': '-100.00',
                'snapshot_date': '2026-11-03', 'nav_date': '2026-10-30', 'nav': '2', 'source': '截图确认',
                'evidence': {'nav_rows': [FRIDAY], 'date_confirmation': '用户确认'}}]}
        self.storage.import_nav_baselines(self.doc, apply=True)
        self.baseline = self.storage.get_nav_baselines()[0]

    def rows(self):
        return self.storage.get_nav_daily_records('009860')

    def apply(self, rows=None):
        return self.storage.apply_nav_history(self.baseline['id'], rows or [FRIDAY, MONDAY, TUESDAY])

    def test_weekend_gap_and_missed_run_uses_prior_nav_not_calendar_day(self):
        self.assertIsNone(self.apply())
        rows = self.rows()
        self.assertEqual([r['daily_profit'] for r in rows], ['10.00', '10.00'])
        self.assertEqual(rows[0]['previous_nav_date'], '2026-10-30')
        holding = self.storage.get_all_holdings()[0]
        self.assertEqual(holding['amount'], 1020)
        self.assertEqual(holding['shares'], '123.45')
        self.assertEqual(holding['cost'], 1234)
        self.assertEqual(rows[-1]['holding_profit'], '-80.00')

    def test_repeat_restart_and_revision_recompute_from_fixed_basis(self):
        self.apply()
        self.storage = LocalStorage(self.path)
        self.apply()
        self.assertEqual(len(self.rows()), 2)
        corrected = nav('2026-11-02', '2.03', '1.50')
        self.apply([FRIDAY, corrected, nav('2026-11-03', '2.04', '0.49')])
        self.assertEqual([r['daily_profit'] for r in self.rows()], ['15.00', '5.00'])
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 1020)

    def test_nullable_return_migration_preserves_history_and_is_atomic(self):
        self.apply()
        tables = ('fund_unit_nav_observations', 'holding_nav_daily')
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('BEGIN')
            original = {}
            for table in tables:
                original[table] = conn.execute(f'SELECT * FROM {table}').fetchall()
                ddl = conn.execute('SELECT sql FROM sqlite_schema WHERE name = ?', (table,)).fetchone()[0]
                conn.execute(f'ALTER TABLE {table} RENAME TO fixture')
                conn.execute(ddl.replace('return_pct TEXT,', 'return_pct TEXT NOT NULL,'))
                conn.execute(f'INSERT INTO {table} SELECT * FROM fixture')
                conn.execute('DROP TABLE fixture')
        with patch.object(LocalStorage, '_create_fund_valuation_profiles_table', side_effect=RuntimeError('injected')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                LocalStorage(self.path)
        for expected in (1, 0, 0):
            if expected == 0:
                self.storage = LocalStorage(self.path)
            with contextlib.closing(sqlite3.connect(self.path)) as conn:
                for table in tables:
                    required = conn.execute(
                        """SELECT "notnull" FROM pragma_table_info(?) WHERE name = 'return_pct'""", (table,)
                    ).fetchone()[0]
                    self.assertEqual(required, expected)
                    self.assertEqual(conn.execute(f'SELECT * FROM {table}').fetchall(), original[table])
                self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_old_response_cannot_move_current_date_backwards(self):
        self.apply()
        self.assertEqual(self.apply([FRIDAY, MONDAY]), 'older_history_ignored')
        self.assertEqual(self.storage.get_all_holdings()[0]['amount_nav_date'], '2026-11-03')

    def test_name_edit_with_unchanged_financial_fields_preserves_basis(self):
        self.storage.update_holding(self.id, {'name': '新名称', 'code': '009860', 'amount': 1000,
            'cost': 1234, 'amount_nav_date': '2026-10-30'})
        self.assertIsNone(self.apply())
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 1020)

    def test_manual_edit_during_fetch_invalidates_baseline(self):
        self.storage.update_holding(self.id, {'amount': 999})
        self.assertEqual(self.apply(), 'baseline_invalidated')
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 999)
        self.assertEqual(self.rows(), [])

    def test_entry_rechecks_baseline_status_but_ignores_identical_poll(self):
        items = [{"code": "009860", "name": "测试C", "amount": "1020.00"}]
        self.assertIsNone(self.apply())
        version = self.storage.preview_holdings_entry(items, "merge")["preview_version"]
        self.assertIsNone(self.apply())
        self.assertEqual(self.storage.preview_holdings_entry(items, "merge")["preview_version"], version)
        self.storage.record_nav_failure(self.baseline["id"], "数据暂缺")
        with self.assertRaises(HoldingConflictError):
            self.storage.apply_holdings_entry(items, "merge", preview_version=version)
        row = self.storage.preview_holdings_entry(items, "merge")["rows"][0]
        self.assertEqual((row["action"], row["baseline_status"]), ("keep", "blocked"))

    def test_entry_rejects_nav_advance_even_with_unchanged_amount(self):
        items = [{"code": "009860", "name": "测试C", "amount": "1000.00", "intent": "rebuild"}]
        version = self.storage.preview_holdings_entry(items, "merge")["preview_version"]
        self.assertIsNone(self.apply([FRIDAY, nav("2026-11-02", "2")]))
        self.assertEqual(self.storage.get_holding(self.id)["amount"], 1000)
        with self.assertRaises(HoldingConflictError):
            self.storage.apply_holdings_entry(items, "merge", preview_version=version)
        self.assertEqual(len(self.storage.get_nav_baselines()), 1)
        version = self.storage.preview_holdings_entry(items, "merge")["preview_version"]
        self.storage.apply_holdings_entry(items, "merge", preview_version=version)
        self.assertEqual(self.apply(), 'baseline_invalidated')

    def test_transaction_failure_rolls_back_daily_and_current(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TRIGGER reject_amount BEFORE UPDATE OF amount ON holdings BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.apply()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 1000)

    def test_distribution_split_and_bad_return_stop_publication(self):
        for changed, reason in [(dict(MONDAY, JZZZL='', FHSP='每份派现金0.1元'), 'distribution_or_split'),
                                (dict(MONDAY, JZZZL='', LJJZ='2.12'), 'distribution_or_split'),
                                (dict(MONDAY, JZZZL='10'), 'nav_return_mismatch')]:
            with self.subTest(reason=reason):
                self.assertEqual(self.apply([FRIDAY, changed]), reason)
                self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 1000)
                self.assertEqual(self.storage.get_valuation_holdings()[0]['nav_tracking']['status'], 'blocked')
        self.assertIsNone(self.apply())

    def test_baseline_revision_and_missing_baseline_block(self):
        self.assertEqual(self.apply([dict(FRIDAY, DWJZ='2.01'), MONDAY]), 'baseline_nav_revised')
        self.assertEqual(self.apply([MONDAY]), 'baseline_nav_missing')

    def test_bad_data_does_not_mutate_holdings(self):
        for value in ('NaN', 'Infinity', '-1', '0', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.apply([FRIDAY, dict(MONDAY, DWJZ=value)])
        for value in ('NaN', 'Infinity', 'invalid'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.apply([FRIDAY, dict(MONDAY, JZZZL=value)])
        with self.assertRaises(ValueError):
            self.apply([FRIDAY, MONDAY, MONDAY])
        self.assertEqual(self.rows(), [])

    def test_blocked_revision_does_not_show_old_daily_as_current(self):
        self.apply()
        self.apply([FRIDAY, dict(MONDAY, JZZZL='99'), TUESDAY])
        result = self.payload()
        self.assertIsNone(result['rows'][0]['daily_profit'])
        self.assertIsNone(result['rows'][0]['today_profit']['amount'])
        self.assertIsNone(result['summary']['total_daily_profit'])
        self.assertEqual(result['rows'][0]['amount'], 1020)
        self.assertEqual(result['rows'][0]['holding_profit'], -80)
        self.assertEqual(result['summary']['total_holding_profit'], -80)

    def payload(self):
        return build_holdings_api_payload(self.storage.get_valuation_holdings(),
            {'009860': {'latest_nav': 2.04, 'nav_date': '2026-11-03', 'daily_return_pct': 0.99}},
            today=date(2026, 11, 3))

    def test_api_amount_daily_holding_profit_and_summary_agree(self):
        self.apply()
        result = self.payload()
        row = result['rows'][0]
        self.assertEqual(row['amount'], 1020)
        self.assertEqual(row['daily_profit'], 10)
        self.assertEqual(row['today_profit']['amount'], 10)
        self.assertEqual(row['session_profit']['amount'], 10)
        self.assertEqual(row['holding_profit'], -80)
        self.assertIsNone(row['holding_profit_rate'])
        self.assertEqual(row['holding_profit_amount_source'], 'confirmed_nav_ratio')
        self.assertEqual(result['summary']['total_daily_profit'], 10)
        self.assertEqual(result['summary']['total_amount'], 1020)
        self.assertEqual(result['summary']['total_holding_profit'], -80)

    def test_pending_basis_preserves_snapshot_without_calculating(self):
        doc = json.loads(json.dumps(self.doc))
        doc['expected_holdings_sha256'] = self.storage.holdings_fingerprint(self.storage.get_all_holdings())
        doc['items'][0].update(nav=None, nav_date=None)
        self.storage.import_nav_baselines(doc, apply=True)
        result = self.payload()
        row = result['rows'][0]
        # 基准待确认仍排除在可核对收益之外，不自动改动持仓金额与截图持有收益
        self.assertIsNone(row['today_profit']['amount'])
        self.assertFalse(row['today_profit']['included'])
        self.assertEqual(result['summary']['today']['verifiable']['count'], 0)
        self.assertIsNone(result['summary']['today']['verifiable']['profit'])
        self.assertEqual(row['amount'], 1000)
        self.assertEqual(row['holding_profit'], -100)
        self.assertEqual(row['nav_tracking']['reason'], 'basis_unconfirmed')
        # 按文档口径保留官方情景测算供主指标展示，不再漏算
        self.assertEqual(row['official_scenario']['amount'], 9.9)
        self.assertFalse(row['official_scenario']['included'])
        self.assertEqual(row['daily_profit'], 9.9)
        self.assertEqual(result['summary']['today']['display_session']['profit'], 9.9)
        self.assertEqual(result['summary']['today']['display_session']['count'], 1)
        self.assertEqual(result['summary']['today']['display_session']['total'], 1)

    def test_preview_stale_import_and_batch_rollback(self):
        doc = json.loads(json.dumps(self.doc))
        doc['expected_holdings_sha256'] = self.storage.holdings_fingerprint(self.storage.get_all_holdings())
        self.assertEqual(len(self.storage.import_nav_baselines(doc)), 1)
        self.assertEqual(len(self.storage.get_nav_baselines()), 1)
        self.storage.update_holding(self.id, {'name': '改名'})
        with self.assertRaisesRegex(ValueError, '持仓已变化'):
            self.storage.import_nav_baselines(doc, apply=True)
        doc['expected_holdings_sha256'] = self.storage.holdings_fingerprint(self.storage.get_all_holdings())
        doc['items'].append(dict(doc['items'][0], code='000001', nav='0'))
        with self.assertRaises(ValueError):
            self.storage.import_nav_baselines(doc, apply=True)
        self.assertEqual(self.storage.get_all_holdings()[0]['name'], '改名')
        self.assertEqual(len(self.storage.get_nav_baselines()), 1)

    def test_edit_committed_while_network_waits_cannot_be_overwritten(self):
        fetched = threading.Event()
        edited = threading.Event()
        results = []
        def worker():
            fetched.set()
            self.assertTrue(edited.wait(3))
            results.append(self.apply())
        thread = threading.Thread(target=worker)
        thread.start()
        self.assertTrue(fetched.wait(3))
        self.storage.update_holding(self.id, {'amount': 777})
        edited.set()
        thread.join(3)
        self.assertEqual(results, ['baseline_invalidated'])
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 777)

    def test_baseline_import_preserves_legacy_daily_records(self):
        self.storage.record_official_daily_profit(market_data('009860'), 2222)
        before = self.storage.get_official_daily_profit_records('009860')
        self.apply()
        self.assertEqual(self.storage.get_official_daily_profit_records('009860'), before)

    def test_http_refresh_reopen_and_history_failure(self):
        class Market:
            broken = False
            def fetch_without_quarterly_holdings(_self, code):
                return market_data(code, nav_date='2026-11-03', latest_nav=2.04, daily_return_pct=None)
            def fetch_unit_nav_history(_self, code, start, end):
                if _self.broken:
                    raise ValueError('injected upstream failure')
                return [FRIDAY, MONDAY, dict(TUESDAY, JZZZL='')]
        provider = Market()
        def app():
            return create_app(storage=LocalStorage(self.path), market_provider=provider,
                estimate_provider=FakeEstimateProvider(estimated_date='2026-11-03'),
                market_quote_provider=FakeMarketQuoteProvider(), curve_provider=FakeCurveProvider())
        with patch.dict(os.environ, {'FUND_ANALYSIS_WRITE_HOSTS': 'testserver'}):
            with TestClient(app()) as client:
                self.assertEqual(client.post('/api/funds/refresh').status_code, 200)
                payload = client.get('/api/holdings').json()
                row = payload['rows'][0]
                self.assertEqual(row['amount'], 1020)
                self.assertEqual(row['session_profit']['amount'], 10)
                self.assertEqual(row['holding_profit'], -80)
                history = client.get('/api/funds/009860/official-profit').json()['confirmed_nav']['items']
                self.assertEqual([r['daily_profit'] for r in history], ['10.00', '10.00'])
                self.assertEqual([r['return_pct'] for r in history], ['1', None])
                self.assertEqual(json.loads(history[-1]['evidence_json'])[-1]['JZZZL'], '')
                with contextlib.closing(sqlite3.connect(self.path)) as conn:
                    observation = conn.execute(
                        "SELECT return_pct FROM fund_unit_nav_observations WHERE nav_date = '2026-11-03'"
                    ).fetchone()
                    self.assertEqual(observation, (None,))
            with TestClient(app()) as client:
                self.assertFalse(client.post('/api/funds/refresh').json()['has_failure'])
                self.assertEqual(client.get('/api/holdings').json()['rows'][0]['amount'], 1020)
                provider.broken = True
                response = client.post('/api/funds/refresh').json()
                self.assertTrue(response['has_failure'])
                self.assertEqual((response['success'], response['failure'], response['holding_nav_failure']), (1, 0, 1))
                self.assertEqual(response['failed_codes'], [])
                self.assertEqual(response['holding_nav_failed_codes'], ['009860'])
                self.assertIn('持仓更新异常 1 只', response['message'])
                runs = {run['job_type']: run for run in self.storage.get_latest_data_source_runs()}
                self.assertEqual(runs['fund_market_snapshot']['status'], 'success')
                self.assertEqual(runs['holding_nav_update']['status'], 'failed')
                row = client.get('/api/holdings').json()['rows'][0]
                self.assertIsNone(row['daily_profit'])
                self.assertEqual(row['nav_tracking']['reason'], 'history_fetch_failed')
                self.assertNotEqual(row['nav_update_status'], 'source_failed')

    def test_today_nav_updates_use_first_seen_day_and_confirmed_profit(self):
        class Clock(datetime):
            # 11-03 16:44 in Beijing.
            instant = datetime(2026, 11, 3, 8, 44, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                return cls.instant.astimezone(tz)

        class Market:
            history = [FRIDAY, MONDAY]

            def fetch_without_quarterly_holdings(self, code):
                row = FRIDAY if code == '009860' else MONDAY
                return market_data(code, nav_date=row['FSRQ'], latest_nav=float(row['DWJZ']),
                                   daily_return_pct=float(row['JZZZL']))

            def fetch_unit_nav_history(self, code, start, end):
                return self.history

        self.storage.add_holding({'code': '110011', 'name': '待核对', 'amount': 500})
        self.storage.save_fund_market_snapshot(market_data('110011', nav_date=FRIDAY['FSRQ'], latest_nav=2.0))
        provider = Market()
        def app():
            return create_app(storage=self.storage, market_provider=provider,
                              estimate_provider=FakeEstimateProvider(estimated_date='2026-11-03'),
                              market_quote_provider=FakeMarketQuoteProvider(), curve_provider=FakeCurveProvider())

        with patch.dict(os.environ, {'FUND_ANALYSIS_WRITE_HOSTS': 'testserver'}), \
                patch('fund_analysis.web.app.datetime', Clock), patch('fund_analysis.web.storage.datetime', Clock), \
                TestClient(app()) as client:
            def updates():
                return client.get('/api/funds').json()['summary']['today']['nav_updates']

            self.assertEqual(updates(), {
                'profit': None, 'count': 0, 'received_count': 0, 'pending_count': 0,
                'expected_count': 1, 'awaiting_count': 1, 'by_nav_date': [],
            })
            self.assertEqual(client.post('/api/funds/refresh').status_code, 200)
            self.assertEqual(updates(), {
                'profit': 10.0, 'count': 1, 'received_count': 2, 'pending_count': 1,
                'expected_count': 2, 'awaiting_count': 0,
                'by_nav_date': [{
                    'nav_date': '2026-11-02', 'received_count': 2, 'verified_count': 1,
                    'pending_count': 1, 'profit': 10.0,
                }],
            })
            rows_by_code = {row['code']: row for row in client.get('/api/funds').json()['rows']}
            self.assertEqual({code: row['updated_nav_date_today'] for code, row in rows_by_code.items()},
                             {'009860': '2026-11-02', '110011': '2026-11-02'})
            self.assertEqual(rows_by_code['009860']['today_nav_update']['verification_status'], 'verified')
            self.assertEqual(rows_by_code['009860']['today_nav_update']['verified_profit'], 10.0)
            self.assertIsNone(rows_by_code['009860']['today_nav_update']['estimated_official_profit'])
            self.assertIsNotNone(rows_by_code['009860']['today_nav_update']['first_seen_at'])
            self.assertEqual(rows_by_code['110011']['today_nav_update']['verification_status'], 'pending_basis')
            self.assertIsNone(rows_by_code['110011']['today_nav_update']['verified_profit'])
            self.assertEqual(rows_by_code['110011']['today_nav_update']['estimated_official_profit'], 5.0)
            self.assertEqual(client.get('/api/funds').json()['summary']['today']['basis_pending_count'], 1)

            provider.history = [FRIDAY, MONDAY, TUESDAY]
            for _ in range(2):
                self.assertEqual(client.post('/api/funds/refresh').status_code, 200)
                self.assertEqual(updates(), {
                    'profit': 20.0, 'count': 1, 'received_count': 2, 'pending_count': 1,
                    'expected_count': 2, 'awaiting_count': 0,
                    'by_nav_date': [
                        {'nav_date': '2026-11-03', 'received_count': 1, 'verified_count': 1, 'pending_count': 0, 'profit': 10.0},
                        {'nav_date': '2026-11-02', 'received_count': 2, 'verified_count': 1, 'pending_count': 1, 'profit': 10.0},
                    ],
                })
                row_009860 = {row['code']: row for row in client.get('/api/funds').json()['rows']}['009860']
                self.assertEqual(row_009860['today_nav_update']['update_count'], 2)
                self.assertEqual(row_009860['today_nav_update']['verified_profit'], 20.0)

            # Beijing midnight falls on 11-03 UTC. Retrying yesterday's NAV must not roll it into today.
            Clock.instant = datetime(2026, 11, 3, 16, 1, tzinfo=timezone.utc)
            self.assertEqual(client.post('/api/funds/refresh').status_code, 200)
            self.assertEqual(updates(), {
                'profit': None, 'count': 0, 'received_count': 0, 'pending_count': 0,
                'expected_count': 1, 'awaiting_count': 1, 'by_nav_date': [],
            })
            self.assertEqual(len(self.storage.get_fund_nav_updates(date(2026, 11, 3))), 3)

    def test_qdii_cross_day_zero_profit_and_retroactive_verification(self):
        class Clock(datetime):
            # 2026-11-02 20:00 Beijing -> 2026-11-02 12:00 UTC
            instant = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                return cls.instant.astimezone(tz)

        # 添加三只基金：
        # 1) 016702 (QDII)：11-02 晚间收到 10-30 净值但基准待确认 -> 11-03 补确认跨日核对
        # 2) 017731 (QDII)：11-03 晚间跨日披露 11-02 净值且收益恰好为 0.00
        # 3) 018036 (QDII)：11-02 已更新到 11-02？无新披露计划（用 11-03 已披露到 11-02 且非今日收到）
        self.storage.add_holding({'code': '016702', 'name': '海外待补核对QDII', 'amount': 1000})
        self.storage.add_holding({'code': '017731', 'name': '海外零收益QDII', 'amount': 1000})
        self.storage.add_holding({'code': '018036', 'name': '海外已最新QDII', 'amount': 1000})
        self.storage.save_fund_market_snapshot(market_data('016702', nav_date='2026-10-29', latest_nav=2.0))
        self.storage.save_fund_market_snapshot(market_data('017731', nav_date='2026-10-30', latest_nav=2.0))
        self.storage.save_fund_market_snapshot(market_data('018036', nav_date='2026-11-02', latest_nav=2.0))

        # 为 017731 建立已确认基准（10-30），为 016702 建立待确认基准（blocked）
        doc = {
            'expected_holdings_sha256': self.storage.holdings_fingerprint(self.storage.get_all_holdings()),
            'items': [
                {
                    'code': '016702', 'name': '海外待补核对QDII', 'amount': '1000.00', 'holding_profit': '0.00',
                    'snapshot_date': '2026-11-02', 'nav_date': None, 'nav': None, 'source': '截图待确认',
                    'evidence': {'date_confirmation': '待确认'},
                },
                {
                    'code': '017731', 'name': '海外零收益QDII', 'amount': '1000.00', 'holding_profit': '0.00',
                    'snapshot_date': '2026-11-02', 'nav_date': '2026-10-30', 'nav': '2', 'source': '截图确认',
                    'evidence': {'nav_rows': [FRIDAY], 'date_confirmation': '用户确认'},
                },
            ],
        }
        self.storage.import_nav_baselines(doc, apply=True)

        with patch('fund_analysis.web.storage.datetime', Clock):
            # 11-02 晚间收到 016702 的 10-30 新净值（首次收到日 = 11-02），因基准待确认暂未核对
            self.storage.save_fund_market_snapshot(
                market_data('016702', nav_date='2026-10-30', latest_nav=2.04, daily_return_pct=2.0)
            )

            # 推进到 11-03 20:00 北京时间
            Clock.instant = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)

            # 先查一次：跨过零点后，016702 依然计入全账户 basis_pending_count；018036 今日无需披露不计入 expected_count
            metadata = self.storage.get_all_fund_metadata()
            qdii_meta = dict(metadata['016702'])
            metadata['017731'] = {**qdii_meta, 'code': '017731', 'name': '海外零收益QDII'}
            metadata['018036'] = {**qdii_meta, 'code': '018036', 'name': '海外已最新QDII'}
            payload_before = build_holdings_api_payload(
                self.storage.get_valuation_holdings(),
                self.storage.get_fund_market_snapshots_by_code(),
                today=date(2026, 11, 3),
                as_of=datetime(2026, 11, 3, 20, 0, tzinfo=Clock.now().tzinfo),
                metadata_by_code=metadata,
                nav_updates=self.storage.get_fund_nav_updates(date(2026, 11, 3)),
                retroactive_verifications=self.storage.get_retroactive_verifications(date(2026, 11, 3)),
            )
            self.assertEqual(payload_before['summary']['today']['basis_pending_count'], 1)
            # 009860(境内待披11-03) + 016702(QDII待披11-02) + 017731(QDII待披11-02) = 3；018036 已至 11-02 不计入今日应披露
            self.assertEqual(payload_before['summary']['today']['nav_updates']['expected_count'], 3)
            self.assertEqual(payload_before['summary']['today']['nav_updates']['awaiting_count'], 3)

            # 11-03 晚间：017731 收到 11-02 净值且涨幅恰好为 0；016702 补确认 10-29 基准并补核对出 10-30 收益 (+20.00)
            b_017731 = next(b for b in self.storage.get_nav_baselines() if b['code'] == '017731')
            self.assertIsNone(self.storage.apply_nav_history(b_017731['id'], [FRIDAY, nav('2026-11-02', '2', '0')]))

            doc_confirm = {
                'expected_holdings_sha256': self.storage.holdings_fingerprint(self.storage.get_all_holdings()),
                'items': [{
                    'code': '016702', 'name': '海外待补核对QDII', 'amount': '1000.00', 'holding_profit': '0.00',
                    'snapshot_date': '2026-11-03', 'nav_date': '2026-10-29', 'nav': '2', 'source': '补确认',
                    'evidence': {'nav_rows': [nav('2026-10-29', '2')], 'date_confirmation': '补确认'},
                }],
            }
            self.storage.import_nav_baselines(doc_confirm, apply=True)
            b_016702 = next(b for b in self.storage.get_nav_baselines() if b['code'] == '016702')
            self.assertIsNone(self.storage.apply_nav_history(
                b_016702['id'], [nav('2026-10-29', '2'), nav('2026-10-30', '2.04', '2')]
            ))

            payload_after = build_holdings_api_payload(
                self.storage.get_valuation_holdings(),
                self.storage.get_fund_market_snapshots_by_code(),
                today=date(2026, 11, 3),
                as_of=datetime(2026, 11, 3, 20, 0, tzinfo=Clock.now().tzinfo),
                metadata_by_code=metadata,
                nav_updates=self.storage.get_fund_nav_updates(date(2026, 11, 3)),
                retroactive_verifications=self.storage.get_retroactive_verifications(date(2026, 11, 3)),
            )
            nu = payload_after['summary']['today']['nav_updates']
            # 今日新收仅 017731 的 11-02 零收益：profit 必须为 0.0 而非 None，且不被 016702 的历史补核对(+20)污染
            self.assertEqual(nu['profit'], 0.0)
            self.assertEqual(nu['count'], 1)
            self.assertEqual(nu['received_count'], 1)
            self.assertEqual(nu['by_nav_date'], [{
                'nav_date': '2026-11-02', 'received_count': 1, 'verified_count': 1,
                'pending_count': 0, 'profit': 0.0,
            }])
            self.assertEqual(payload_after['summary']['today']['basis_pending_count'], 0)
            # 016702 的跨日补核对进入 retroactive_verifications
            retro = payload_after['summary']['today']['retroactive_verifications']
            self.assertEqual(len(retro), 1)
            self.assertEqual(retro[0]['code'], '016702')
            self.assertEqual(retro[0]['nav_date'], '2026-10-30')
            self.assertEqual(retro[0]['first_seen_date'], '2026-11-02')
            self.assertEqual(retro[0]['profit'], 20.0)

            # 跨到 11-04 后重复刷新同一批历史，holding_nav_daily.updated_at 保持 11-03，不会在 11-04 重复冒出补核对
            Clock.instant = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
            self.assertIsNone(self.storage.apply_nav_history(
                b_016702['id'], [nav('2026-10-29', '2'), nav('2026-10-30', '2.04', '2')]
            ))
            self.assertEqual(self.storage.get_retroactive_verifications(date(2026, 11, 4)), [])

    def test_zero_return_is_recorded_and_missing_intermediate_nav_blocks(self):
        self.apply([FRIDAY, nav('2026-11-02', '2', '0')])
        self.assertEqual(self.rows()[0]['daily_profit'], '0.00')
        self.assertEqual(self.apply([FRIDAY, TUESDAY]), 'nav_return_mismatch')

    def test_missing_intermediate_nav_with_blank_return_rejects_and_keeps_daily_sum(self):
        self.assertIsNone(self.apply([FRIDAY, MONDAY, TUESDAY]))
        before_rows = self.rows()
        self.assertEqual([(r['nav_date'], r['daily_profit']) for r in before_rows],
                         [('2026-11-02', '10.00'), ('2026-11-03', '10.00')])
        # 历史源漏掉周一且周二涨幅为空，必须拒绝覆盖，防止周一+10 与周二+20 叠加成+30
        gap_tuesday = dict(TUESDAY, JZZZL='')
        self.assertEqual(self.apply([FRIDAY, gap_tuesday]), 'history_gap_detected')
        after_rows = self.rows()
        # 基准标为 blocked 后 get_nav_daily_records 不返回，直接查库验证原日记录未被污染
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            db_rows = conn.execute(
                'SELECT nav_date, daily_profit, previous_nav_date FROM holding_nav_daily ORDER BY nav_date'
            ).fetchall()
        self.assertEqual(db_rows, [('2026-11-02', '10.00', '2026-10-30'), ('2026-11-03', '10.00', '2026-11-02')])
        self.assertEqual(self.storage.get_valuation_holdings()[0]['nav_tracking']['reason'], 'history_gap_detected')
        self.assertEqual(after_rows, [])
        # 后续历史恢复完整后自动恢复 ready，原日记录一致
        self.assertIsNone(self.apply([FRIDAY, MONDAY, TUESDAY]))
        self.assertEqual([(r['nav_date'], r['daily_profit']) for r in self.rows()],
                         [('2026-11-02', '10.00'), ('2026-11-03', '10.00')])

    def test_partial_theme_edit_preserves_background_nav_update_and_detects_financial_conflict(self):
        with patch.dict(os.environ, {'FUND_ANALYSIS_WRITE_HOSTS': 'testserver'}):
            app = create_app(db_path=self.path)
            with TestClient(app) as client:
                initial_row = client.get('/api/holdings').json()['rows'][0]
                stale_updated_at = initial_row['holding_updated_at']
                self.assertEqual(initial_row['amount'], 1000)
                # 模拟抽屉打开期间定时采集把金额从 1000 推进到 1020
                self.assertIsNone(self.apply([FRIDAY, MONDAY, TUESDAY]))
                # 1) 只改主题：仅提交变动字段，不应把金额覆盖回 1000 或作废基准
                resp = client.put(f'/api/holdings/{self.id}', json={'theme': '银行'})
                self.assertEqual(resp.status_code, 200)
                after_theme = client.get('/api/holdings').json()['rows'][0]
                self.assertEqual(after_theme['theme'], '银行')
                self.assertEqual(after_theme['amount'], 1020)
                self.assertEqual(after_theme['amount_nav_date'], '2026-11-03')
                self.assertEqual(after_theme['nav_tracking']['status'], 'ready')
                # 2) 显式改金额但携带旧版本时间戳：应返回 409 冲突且不覆盖新净值
                conflict = client.put(
                    f'/api/holdings/{self.id}',
                    json={'amount': 1500, 'amount_nav_date': None, 'expected_updated_at': stale_updated_at},
                )
                self.assertEqual(conflict.status_code, 409)
                after_conflict = client.get('/api/holdings').json()['rows'][0]
                self.assertEqual(after_conflict['amount'], 1020)
                self.assertEqual(after_conflict['nav_tracking']['status'], 'ready')
                # 3) 携带最新时间戳显式改金额：成功写入并按契约作废活跃基准
                ok = client.put(
                    f'/api/holdings/{self.id}',
                    json={'amount': 1500, 'amount_nav_date': None, 'expected_updated_at': after_conflict['holding_updated_at']},
                )
                self.assertEqual(ok.status_code, 200)
                after_ok = client.get('/api/holdings').json()['rows'][0]
                self.assertEqual(after_ok['amount'], 1500)
                self.assertIsNone(after_ok['nav_tracking'])

    def test_repeated_nav_history_preserves_version_for_financial_edit(self):
        self.assertIsNone(self.apply())
        app = create_app(storage=self.storage, write_origin_hosts=['testserver'])
        with TestClient(app) as client:
            initial = client.get('/api/holdings').json()['rows'][0]
            self.assertIsNone(self.apply())
            collected = client.get('/api/holdings').json()['rows'][0]
            self.assertEqual(collected['holding_updated_at'], initial['holding_updated_at'])

            response = client.put(
                f'/api/holdings/{self.id}',
                json={'cost': 1111, 'expected_updated_at': initial['holding_updated_at']},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.storage.get_holding(self.id)['cost'], 1111)

    def test_failed_revision_preserves_previous_daily_records(self):
        self.apply()
        before = self.rows()
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TRIGGER reject_revision BEFORE UPDATE OF amount ON holdings BEGIN SELECT RAISE(ABORT, 'revision failed'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.apply([FRIDAY, nav('2026-11-02', '2.03', '1.5'), nav('2026-11-03', '2.05', '0.99')])
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.storage.get_all_holdings()[0]['amount'], 1020)

    def test_round_half_up_and_no_compounded_rounded_returns(self):
        self.assertEqual(money(number('1.005')), '1.01')
        self.assertEqual(money(number('-1.005')), '-1.01')
        base = dict(self.baseline, amount='1000', nav='3')
        updates, reason = calculate_nav_updates(base, [nav('2026-10-30', '3'), nav('2026-11-02', '3.0001', '0'), nav('2026-11-03', '3.0002', '0')])
        self.assertIsNone(reason)
        self.assertEqual(updates[-1]['amount'], '1000.07')
        self.assertEqual(updates[-1]['daily_profit'], '0.03')


class UnitNavProviderTest(unittest.TestCase):
    def test_pagination_keeps_unit_nav_and_raw_distribution(self):
        missing_rate = dict(MONDAY, JZZZL='')
        batches = [{'ErrCode': 0, 'TotalCount': 2, 'Data': {'LSJZList': [missing_rate]}},
                   {'ErrCode': 0, 'TotalCount': 2, 'Data': {'LSJZList': [FRIDAY]}}]
        provider = EastmoneyFundDataProvider(json_getter=lambda url, params: batches[int(params['pageIndex']) - 1])
        rows = provider.fetch_unit_nav_history('009860', '2026-10-30', '2026-11-03')
        self.assertEqual(rows, [FRIDAY, missing_rate])

    def test_incomplete_or_out_of_range_history_is_rejected(self):
        for batch in ({'ErrCode': 0, 'TotalCount': 1, 'Data': {'LSJZList': []}},
                      {'ErrCode': 1, 'TotalCount': 0, 'Data': {'LSJZList': []}},
                      {'ErrCode': 0, 'TotalCount': 1, 'Data': {'LSJZList': [FRIDAY]}}):
            provider = EastmoneyFundDataProvider(json_getter=lambda url, params: batch)
            with self.assertRaises(FundDataFetchError):
                provider.fetch_unit_nav_history('009860', '2026-11-02', '2026-11-03')
