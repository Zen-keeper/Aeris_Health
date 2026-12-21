"""Task C 评审答案的自动化契约测试。

Task C 本身要求以 Markdown 回答，因此这里验证交付文档是否覆盖题目的
硬性要求（C1–C6、官方引用、假设、测试设计），并防止占位内容或密钥进入仓库。

运行命令（仓库根目录）：
    python3 -m unittest C.tests.test_answer -v
"""

import re
import unittest
from pathlib import Path

C_DIR = Path(__file__).resolve().parent.parent
ANSWER_PATH = C_DIR / "README.md"

REQUIRED_XERO_URLS = {
    "https://developer.xero.com/documentation/guides/oauth2/auth-flow/",
    "https://developer.xero.com/faq/oauth2",
    "https://developer.xero.com/documentation/guides/oauth2/scopes/",
    "https://developer.xero.com/faq/granular-scopes",
    "https://developer.xero.com/documentation/best-practices/managing-connections/multi-tenancy",
    "https://developer.xero.com/documentation/api/accounting/invoices",
    "https://developer.xero.com/documentation/api/accounting/requests-and-responses",
    "https://developer.xero.com/documentation/best-practices/api-call-efficiencies/paging",
    "https://developer.xero.com/documentation/guides/oauth2/limits/",
    "https://developer.xero.com/faq/limits",
    "https://developer.xero.com/documentation/api/accounting/responsecodes",
    "https://developer.xero.com/documentation/best-practices/data-integrity/idempotency",
    "https://developer.xero.com/documentation/best-practices/data-integrity/creating-invoices/",
}


def _extract_urls(text: str) -> set[str]:
    urls = set(re.findall(r"https://[^\s<>`)\]]+", text))
    return {url.rstrip(".,;:") for url in urls}


class TestTaskCReviewAnswer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not ANSWER_PATH.is_file():
            raise AssertionError(f"缺少 Task C 答案文件: {ANSWER_PATH}")
        cls.text = ANSWER_PATH.read_text(encoding="utf-8")
        cls.lower = cls.text.lower()

    def assertContainsAll(self, *needles: str) -> None:
        for needle in needles:
            self.assertIn(needle.lower(), self.lower, f"答案缺少必需内容: {needle}")

    def test_has_required_sections_in_order(self) -> None:
        markers = [
            "## C1 — Connection verification",
            "## C2 — Failure diagnosis",
            "## C3 — Incremental synchronisation",
            "## C4 — Rate limits",
            "## C5 — Data integrity",
            "## C6 — Observability and security",
            "## Test design",
            "## References",
        ]
        positions = []
        for marker in markers:
            pos = self.text.find(marker)
            self.assertNotEqual(pos, -1, f"缺少章节: {marker}")
            positions.append(pos)
        self.assertEqual(positions, sorted(positions), "章节顺序不正确")

    def test_assumptions_cover_sdk_and_api_version(self) -> None:
        self.assertContainsAll(
            "Assumptions",
            "Accounting API **2.0**",
            "OAuth 2.0 Authorization Code",
            "offline_access",
            "granular scopes",
            "SDK",
            "2026-12-20",
        )

    def test_c1_describes_connection_verification_sequence(self) -> None:
        start = self.text.index("## C1 — Connection verification")
        end = self.text.index("## C2 — Failure diagnosis")
        section = self.text[start:end].lower()
        for needle in [
            "https://identity.xero.com/connect/token",
            "https://api.xero.com/connections",
            "xero-tenant-id",
            "organisation",
            "page=1&pagesize=1",
            "what it proves",
            "tenantid",
        ]:
            self.assertIn(needle, section, f"C1 缺少验证点: {needle}")

    def test_c2_covers_all_three_statuses_and_causes(self) -> None:
        start = self.text.index("## C2 — Failure diagnosis")
        end = self.text.index("## C3 — Incremental synchronisation")
        section = self.text[start:end].lower()
        for needle in [
            "401",
            "403",
            "404",
            "expired",
            "insufficient_scope",
            "xero-tenant-id",
            "permission",
            "configuration",
            "do not retry",
        ]:
            self.assertIn(needle, section, f"C2 缺少诊断要素: {needle}")

    def test_c3_covers_incremental_sync_requirements(self) -> None:
        start = self.text.index("## C3 — Incremental synchronisation")
        end = self.text.index("## C4 — Rate limits")
        section = self.text[start:end].lower()
        for needle in [
            "pagination",
            "if-modified-since",
            "pagesize",
            "cursor",
            "duplicate",
            "partial failure",
            "checkpoint",
            "replay",
            "idempotent",
            "webhooks",
        ]:
            self.assertIn(needle, section, f"C3 缺少增量同步要素: {needle}")

    def test_c4_covers_rate_limit_headers_backoff_and_errors(self) -> None:
        start = self.text.index("## C4 — Rate limits")
        end = self.text.index("## C5 — Data integrity")
        section = self.text[start:end].lower()
        for needle in [
            "429",
            "retry-after",
            "x-rate-limit-problem",
            "x-daylimit-remaining",
            "backoff",
            "jitter",
            "concurrency",
            "retry budget",
            "scheduling",
            "do not retry",
        ]:
            self.assertIn(needle, section, f"C4 缺少限流要素: {needle}")

    def test_c5_covers_idempotency_and_reconciliation(self) -> None:
        start = self.text.index("## C5 — Data integrity")
        end = self.text.index("## C6 — Observability and security")
        section = self.text[start:end].lower()
        for needle in [
            "idempotency-key",
            "6 minutes",
            "128 characters",
            "timeout",
            "reconciliation",
            "outbox",
            "new key",
            "same key",
        ]:
            self.assertIn(needle, section, f"C5 缺少数据完整性要素: {needle}")

    def test_c6_covers_observability_and_security(self) -> None:
        start = self.text.index("## C6 — Observability and security")
        end = self.text.index("## Test design")
        section = self.text[start:end].lower()
        for needle in [
            "correlation_id",
            "metrics",
            "alerts",
            "never log",
            "secret manager",
            "rotate",
            "refresh token",
            "multi-tenant",
        ]:
            self.assertIn(needle, section, f"C6 缺少可观测/安全要素: {needle}")

    def test_test_design_includes_scenarios_and_methods(self) -> None:
        start = self.text.index("## Test design")
        end = self.text.index("## References")
        section = self.text[start:end].lower()
        for needle in [
            "positive",
            "boundary",
            "exception",
            "decision table",
            "fault injection",
            "concurrency",
            "security test",
            "c1-",
            "c2-",
            "c3-",
            "c4-",
            "c5-",
            "c6-",
        ]:
            self.assertIn(needle, section, f"测试设计缺少要素: {needle}")

    def test_references_are_official_xero_documentation(self) -> None:
        references = self.text[self.text.index("## References") :]
        reference_urls = _extract_urls(references)
        self.assertTrue(reference_urls, "References 章节没有包含任何官方文档链接")
        for url in reference_urls:
            self.assertTrue(
                url.startswith("https://developer.xero.com/"),
                f"存在非 Xero 官方文档引用: {url}",
            )
        missing = sorted(REQUIRED_XERO_URLS - reference_urls)
        self.assertEqual(missing, [], f"缺少关键官方文档引用: {missing}")

    def test_no_placeholders_or_secret_material(self) -> None:
        for marker in ("TODO", "FIXME", "待补充", "占位", "TaskCPlaceholder"):
            self.assertNotIn(marker, self.text, f"答案中不应残留占位内容: {marker}")
        secret_patterns = [
            r"Bearer\s+[A-Za-z0-9._-]{20,}",
            r"\bAKIA[0-9A-Z]{16}\b",
            r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
            r"\bsk-[A-Za-z0-9]{20,}\b",
        ]
        for pattern in secret_patterns:
            self.assertIsNone(
                re.search(pattern, self.text),
                f"答案疑似包含真实凭证: {pattern}",
            )


if __name__ == "__main__":
    unittest.main()