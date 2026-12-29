import unittest

from scripts.owner_review import OWNER, is_generated_data, owner_approved, push_problems, review_status

BOT = "github-actions[bot]"


class PullRequests(unittest.TestCase):
    def test_owner_needs_no_approval(self):
        self.assertEqual(review_status(OWNER, ["nano/run_tms.sh"], False)[0], "success")

    def test_others_are_flagged_for_sensitive_and_unknown_paths(self):
        for path in ("nano/run_tms.sh", "scraper/items.py", ".github/workflows/x.yml", "site/worker.ts",
                     "site/src/main.ts", "data/raw/x.jsonl", "brand-new/file", "requirements.txt"):
            for author in ("stranger", "dependabot[bot]"):
                self.assertEqual(review_status(author, ["docs/a.md", path], False)[0], "failure", path)
        self.assertIn("Nano", review_status("x", ["scripts/a.py"], False)[1])

    def test_docs_pass_and_approval_clears(self):
        self.assertEqual(review_status("stranger", ["docs/a.md"], False)[0], "success")
        self.assertEqual(review_status("stranger", ["nano/a.sh"], True)[0], "success")

    def test_status_fits_the_api_limit(self):
        self.assertLessEqual(len(review_status("x", ["nano/a"] * 3000, False)[1]), 140)

    def test_only_the_owners_latest_verdict_on_this_commit_counts(self):
        def review(login, state, sha):
            return {"user": {"login": login}, "state": state, "commit_id": sha}
        ok = review(OWNER, "APPROVED", "new")
        self.assertTrue(owner_approved([ok, review(OWNER, "COMMENTED", "new")], "new"))
        self.assertFalse(owner_approved([review("stranger", "APPROVED", "new")], "new"))
        self.assertFalse(owner_approved([review(OWNER, "APPROVED", "old")], "new"))
        self.assertFalse(owner_approved([ok, review(OWNER, "CHANGES_REQUESTED", "new")], "new"))
        self.assertFalse(owner_approved([], "new"))


class MainPushes(unittest.TestCase):
    def test_price_updates_pass(self):
        files = ["data/raw/2026-12-29/tms.jsonl", "data/catalog.json", "data/site/cpu.json"]
        self.assertEqual(push_problems(BOT, "push", [("pc-parts-il-bot", files)]), [])
        self.assertEqual(push_problems(OWNER, "push", [("nano-sync-bot", files)]), [])

    def test_automation_touching_code_is_flagged(self):
        for actor, committer in ((BOT, "pc-parts-il-bot"), (BOT, OWNER), (OWNER, "nano-sync-bot")):
            self.assertEqual(push_problems(actor, "push", [(committer, ["data/a", "nano/x.sh"])]), ["nano/x.sh"])
        self.assertFalse(is_generated_data("data/matching/manual_products.json"))

    def test_owner_push_passes_and_strangers_and_rewrites_do_not(self):
        self.assertEqual(push_problems(OWNER, "push", [(OWNER, ["nano/x.sh"])]), [])
        self.assertTrue(push_problems("stranger", "push", []))
        self.assertTrue(push_problems(OWNER, "force_push", []))


if __name__ == "__main__":
    unittest.main()
