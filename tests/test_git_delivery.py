import json
import io
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import call, patch

import git_delivery as delivery
from tests import test_artifacts as fixture


class GitDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.room = fixture.ArtifactTest()
        self.room.setUp()
        self.addCleanup(self.room.doCleanups)
        scratch = tempfile.TemporaryDirectory(prefix="flowroom-git-test-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = self.room.db
        self.run = self.room.turn((0, "host", "host"), "start", topic="Git delivery", mode="proposal")["run_id"]
        self.room.run = self.run
        self.remote = self.root / "origin.git"
        self.docs = f"docs/flowroom-run-{self.run}.md"

    def approve(self, files):
        room, sentences = self.room, fixture.SENTENCES
        mains = [(seat, "main", "gemini") for seat in range(1, 5)]
        proposals = [room.turn(actor, "post", kind="proposal", sentences=sentences)["event_id"] for actor in mains]
        for i, actor in enumerate(mains):
            room.turn(actor, "post", kind="rebuttal", refs=[proposals[(i + 1) % 4]], sentences=sentences)
        room.coordinator("post", kind="spec", sentences=sentences)
        allocations, parent_lease = room.allocate(list(files))
        (parent, parent_actor), (child, child_actor) = allocations
        child_lease = room.turn(child_actor, "claim", task_id=child)["lease"]
        for (task, actor, lease), name in zip(
            [(child, child_actor, child_lease), (parent, parent_actor, parent_lease)], reversed(files),
        ):
            artifact = room.call_artifact(actor, "artifact_put", task_id=task, lease=lease, files={name: files[name]})["artifact"]
            room.turn(actor, "submit", task_id=task, lease=lease, artifact=artifact, sentences=sentences, guard=True)
        digest = room.call_artifact((4, "main", "gemini"), "candidate_build")["artifact"]
        with closing(room.artifacts.connect()) as db, db:
            receipt = room.artifacts.receipt(db, self.run, digest, "local-verifier", {"independent check": True})
        room.coordinator("candidate", artifact=digest, evidence=receipt["evidence"], guard=True)
        refs = room.review(digest, "approve")
        self.assertEqual(room.coordinator("decide", artifact=digest, refs=refs, verdict="accepted",
                                          sentences=sentences, guard=True)["stage"], "test")
        room.turn((1, "tester", "codex"), "test_report", artifact=digest, evidence=receipt["evidence"],
                  passed=True, sentences=sentences)
        self.assertEqual(room.turn((4, "docs", "claude"), "docs_publish", artifact=digest,
                                   markdown="# Run report\n")["stage"], "accepted")
        return digest

    def refs(self):
        return delivery.git("--git-dir", self.remote, "rev-list", "--parents", "main").decode().splitlines()

    def seed_existing(self, *, links=False):
        delivery.git("init", "--bare", "--initial-branch=main", self.remote)
        work = self.root / "seed"
        delivery.git("clone", self.remote, work)
        (work / "keep.txt").write_bytes(b"existing\n")
        (work / "src.txt").write_bytes(b"before\n")
        (work / "opaque.dat").write_bytes(b"\xff\x00unchanged")
        delivery.git("-C", work, "add", "keep.txt", "src.txt", "opaque.dat")
        delivery.git("-C", work, "update-index", "--chmod=+x", "--", "src.txt")
        delivery.git("-C", work, "commit", "-m", "Baseline")
        if links:
            head = delivery.git("-C", work, "rev-parse", "HEAD").decode().strip()
            outside = self.root / "protected"
            outside.mkdir()
            (outside / "sentinel.txt").write_text("preserve", encoding="utf-8")
            link = delivery.git("-C", work, "hash-object", "-w", "--stdin",
                                data=str(outside).encode("utf-8")).decode().strip()
            delivery.git("-C", work, "update-index", "--add", "--cacheinfo", f"120000,{link},alias")
            delivery.git("-C", work, "update-index", "--add", "--cacheinfo", f"160000,{head},external")
            delivery.git("-C", work, "commit", "-m", "Existing link entries")
        delivery.git("-C", work, "push", "origin", "HEAD:refs/heads/main")
        return work

    def bind_existing(self, work, names):
        files = {name: delivery.git("--git-dir", self.remote, "show", f"main:{name}").decode("utf-8") for name in names}
        with closing(self.room.artifacts.connect()) as db, db:
            base = self.room.artifacts.store(db, self.run, -1, files)
            db.execute("UPDATE runs SET base_artifact=? WHERE id=?", (base, self.run))
        target, helpers = delivery.configured_remote(work, "origin")
        bound = delivery.bind_target(self.db, self.run, target, "main", helpers)
        result = self.room.turn((2, "builder", "codex"), "read")
        self.assertEqual(result["runs"][0]["base_artifact"], base)
        self.assertEqual(self.room.call_artifact((2, "builder", "codex"), "artifact_get", artifact=base)["files"], files)
        return bound

    def test_initializes_inside_existing_checkout_and_merges_exact_accepted_bytes(self):
        outer = self.root / "outer"
        outer.mkdir()
        delivery.git("-C", outer, "init", "-b", "main")
        (outer / "owner.txt").write_bytes(b"don't touch\n")
        delivery.git("-C", outer, "add", "owner.txt")
        delivery.git("-C", outer, "commit", "-m", "Host work")
        head = delivery.git("-C", outer, "rev-parse", "HEAD")
        self.remote = outer / "room.git"
        self.assertIsNone(delivery.delivery_status(self.db, self.run))
        initial = delivery.init_target(self.db, self.run, self.remote, "main")
        self.assertEqual(initial["state"], "bound")
        self.assertEqual(delivery.sync_once(self.db, self.run)["state"], "waiting_approval")
        files = {"소스.txt": "데이터\r\n", "nested/check.py": "print(1)\n"}
        digest = self.approve(files)
        status = delivery.sync_once(self.db, self.run)
        self.assertEqual(status["state"], "synced", status)
        self.assertEqual(status["candidate"], digest)
        self.assertEqual(status["merge_commit"], status["remote_oid"])
        self.assertEqual(self.refs()[0].split(), [status["merge_commit"], initial["base_oid"], status["feature_commit"]])
        for name, text in {**files, self.docs: "# Run report\n"}.items():
            blob = delivery.git("--git-dir", self.remote, "show", f"main:{name}")
            self.assertEqual(blob, text.encode("utf-8"))
        refs = self.refs()
        self.assertEqual(delivery.sync_once(self.db, self.run)["merge_commit"], status["merge_commit"])
        self.assertEqual(self.refs(), refs)
        self.assertEqual(delivery.git("-C", outer, "rev-parse", "HEAD"), head)
        self.assertEqual((outer / "owner.txt").read_bytes(), b"don't touch\n")
        self.assertNotIn(str(self.remote), json.dumps(status))

    def test_binds_existing_bytes_for_builder_and_preserves_unrelated_modes_and_changes(self):
        work = self.seed_existing(links=True)
        bound = self.bind_existing(work, ["src.txt", "keep.txt"])
        (work / "keep.txt").write_bytes(b"Other user's uncommitted work\r\n")
        before = delivery.git("-C", work, "status", "--porcelain=v1", "-z")
        self.assertTrue(before)
        digest = self.approve({"src.txt": "새 내용\r\n", "new.txt": "new\n"})
        status = delivery.sync_once(self.db, self.run)
        self.assertEqual(status["state"], "synced", status)
        remote = ("--git-dir", self.remote)
        paths = delivery.git(*remote, "diff-tree", "--name-only", "-r", "-z", bound["base_oid"], "main")
        self.assertEqual(set(paths.rstrip(b"\0").decode().split("\0")), {"src.txt", "new.txt", self.docs})
        for path, body in self.room.artifacts.release_files(self.run, digest).items():
            self.assertEqual(delivery.git(*remote, "show", f"main:{path}"), body.encode("utf-8"))
        for path, mode in [("src.txt", b"100755"), ("alias", b"120000"), ("external", b"160000")]:
            self.assertTrue(delivery.git(*remote, "ls-tree", "main", "--", path).startswith(mode + b" "))
        self.assertEqual(delivery.git(*remote, "show", "main:opaque.dat"), b"\xff\x00unchanged")
        self.assertEqual(delivery.git(*remote, "rev-parse", "main^{tree}"),
                         delivery.git(*remote, "rev-parse", "main^2^{tree}"))
        self.assertEqual(delivery.git("-C", work, "status", "--porcelain=v1", "-z"), before)
        self.assertEqual((work / "keep.txt").read_bytes(), b"Other user's uncommitted work\r\n")
        self.assertEqual(delivery.git("-C", work, "rev-parse", "HEAD").strip().decode(), bound["base_oid"])

    def test_rejects_git_symlink_gitlink_and_unapproved_existing_alias(self):
        work = self.seed_existing(links=True)
        bound = self.bind_existing(work, ["src.txt"])
        location = ("--git-dir", self.remote)
        for name in ("alias/sentinel.txt", "external/new.txt", "ALIAS/new.txt"):
            with self.subTest(name=name), self.assertRaisesRegex(delivery.DeliveryError, "^git_path_collision$"):
                delivery.vetted_tree(location, bound["base_oid"], {}, {name: "unexpected"})
        with self.assertRaisesRegex(delivery.DeliveryError, "^git_path_missing_from_base$"):
            delivery.vetted_tree(location, bound["base_oid"], {}, {"KEEP.TXT": "unexpected"})
        self.approve({"src.txt": "after\n", "alias/sentinel.txt": "Unexpected"})
        status = delivery.sync_once(self.db, self.run)
        self.assertEqual(status["error"], "git_path_collision", status)
        self.assertEqual(self.refs()[0].split()[0], bound["base_oid"])
        self.assertEqual((self.root / "protected" / "sentinel.txt").read_text(encoding="utf-8"), "preserve")

    def test_blocks_concurrent_advance(self):
        work = self.seed_existing()
        bound = self.bind_existing(work, ["src.txt"])
        self.approve({"src.txt": "after\n", "new.txt": "new\n"})
        racer = self.root / "racer"
        delivery.git("clone", self.remote, racer)
        (racer / "keep.txt").write_bytes(b"concurrent\n")
        delivery.git("-C", racer, "add", "keep.txt")
        delivery.git("-C", racer, "commit", "-m", "Advance target")
        normal_git = delivery.git
        raced = False

        def advance(*args, **kwargs):
            nonlocal raced
            if kwargs.get("guard") and not raced:
                raced = True
                normal_git("-C", racer, "push", "origin", "HEAD:refs/heads/main")
            return normal_git(*args, **kwargs)

        with patch.object(delivery, "git", side_effect=advance):
            status = delivery.sync_once(self.db, self.run)
        self.assertTrue(raced)
        self.assertEqual(status["state"], "target_advanced", status)
        self.assertEqual(status["base_oid"], bound["base_oid"])
        self.assertIsNotNone(status["merge_commit"])
        self.assertEqual(delivery.git("--git-dir", self.remote, "show", "main:keep.txt"), b"concurrent\n")
        self.assertEqual(delivery.git("--git-dir", self.remote, "show", "main:src.txt"), b"before\n")
        self.assertEqual(delivery.sync_once(self.db, self.run)["state"], "target_advanced")

    def test_push_guard_refuses_concurrent_rewind(self):
        work = self.seed_existing()
        earlier = delivery.git("-C", work, "rev-parse", "HEAD").decode().strip()
        delivery.git("-C", work, "commit", "--allow-empty", "-m", "Current baseline")
        delivery.git("-C", work, "push", "origin", "HEAD:refs/heads/main")
        bound = self.bind_existing(work, ["src.txt"])
        self.approve({"src.txt": "after\n", "new.txt": "new\n"})
        normal_git = delivery.git
        raced = False

        def rewind(*args, **kwargs):
            nonlocal raced
            if kwargs.get("guard") and not raced:
                raced = True
                normal_git("--git-dir", self.remote, "update-ref", "refs/heads/main", earlier, bound["base_oid"])
            return normal_git(*args, **kwargs)

        with patch.object(delivery, "git", side_effect=rewind):
            status = delivery.sync_once(self.db, self.run)
        self.assertTrue(raced)
        self.assertEqual(status["state"], "target_advanced", status)
        self.assertEqual(status["remote_oid"], earlier)
        self.assertEqual(self.refs()[0].split()[0], earlier)

    def test_rejects_redirected_local_store_and_windows_tree_aliases(self):
        initial = delivery.init_target(self.db, self.run, self.remote, "main")
        self.approve({"a.txt": "A", "b.txt": "B"})
        with patch.object(delivery, "local_bare", return_value=self.root / "redirected.git"):
            status = delivery.sync_once(self.db, self.run)
        self.assertEqual(status["error"], "local_remote_redirected")
        self.assertEqual(self.refs(), [initial["base_oid"]])
        tree = b"100644 blob aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\tAlias\\Leaf.txt.\0"
        for path in ("alias", "alias/leaf.txt"):
            with self.subTest(path=path), patch.object(delivery, "git", return_value=tree):
                with self.assertRaisesRegex(delivery.DeliveryError, "^git_path_missing_from_base$"):
                    delivery.vetted_tree((), initial["base_oid"], {}, {path: "unexpected"})

    def test_recovers_verified_push_after_fresh_fetch_fails(self):
        delivery.init_target(self.db, self.run, self.remote, "main")
        self.approve({"a.txt": "A", "b.txt": "B"})
        fetch = delivery.fetched_tip
        count = 0

        def disconnected_after_push(*args, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                raise delivery.DeliveryError("target_unavailable")
            return fetch(*args, **kwargs)

        with patch.object(delivery, "fetched_tip", side_effect=disconnected_after_push):
            status = delivery.sync_once(self.db, self.run)
        self.assertEqual(status["state"], "unverified", status)
        refs = self.refs()
        self.assertEqual(refs[0].split()[0], status["merge_commit"])
        self.assertEqual(delivery.sync_once(self.db, self.run)["state"], "synced")
        self.assertEqual(self.refs(), refs)

    def test_refuses_missing_receipt_and_network_transport_without_opt_in(self):
        delivery.init_target(self.db, self.run, self.remote, "main")
        digest = self.approve({"a.txt": "A", "b.txt": "B"})
        with closing(self.room.artifacts.connect()) as db, db:
            db.execute("DELETE FROM receipts WHERE run_id=? AND artifact=?", (self.run, digest))
        self.assertEqual(delivery.sync_once(self.db, self.run)["error"], "passed_receipt_required")
        external = self.root / "configuration"
        external.mkdir()
        delivery.git("-C", external, "init")
        delivery.git("-C", external, "remote", "add", "untrusted", "https://github.com/example/project.git")
        subdirectory = external / "nested"
        subdirectory.mkdir()
        with self.assertRaisesRegex(delivery.DeliveryError, "^repository_root_required$"):
            delivery.configured_remote(subdirectory, "untrusted")
        with self.assertRaisesRegex(delivery.DeliveryError, "^network_opt_in_required$"):
            delivery.configured_remote(external, "untrusted")
        self.assertEqual(delivery.configured_remote(external, "untrusted", allow_network=True)[0],
                         "https://github.com/example/project.git")
        for url in ("ssh://git@github.com/team/project.git", "git@github.com:team/project.git"):
            self.assertTrue(delivery.network_remote(url))
        for url in ("http://github.com/team/project.git", "ext::git host", "https://token@github.com/team/project.git",
                    "https://github.com/team/repo.git?token=secret", "git@github.com:../../private.git"):
            self.assertFalse(delivery.network_remote(url))

    def test_seven_hour_watch_syncs_only_after_approval(self):
        self.remote.mkdir()
        initial = delivery.init_target(self.db, self.run, self.remote, "main")
        output = io.StringIO()
        args = ["--db", str(self.db), "sync", str(self.run), "--watch"]

        def approve_during_wait(_):
            self.assertEqual(self.refs(), [initial["base_oid"]])
            self.approve({"a.txt": "A", "b.txt": "B"})

        with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as error:
            delivery.main([*args, "25201"])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("0 and 25200 seconds", stderr.getvalue())
        with (patch.object(delivery.time, "sleep", side_effect=approve_during_wait) as wait,
              patch.object(delivery.time, "monotonic", side_effect=[0, 25199, 25200]), redirect_stdout(output)):
            result = delivery.main([*args, "25200"])
        self.assertEqual(result, 0, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())["state"], "synced")
        wait.assert_called_once_with(1)

    def test_bind_url_pins_https_branch_without_publishing(self):
        url = "https://github.com/example/project.git"
        oid = "a" * 40
        location = ("-C", self.root / "mock-clone")
        output = io.StringIO()
        with (patch.object(delivery, "clone_target", return_value=location) as clone,
              patch.object(delivery, "fetched_tip", return_value=oid) as fetch,
              patch.object(delivery, "credential_helpers", return_value=["manager"]) as helpers,
              patch.object(delivery, "publish") as publish, redirect_stdout(output)):
            result = delivery.main(["--db", str(self.db), "bind-url", str(self.run), url,
                                    "--branch", "event/main", "--allow-network"])
        self.assertEqual(result, 0, output.getvalue())
        self.assertEqual(delivery.delivery_status(self.db, self.run), json.loads(output.getvalue()))
        self.assertEqual(json.loads(output.getvalue())["state"], "bound")
        self.assertEqual(json.loads(output.getvalue())["base_oid"], oid)
        self.assertEqual(clone.call_args.args[1:], (url, "event/main"))
        self.assertEqual(clone.call_args.kwargs, {"network": True, "helpers": ["manager"]})
        fetch.assert_called_once_with(location, "refs/heads/event/main", network=True, helpers=["manager"])
        helpers.assert_called_once_with()
        publish.assert_not_called()

    def test_bind_url_rejects_non_https_credentials_and_missing_opt_in(self):
        url = "https://github.com/example/project.git"
        prefix = ["--db", str(self.db), "bind-url", str(self.run)]
        invalid_urls = (
            "http://github.com/example/project.git", "git@github.com:example/project.git",
            "ssh://git@github.com/example/project.git", "file:///tmp/project.git",
            "https://user:secret@github.com/example/project.git",
            f"{url}?token=secret", f"{url}#fragment",
        )
        cases = [([url], "network_opt_in_required")]
        cases.extend(([value, "--allow-network"], "invalid_network_remote") for value in invalid_urls)
        with patch.object(delivery, "bind_target") as bind, patch.object(delivery, "credential_helpers") as helpers:
            for args, error in cases:
                with self.subTest(error=error, url=args[0]), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(delivery.main([*prefix, *args]), 2)
                    self.assertEqual(json.loads(output.getvalue()), {"state": "blocked", "error": error})
        bind.assert_not_called()
        helpers.assert_not_called()
        self.assertIsNone(delivery.delivery_status(self.db, self.run))

    def test_url_credential_helpers_use_only_system_and_global_allowlisted_values(self):
        with patch.object(delivery, "git", side_effect=[
            CompletedProcess([], 0, stdout=b"manager\n!arbitrary-command\n"),
            CompletedProcess([], 0, stdout=b"manager\nwincred\n"),
        ]) as git:
            self.assertEqual(delivery.credential_helpers(), ["manager", "wincred"])
        self.assertEqual(git.call_args_list, [
            call("config", section, "--no-includes", "--get-all", "credential.helper", check=False, host_config=True)
            for section in ("--system", "--global")
        ])


if __name__ == "__main__":
    unittest.main()
