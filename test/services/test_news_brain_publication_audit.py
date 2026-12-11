from datetime import date, datetime
import sqlite3

from app.services.news_brain_publication_audit import audit, important_news, update_alert_state


def test_publication_audit_groups_sources_and_distinguishes_saved_analysis_from_publication(tmp_path):
    path = tmp_path / "news.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE wp_posts (ID INTEGER, post_title TEXT, post_type TEXT, post_status TEXT,
                                  post_date_gmt TEXT, post_modified_gmt TEXT);
            CREATE TABLE wp_postmeta (post_id INTEGER, meta_key TEXT, meta_value TEXT);
            CREATE TABLE wp_terms (term_id INTEGER, name TEXT);
            CREATE TABLE wp_termmeta (term_id INTEGER, meta_key TEXT, meta_value TEXT);
            CREATE TABLE wp_term_taxonomy (term_taxonomy_id INTEGER, term_id INTEGER, taxonomy TEXT);
            CREATE TABLE wp_term_relationships (object_id INTEGER, term_taxonomy_id INTEGER);
            INSERT INTO wp_posts VALUES
              (1, '首篇来源', 'tn_source_report', 'private', '', ''),
              (2, '同案另一来源', 'tn_source_report', 'private', '', ''),
              (3, '昨天失败', 'tn_source_report', 'private', '', ''),
              (4, '另一起更新', 'tn_source_report', 'private', '', ''),
              (5, '曼谷警方通报中国籍男子被捕', 'tn_source_report', 'private', '2026-11-15 04:04:00', ''),
              (6, '中国籍男子被捕的补充报道', 'tn_source_report', 'private', '2026-11-15 04:00:00', ''),
              (50, '另一起旧稿', 'post', 'publish', '2026-11-14 15:00:00', ''),
              (51, '另一起已上站稿', 'post', 'publish', '2026-11-15 05:00:00', '');
            INSERT INTO wp_terms VALUES (10, '逾期居留案'), (12, '另一起更新');
            INSERT INTO wp_termmeta VALUES
              (11, '_tne_duplicate_event_of', '10'), (10, '_tne_thai_editorial_draft', 'draft'),
              (10, '_tne_analysis', 'cached');
            INSERT INTO wp_term_taxonomy VALUES (20, 10, 'special'), (21, 11, 'special'), (22, 12, 'special');
            INSERT INTO wp_term_relationships VALUES (1, 20), (2, 21), (4, 22), (6, 22);
            INSERT INTO wp_postmeta VALUES (50, '_tne_event_id', '12'), (51, '_tne_event_id', '12');
            INSERT INTO wp_postmeta VALUES
              (5, '_tne_state', 'inbox'), (5, '_tne_url', 'https://www.example.go.th/news/5'),
              (6, '_tne_state', 'assigned'), (6, '_tne_url', 'https://example.com/news/6');
        """)
        for source, code, completed in (
            (1, "thai_name_evidence", "2026-11-14T17:00:05+00:00"),
            (2, "name_original_missing", "2026-11-15T04:01:00+00:00"),
            (3, "body_fetch_failed", "2026-11-14T16:59:59+00:00"),
            (4, "body_missing", "2026-11-15T04:00:00+00:00"),
        ):
            values = {"queue_outcome": "failed-skipped", "queue_completed_at": completed,
                      "no_retry_record": f'a:2:{{s:4:"code";s:{len(code)}:"{code}";s:5:"stage";s:7:"compile";}}'}
            db.executemany("INSERT INTO wp_postmeta VALUES(?, ?, ?)",
                           ((source, f"_tne_{key}", value) for key, value in values.items()))

    before = path.read_bytes()
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        result = audit(db, date(2026, 11, 15))
        watch = important_news(db, now=datetime.fromisoformat("2026-11-15T12:30:00+07:00"))
    assert path.read_bytes() == before
    assert result["skipped_sources"] == 3 and result["name_gate_sources"] == 2
    unresolved, published = result["groups"]
    assert unresolved["title"] == "逾期居留案"
    assert unresolved["status"] == "unpublished" and unresolved["thai_draft_saved"] and unresolved["analysis_saved"]
    assert [report["id"] for report in unresolved["reports"]] == [1, 2]
    assert published["published_post_ids"] == [51] and published["older_post_ids"] == [50]
    assert watch["needs_review"] == watch["not_grouped"] == 1
    assert watch["items"][0]["signals"] == ["官方重要通报", "治安或公共安全", "涉华优先线索"]
    assert watch["items"][0]["reports"][0]["id"] == 5
    state = tmp_path / "alerts.json"
    assert update_alert_state(state, watch)["alerts"] == watch["items"]
    assert update_alert_state(state, watch)["alerts"] == []
    watch["items"][0]["reports"][0]["outcome"] = "failed-skipped"
    assert update_alert_state(state, watch)["alerts"] == watch["items"]
