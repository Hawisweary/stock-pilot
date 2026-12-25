"""
数据库 schema 版本迁移
"""
from __future__ import annotations

import sqlite3

CURRENT_SCHEMA_VERSION = 57

MIGRATIONS: list[tuple[int, str]] = [
    (2, """
        ALTER TABLE factor_scores ADD COLUMN momentum_score REAL;
    """),
    (3, """
        ALTER TABLE stocks ADD COLUMN industry_sw TEXT DEFAULT '';
        CREATE TABLE IF NOT EXISTS factor_weights (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            weight_quality REAL NOT NULL DEFAULT 0.30,
            weight_growth REAL NOT NULL DEFAULT 0.25,
            weight_value REAL NOT NULL DEFAULT 0.20,
            weight_momentum REAL NOT NULL DEFAULT 0.10,
            weight_risk REAL NOT NULL DEFAULT 0.15
        );
        INSERT OR IGNORE INTO factor_weights (id) VALUES (1);
    """),
    (4, """
        CREATE TABLE IF NOT EXISTS valuation_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            as_of_date TEXT NOT NULL,
            pe_ttm REAL,
            pb REAL,
            market_cap REAL,
            dividend_yield REAL,
            source TEXT DEFAULT 'tencent',
            UNIQUE(stock_id, as_of_date)
        );
        CREATE INDEX IF NOT EXISTS idx_valuation_stock ON valuation_snapshots(stock_id, as_of_date DESC);
    """),
    (5, """
        CREATE TABLE IF NOT EXISTS trend_alerts_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            data_hash TEXT NOT NULL,
            alerts_json TEXT NOT NULL DEFAULT '[]',
            source TEXT DEFAULT 'rules',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(stock_id, data_hash)
        );
        CREATE TABLE IF NOT EXISTS industry_aliases (
            raw_name TEXT PRIMARY KEY,
            industry_sw TEXT NOT NULL
        );
        ALTER TABLE ai_analyses ADD COLUMN input_hash TEXT DEFAULT '';
    """),
    (6, """
        CREATE TABLE IF NOT EXISTS fetch_jobs (
            stock_id INTEGER PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'pending',
            running INTEGER NOT NULL DEFAULT 0,
            quotes INTEGER DEFAULT 0,
            financials INTEGER DEFAULT 0,
            indicators INTEGER DEFAULT 0,
            errors_json TEXT DEFAULT '[]',
            error TEXT DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS report_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            title TEXT NOT NULL DEFAULT '',
            file_name TEXT NOT NULL DEFAULT '',
            file_path TEXT NOT NULL,
            content_hash TEXT NOT NULL DEFAULT '',
            extracted_text TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_report_docs_stock ON report_documents(stock_id);
        CREATE TABLE IF NOT EXISTS report_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES report_documents(id),
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            UNIQUE(document_id, chunk_index)
        );
    """),
    (7, """
        CREATE VIRTUAL TABLE IF NOT EXISTS report_chunks_fts USING fts5(
            chunk_id UNINDEXED,
            document_id UNINDEXED,
            stock_id UNINDEXED,
            content,
            tokenize='unicode61'
        );
    """),
    (8, """
        CREATE TABLE IF NOT EXISTS comprehensive_scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL,
            calc_date TEXT NOT NULL,
            fundamental_score REAL,
            technical_score REAL,
            sentiment_score REAL,
            composite_score REAL,
            breakdown_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            capital_score REAL,
            policy_score REAL,
            mood_score REAL,
            val_score REAL,
            debate_locked INTEGER DEFAULT 0,
            risk_score REAL,
            max_drawdown_60d REAL,
            volatility_20d REAL,
            UNIQUE(stock_id, calc_date)
        );
        CREATE INDEX IF NOT EXISTS idx_comp_scores_stock_date
            ON comprehensive_scores(stock_id, calc_date DESC);
    """),
    (9, """
        CREATE TABLE IF NOT EXISTS portfolios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            initial_cash REAL NOT NULL DEFAULT 100000,
            cash REAL NOT NULL DEFAULT 100000,
            created_at TEXT NOT NULL DEFAULT (date('now'))
        );
        CREATE TABLE IF NOT EXISTS portfolio_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            portfolio_id INTEGER NOT NULL,
            stock_id INTEGER NOT NULL,
            shares INTEGER NOT NULL DEFAULT 0,
            avg_cost REAL NOT NULL DEFAULT 0,
            buy_date TEXT,
            UNIQUE(portfolio_id, stock_id)
        );
        CREATE TABLE IF NOT EXISTS portfolio_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            portfolio_id INTEGER NOT NULL,
            stock_id INTEGER NOT NULL,
            shares INTEGER NOT NULL,
            avg_cost REAL NOT NULL,
            buy_date TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_portfolio_lots_pf ON portfolio_lots(portfolio_id, stock_id);
        CREATE TABLE IF NOT EXISTS trade_journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            portfolio_id INTEGER NOT NULL,
            stock_id INTEGER,
            action TEXT NOT NULL,
            shares INTEGER NOT NULL DEFAULT 0,
            price REAL NOT NULL DEFAULT 0,
            trade_date TEXT NOT NULL,
            code TEXT,
            name TEXT,
            commission REAL DEFAULT 0,
            tax REAL DEFAULT 0,
            cash_delta REAL DEFAULT 0,
            reason TEXT DEFAULT '',
            strategy TEXT DEFAULT '',
            notes TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_trade_journal_pf ON trade_journal(portfolio_id, trade_date DESC);
        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            portfolio_id INTEGER NOT NULL,
            snapshot_date TEXT NOT NULL,
            total_value REAL NOT NULL,
            PRIMARY KEY (portfolio_id, snapshot_date)
        );
    """),
    (10, """
        ALTER TABLE portfolios ADD COLUMN owner_id TEXT DEFAULT 'default';
        ALTER TABLE portfolios ADD COLUMN rebalance_schedule TEXT DEFAULT 'none';
        ALTER TABLE portfolios ADD COLUMN last_rebalance_date TEXT;
        ALTER TABLE portfolios ADD COLUMN max_weight_pct REAL DEFAULT 30;
        ALTER TABLE portfolios ADD COLUMN min_cash_pct REAL DEFAULT 5;
        ALTER TABLE portfolios ADD COLUMN default_strategy TEXT DEFAULT 'composite';
        ALTER TABLE portfolios ADD COLUMN default_top_n INTEGER DEFAULT 5;
        ALTER TABLE portfolios ADD COLUMN default_min_score REAL DEFAULT 50;
        ALTER TABLE portfolios ADD COLUMN default_pos_style TEXT DEFAULT 'equal';
    """),
    (11, """
        CREATE TABLE IF NOT EXISTS ml_predictions (
            stock_id INTEGER NOT NULL,
            pred_date TEXT NOT NULL,
            score REAL NOT NULL,
            model_version TEXT NOT NULL DEFAULT 'v0',
            PRIMARY KEY (stock_id, pred_date, model_version)
        );
        CREATE TABLE IF NOT EXISTS job_runs (
            id TEXT PRIMARY KEY,
            job_type TEXT NOT NULL,
            payload_json TEXT,
            status TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            created_at TEXT,
            started_at TEXT,
            finished_at TEXT
        );
    """),
    (12, """
        ALTER TABLE financial_indicators ADD COLUMN interest_coverage_ratio REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN peg_ratio REAL;
    """),
    (13, """
        ALTER TABLE valuation_snapshots ADD COLUMN ps_ratio REAL;
    """),
    (14, """
        CREATE TABLE IF NOT EXISTS debate_v2 (
            stock_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            original_score REAL,
            adjusted_score REAL,
            debate_json TEXT,
            PRIMARY KEY (stock_id, date)
        );
        CREATE INDEX IF NOT EXISTS idx_debate_v2_stock ON debate_v2(stock_id, date DESC);
    """),
    (15, """
        CREATE TABLE IF NOT EXISTS score_gap_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            target_date TEXT NOT NULL,
            alert_key TEXT,
            mode TEXT,
            job_id TEXT,
            active_stocks_count INTEGER,
            stock_scope_json TEXT,
            sync_rate_all_before REAL,
            sync_rate_required_before REAL,
            sync_rate_all_after REAL,
            sync_rate_required_after REAL,
            gap_summary_json TEXT,
            actions_json TEXT,
            alert_detail_json TEXT,
            filled_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            duration_ms INTEGER,
            triggered_by TEXT DEFAULT 'api',
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_gap_log_date ON score_gap_log(target_date, created_at);
        CREATE INDEX IF NOT EXISTS idx_gap_log_alert ON score_gap_log(alert_key, event_type, created_at);
    """),
    (16, """
        ALTER TABLE debate_v2 ADD COLUMN input_hash TEXT;
        CREATE INDEX IF NOT EXISTS idx_debate_v2_input_hash ON debate_v2(stock_id, date, input_hash);
        CREATE TABLE IF NOT EXISTS debate_batch_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            job_id TEXT,
            mode TEXT,
            calc_date TEXT,
            target_date TEXT,
            total INTEGER,
            to_run INTEGER,
            llm_count INTEGER,
            light_count INTEGER,
            skipped INTEGER,
            completed INTEGER,
            error_count INTEGER,
            batch_retry_passes INTEGER DEFAULT 0,
            concurrency INTEGER,
            tier_counts_json TEXT,
            skip_reasons_json TEXT,
            duration_ms INTEGER,
            triggered_by TEXT DEFAULT 'api',
            detail_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_debate_batch_log_job ON debate_batch_log(job_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_debate_batch_log_date ON debate_batch_log(target_date, created_at);
    """),
    (17, """
        CREATE TABLE IF NOT EXISTS stock_lifecycle (
            stock_id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            list_date TEXT,
            delist_date TEXT,
            source TEXT DEFAULT 'stocks',
            updated_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_lifecycle_list ON stock_lifecycle(list_date);
        CREATE INDEX IF NOT EXISTS idx_lifecycle_delist ON stock_lifecycle(delist_date);
        CREATE TABLE IF NOT EXISTS financial_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL,
            period_end_date TEXT NOT NULL,
            report_type TEXT DEFAULT 'annual',
            disclosure_date TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'conservative+45',
            UNIQUE(stock_id, period_end_date, report_type)
        );
        CREATE INDEX IF NOT EXISTS idx_fin_cal_stock ON financial_calendar(stock_id, period_end_date);
        CREATE INDEX IF NOT EXISTS idx_fin_cal_disc ON financial_calendar(stock_id, disclosure_date);
        CREATE TABLE IF NOT EXISTS factor_values_wide (
            stock_id INTEGER NOT NULL,
            calc_date TEXT NOT NULL,
            f001 REAL, f002 REAL, f003 REAL, f004 REAL, f005 REAL,
            f006 REAL, f007 REAL, f008 REAL, f009 REAL, f010 REAL,
            f011 REAL, f012 REAL, f013 REAL, f014 REAL, f015 REAL,
            quality_flags TEXT DEFAULT '{}',
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, calc_date)
        );
        CREATE INDEX IF NOT EXISTS idx_fvw_date ON factor_values_wide(calc_date);
        CREATE INDEX IF NOT EXISTS idx_fvw_stock ON factor_values_wide(stock_id, calc_date DESC);
    """),
    (18, """
        CREATE TABLE IF NOT EXISTS factor_combinations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            factor_ids_json TEXT NOT NULL,
            weight_method TEXT NOT NULL DEFAULT 'equal',
            weights_json TEXT,
            output_factor_id TEXT,
            formula_json TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_factor_combos_out ON factor_combinations(output_factor_id);
    """),
    (19, """
        CREATE TABLE IF NOT EXISTS factor_compute_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mode TEXT NOT NULL,
            target_date TEXT,
            stocks_touched INTEGER DEFAULT 0,
            cells_written INTEGER DEFAULT 0,
            duration_ms INTEGER,
            detail_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_factor_compute_log_created ON factor_compute_log(created_at DESC);
    """),
    (20, """
        CREATE TABLE IF NOT EXISTS factor_expressions (
            factor_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            formula TEXT NOT NULL,
            kind TEXT DEFAULT 'timeseries',
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS factor_gp_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT,
            status TEXT DEFAULT 'pending',
            population INTEGER,
            generations INTEGER,
            candidates_json TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS factor_metrics_cache (
            cache_key TEXT PRIMARY KEY,
            calc_date TEXT NOT NULL,
            benchmark_mode TEXT NOT NULL,
            stock_count INTEGER DEFAULT 0,
            updated_at TEXT DEFAULT (datetime('now'))
        );
    """),
    (21, """
        -- data_fetch_log.source 标记抓取数据源
    """),
    (22, """
        CREATE TABLE IF NOT EXISTS stock_ex_rights (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            ex_date TEXT NOT NULL,
            cash_div REAL DEFAULT 0,
            bonus_ratio REAL DEFAULT 0,
            transfer_ratio REAL DEFAULT 0,
            plan_notice_date TEXT DEFAULT '',
            source TEXT DEFAULT 'eastmoney',
            UNIQUE(stock_id, ex_date)
        );
        CREATE INDEX IF NOT EXISTS idx_ex_rights_stock ON stock_ex_rights(stock_id, ex_date);
        CREATE TABLE IF NOT EXISTS stock_announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            title TEXT NOT NULL,
            ann_type TEXT DEFAULT '',
            pub_date TEXT NOT NULL,
            url TEXT DEFAULT '',
            pdf_url TEXT DEFAULT '',
            source TEXT DEFAULT 'eastmoney',
            art_code TEXT DEFAULT '',
            UNIQUE(stock_id, art_code)
        );
        CREATE INDEX IF NOT EXISTS idx_ann_stock_date ON stock_announcements(stock_id, pub_date DESC);
    """),
    (23, """
        ALTER TABLE stocks ADD COLUMN industry_sw2 TEXT DEFAULT '';
        ALTER TABLE financial_reports ADD COLUMN accounts_receivable REAL;
        CREATE TABLE IF NOT EXISTS stock_fund_flow_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            trade_date TEXT NOT NULL,
            main_net_inflow REAL,
            super_large_inflow REAL,
            main_net_5d REAL,
            source TEXT DEFAULT 'eastmoney',
            UNIQUE(stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_fund_flow_stock ON stock_fund_flow_daily(stock_id, trade_date DESC);
        CREATE TABLE IF NOT EXISTS sector_fund_flow_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sector_code TEXT NOT NULL,
            sector_name TEXT NOT NULL DEFAULT '',
            trade_date TEXT NOT NULL,
            net_inflow REAL,
            net_inflow_pct REAL,
            change_pct REAL,
            rs_csi300_20d REAL,
            source TEXT DEFAULT 'eastmoney',
            UNIQUE(sector_code, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_sector_flow_date ON sector_fund_flow_daily(trade_date DESC);
        CREATE TABLE IF NOT EXISTS stock_v5_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            calc_date TEXT NOT NULL,
            revenue_yoy_q REAL,
            profit_yoy_q REAL,
            growth_qoq_delta REAL,
            cfo_np REAL,
            accrual_ratio REAL,
            cfo_yoy REAL,
            debt_ratio REAL,
            debt_vs_industry REAL,
            quality_tier INTEGER,
            growth_tier INTEGER,
            source TEXT DEFAULT 'computed',
            UNIQUE(stock_id, calc_date)
        );
        CREATE INDEX IF NOT EXISTS idx_v5_metrics_stock ON stock_v5_metrics(stock_id, calc_date DESC);
    """),
    (24, """
        CREATE TABLE IF NOT EXISTS stock_eps_forecast (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            as_of_date TEXT NOT NULL,
            eps_fy1 REAL,
            eps_fy2 REAL,
            eps_fy1_year INTEGER,
            eps_fy2_year INTEGER,
            analyst_count INTEGER,
            rating_buy INTEGER,
            industry_board TEXT DEFAULT '',
            revision_3m_pct REAL,
            source TEXT DEFAULT 'eastmoney',
            UNIQUE(stock_id, as_of_date)
        );
        CREATE INDEX IF NOT EXISTS idx_eps_forecast_stock ON stock_eps_forecast(stock_id, as_of_date DESC);
        CREATE TABLE IF NOT EXISTS industry_eps_revision_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            industry_sw2 TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            revision_3m_pct REAL,
            stock_count INTEGER DEFAULT 0,
            tier INTEGER,
            source TEXT DEFAULT 'computed',
            UNIQUE(industry_sw2, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_ind_eps_rev_date ON industry_eps_revision_daily(trade_date DESC);
        CREATE TABLE IF NOT EXISTS risk_flags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            flag_date TEXT NOT NULL,
            flag_type TEXT NOT NULL,
            severity TEXT DEFAULT 'high',
            detail TEXT DEFAULT '',
            source TEXT DEFAULT 'computed',
            UNIQUE(stock_id, flag_date, flag_type)
        );
        CREATE INDEX IF NOT EXISTS idx_risk_flags_stock ON risk_flags(stock_id, flag_date DESC);
        ALTER TABLE stock_announcements ADD COLUMN event_type TEXT DEFAULT '';
    """),
    (25, """
        CREATE TABLE IF NOT EXISTS policy_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pub_date TEXT NOT NULL,
            title TEXT NOT NULL,
            level INTEGER NOT NULL DEFAULT 0,
            industries_json TEXT DEFAULT '[]',
            source TEXT DEFAULT 'announcement',
            UNIQUE(pub_date, title)
        );
        CREATE INDEX IF NOT EXISTS idx_policy_events_date ON policy_events(pub_date DESC);
        CREATE TABLE IF NOT EXISTS policy_industry_response (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL REFERENCES policy_events(id),
            industry_sw2 TEXT NOT NULL,
            excess_return_20d REAL,
            coef REAL,
            UNIQUE(event_id, industry_sw2)
        );
        CREATE INDEX IF NOT EXISTS idx_policy_resp_event ON policy_industry_response(event_id);
        CREATE TABLE IF NOT EXISTS stock_mood_v5_daily (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER NOT NULL REFERENCES stocks(id),
            calc_date TEXT NOT NULL,
            mood_raw REAL,
            mood_tier INTEGER,
            turnover_pct REAL,
            news_heat REAL,
            main_net_5d REAL,
            capital_tier INTEGER,
            flipped INTEGER DEFAULT 0,
            source TEXT DEFAULT 'proxy_v5',
            UNIQUE(stock_id, calc_date)
        );
        CREATE INDEX IF NOT EXISTS idx_mood_v5_stock ON stock_mood_v5_daily(stock_id, calc_date DESC);
    """),
    (26, """
        ALTER TABLE comprehensive_scores ADD COLUMN quality_score REAL;
        ALTER TABLE comprehensive_scores ADD COLUMN industry_score REAL;
        ALTER TABLE comprehensive_scores ADD COLUMN market_env_score REAL;
        ALTER TABLE comprehensive_scores ADD COLUMN composite_v5 REAL;
        ALTER TABLE comprehensive_scores ADD COLUMN veto_status TEXT DEFAULT 'ok';
        ALTER TABLE comprehensive_scores ADD COLUMN v5_breakdown_json TEXT DEFAULT '{}';
    """),
    (27, """
        CREATE TABLE IF NOT EXISTS event_title_cache (
            title_key TEXT PRIMARY KEY,
            event_type TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'llm',
            hit_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_event_title_cache_updated
            ON event_title_cache(updated_at DESC);
    """),
    (28, """
        CREATE TABLE IF NOT EXISTS lhb_daily (
            stock_id INTEGER NOT NULL,
            trade_date TEXT NOT NULL,
            code TEXT NOT NULL,
            net_buy REAL,
            buy_amount REAL,
            sell_amount REAL,
            deal_amount REAL,
            change_pct REAL,
            turnover_pct REAL,
            reason TEXT DEFAULT '',
            source TEXT DEFAULT 'eastmoney',
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_lhb_daily_date ON lhb_daily(trade_date DESC);
    """),
    (29, """
        CREATE TABLE IF NOT EXISTS lhb_market_daily (
            trade_date TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT,
            close REAL,
            net_buy REAL,
            buy_amount REAL,
            sell_amount REAL,
            deal_amount REAL,
            change_pct REAL,
            turnover_pct REAL,
            reason TEXT DEFAULT '',
            source TEXT DEFAULT 'eastmoney',
            synced_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (trade_date, code)
        );
        CREATE INDEX IF NOT EXISTS idx_lhb_market_daily_date ON lhb_market_daily(trade_date DESC);
    """),
    (30, """
        CREATE TABLE IF NOT EXISTS fetch_step_status (
            stock_id INTEGER NOT NULL,
            step TEXT NOT NULL,
            status TEXT NOT NULL,
            message TEXT DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, step)
        );
        CREATE INDEX IF NOT EXISTS idx_fetch_step_status_stock ON fetch_step_status(stock_id);
    """),
    (31, """
        ALTER TABLE portfolios ADD COLUMN default_combination_id INTEGER;
        ALTER TABLE portfolios ADD COLUMN default_lookback INTEGER DEFAULT 20;
    """),
    (32, """
        ALTER TABLE portfolios ADD COLUMN default_sector_window INTEGER DEFAULT 5;
        ALTER TABLE portfolios ADD COLUMN default_per_sector INTEGER DEFAULT 2;
    """),
    (33, """
        ALTER TABLE portfolio_positions ADD COLUMN turtle_stop_price REAL;
    """),
    (34, """
        DROP VIEW IF EXISTS v_stock_scores;
        CREATE VIEW v_stock_scores AS
        SELECT
            s.id          AS stock_id,
            s.code,
            s.name,
            s.market,
            s.sector,
            s.industry,
            s.industry_sw,
            s.is_active,
            cs.calc_date,
            cs.composite_v5                AS score,
            cs.veto_status,
            cs.v5_breakdown_json           AS breakdown_json,
            cs.fundamental_score,
            cs.technical_score,
            cs.sentiment_score,
            cs.capital_score,
            cs.policy_score,
            cs.mood_score,
            cs.val_score,
            cs.quality_score,
            cs.industry_score,
            cs.market_env_score
        FROM stocks s
        LEFT JOIN (
            SELECT cs2.*
            FROM comprehensive_scores cs2
            INNER JOIN (
                SELECT stock_id, MAX(calc_date) AS md
                FROM comprehensive_scores
                GROUP BY stock_id
            ) t ON cs2.stock_id = t.stock_id AND cs2.calc_date = t.md
        ) cs ON s.id = cs.stock_id
        WHERE s.is_active = 1;
    """),
    (35, """
        CREATE TABLE IF NOT EXISTS score_change_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id    INTEGER NOT NULL,
            calc_date   TEXT    NOT NULL,
            old_score   REAL,
            new_score   REAL    NOT NULL,
            delta       REAL    NOT NULL,
            old_veto    TEXT,
            new_veto    TEXT,
            veto_changed INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT    NOT NULL DEFAULT (datetime('now')),
            UNIQUE(stock_id, calc_date),
            FOREIGN KEY(stock_id) REFERENCES stocks(id)
        );
        CREATE INDEX IF NOT EXISTS idx_scl_stock ON score_change_log(stock_id, calc_date DESC);
        CREATE INDEX IF NOT EXISTS idx_scl_delta ON score_change_log(ABS(delta) DESC);
        CREATE INDEX IF NOT EXISTS idx_scl_created ON score_change_log(created_at DESC);
    """),
    (36, """
        CREATE TABLE IF NOT EXISTS stock_score_profiles (
            stock_id       INTEGER NOT NULL,
            calc_date      TEXT    NOT NULL,
            profile        TEXT    NOT NULL CHECK(profile IN ('momentum','dividend')),
            score          REAL    NOT NULL,
            breakdown_json TEXT,
            PRIMARY KEY (stock_id, calc_date, profile),
            FOREIGN KEY(stock_id) REFERENCES stocks(id)
        );
        CREATE INDEX IF NOT EXISTS idx_ssp_stock ON stock_score_profiles(stock_id, profile, calc_date DESC);
        CREATE INDEX IF NOT EXISTS idx_ssp_profile ON stock_score_profiles(profile, calc_date DESC);
    """),
    (37, """
        -- 影子表：每只股票只存最新行的 id
        CREATE TABLE IF NOT EXISTS comprehensive_scores_latest (
            stock_id INTEGER PRIMARY KEY,
            cs_id    INTEGER NOT NULL
        );

        -- 初始化：填入历史数据中每只股票 calc_date 最大的那行
        INSERT OR REPLACE INTO comprehensive_scores_latest (stock_id, cs_id)
        SELECT cs.stock_id, cs.id
        FROM comprehensive_scores cs
        INNER JOIN (
            SELECT stock_id, MAX(calc_date) AS md
            FROM comprehensive_scores
            GROUP BY stock_id
        ) t ON cs.stock_id = t.stock_id AND cs.calc_date = t.md;

        -- INSERT 触发器：新行 calc_date >= 当前最新时才替换
        CREATE TRIGGER IF NOT EXISTS trg_cs_latest_insert
        AFTER INSERT ON comprehensive_scores
        BEGIN
            INSERT INTO comprehensive_scores_latest (stock_id, cs_id)
            VALUES (NEW.stock_id, NEW.id)
            ON CONFLICT(stock_id) DO UPDATE SET cs_id = NEW.id
            WHERE NEW.calc_date >= (
                SELECT calc_date FROM comprehensive_scores WHERE id = excluded.cs_id
            );
        END;

        -- UPDATE 触发器：calc_date 变化时重新比较
        CREATE TRIGGER IF NOT EXISTS trg_cs_latest_update
        AFTER UPDATE OF calc_date ON comprehensive_scores
        BEGIN
            INSERT INTO comprehensive_scores_latest (stock_id, cs_id)
            VALUES (NEW.stock_id, NEW.id)
            ON CONFLICT(stock_id) DO UPDATE SET cs_id = NEW.id
            WHERE NEW.calc_date >= (
                SELECT calc_date FROM comprehensive_scores WHERE id = excluded.cs_id
            );
        END;

        -- 重建视图：走影子表点查，不再 GROUP BY 全表
        DROP VIEW IF EXISTS v_stock_scores;
        CREATE VIEW v_stock_scores AS
        SELECT
            s.id          AS stock_id,
            s.code,
            s.name,
            s.market,
            s.sector,
            s.industry,
            s.industry_sw,
            s.is_active,
            cs.calc_date,
            cs.composite_v5                AS score,
            cs.veto_status,
            cs.v5_breakdown_json           AS breakdown_json,
            cs.fundamental_score,
            cs.technical_score,
            cs.sentiment_score,
            cs.capital_score,
            cs.policy_score,
            cs.mood_score,
            cs.val_score,
            cs.quality_score,
            cs.industry_score,
            cs.market_env_score
        FROM stocks s
        LEFT JOIN comprehensive_scores_latest l ON s.id = l.stock_id
        LEFT JOIN comprehensive_scores cs ON cs.id = l.cs_id
        WHERE s.is_active = 1;
    """),
    (38, """
        -- get_market_context() 里 SELECT MAX(trade_date) FROM stock_daily_quotes
        -- 在 180万行表上找不到可用索引(现有 idx_quotes_date 是 (stock_id, trade_date)
        -- 复合索引，对不带 stock_id 条件的 MAX 全局聚合用不上)，退化成全表扫描，
        -- 单次 ~0.3s。组合列表/盈亏摘要等按组合数循环调用时被放大成秒级延迟。
        CREATE INDEX IF NOT EXISTS idx_quotes_trade_date_only ON stock_daily_quotes(trade_date);
    """),
    (39, """
        ALTER TABLE stocks ADD COLUMN industry_sw3 TEXT DEFAULT '';
    """),
    (40, """
        ALTER TABLE stock_concept_boards ADD COLUMN source TEXT NOT NULL DEFAULT 'unknown';
    """),
    (41, """
        CREATE TABLE IF NOT EXISTS trade_calendar (
            cal_date TEXT PRIMARY KEY,
            is_open  INTEGER NOT NULL
        );
    """),
    (42, """
        CREATE TABLE IF NOT EXISTS stock_company_info (
            stock_id      INTEGER PRIMARY KEY,
            com_name      TEXT DEFAULT '',
            chairman      TEXT DEFAULT '',
            manager       TEXT DEFAULT '',
            secretary     TEXT DEFAULT '',
            reg_capital   REAL,
            setup_date    TEXT DEFAULT '',
            province      TEXT DEFAULT '',
            city          TEXT DEFAULT '',
            website       TEXT DEFAULT '',
            employees     INTEGER,
            main_business TEXT DEFAULT '',
            business_scope TEXT DEFAULT '',
            introduction  TEXT DEFAULT '',
            updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS stock_managers (
            stock_id   INTEGER NOT NULL,
            name       TEXT NOT NULL,
            lev        TEXT DEFAULT '',
            title      TEXT DEFAULT '',
            gender     TEXT DEFAULT '',
            edu        TEXT DEFAULT '',
            birthday   TEXT DEFAULT '',
            begin_date TEXT DEFAULT '',
            end_date   TEXT DEFAULT '',
            PRIMARY KEY (stock_id, name, title, begin_date)
        );
        CREATE INDEX IF NOT EXISTS idx_stock_managers_stock ON stock_managers(stock_id);
    """),
    (43, """
        ALTER TABLE valuation_snapshots ADD COLUMN pe REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN turnover_rate REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN turnover_rate_f REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN volume_ratio REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN dividend_yield_ttm REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN total_share REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN float_share REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN free_share REAL;
        ALTER TABLE valuation_snapshots ADD COLUMN limit_status INTEGER;
    """),
    (44, """
        ALTER TABLE financial_reports ADD COLUMN rd_exp REAL;
        ALTER TABLE financial_reports ADD COLUMN money_cap REAL;
        ALTER TABLE financial_reports ADD COLUMN inventories REAL;
        ALTER TABLE financial_reports ADD COLUMN goodwill REAL;
        ALTER TABLE financial_reports ADD COLUMN fix_assets REAL;
        CREATE TABLE IF NOT EXISTS hsgt_top10_daily (
            stock_id    INTEGER NOT NULL,
            trade_date  TEXT NOT NULL,
            market_type TEXT NOT NULL,
            name        TEXT DEFAULT '',
            close       REAL,
            change      REAL,
            rank        INTEGER,
            amount      REAL,
            net_amount  REAL,
            buy         REAL,
            sell        REAL,
            PRIMARY KEY (stock_id, trade_date, market_type)
        );
        CREATE INDEX IF NOT EXISTS idx_hsgt_top10_date ON hsgt_top10_daily(trade_date);
    """),
    (45, """
        CREATE TABLE IF NOT EXISTS earnings_forecast (
            stock_id        INTEGER NOT NULL,
            period_end_date TEXT NOT NULL,
            ann_date        TEXT DEFAULT '',
            type            TEXT DEFAULT '',
            p_change_min    REAL,
            p_change_max    REAL,
            net_profit_min  REAL,
            net_profit_max  REAL,
            last_parent_net REAL,
            summary         TEXT DEFAULT '',
            change_reason   TEXT DEFAULT '',
            PRIMARY KEY (stock_id, period_end_date)
        );
        CREATE TABLE IF NOT EXISTS earnings_express (
            stock_id        INTEGER NOT NULL,
            period_end_date TEXT NOT NULL,
            ann_date        TEXT DEFAULT '',
            revenue         REAL,
            operate_profit  REAL,
            n_income        REAL,
            total_assets    REAL,
            diluted_eps     REAL,
            diluted_roe     REAL,
            yoy_sales       REAL,
            yoy_dedu_np     REAL,
            perf_summary    TEXT DEFAULT '',
            PRIMARY KEY (stock_id, period_end_date)
        );
    """),
    (46, """
        CREATE TABLE IF NOT EXISTS stock_moneyflow_l2_daily (
            stock_id       INTEGER NOT NULL,
            trade_date     TEXT NOT NULL,
            buy_sm_amount  REAL,
            sell_sm_amount REAL,
            buy_md_amount  REAL,
            sell_md_amount REAL,
            buy_lg_amount  REAL,
            sell_lg_amount REAL,
            buy_elg_amount REAL,
            sell_elg_amount REAL,
            net_mf_amount  REAL,
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE TABLE IF NOT EXISTS stock_moneyflow_dc_daily (
            stock_id         INTEGER NOT NULL,
            trade_date       TEXT NOT NULL,
            net_amount       REAL,
            net_amount_rate  REAL,
            buy_elg_amount   REAL,
            buy_lg_amount    REAL,
            buy_md_amount    REAL,
            buy_sm_amount    REAL,
            PRIMARY KEY (stock_id, trade_date)
        );
    """),
    (47, """
        CREATE TABLE IF NOT EXISTS market_new_high_low_daily (
            trade_date TEXT PRIMARY KEY,
            close      REAL,
            high20     INTEGER,
            low20      INTEGER,
            high60     INTEGER,
            low60      INTEGER,
            high120    INTEGER,
            low120     INTEGER
        );
        CREATE TABLE IF NOT EXISTS stock_lhb_period_stats (
            stock_id       INTEGER NOT NULL,
            period         TEXT NOT NULL,
            updated_date   TEXT NOT NULL,
            last_lhb_date  TEXT DEFAULT '',
            close          REAL,
            change_pct     REAL,
            lhb_count      INTEGER,
            lhb_net_amount REAL,
            lhb_buy_amount REAL,
            lhb_sell_amount REAL,
            inst_buy_count  INTEGER,
            inst_sell_count INTEGER,
            inst_net_amount REAL,
            chg_1m REAL,
            chg_3m REAL,
            chg_6m REAL,
            chg_1y REAL,
            PRIMARY KEY (stock_id, period)
        );
        CREATE TABLE IF NOT EXISTS market_summary_daily (
            trade_date TEXT NOT NULL,
            exchange   TEXT NOT NULL,
            category   TEXT NOT NULL,
            count      INTEGER,
            turnover   REAL,
            total_mv   REAL,
            circ_mv    REAL,
            pe_avg     REAL,
            PRIMARY KEY (trade_date, exchange, category)
        );
    """),
    (48, """
        CREATE TABLE IF NOT EXISTS earnings_surprise_factor (
            stock_id        INTEGER NOT NULL,
            period_end_date TEXT NOT NULL,
            actual_source   TEXT NOT NULL,
            actual_growth   REAL,
            guided_growth   REAL,
            guided_ann_date TEXT DEFAULT '',
            actual_ann_date TEXT DEFAULT '',
            surprise_pct    REAL,
            tier            INTEGER,
            PRIMARY KEY (stock_id, period_end_date)
        );
        CREATE TABLE IF NOT EXISTS capital_resonance_daily (
            stock_id         INTEGER NOT NULL,
            trade_date       TEXT NOT NULL,
            l2_net_amount    REAL,
            lhb_net_buy      REAL,
            hsgt_net_amount  REAL,
            resonance_count  INTEGER,
            tier             INTEGER,
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_capital_resonance_date ON capital_resonance_daily(trade_date);
    """),
    (49, """
        -- factor_values 主键(stock_id,date,factor_id)无法服务按因子查询,
        -- MAX(date)/按因子取截面曾全表扫描4秒+(366MB表)
        CREATE INDEX IF NOT EXISTS idx_factor_values_fid_date ON factor_values(factor_id, date);
    """),
    (50, """
        -- Tushare 事件类 / 筹码类 / 融资融券数据
        CREATE TABLE IF NOT EXISTS stock_pledge_detail (
            stock_id        INTEGER NOT NULL,
            ann_date        TEXT NOT NULL,
            holder_name     TEXT DEFAULT '',
            pledge_amount   REAL,
            start_date      TEXT,
            end_date        TEXT,
            is_release      TEXT,
            release_date    TEXT,
            pledgor         TEXT,
            holding_amount  REAL,
            pledged_amount  REAL,
            p_total_ratio   REAL,
            h_total_ratio   REAL,
            is_buyback      TEXT,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, ann_date, holder_name, start_date)
        );
        CREATE INDEX IF NOT EXISTS idx_pledge_detail_stock ON stock_pledge_detail(stock_id, ann_date);

        CREATE TABLE IF NOT EXISTS stock_pledge_stat (
            stock_id        INTEGER NOT NULL,
            end_date        TEXT NOT NULL,
            pledge_count    INTEGER,
            unrest_pledge   REAL,
            rest_pledge     REAL,
            total_share     REAL,
            pledge_ratio    REAL,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, end_date)
        );

        CREATE TABLE IF NOT EXISTS stock_share_float (
            stock_id        INTEGER NOT NULL,
            ann_date        TEXT NOT NULL,
            float_date      TEXT NOT NULL,
            float_share     REAL,
            float_ratio     REAL,
            holder_name     TEXT DEFAULT '',
            share_type      TEXT,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, ann_date, float_date, holder_name, share_type)
        );
        CREATE INDEX IF NOT EXISTS idx_share_float_stock ON stock_share_float(stock_id, float_date);

        CREATE TABLE IF NOT EXISTS stock_repurchase (
            stock_id        INTEGER NOT NULL,
            ann_date        TEXT NOT NULL,
            end_date        TEXT,
            proc            TEXT,
            exp_date        TEXT,
            vol             REAL,
            amount          REAL,
            high_limit      REAL,
            low_limit       REAL,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, ann_date)
        );

        CREATE TABLE IF NOT EXISTS stock_holder_trade (
            stock_id        INTEGER NOT NULL,
            ann_date        TEXT NOT NULL,
            holder_name     TEXT DEFAULT '',
            holder_type     TEXT,
            in_de           TEXT,
            change_vol      REAL,
            change_ratio    REAL,
            after_share     REAL,
            after_ratio     REAL,
            avg_price       REAL,
            total_share     REAL,
            begin_date      TEXT,
            close_date      TEXT,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, ann_date, holder_name, in_de, begin_date)
        );
        CREATE INDEX IF NOT EXISTS idx_holder_trade_stock ON stock_holder_trade(stock_id, ann_date);

        CREATE TABLE IF NOT EXISTS stock_holdernumber (
            stock_id        INTEGER NOT NULL,
            ann_date        TEXT,
            end_date        TEXT NOT NULL,
            holder_num      INTEGER,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, end_date)
        );
        CREATE INDEX IF NOT EXISTS idx_holdernumber_stock ON stock_holdernumber(stock_id, end_date);

        CREATE TABLE IF NOT EXISTS stock_cyq_perf (
            stock_id        INTEGER NOT NULL,
            trade_date      TEXT NOT NULL,
            his_low         REAL,
            his_high        REAL,
            cost_5pct       REAL,
            cost_15pct      REAL,
            cost_50pct      REAL,
            cost_85pct      REAL,
            cost_95pct      REAL,
            weight_avg      REAL,
            winner_rate     REAL,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_cyq_perf_stock ON stock_cyq_perf(stock_id, trade_date);

        CREATE TABLE IF NOT EXISTS broker_recommend_monthly (
            month           TEXT NOT NULL,
            broker          TEXT NOT NULL,
            stock_id        INTEGER NOT NULL,
            name            TEXT,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (month, broker, stock_id)
        );

        CREATE TABLE IF NOT EXISTS tushare_margin_detail (
            stock_id        INTEGER NOT NULL,
            trade_date      TEXT NOT NULL,
            rzye            REAL,
            rqye            REAL,
            rzmre           REAL,
            rqyl            REAL,
            rzche           REAL,
            rqchl           REAL,
            rqmcl           REAL,
            rzrqye          REAL,
            updated_at      TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_tushare_margin_date ON tushare_margin_detail(trade_date);
    """),
    (51, """
        -- Phase 1 数据质量告警
        CREATE TABLE IF NOT EXISTS data_quality_alerts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id        INTEGER NOT NULL,
            trade_date      TEXT    NOT NULL,
            anomaly_score   REAL    NOT NULL DEFAULT 0,
            flags           TEXT    NOT NULL DEFAULT '[]',
            severity        TEXT    NOT NULL DEFAULT 'info',
            isolation_score REAL,
            created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
            UNIQUE(stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_dqa_date ON data_quality_alerts(trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_dqa_stock ON data_quality_alerts(stock_id, trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_dqa_score ON data_quality_alerts(anomaly_score DESC);
    """),
    (52, """
        -- 市场状态分类
        CREATE TABLE IF NOT EXISTS market_regime_daily (
            trade_date          TEXT    PRIMARY KEY,
            index_code          TEXT    NOT NULL DEFAULT 'sh000300',
            regime              TEXT    NOT NULL DEFAULT 'oscillation',
            rsi_14              REAL,
            volatility_20       REAL,
            adx                 REAL,
            return_20d          REAL,
            return_60d          REAL,
            price_vs_ma20       REAL,
            price_vs_ma60       REAL,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_market_regime_date ON market_regime_daily(trade_date DESC);
    """),
    (53, """
        -- 个股波动率 / 流动性预测
        CREATE TABLE IF NOT EXISTS volatility_forecast_daily (
            stock_id            INTEGER NOT NULL,
            trade_date          TEXT    NOT NULL,
            realized_vol_20     REAL,
            realized_vol_60     REAL,
            avg_turnover_20     REAL,
            avg_amount_20       REAL,
            amihud_illiq_20     REAL,
            forecast_vol_20     REAL,
            forecast_horizon    INTEGER NOT NULL DEFAULT 20,
            forecast_method     TEXT    NOT NULL DEFAULT 'ewma',
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (stock_id, trade_date)
        );
        CREATE INDEX IF NOT EXISTS idx_vol_forecast_date ON volatility_forecast_daily(trade_date DESC);
        CREATE INDEX IF NOT EXISTS idx_vol_forecast_stock ON volatility_forecast_daily(stock_id, trade_date DESC);
    """),
    (54, """
        -- 市场状态 Phase A 扩展特征
        ALTER TABLE market_regime_daily ADD COLUMN ad_ratio REAL;
        ALTER TABLE market_regime_daily ADD COLUMN amount_ratio_20 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN amount_slope_5 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN rotation_speed REAL;
        ALTER TABLE market_regime_daily ADD COLUMN avg_corr_20 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN ma20_slope REAL;
        ALTER TABLE market_regime_daily ADD COLUMN liquidity_score REAL;
        ALTER TABLE market_regime_daily ADD COLUMN regime_label TEXT;
    """),
    (55, """
        -- 市场状态双轨：CSI300（惯例）+ CSI800（策略推荐基准）
        ALTER TABLE market_regime_daily ADD COLUMN regime_csi800 TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_csi800_label TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_bucket_csi300 TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_bucket_csi800 TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_label_agreement INTEGER;
        ALTER TABLE market_regime_daily ADD COLUMN regime_bucket_agreement INTEGER;
        ALTER TABLE market_regime_daily ADD COLUMN rsi_14_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN volatility_20_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN adx_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN return_20d_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN return_60d_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN price_vs_ma20_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN price_vs_ma60_csi800 REAL;
        ALTER TABLE market_regime_daily ADD COLUMN ma20_slope_csi800 REAL;
    """),
    (56, """
        -- L2：策略 × 市场状态（四格）绩效矩阵
        CREATE TABLE IF NOT EXISTS strategy_regime_metrics (
            strategy_id         TEXT    NOT NULL,
            regime_bucket       TEXT    NOT NULL,
            source              TEXT    NOT NULL DEFAULT 'backtest',
            portfolio_id        INTEGER NOT NULL DEFAULT 0,
            sample_days         INTEGER,
            total_return_pct    REAL,
            ann_return_pct      REAL,
            ann_vol_pct         REAL,
            sharpe              REAL,
            max_drawdown_pct    REAL,
            win_rate_pct        REAL,
            is_recommended      INTEGER NOT NULL DEFAULT 0,
            as_of_date          TEXT    NOT NULL,
            lookback_days       INTEGER,
            backtest_days       INTEGER,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (strategy_id, regime_bucket, source, portfolio_id, as_of_date)
        );
        CREATE INDEX IF NOT EXISTS idx_srm_date ON strategy_regime_metrics(as_of_date DESC);
        CREATE INDEX IF NOT EXISTS idx_srm_bucket ON strategy_regime_metrics(regime_bucket, as_of_date DESC);
    """),
    (57, """
        -- L3：每日策略推荐快照
        CREATE TABLE IF NOT EXISTS strategy_recommendations_daily (
            trade_date          TEXT    PRIMARY KEY,
            regime_bucket       TEXT,
            primary_strategy    TEXT,
            confidence          REAL,
            payload_json        TEXT    NOT NULL,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_rec_date ON strategy_recommendations_daily(trade_date DESC);
    """),
    (58, """
        -- L1：日频 raw 快照 vs 持续性确认状态
        ALTER TABLE market_regime_daily ADD COLUMN regime_raw TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_csi800_raw TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_bucket_csi300_raw TEXT;
        ALTER TABLE market_regime_daily ADD COLUMN regime_bucket_csi800_raw TEXT;
    """),
    (59, """
        -- P1：L3 推荐质量监控
        CREATE TABLE IF NOT EXISTS regime_switch_log (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date          TEXT    NOT NULL,
            prev_bucket         TEXT,
            new_bucket          TEXT    NOT NULL,
            prev_strategy       TEXT,
            new_strategy        TEXT,
            bucket_changed      INTEGER NOT NULL DEFAULT 0,
            strategy_changed    INTEGER NOT NULL DEFAULT 0,
            confidence          REAL,
            note                TEXT,
            created_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_rsl_date ON regime_switch_log(trade_date DESC);

        CREATE TABLE IF NOT EXISTS strategy_recommendation_outcomes (
            trade_date          TEXT    NOT NULL,
            horizon_days        INTEGER NOT NULL,
            regime_bucket       TEXT,
            primary_strategy    TEXT    NOT NULL,
            confidence          REAL,
            strategy_return_pct REAL,
            benchmark_return_pct REAL,
            excess_return_pct   REAL,
            hit                 INTEGER,
            evaluated_at        TEXT,
            matrix_as_of        TEXT,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (trade_date, horizon_days)
        );
        CREATE INDEX IF NOT EXISTS idx_sro_eval ON strategy_recommendation_outcomes(evaluated_at DESC);
    """),
    (60, """
        -- P3-C：HMM 并行 regime（对照层，不替换规则 L1）
        CREATE TABLE IF NOT EXISTS market_regime_hmm_daily (
            trade_date          TEXT    PRIMARY KEY,
            index_code          TEXT    NOT NULL DEFAULT 'sh000906',
            hmm_state           INTEGER,
            regime_bucket       TEXT,
            model_version       TEXT,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_hmm_bucket ON market_regime_hmm_daily(regime_bucket, trade_date DESC);
    """),
    (61, """
        -- P3-D：K-Means / GMM 并行 regime（sklearn 对照层）
        CREATE TABLE IF NOT EXISTS market_regime_cluster_daily (
            trade_date          TEXT    NOT NULL,
            index_code          TEXT    NOT NULL DEFAULT 'sh000906',
            method              TEXT    NOT NULL,
            cluster_id          INTEGER,
            regime_bucket       TEXT,
            model_version       TEXT,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (trade_date, method)
        );
        CREATE INDEX IF NOT EXISTS idx_cluster_bucket
            ON market_regime_cluster_daily(regime_bucket, method, trade_date DESC);
    """),
    (62, """
        -- P3-E：Jump Model 并行 regime（对照层）
        CREATE TABLE IF NOT EXISTS market_regime_jump_daily (
            trade_date          TEXT    PRIMARY KEY,
            index_code          TEXT    NOT NULL DEFAULT 'sh000906',
            jump_state          INTEGER,
            regime_bucket       TEXT,
            jump_penalty        REAL,
            backend             TEXT,
            model_version       TEXT,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_jump_bucket
            ON market_regime_jump_daily(regime_bucket, trade_date DESC);
    """),
    (63, """
        -- P3-E：Jump Model Walk-Forward λ 时间线
        CREATE TABLE IF NOT EXISTS jump_lambda_walkforward (
            trade_date          TEXT    PRIMARY KEY,
            jump_penalty        REAL    NOT NULL,
            train_start         TEXT,
            train_end           TEXT,
            val_start           TEXT,
            val_end             TEXT,
            window_score        REAL,
            consistency_pct     REAL,
            dwell_mean          REAL,
            backend             TEXT,
            updated_at          TEXT    NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_jump_lambda_date
            ON jump_lambda_walkforward(trade_date DESC);
    """),
    (64, """
        -- D21 第 0 步:新闻 / 公告存完整发布时间(北京时间 YYYY-MM-DD HH:MM:SS;源只给日期时为 NULL)
        ALTER TABLE stock_news ADD COLUMN pub_time TEXT;
        ALTER TABLE stock_announcements ADD COLUMN pub_time TEXT
    """),
    (65, """
        -- P16 改法 4:因子挖掘每次运行的完整明细(切段、选择偏差、全部候选含落选),P12 试验账本先行版
        CREATE TABLE IF NOT EXISTS factor_gp_run_details (
            run_id      INTEGER PRIMARY KEY,
            report_json TEXT,
            created_at  TEXT DEFAULT (datetime('now'))
        )
    """),
    (66, """
        -- D5:模拟组合属于哪个市场(cn_a / us),已有组合全部是 A 股
        ALTER TABLE portfolios ADD COLUMN market TEXT NOT NULL DEFAULT 'cn_a'
    """),
    (67, """
        -- D18:宏观数据发布日程和数值。local_date = 发布地当地日期,time_utc = UTC 时刻,数值按原单位(百分数 / 个 / 元)
        CREATE TABLE IF NOT EXISTS macro_events (
            key        TEXT NOT NULL,
            local_date TEXT NOT NULL,
            time_utc   TEXT,
            period     TEXT,
            actual     REAL,
            previous   REAL,
            forecast   REAL,
            source     TEXT NOT NULL,
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (key, local_date)
        );
        CREATE INDEX IF NOT EXISTS idx_macro_events_date ON macro_events(local_date)
    """),
]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _safe_add_column(conn: sqlite3.Connection, table: str, column: str, ddl: str):
    if not _table_exists(conn, table):
        return
    if column not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _split_complete_statements(sql_block: str) -> list[str]:
    """按 sqlite3.complete_statement 切分 SQL,正确处理触发器 BEGIN...END、字符串/注释中的分号。"""
    stmts: list[str] = []
    buf = ""
    for part in sql_block.split(";"):
        buf += part + ";"
        if sqlite3.complete_statement(buf):
            s = buf.strip()
            # 去掉只有注释/空白的片段
            body = "\n".join(
                ln for ln in s.splitlines() if not ln.strip().startswith("--")
            ).strip()
            if body and body != ";":
                stmts.append(s)
            buf = ""
    if buf.strip(" \n\t;"):
        tail = "\n".join(
            ln for ln in buf.splitlines() if not ln.strip().startswith("--")
        ).strip(" \n\t;")
        if tail:
            raise sqlite3.OperationalError(f"incomplete SQL statement in migration: {buf[:200]!r}")
    return stmts


def run_migrations(conn: sqlite3.Connection) -> int:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            version INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    row = conn.execute("SELECT version FROM schema_version WHERE id=1").fetchone()
    current = row[0] if row else 1
    if not row:
        conn.execute("INSERT INTO schema_version (id, version) VALUES (1, 1)")
        conn.commit()

    for version, sql_block in MIGRATIONS:
        if version <= current:
            continue
        print(f"[DB] 迁移 v{current} -> v{version}")
        # v2 momentum_score — 可能已存在
        if version == 2:
            _safe_add_column(conn, "factor_scores", "momentum_score", "momentum_score REAL")
        elif version == 3:
            _safe_add_column(conn, "stocks", "industry_sw", "industry_sw TEXT DEFAULT ''")
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s and "ADD COLUMN" not in s:
                    conn.execute(s)
        elif version == 5:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if not s:
                    continue
                if "ai_analyses ADD COLUMN" in s or "ALTER TABLE ai_analyses" in s:
                    _safe_add_column(conn, "ai_analyses", "input_hash", "input_hash TEXT DEFAULT ''")
                    continue
                try:
                    conn.execute(s)
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e).lower():
                        raise
        elif version == 9:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s:
                    try:
                        conn.execute(s)
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e).lower():
                            raise
            for col, ddl in [
                ("stock_id", "stock_id INTEGER"),
                ("code", "code TEXT"),
                ("name", "name TEXT"),
                ("commission", "commission REAL DEFAULT 0"),
                ("tax", "tax REAL DEFAULT 0"),
                ("cash_delta", "cash_delta REAL DEFAULT 0"),
                ("reason", "reason TEXT DEFAULT ''"),
                ("strategy", "strategy TEXT DEFAULT ''"),
                ("notes", "notes TEXT DEFAULT ''"),
            ]:
                _safe_add_column(conn, "trade_journal", col, ddl)
            _safe_add_column(conn, "portfolio_positions", "buy_date", "buy_date TEXT")
        elif version == 10:
            for col, ddl in [
                ("owner_id", "owner_id TEXT DEFAULT 'default'"),
                ("rebalance_schedule", "rebalance_schedule TEXT DEFAULT 'none'"),
                ("last_rebalance_date", "last_rebalance_date TEXT"),
                ("max_weight_pct", "max_weight_pct REAL DEFAULT 30"),
                ("min_cash_pct", "min_cash_pct REAL DEFAULT 5"),
                ("default_strategy", "default_strategy TEXT DEFAULT 'composite'"),
                ("default_top_n", "default_top_n INTEGER DEFAULT 5"),
                ("default_min_score", "default_min_score REAL DEFAULT 50"),
                ("default_pos_style", "default_pos_style TEXT DEFAULT 'equal'"),
            ]:
                _safe_add_column(conn, "portfolios", col, ddl)
        elif version == 11:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s:
                    try:
                        conn.execute(s)
                    except sqlite3.OperationalError as e:
                        if "already exists" not in str(e).lower():
                            raise
        elif version == 17:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s:
                    try:
                        conn.execute(s)
                    except sqlite3.OperationalError as e:
                        if "already exists" not in str(e).lower():
                            raise
            _safe_add_column(conn, "stock_daily_quotes", "adj_close", "adj_close REAL")
            _safe_add_column(
                conn, "stock_daily_quotes", "is_suspended", "is_suspended INTEGER DEFAULT 0"
            )
        elif version == 21:
            _safe_add_column(conn, "data_fetch_log", "source", "source TEXT DEFAULT ''")
        elif version == 22:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s:
                    try:
                        conn.execute(s)
                    except sqlite3.OperationalError as e:
                        if "already exists" not in str(e).lower():
                            raise
        elif version == 23:
            for col, ddl in [
                ("industry_sw2", "industry_sw2 TEXT DEFAULT ''"),
                ("accounts_receivable", "accounts_receivable REAL"),
            ]:
                table = "stocks" if col == "industry_sw2" else "financial_reports"
                _safe_add_column(conn, table, col, ddl)
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if not s or s.upper().startswith("ALTER TABLE"):
                    continue
                try:
                    conn.execute(s)
                except sqlite3.OperationalError as e:
                    if "already exists" not in str(e).lower():
                        raise
            for col, ddl in [
                ("social_financing", "social_financing REAL"),
                ("social_financing_yoy", "social_financing_yoy REAL"),
                ("social_financing_mom", "social_financing_mom REAL"),
                ("bond_yield_10y", "bond_yield_10y REAL"),
                ("usd_cnh", "usd_cnh REAL"),
            ]:
                _safe_add_column(conn, "macro_indicators", col, ddl)
        elif version == 24:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if not s or s.upper().startswith("ALTER TABLE"):
                    continue
                try:
                    conn.execute(s)
                except sqlite3.OperationalError as e:
                    if "already exists" not in str(e).lower():
                        raise
            _safe_add_column(conn, "stock_announcements", "event_type", "event_type TEXT DEFAULT ''")
            if _table_exists(conn, "stock_news"):
                _safe_add_column(conn, "stock_news", "event_type", "event_type TEXT DEFAULT ''")
        elif version == 25:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if not s:
                    continue
                try:
                    conn.execute(s)
                except sqlite3.OperationalError as e:
                    if "already exists" not in str(e).lower():
                        raise
        elif version == 64:
            # 表可能还不存在(新库),存在且缺列才加
            _safe_add_column(conn, "stock_news", "pub_time", "pub_time TEXT")
            _safe_add_column(conn, "stock_announcements", "pub_time", "pub_time TEXT")
        elif version == 26:
            for col, ddl in [
                ("quality_score", "quality_score REAL"),
                ("industry_score", "industry_score REAL"),
                ("market_env_score", "market_env_score REAL"),
                ("composite_v5", "composite_v5 REAL"),
                ("veto_status", "veto_status TEXT DEFAULT 'ok'"),
                ("v5_breakdown_json", "v5_breakdown_json TEXT DEFAULT '{}'"),
            ]:
                _safe_add_column(conn, "comprehensive_scores", col, ddl)
        elif version == 37:
            # v37 含 CREATE TRIGGER ... BEGIN ...; ... END; —— 按 ";" 粗拆会把触发器体拆断
            # (sqlite3.OperationalError: incomplete input)。改为按完整语句执行,语义不变。
            for s in _split_complete_statements(sql_block):
                try:
                    conn.execute(s)
                except sqlite3.OperationalError as e:
                    if "duplicate column" not in str(e).lower():
                        raise
        elif version == 40:
            # stock_concept_boards 原本由 services/astock_data.py 懒建;全新空库上 ALTER 会报
            # "no such table"。先按 astock_data 的同一 schema 建表(已存在则不动),再幂等加列。
            conn.execute("""
                CREATE TABLE IF NOT EXISTS stock_concept_boards (
                    stock_id  INTEGER NOT NULL,
                    bk_code   TEXT NOT NULL,
                    name      TEXT NOT NULL,
                    type      TEXT NOT NULL DEFAULT '概念',
                    fetched_date TEXT NOT NULL,
                    PRIMARY KEY (stock_id, bk_code)
                )
            """)
            _safe_add_column(
                conn, "stock_concept_boards", "source", "source TEXT NOT NULL DEFAULT 'unknown'"
            )
        elif version == 49:
            # factor_values 原本由 services/factor_factory.init_factor_store 懒建;全新空库上
            # 建索引会报 "no such table"。先按同一 schema 建表(已存在则不动),再建索引。
            conn.execute("""
                CREATE TABLE IF NOT EXISTS factor_values (
                    stock_id INTEGER, date TEXT, factor_id TEXT,
                    value REAL, rank INTEGER,
                    PRIMARY KEY (stock_id, date, factor_id)
                )
            """)
            for s in _split_complete_statements(sql_block):
                conn.execute(s)
        else:
            for stmt in sql_block.strip().split(";"):
                s = stmt.strip()
                if s:
                    try:
                        conn.execute(s)
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e).lower():
                            raise
        conn.execute(
            "UPDATE schema_version SET version=?, updated_at=datetime('now') WHERE id=1",
            (version,),
        )
        conn.commit()
        current = version

    _seed_industry_aliases(conn)
    return current


def _seed_industry_aliases(conn: sqlite3.Connection):
    """常见行业别名 -> 申万一级"""
    from services.industry_normalize import INDUSTRY_ALIASES

    for raw, sw in INDUSTRY_ALIASES.items():
        conn.execute(
            "INSERT OR IGNORE INTO industry_aliases (raw_name, industry_sw) VALUES (?, ?)",
            (raw, sw),
        )
    conn.commit()
