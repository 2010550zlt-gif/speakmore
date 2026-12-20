"""审查复现门禁：CLI-SKILL-AVAILABILITY-AUDIT-20261020.md 的每条失败复现都必须保持关闭。

全部离线：不录麦克风、不发送按键、不调用付费 API、不修改真实会话库。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from validation import audit_cli


class AuditProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="speakmore-audit-test-", ignore_cleanup_errors=True) as tmp:
            cls.results = audit_cli.probes(Path(tmp))

    def test_every_audit_probe_passes(self):
        failed = [item for item in self.results if not item["ok"]]
        self.assertEqual(failed, [], json.dumps(failed, ensure_ascii=False, indent=2))

    def test_probe_set_covers_every_audit_finding(self):
        names = {item["name"] for item in self.results}
        self.assertEqual(names - set(audit_cli.PROBE_NAMES), set())
        self.assertEqual(set(audit_cli.PROBE_NAMES) - names, set())

    def test_real_database_probe_is_informational_only(self):
        probe = next(item for item in self.results if item["name"] == "real_database_readonly_probe")
        self.assertTrue(probe["informational"])
        self.assertIn("state", probe["detail"])


class EvidenceBatchTests(unittest.TestCase):
    """非逻辑层只判定每类最新一批；旧批次留在盘上当历史，不参与判定。"""

    def test_latest_batch_wins_per_category(self):
        from validation.evidence_gate import latest_batches

        with tempfile.TemporaryDirectory(prefix="speakmore-batch-", ignore_cleanup_errors=True) as tmp:
            evidence = Path(tmp)
            old = evidence / "corpus-v1.jsonl"
            new = evidence / "corpus-v2.jsonl"
            old.write_text("{}", encoding="utf-8")
            import os
            import time

            time.sleep(0.01)
            new.write_text("{}", encoding="utf-8")
            os.utime(old, (1000, 1000))
            names = latest_batches(evidence)
            self.assertEqual(names["corpus"], "corpus-v2.jsonl")
            self.assertEqual(names["cold"], "cold-50d.jsonl")  # 没有新批次时回落到旧名
            self.assertEqual(names["idle"], "idle-50b.jsonl")


if __name__ == "__main__":
    unittest.main()
