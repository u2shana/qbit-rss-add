"""Unit tests for core.py."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import core


EXPECTED_TEMPLATE_SNIPPET = """{
    "黑色五葉草": {
        "addPaused": null,
        "affectedFeeds": [
            "https://acg.rip/team/173.xml"
        ],
        "assignedCategory": "",
        "enabled": true,
        "episodeFilter": "",
        "ignoreDays": 0,
        "lastMatch": "19 Dec 2026 15:01:00 +0000",
        "mustContain": "黑色五葉草",
        "mustNotContain": "",
        "previouslyMatchedEpisodes": [
        ],
        "priority": 0,
        "savePath": "",
        "smartFilter": false,
        "torrentContentLayout": null,
        "torrentParams": {
            "category": "",
            "download_limit": -1,
            "download_path": "",
            "inactive_seeding_time_limit": -2,
            "operating_mode": "AutoManaged",
            "ratio_limit": -2,
            "save_path": "",
            "seed_mode": false,
            "seeding_time_limit": -2,
            "share_limit_action": "Default",
            "share_limits_mode": "Default",
            "ssl_certificate": "",
            "ssl_dh_params": "",
            "ssl_private_key": "",
            "tags": [
            ],
            "upload_limit": -1
        },
        "useRegex": false
    }
}
"""


class CoreTests(unittest.TestCase):
    def test_exact_template_serialization(self) -> None:
        payload = {"黑色五葉草": core.build_rule("黑色五葉草", ["https://acg.rip/team/173.xml"])}
        self.assertEqual(core.format_qbit_json(payload), EXPECTED_TEMPLATE_SNIPPET)

    def test_title_containing_brackets_is_not_corrupted(self) -> None:
        payload = {"foo[]": core.build_rule("foo[]", ["https://example.com/rss.xml"])}
        formatted = core.format_qbit_json(payload)
        parsed = json.loads(formatted)
        self.assertIn("foo[]", parsed)
        self.assertEqual(parsed["foo[]"]["mustContain"], "foo[]")
        self.assertEqual(parsed["foo[]"]["previouslyMatchedEpisodes"], [])
        self.assertIn('"previouslyMatchedEpisodes": [\n        ],', formatted)
        self.assertIn('"tags": [\n            ],', formatted)

    def test_build_rule_preserves_template_fields_and_isolation(self) -> None:
        feeds = ["https://a.example/1.xml", "https://b.example/2.xml", "https://a.example/1.xml"]
        r1 = core.build_rule("作品A", feeds)
        r2 = core.build_rule("作品B", ["https://c.example/3.xml"])
        r1["affectedFeeds"].append("https://mutated.example/x.xml")
        r1["torrentParams"]["tags"].append("temp")

        self.assertEqual(r2["mustContain"], "作品B")
        self.assertEqual(r2["affectedFeeds"], ["https://c.example/3.xml"])
        self.assertEqual(r2["lastMatch"], "19 Dec 2026 15:01:00 +0000")
        self.assertEqual(r2["torrentParams"]["tags"], [])
        self.assertEqual(core.DEFAULT_RULE_TEMPLATE["affectedFeeds"], [])
        self.assertEqual(core.DEFAULT_RULE_TEMPLATE["torrentParams"]["tags"], [])

    def test_parse_titles_strips_blanks_and_duplicates(self) -> None:
        raw = "\n  黑色五葉草  \r\n\n葬送的芙莉蓮\n黑色五葉草\n   \n薬屋のひとりごと\n葬送的芙莉蓮\n"
        parsed = core.parse_titles(raw)
        self.assertEqual(parsed.titles, ["黑色五葉草", "葬送的芙莉蓮", "薬屋のひとりごと"])
        self.assertEqual(parsed.blank_count, 3)
        self.assertEqual(parsed.duplicate_count, 2)

    def test_resolve_download_rules_path_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Portable layout
            portable_rules = root / "portable" / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json"
            portable_rules.parent.mkdir(parents=True)
            portable_rules.write_text("{}", encoding="utf-8")
            self.assertEqual(core.resolve_download_rules_path(root / "portable"), portable_rules)

            # Direct JSON path
            self.assertEqual(core.resolve_download_rules_path(portable_rules), portable_rules)

            # rss folder path
            self.assertEqual(core.resolve_download_rules_path(portable_rules.parent), portable_rules)

            # Portable install dir with exe & profile dir before JSON exists
            fresh = root / "fresh_portable"
            (fresh / "profile" / "qBittorrent" / "config").mkdir(parents=True)
            self.assertEqual(
                core.resolve_download_rules_path(fresh),
                fresh / "profile" / "qBittorrent" / "config" / "rss" / "download_rules.json",
            )

    def test_batch_add_skip_overwrite_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_path = root / "rss" / "download_rules.json"
            backup_dir = root / "backups"
            rules_path.parent.mkdir(parents=True)

            existing = {"已存在": core.build_rule("已存在", ["https://old.example/rss.xml"])}
            existing["已存在"]["ignoreDays"] = 7
            rules_path.write_text(core.format_qbit_json(existing, newline="\r\n"), encoding="utf-8")

            preview = core.preview_batch_add(
                rules_path=rules_path,
                titles=["已存在", "新作品"],
                affected_feeds=["https://new.example/rss.xml"],
                duplicate_strategy="skip",
            )
            self.assertEqual(preview.to_add, ["新作品"])
            self.assertEqual(preview.to_skip, ["已存在"])
            self.assertEqual(preview.to_overwrite, [])

            res_skip = core.apply_batch_add(
                rules_path=rules_path,
                titles=["已存在", "新作品"],
                affected_feeds=["https://new.example/rss.xml"],
                duplicate_strategy="skip",
                create_backup=True,
                backup_dir=backup_dir,
            )
            self.assertEqual(res_skip.added, ["新作品"])
            self.assertEqual(res_skip.skipped, ["已存在"])
            self.assertIsNotNone(res_skip.backup_path)
            assert res_skip.backup_path is not None
            self.assertTrue(res_skip.backup_path.is_file())

            raw_bytes = rules_path.read_bytes()
            self.assertIn(b"\r\n", raw_bytes)
            loaded = json.loads(raw_bytes.decode("utf-8"))
            self.assertEqual(loaded["已存在"]["ignoreDays"], 7)
            self.assertEqual(loaded["新作品"]["affectedFeeds"], ["https://new.example/rss.xml"])
            self.assertEqual(loaded["新作品"]["lastMatch"], "19 Dec 2026 15:01:00 +0000")

            res_overwrite = core.apply_batch_add(
                rules_path=rules_path,
                titles=["已存在"],
                affected_feeds=["https://override.example/rss.xml"],
                duplicate_strategy="overwrite",
                create_backup=True,
                backup_dir=backup_dir,
            )
            self.assertEqual(res_overwrite.overwritten, ["已存在"])
            loaded2 = json.loads(rules_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded2["已存在"]["ignoreDays"], 0)
            self.assertEqual(loaded2["已存在"]["affectedFeeds"], ["https://override.example/rss.xml"])

    def test_batch_add_creates_missing_file_and_handles_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nested" / "rss" / "download_rules.json"
            res = core.apply_batch_add(
                rules_path=target,
                titles=["黑色五葉草"],
                affected_feeds=["https://acg.rip/team/173.xml"],
                create_backup=True,
                backup_dir=root / "backups",
            )
            self.assertIsNone(res.backup_path)
            self.assertEqual(target.read_text(encoding="utf-8"), EXPECTED_TEMPLATE_SNIPPET)

            # Write BOM file and ensure load + append works cleanly.
            bom_target = root / "bom.json"
            bom_target.write_bytes("\ufeff{}".encode("utf-8"))
            data, exists, _ = core.load_rules_file(bom_target)
            self.assertTrue(exists)
            self.assertEqual(data, {})

    def test_invalid_json_is_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "download_rules.json"
            bad.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                core.apply_batch_add(
                    rules_path=bad,
                    titles=["测试"],
                    affected_feeds=["https://example.com/rss.xml"],
                )
            self.assertEqual(bad.read_text(encoding="utf-8"), "{not valid json")

    def test_load_feeds_recursive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules_path = Path(tmp) / "download_rules.json"
            feeds_path = Path(tmp) / "feeds.json"
            feeds_path.write_text(
                json.dumps(
                    {
                        "ANi": {"uid": "{1}", "url": "https://acg.rip/team/173.xml"},
                        "分类文件夹": {
                            "子源": {"uid": "{2}", "url": "https://example.com/sub.xml"},
                            "重复源": {"uid": "{3}", "url": "https://acg.rip/team/173.xml"},
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            items = core.load_feeds_from_qbittorrent(rules_path)
            self.assertEqual(
                items,
                [
                    core.FeedItem(name="ANi", url="https://acg.rip/team/173.xml"),
                    core.FeedItem(name="分类文件夹/子源", url="https://example.com/sub.xml"),
                ],
            )

    def test_app_config_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "app_config.json"
            cfg = core.AppConfig(
                qbit_path=r"D:\Software\qBittorrent",
                feeds=[
                    core.FeedItem(name="ANi", url="https://acg.rip/team/173.xml"),
                    core.FeedItem(name="备用", url="https://example.com/feed.xml"),
                ],
                selected_feed_urls=["https://example.com/feed.xml", "https://removed.example/x.xml"],
                duplicate_strategy="overwrite",
                create_backup=False,
            )
            core.save_app_config(cfg, cfg_path)
            loaded = core.load_app_config(cfg_path)
            self.assertEqual(loaded.qbit_path, r"D:\Software\qBittorrent")
            self.assertEqual(len(loaded.feeds), 2)
            self.assertEqual(loaded.selected_feed_urls, ["https://example.com/feed.xml"])
            self.assertEqual(loaded.duplicate_strategy, "overwrite")
            self.assertFalse(loaded.create_backup)
            self.assertEqual(loaded.rule_template, core.DEFAULT_RULE_TEMPLATE)

    def test_validate_and_persist_custom_rule_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "app_config.json"
            rules_path = root / "download_rules.json"

            custom = json.loads(json.dumps(core.DEFAULT_RULE_TEMPLATE))
            custom["assignedCategory"] = "Anime"
            custom["ignoreDays"] = 3
            custom["savePath"] = r"D:\Downloads\Anime"

            cfg = core.AppConfig(qbit_path=str(rules_path), rule_template=custom)
            core.save_app_config(cfg, cfg_path)
            loaded = core.load_app_config(cfg_path)
            self.assertEqual(loaded.rule_template["assignedCategory"], "Anime")
            self.assertEqual(loaded.rule_template["ignoreDays"], 3)

            preview = core.preview_batch_add(
                rules_path=rules_path,
                titles=["新番A"],
                affected_feeds=["https://example.com/rss.xml"],
                template=loaded.rule_template,
            )
            self.assertIn('"assignedCategory": "Anime"', preview.sample_json)
            self.assertIn('"mustContain": "新番A"', preview.sample_json)

            core.apply_batch_add(
                rules_path=rules_path,
                titles=["新番A"],
                affected_feeds=["https://example.com/rss.xml"],
                template=loaded.rule_template,
            )
            written = json.loads(rules_path.read_text(encoding="utf-8"))
            self.assertEqual(written["新番A"]["assignedCategory"], "Anime")
            self.assertEqual(written["新番A"]["ignoreDays"], 3)
            self.assertEqual(written["新番A"]["mustContain"], "新番A")
            self.assertEqual(written["新番A"]["affectedFeeds"], ["https://example.com/rss.xml"])

            # Wrapped outer title key should be rejected
            with self.assertRaises(ValueError):
                core.validate_rule_template(json.dumps({"某作品": core.DEFAULT_RULE_TEMPLATE}))
            with self.assertRaises(ValueError):
                core.validate_rule_template("[]")
            with self.assertRaises(ValueError):
                core.validate_rule_template("{bad")

    def test_default_template_has_no_hardcoded_title(self) -> None:
        self.assertEqual(core.DEFAULT_RULE_TEMPLATE["mustContain"], "")
        self.assertEqual(core.DEFAULT_RULE_TEMPLATE["affectedFeeds"], [])
        app_dir = Path(__file__).resolve().parent
        for fname in ("core.py", "gui.py"):
            content = (app_dir / fname).read_text(encoding="utf-8")
            self.assertNotIn("黑色五葉草", content)

    def test_single_rule_validate_update_rename_and_restore_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_path = root / "download_rules.json"
            backup_dir = root / "backups"
            rules = {
                "第一条 ": core.build_rule("第一条 ", ["https://a.example/1.xml"]),
                "第二条": core.build_rule("第二条", ["https://b.example/2.xml"]),
                "第三条": core.build_rule("第三条", ["https://c.example/3.xml"]),
            }
            rules_path.write_text(core.format_qbit_json(rules, newline="\r\n"), encoding="utf-8")
            initial_snapshot = json.loads(rules_path.read_text(encoding="utf-8"))

            # Validate preserves trailing spaces and rejects invalid shapes
            name, body = core.validate_single_rule_entry(
                json.dumps({"第一条 ": rules["第一条 "]}, ensure_ascii=False)
            )
            self.assertEqual(name, "第一条 ")
            self.assertEqual(body["mustContain"], "第一条 ")
            with self.assertRaises(ValueError):
                core.validate_single_rule_entry("{}")
            with self.assertRaises(ValueError):
                core.validate_single_rule_entry('{"a": {}, "b": {}}')
            with self.assertRaises(ValueError):
                core.validate_single_rule_entry('{"a": []}')

            # No-op change writes nothing and creates no backup
            noop_res = core.update_single_rule(
                rules_path=rules_path,
                original_name="第二条",
                new_name="第二条",
                new_rule=rules["第二条"],
                create_backup=True,
                backup_dir=backup_dir,
            )
            self.assertFalse(noop_res.changed)
            self.assertIsNone(noop_res.backup_path)

            # Edit & rename middle rule preserves key order and CRLF
            edited_body = json.loads(json.dumps(rules["第二条"]))
            edited_body["mustNotContain"] = "720p"
            upd_res = core.update_single_rule(
                rules_path=rules_path,
                original_name="第二条",
                new_name="第二条-改",
                new_rule=edited_body,
                create_backup=True,
                backup_dir=backup_dir,
            )
            self.assertTrue(upd_res.changed)
            self.assertIsNotNone(upd_res.backup_path)
            raw_bytes = rules_path.read_bytes()
            self.assertIn(b"\r\n", raw_bytes)
            after = json.loads(raw_bytes.decode("utf-8"))
            self.assertEqual(list(after.keys()), ["第一条 ", "第二条-改", "第三条"])
            self.assertEqual(after["第二条-改"]["mustNotContain"], "720p")

            # Rename collision is rejected
            with self.assertRaises(ValueError):
                core.update_single_rule(
                    rules_path=rules_path,
                    original_name="第二条-改",
                    new_name="第三条",
                    new_rule=edited_body,
                    create_backup=True,
                    backup_dir=backup_dir,
                )

            # Corrupt backup file is safely ignored
            (backup_dir / "download_rules_20990101_000000.json").write_text("{bad", encoding="utf-8")

            # History with alias finds original pre-rename entry and backup entry (deduped)
            history = core.list_rule_history(
                rule_name="第二条-改",
                current_rule=after["第二条-改"],
                backup_dir=backup_dir,
                initial_rules=initial_snapshot,
                alias_names=["第二条"],
            )
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0].source_label, "打开列表时的原始版本")
            self.assertEqual(history[0].rule_name, "第二条")
            self.assertEqual(history[0].rule_data["mustNotContain"], "")

            # Without initial_rules (e.g. reopened tool), backup file alone still restores it
            history_backup_only = core.list_rule_history(
                rule_name="第二条",
                current_rule=edited_body,
                backup_dir=backup_dir,
            )
            self.assertEqual(len(history_backup_only), 1)
            self.assertTrue(history_backup_only[0].source_label.startswith("备份 "))

            # Restore brings rule back in place
            restored = core.update_single_rule(
                rules_path=rules_path,
                original_name="第二条-改",
                new_name=history[0].rule_name,
                new_rule=history[0].rule_data,
                create_backup=True,
                backup_dir=backup_dir,
            )
            self.assertTrue(restored.changed)
            final_data = json.loads(rules_path.read_text(encoding="utf-8"))
            self.assertEqual(list(final_data.keys()), ["第一条 ", "第二条", "第三条"])
            self.assertEqual(final_data["第二条"]["mustNotContain"], "")


if __name__ == "__main__":
    unittest.main()
