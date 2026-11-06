#!/usr/bin/env python3
"""Commit explicitly selected real changes and push the current branch to GitHub."""

import argparse
import os
import subprocess
import sys
from pathlib import Path


def run_git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        env=env,
        check=True,
        text=True,
        capture_output=True,
    )
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create one commit from explicitly named changed files using the current "
            "Git clock, then push it to a GitHub remote."
        )
    )
    parser.add_argument("--message", required=True, help="Commit message")
    parser.add_argument("--remote", default="origin", help="Git remote (default: origin)")
    parser.add_argument(
        "paths",
        nargs="+",
        help="Changed files to stage, relative to the repository root",
    )
    args = parser.parse_args()

    try:
        root = Path(run_git(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()
        branch = run_git(root, "branch", "--show-current")
        if not branch:
            raise ValueError("The repository is in detached HEAD state; check out a branch first.")

        remote_url = run_git(root, "remote", "get-url", args.remote)
        if "github.com" not in remote_url.lower():
            raise ValueError(f"Remote '{args.remote}' is not a GitHub URL.")

        paths = []
        for value in args.paths:
            path = (root / value).resolve()
            try:
                relative = path.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Path is outside the repository: {value}") from exc
            if not path.is_file():
                raise ValueError(f"Not a file: {value}")
            paths.append(str(relative))

        staged = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=root,
            check=False,
        )
        if staged.returncode == 1:
            raise ValueError("There are already staged changes. Commit or unstage them first.")
        if staged.returncode != 0:
            raise subprocess.CalledProcessError(staged.returncode, staged.args)

        env = os.environ.copy()
        env.pop("GIT_AUTHOR_DATE", None)
        env.pop("GIT_COMMITTER_DATE", None)

        subprocess.run(["git", "add", "--", *paths], cwd=root, check=True, env=env)
        staged = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=root,
            check=False,
        )
        if staged.returncode == 0:
            raise ValueError("The selected files contain no new changes to commit.")
        if staged.returncode != 1:
            raise subprocess.CalledProcessError(staged.returncode, staged.args)

        print(f"Repository: {root}")
        print(f"Branch: {branch}")
        print(f"Remote: {args.remote} ({remote_url})")
        print(f"Files: {', '.join(paths)}")
        print(f"Commit: {args.message}")
        print("Commit timestamps will use the current Git/system clock.")
        if input("Create the commit and push it now? [y/N] ").strip().lower() != "y":
            run_git(root, "reset", "--", *paths)
            print("Cancelled; selected changes were unstaged.")
            return 0

        subprocess.run(
            ["git", "commit", "-m", args.message],
            cwd=root,
            check=True,
            env=env,
        )
        commit = run_git(root, "rev-parse", "HEAD")
        try:
            subprocess.run(
                ["git", "push", "--set-upstream", args.remote, branch],
                cwd=root,
                check=True,
                env=env,
            )
        except subprocess.CalledProcessError:
            print(
                f"Commit {commit} was created locally, but pushing failed. "
                "Resolve the GitHub/remote error and push the branch manually.",
                file=sys.stderr,
            )
            return 1
        print(f"Pushed commit {commit}.")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Could not create and push commit: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
