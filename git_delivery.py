"""Host-only delivery of an accepted room snapshot to a dedicated Git remote."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
from urllib.parse import urlsplit

from artifacts import Artifacts, encode_files


MAX_WATCH_SECONDS = 7 * 60 * 60
SCHEMA = """CREATE TABLE IF NOT EXISTS git_deliveries(
    run_id INTEGER PRIMARY KEY, remote_path TEXT NOT NULL, target TEXT NOT NULL,
    base_oid TEXT NOT NULL, base_artifact TEXT, bound_at INTEGER NOT NULL,
    state TEXT NOT NULL, candidate TEXT, feature_commit TEXT, merge_commit TEXT,
    remote_oid TEXT, updated_at INTEGER NOT NULL, error TEXT, verified_at INTEGER,
    network INTEGER NOT NULL, helpers TEXT NOT NULL
)"""
STATUS_FIELDS = ("state", "target", "base_oid", "candidate", "feature_commit",
                 "merge_commit", "remote_oid", "updated_at", "error", "verified_at")
SAFE_CREDENTIAL_HELPERS = {"manager", "manager-core", "osxkeychain", "libsecret", "wincred", "cache"}
PUSH_GUARD = """#!/bin/sh
set -eu
read -r local_ref local_oid remote_ref remote_oid || exit 1
[ "$local_oid" = "$FLOWROOM_PUSH_COMMIT" ] &&
[ "$remote_ref" = "$FLOWROOM_PUSH_TARGET" ] &&
[ "$remote_oid" = "$FLOWROOM_PUSH_BASE" ] &&
! read -r extra
"""


class DeliveryError(RuntimeError):
    """An operator-facing error code without paths, credentials or arbitrary Git output."""


def git(*args, data=None, timestamp=None, guard=None, check=True, network=False, helpers=(), host_config=False):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_OPTIONAL_LOCKS="0", GIT_AUTHOR_NAME="Flowroom", GIT_COMMITTER_NAME="Flowroom",
               GIT_AUTHOR_EMAIL="flowroom@localhost", GIT_COMMITTER_EMAIL="flowroom@localhost")
    if not host_config:
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    if timestamp is not None:
        env.update(GIT_AUTHOR_DATE=f"{timestamp} +0000", GIT_COMMITTER_DATE=f"{timestamp} +0000")
    if guard:
        env.update(zip(("FLOWROOM_PUSH_TARGET", "FLOWROOM_PUSH_BASE", "FLOWROOM_PUSH_COMMIT"), guard))
    options = ["-c", "protocol.allow=never", "-c", "protocol.file.allow=always", "-c", "commit.gpgsign=false"]
    if network:
        if any(helper not in SAFE_CREDENTIAL_HELPERS for helper in helpers):
            raise DeliveryError("unsupported_credential_helper")
        options += ["-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always",
                    "-c", "http.followRedirects=false", "-c", "http.sslVerify=true",
                    "-c", "core.sshCommand=ssh -o BatchMode=yes", "-c", "credential.helper="]
        for helper in helpers:
            options += ["-c", f"credential.helper={helper}"]
    try:
        result = subprocess.run(
            ["git", *options, *map(str, args)],
            input=data, capture_output=True, env=env, timeout=15,
        )
    except FileNotFoundError:
        raise DeliveryError("git_missing") from None
    except subprocess.TimeoutExpired:
        raise DeliveryError("git_timeout") from None
    if check and result.returncode:
        raise DeliveryError("git_failed")
    return result if not check else result.stdout


def connect(db_path, read_only=False):
    path = Path(db_path).resolve()
    uri = path.as_uri() + ("?mode=ro" if read_only else "?mode=rw")
    db = sqlite3.connect(uri, uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def delivery_status(db_path, run_id):
    """Public status fields only. The caller is responsible for room authorization."""
    if not Path(db_path).is_file():
        return None
    with closing(connect(db_path, read_only=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='git_deliveries'").fetchone():
            return None
        row = db.execute("SELECT * FROM git_deliveries WHERE run_id=?", (run_id,)).fetchone()
        return {key: row[key] for key in STATUS_FIELDS} if row else None


def store_status(db_path, run, state, *, error=None, remote=None):
    with closing(connect(db_path)) as db, db:
        now = int(time.time())
        db.execute(
            """UPDATE git_deliveries SET state=?, updated_at=?, error=?,
               remote_oid=COALESCE(?, remote_oid),
               verified_at=CASE WHEN ?='synced' THEN ? ELSE verified_at END
               WHERE run_id=? AND (verified_at IS NULL OR ? IN ('synced', 'remote_rewritten'))""",
            (state, now, error, remote, state, now, run, state),
        )


def proposal_base(db, run):
    row = db.execute("SELECT stage,base_artifact FROM runs WHERE id=?", (run,)).fetchone()
    if not row or row["stage"] != "proposal":
        raise DeliveryError("binding_requires_proposal")
    return row["base_artifact"]


def target_ref(branch):
    if (not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,119}", branch)
            or git("check-ref-format", f"refs/heads/{branch}", check=False).returncode):
        raise DeliveryError("invalid_target")
    return f"refs/heads/{branch}"


def local_bare(path):
    path = Path(path).resolve(strict=True)
    if not path.is_dir() or git("--git-dir", path, "rev-parse", "--is-bare-repository").strip() != b"true":
        raise DeliveryError("local_bare_remote_required")
    return path


def network_remote(name):
    host = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
    part = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
    path = rf"{part}(?:/{part})*"
    if re.fullmatch(rf"[A-Za-z0-9_][A-Za-z0-9_.-]*@{host}:{path}", name):
        return True
    if not name.startswith(("https://", "ssh://")) or any(ch.isspace() for ch in name):
        return False
    try:
        parsed = urlsplit(name)
        port = parsed.port
    except ValueError:
        return False
    return bool(
        re.fullmatch(host, parsed.hostname or "") and re.fullmatch(rf"/{path}", parsed.path)
        and (port is None or 1 <= port <= 65535) and parsed.password is None
        and (parsed.username is None or parsed.scheme == "ssh" and re.fullmatch(part, parsed.username))
        and not parsed.query and not parsed.fragment and not any(ch in name for ch in "?#%\\")
    )


def credential_helpers(repository=None):
    helpers = []
    location = ("-C", repository) if repository is not None else ()
    sections = ("--system", "--global", "--local") if location else ("--system", "--global")
    for section in sections:
        result = git(*location, "config", section, "--no-includes", "--get-all", "credential.helper",
                     check=False, host_config=True)
        for name in result.stdout.decode("utf-8", errors="replace").splitlines():
            if not name:
                helpers.clear()
            elif name in SAFE_CREDENTIAL_HELPERS and name not in helpers:
                helpers.append(name)
    return helpers


def configured_remote(repository, remote, allow_network=False):
    repository = Path(repository).resolve(strict=True)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,59}", remote):
        raise DeliveryError("invalid_remote_name")
    kind = git("-C", repository, "rev-parse", "--is-bare-repository").strip()
    where = "--absolute-git-dir" if kind == b"true" else "--show-toplevel"
    owner = Path(git("-C", repository, "rev-parse", where).decode("utf-8").strip()).resolve()
    if owner != repository:
        raise DeliveryError("repository_root_required")
    key = f"remote.{remote}"
    url = git("-C", repository, "config", "--local", "--no-includes", "--get-all", f"{key}.url",
              check=False)
    push = git("-C", repository, "config", "--local", "--no-includes", "--get-all", f"{key}.pushurl",
               check=False)
    names = url.stdout.decode("utf-8").splitlines()
    if (url.returncode or len(names) != 1 or push.returncode not in (0, 1)
            or (push.returncode == 0 and push.stdout != url.stdout)):
        raise DeliveryError("single_local_remote_required")
    name = names[0]
    if network_remote(name):
        if not allow_network:
            raise DeliveryError("network_opt_in_required")
        return name, credential_helpers(repository) if name.startswith("https://") else []
    # Remote helpers, URL rewrites and embedded credentials are outside this CLI.
    if not name or ":" in name[2:] or (":" in name and not re.match(r"^[A-Za-z]:[/\\]", name)):
        raise DeliveryError("local_bare_remote_required")
    if name.startswith(("//", "\\")):
        raise DeliveryError("local_bare_remote_required")
    return local_bare(repository / name), []


def bare_tip(remote, ref):
    result = git("--git-dir", remote, "rev-parse", "--verify", f"{ref}^{{commit}}", check=False)
    if result.returncode:
        raise DeliveryError("target_unavailable")
    return result.stdout.decode("ascii").strip()


def bind_target(db_path, run, remote, branch, helpers=()):
    ref = target_ref(branch)
    now = int(time.time())
    network = isinstance(remote, str) and network_remote(remote)
    with closing(connect(db_path, read_only=True)) as db:
        previous = delivery_status(db_path, run)
        base = None if previous else proposal_base(db, run)
        files = Artifacts.snapshot(db, run, base, -1) if base else {}
    if not previous:
        if base and encode_files(files)[0] != base:
            raise DeliveryError("base_snapshot_mismatch")
        if network:
            with tempfile.TemporaryDirectory(prefix="flowroom-git-binding-") as temp:
                location = clone_target(Path(temp) / "project", remote, branch, network=True, helpers=helpers)
                oid = fetched_tip(location, ref, network=True, helpers=helpers)
                if base:
                    vetted_tree(location, oid, files, files)
        else:
            oid = bare_tip(remote, ref)
            if base:
                vetted_tree(("--git-dir", remote), oid, files, files)
    with closing(connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(SCHEMA)
        previous = db.execute("SELECT remote_path,target FROM git_deliveries WHERE run_id=?", (run,)).fetchone()
        if previous and (previous["remote_path"], previous["target"]) != (str(remote), branch):
            raise DeliveryError("binding_immutable")
        if not previous:
            if proposal_base(db, run) != base:
                raise DeliveryError("base_binding_changed")
            db.execute(
                """INSERT INTO git_deliveries(run_id,remote_path,target,base_oid,base_artifact,bound_at,state,updated_at,network,helpers)
                   VALUES(?,?,?,?,?,?,'bound',?,?,?)""",
                (run, str(remote), branch, oid, base, now, now, int(network), json.dumps(list(helpers))),
            )
    return delivery_status(db_path, run)


def init_target(db_path, run, remote, branch):
    path = Path(remote).resolve()
    if path.exists():
        previous = delivery_status(db_path, run)
        if previous:
            return bind_target(db_path, run, local_bare(path), branch)
        if not path.is_dir() or any(path.iterdir()):
            raise DeliveryError("new_bare_path_required")
    ref = target_ref(branch)
    with closing(connect(db_path, read_only=True)) as db:
        if proposal_base(db, run):
            raise DeliveryError("new_remote_requires_empty_base")
    if not path.parent.is_dir() or any(part.casefold() == ".git" for part in path.parts):
        raise DeliveryError("new_bare_path_required")
    if any((parent / "HEAD").is_file() and (parent / "objects").is_dir() and (parent / "refs").is_dir()
           for parent in path.parents):
        raise DeliveryError("new_bare_path_required")
    path.mkdir(exist_ok=True)
    if any(path.iterdir()):
        raise DeliveryError("new_bare_path_required")
    location = ("--git-dir", path)
    git(*location, "init", "--bare", f"--initial-branch={branch}", path)
    tree = git(*location, "mktree", data=b"").decode("ascii").strip()
    oid = git(*location, "commit-tree", tree, data=b"Initialize Flowroom project\n",
              timestamp=int(time.time())).decode("ascii").strip()
    git(*location, "update-ref", ref, oid)
    return bind_target(db_path, run, path, branch)


def released_snapshot(db_path, run, binding):
    with closing(connect(db_path, read_only=True)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT stage,candidate,base_artifact,workflow_version FROM runs WHERE id=?", (run,)).fetchone()
        if not row or row["stage"] != "accepted":
            raise DeliveryError("approval_closed" if row and row["stage"] in ("blocked", "cancelled") else "awaiting_approval")
        if row["base_artifact"] != binding["base_artifact"]:
            raise DeliveryError("base_binding_changed")
        digest = row["candidate"]
        receipt = db.execute("SELECT evidence,origin,passed,detail FROM receipts WHERE run_id=? AND artifact=?",
                             (run, digest)).fetchone()
        if not receipt or not receipt["passed"]:
            raise DeliveryError("passed_receipt_required")
        checks = json.loads(receipt["detail"])
        evidence = hashlib.sha256(f"{run}/{digest}/{receipt['origin']}/{receipt['detail']}".encode()).hexdigest()
        if not isinstance(checks, dict) or not checks or any(value is not True for value in checks.values()) or receipt["evidence"] != evidence:
            raise DeliveryError("receipt_mismatch")
        reviews = [json.loads(event["body"]) for event in db.execute(
            "SELECT body FROM events WHERE run_id=? AND kind='candidate' ORDER BY id DESC", (run,)
        )]
        if not any(event.get("artifact") == digest and event.get("evidence") == evidence and
                   event.get("checks_passed") is True for event in reviews):
            raise DeliveryError("receipt_not_linked")
        base = Artifacts.snapshot(db, run, binding["base_artifact"], -1) if binding["base_artifact"] else {}
        sources = Artifacts.snapshot(db, run, digest, 0)
        if encode_files(sources)[0] != digest or (binding["base_artifact"] and encode_files(base)[0] != binding["base_artifact"]):
            raise DeliveryError("snapshot_hash_mismatch")
        if sources != Artifacts.candidate_files(db, run) or not base.keys() <= sources.keys():
            raise DeliveryError("approved_scope_mismatch")
        manifest = Artifacts(db_path).release_files(run, digest)
        doc_path = f"docs/flowroom-run-{run}.md"
        extras = {doc_path} if row["workflow_version"] == 2 else set()
        if any(manifest.get(name) != body for name, body in sources.items()) or manifest.keys() - sources.keys() != extras:
            raise DeliveryError("release_manifest_mismatch")
        return digest, base, {name: body for name, body in manifest.items() if name not in base or base[name] != body}


def vetted_tree(location, oid, base, changes):
    tree = {}
    for line in git(*location, "ls-tree", "-r", "-t", "-z", oid).split(b"\0"):
        if not line:
            continue
        header, encoded = line.split(b"\t", 1)
        mode, kind, blob = header.decode("ascii").split()
        name = encoded.decode("utf-8", errors="surrogateescape")
        windows_alias = "/".join(part.rstrip(" .") for part in name.replace("\\", "/").split("/"))
        tree.setdefault(unicodedata.normalize("NFC", windows_alias).casefold(), []).append((name, mode, kind, blob))
    modes = {}
    for name in base.keys() | changes.keys():
        parts = name.split("/")
        for end in range(1, len(parts)):
            parent = "/".join(parts[:end])
            matches = tree.get(parent.casefold(), [])
            if matches and (len(matches) != 1 or matches[0][:3] != (parent, "040000", "tree")):
                raise DeliveryError("git_path_collision")
        matches = tree.get(name.casefold(), [])
        has_children = any(other.startswith(name.casefold() + "/") for other in tree)
        if name not in base:
            if matches or has_children:
                raise DeliveryError("git_path_missing_from_base")
            modes[name] = "100644"
            continue
        if has_children or len(matches) != 1 or matches[0][0] != name or matches[0][1] not in ("100644", "100755"):
            raise DeliveryError("git_base_path_mismatch")
        _, mode, _, blob = matches[0]
        if git(*location, "cat-file", "blob", blob) != base[name].encode("utf-8"):
            raise DeliveryError("git_base_content_mismatch")
        modes[name] = mode
    return modes


def clone_target(clone, remote, branch, **transport):
    # A neutral repository keeps discovery inside scratch even if the OS temp folder sits under a checkout.
    anchor = clone.parent / "anchor"
    git("--git-dir", anchor, "init", "--bare", anchor)
    result = git("--git-dir", anchor, "clone", "--no-checkout", "--no-local", "--no-tags", "--single-branch",
                 "--branch", branch, "--", remote, clone, check=False, **transport)
    if result.returncode:
        raise DeliveryError("target_unavailable")
    return "-C", clone


def fetched_tip(location, ref, **transport):
    result = git(*location, "fetch", "--no-tags", "origin", ref, check=False, **transport)
    if result.returncode:
        raise DeliveryError("target_unavailable")
    return git(*location, "rev-parse", "--verify", "FETCH_HEAD^{commit}").decode("ascii").strip()


def checkpoint(db_path, run, digest, feature, merge):
    with closing(connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT candidate,feature_commit,merge_commit FROM git_deliveries WHERE run_id=?", (run,)).fetchone()
        if row["candidate"] is not None and tuple(row) != (digest, feature, merge):
            raise DeliveryError("checkpoint_mismatch")
        db.execute(
            """UPDATE git_deliveries SET candidate=?,feature_commit=?,merge_commit=?,
               state='prepared',updated_at=?,error=NULL WHERE run_id=? AND verified_at IS NULL""",
            (digest, feature, merge, int(time.time()), run),
        )


def delivered(location, merge, tip):
    return merge is not None and not git(*location, "merge-base", "--is-ancestor", merge, tip, check=False).returncode


def publish(db_path, run, binding, digest, base, files):
    remote = binding["remote_path"]
    transport = {"network": bool(binding["network"]), "helpers": json.loads(binding["helpers"])}
    if not transport["network"]:
        remote = local_bare(remote)
        if remote != Path(binding["remote_path"]):
            raise DeliveryError("local_remote_redirected")
    elif not network_remote(remote):
        raise DeliveryError("invalid_network_remote")
    ref = target_ref(binding["target"])
    with tempfile.TemporaryDirectory(prefix="flowroom-git-delivery-") as temp:
        scratch = Path(temp)
        location = clone_target(scratch / "project", remote, binding["target"], **transport)
        base_oid = binding["base_oid"]
        tip = fetched_tip(location, ref, **transport)
        if binding["candidate"] and binding["candidate"] != digest:
            raise DeliveryError("checkpoint_mismatch")
        if delivered(location, binding["merge_commit"], tip):
            store_status(db_path, run, "synced", remote=tip)
            return
        if tip != base_oid or binding["verified_at"]:
            state = "remote_rewritten" if binding["verified_at"] else "target_advanced"
            store_status(db_path, run, state, error=state, remote=tip)
            return

        modes = vetted_tree(location, base_oid, base, files)
        git(*location, "read-tree", base_oid)
        entries = []
        for name, body in sorted(files.items()):
            blob = git(*location, "hash-object", "-w", "--stdin", data=body.encode("utf-8")).strip()
            entries.append(modes[name].encode() + b" " + blob + b"\t" + name.encode("utf-8") + b"\0")
        if entries:
            git(*location, "update-index", "-z", "--index-info", data=b"".join(entries))
        tree = git(*location, "write-tree").decode("ascii").strip()
        note = f"Flowroom-Run: {run}\nFlowroom-Artifact: {digest}\n"
        feature = git(*location, "commit-tree", tree, "-p", base_oid, timestamp=binding["bound_at"],
                      data=f"Apply accepted Flowroom snapshot {run}\n\n{note}".encode()).decode("ascii").strip()
        git(*location, "update-ref", f"refs/heads/castle923/flowroom-run-{run}", feature)
        merge = git(*location, "commit-tree", tree, "-p", base_oid, "-p", feature, timestamp=binding["bound_at"],
                    data=f"Merge accepted Flowroom snapshot {run}\n\n{note}".encode()).decode("ascii").strip()
        checkpoint(db_path, run, digest, feature, merge)

        # Check Git's advertised previous ref without asking Git to force any update.
        hooks = scratch / "hooks"
        hooks.mkdir()
        guard = hooks / "pre-push"
        guard.write_bytes(PUSH_GUARD.encode("ascii"))
        guard.chmod(0o755)
        try:
            pushed = git(*location, "-c", f"core.hooksPath={hooks.as_posix()}", "push", "--porcelain",
                         "origin", f"{merge}:{ref}", guard=(ref, base_oid, merge), check=False, **transport)
            push_error = "push_rejected" if pushed.returncode else "push_not_verified"
        except DeliveryError as error:
            push_error = str(error)
        try:
            tip = fetched_tip(location, ref, **transport)
        except DeliveryError:
            store_status(db_path, run, "unverified", error="push_not_verified")
            return
        if delivered(location, merge, tip):
            store_status(db_path, run, "synced", remote=tip)
        elif tip != base_oid:
            store_status(db_path, run, "target_advanced", error="target_advanced", remote=tip)
        else:
            store_status(db_path, run, "unverified", error=push_error, remote=tip)


def sync_once(db_path, run):
    with closing(connect(db_path, read_only=True)) as db:
        bound = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='git_deliveries'").fetchone()
        binding = db.execute("SELECT * FROM git_deliveries WHERE run_id=?", (run,)).fetchone() if bound else None
    if not binding:
        raise DeliveryError("binding_required")
    try:
        digest, base, files = released_snapshot(db_path, run, binding)
        publish(db_path, run, binding, digest, base, files)
    except DeliveryError as error:
        code = str(error)
        waiting = code == "awaiting_approval"
        store_status(db_path, run, "waiting_approval" if waiting else "blocked", error=None if waiting else code)
    except (ValueError, RuntimeError):
        store_status(db_path, run, "blocked", error="release_validation_failed")
    return delivery_status(db_path, run)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Synchronize an accepted Flowroom snapshot (host only).")
    parser.add_argument("--db", required=True, type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "bind", "bind-url", "sync", "status"):
        command = commands.add_parser(action)
        command.add_argument("run_id", type=int)
        if action in ("init", "bind"):
            command.add_argument("repository", type=Path)
        if action == "bind-url":
            command.add_argument("url")
        if action in ("init", "bind", "bind-url"):
            command.add_argument("--branch", default="main")
        if action == "bind":
            command.add_argument("--remote", default="origin")
        if action in ("bind", "bind-url"):
            command.add_argument("--allow-network", action="store_true")
        if action == "sync":
            command.add_argument("--watch", nargs="?", const=60, type=int, default=0, metavar="SECONDS")
    args = parser.parse_args(argv)
    if not 1 <= args.run_id <= 2**63 - 1 or not 0 <= getattr(args, "watch", 0) <= MAX_WATCH_SECONDS:
        parser.error(f"run must be positive and --watch must be between 0 and {MAX_WATCH_SECONDS} seconds")
    try:
        if args.action == "init":
            status = init_target(args.db, args.run_id, args.repository, args.branch)
        elif args.action == "bind":
            remote, helpers = configured_remote(args.repository, args.remote, args.allow_network)
            status = bind_target(args.db, args.run_id, remote, args.branch, helpers)
        elif args.action == "bind-url":
            if not args.allow_network:
                raise DeliveryError("network_opt_in_required")
            if not args.url.startswith("https://") or not network_remote(args.url):
                raise DeliveryError("invalid_network_remote")
            status = bind_target(args.db, args.run_id, args.url, args.branch, credential_helpers())
        elif args.action == "sync":
            deadline = time.monotonic() + args.watch
            while True:
                status = sync_once(args.db, args.run_id)
                remaining = deadline - time.monotonic()
                if status["state"] != "waiting_approval" or remaining <= 0:
                    break
                time.sleep(min(1, remaining))
        else:
            status = delivery_status(args.db, args.run_id) or {"state": "unbound"}
    except (DeliveryError, OSError, ValueError, sqlite3.Error) as error:
        print(json.dumps({"state": "blocked", "error": str(error) if isinstance(error, DeliveryError) else "local_configuration_error"}))
        return 2
    print(json.dumps(status, ensure_ascii=False))
    return 2 if status["state"] in ("blocked", "unverified", "remote_rewritten", "target_advanced", "waiting_approval") else 0


if __name__ == "__main__":
    raise SystemExit(main())
