#!/usr/bin/env python3
"""ghbin - install the latest GitHub release binary in one command.

    ghbin install cli/cli
    ghbin install sharkdp/bat --bin bat
    ghbin list BurntSushi/ripgrep

Single file, Python 3.8+, standard library only.
Set GITHUB_TOKEN (or GH_TOKEN) to raise the API limit from 60/h to 5000/h.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

API = "https://api.github.com"
UA = "ghbin/1.0"

OS_WORDS = {
    "linux": ["linux", "musl", "gnu"],
    "darwin": ["darwin", "macos", "osx", "apple"],
    "windows": ["windows", "win32", "win64", "mingw", "pc-windows"],
}
ARCH_WORDS = {
    "x86_64": ["x86_64", "x86-64", "amd64", "x64"],
    "aarch64": ["aarch64", "arm64"],
    "armv7": ["armv7", "armhf", "armv6"],
    "i686": ["i686", "i386", "x86"],
}
EXCLUDE = (
    "sha256", "sha512", "sha1", "checksum", "md5", ".sig", ".asc",
    ".json", ".txt", ".sbom", "sbom", "intoto", "provenance", "attestation",
    ".deb", ".rpm", ".apk", ".msi", ".pkg", ".dmg", ".appimage", ".snap",
    "source code", "changelog", "release-notes",
)
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar.xz", ".txz", ".zip", ".gz", ".bz2", ".xz")


def fail(msg):
    print("ghbin: " + msg, file=sys.stderr)
    raise SystemExit(1)


def os_key():
    p = sys.platform
    if p.startswith("linux"):
        return "linux"
    if p == "darwin":
        return "darwin"
    if p.startswith(("win", "cygwin", "msys")):
        return "windows"
    return p


def arch_key():
    m = platform.machine().lower()
    if m in ("x86_64", "amd64", "x64"):
        return "x86_64"
    if m in ("aarch64", "arm64"):
        return "aarch64"
    if m in ("i386", "i486", "i586", "i686", "x86"):
        return "i686"
    if m.startswith("arm"):
        return "armv7"
    return m


def http_json(path):
    """GET an api.github.com path. Returns (status_code, parsed_or_None)."""
    req = urllib.request.Request(API + path, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None
    except urllib.error.URLError as e:
        fail("network error: " + str(e.reason))


def get_release(repo, tag=None):
    if tag:
        code, data = http_json("/repos/%s/releases/tags/%s" % (repo, tag))
        if code != 200 or not data:
            fail("release %s not found in %s" % (tag, repo))
        return data
    code, data = http_json("/repos/%s/releases/latest" % repo)
    if code == 200 and data:
        return data
    if code in (403, 429):
        fail("GitHub API rate limit hit, set GITHUB_TOKEN and retry")
    if code != 404:
        fail("HTTP %s while reading releases of %s" % (code, repo))
    # no 'latest' marker: fall back to the newest stable release
    code, rels = http_json("/repos/%s/releases?per_page=30" % repo)
    if code in (403, 429):
        fail("GitHub API rate limit hit, set GITHUB_TOKEN and retry")
    if not rels:
        fail("%s has no published releases" % repo)
    for r in rels:
        if not r.get("draft") and not r.get("prerelease"):
            return r
    return rels[0]


def score(name, osk, arch):
    n = name.lower()
    s = 0
    for key, words in OS_WORDS.items():
        if any(w in n for w in words):
            s += 6 if key == osk else -6
            break
    for key, words in ARCH_WORDS.items():
        if any(w in n for w in words):
            s += 4 if key == arch else -4
            break
    if n.endswith((".tar.gz", ".tgz", ".zip", ".tar.xz")):
        s += 1
    return s


def pick_asset(assets, osk, arch):
    usable = [a for a in assets
              if not any(x in (a.get("name") or "").lower() for x in EXCLUDE)]
    if not usable:
        fail("this release has no downloadable asset")
    usable.sort(key=lambda a: (-score(a["name"], osk, arch), len(a["name"])))
    return usable[0]


def _download_once(url, dest, label, token):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if token and url.startswith(API):
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total and sys.stderr.isatty():
                sys.stderr.write("\r  %s  %5.1f%%  %.1f/%.1f MB"
                                 % (label, got * 100.0 / total, got / 1048576.0, total / 1048576.0))
                sys.stderr.flush()


def download(asset, dest):
    url = asset["browser_download_url"]
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    label = asset["name"]
    last = None
    for attempt in range(1, 4):
        try:
            _download_once(url, dest, label, token)
            if sys.stderr.isatty():
                sys.stderr.write("\r" + " " * 72 + "\r")
            return
        except urllib.error.HTTPError as e:
            fail("download failed: HTTP %s %s" % (e.code, url))
        except (urllib.error.URLError, OSError) as e:
            last = getattr(e, "reason", e)
            if attempt < 3:
                print("  retry %d/3 after: %s" % (attempt, last), file=sys.stderr)
                time.sleep(attempt)
    fail("download failed after 3 attempts: %s" % last)


def unpack(path, workdir):
    """Extract an archive into workdir; return a directory or a single file path."""
    low = path.lower()
    if low.endswith((".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar")):
        with tarfile.open(path) as t:
            try:
                t.extractall(workdir, filter="data")
            except TypeError:            # Python < 3.12
                t.extractall(workdir)
        return workdir
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            z.extractall(workdir)
        return workdir
    if low.endswith(".gz"):
        out = os.path.join(workdir, os.path.basename(path)[:-3])
        with gzip.open(path, "rb") as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst)
        return out
    return path


def find_binary(root, want, osk):
    """Pick the executable inside an extracted tree. Returns (path, name)."""
    want = want.lower()
    if os.path.isfile(root):          # the asset itself was a bare binary
        base = os.path.basename(root)
        stem = base[:-4] if base.lower().endswith(".exe") else base
        return root, (want if stem.lower().startswith(want) else stem)
    files = []
    for base, _dirs, names in os.walk(root):
        for n in names:
            p = os.path.join(base, n)
            low = n.lower()
            if low.endswith((".md", ".txt", ".json", ".sha256", ".sig", ".asc")):
                continue
            if low.endswith(ARCHIVE_SUFFIXES):
                continue
            files.append((p, low, os.path.getsize(p)))
    if not files:
        fail("archive is empty")

    def stem(low):
        return low[:-4] if low.endswith(".exe") else low

    for p, low, _ in files:
        if stem(low) == want:
            return p, want
    for p, low, _ in files:
        if stem(low).startswith(want):
            return p, want
    if osk == "windows":
        exes = [f for f in files if f[1].endswith(".exe")]
        if exes:
            p = max(exes, key=lambda f: f[2])[0]
            return p, stem(os.path.basename(p).lower())
    p = max(files, key=lambda f: f[2])[0]
    return p, stem(os.path.basename(p).lower())


def on_path(directory):
    target = os.path.abspath(directory)
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if p and os.path.abspath(p) == target:
            return True
    return False


def cmd_install(args):
    repo = args.repo.strip().strip("/")
    if repo.count("/") != 1:
        fail("expected owner/repo, got %r" % args.repo)
    osk, arch = os_key(), arch_key()
    release = get_release(repo, args.tag)
    asset = pick_asset(release.get("assets") or [], osk, arch)
    want = (args.bin or repo.split("/")[1]).lower()
    target_dir = os.path.realpath(os.path.expanduser(args.dir))
    os.makedirs(target_dir, exist_ok=True)

    print("release  %s  (%s)" % (release.get("tag_name"), repo))
    print("asset    %s  %.1f MB" % (asset["name"], asset.get("size", 0) / 1048576.0))
    with tempfile.TemporaryDirectory(prefix="ghbin-") as td:
        dl = os.path.join(td, asset["name"])
        workdir = os.path.join(td, "x")
        os.makedirs(workdir, exist_ok=True)
        download(asset, dl)
        root = unpack(dl, workdir)
        src, found = find_binary(root, want, osk)
        name = args.bin or found
        out = os.path.join(target_dir, name + (".exe" if osk == "windows" else ""))
        shutil.copyfile(src, out)
    try:
        os.chmod(out, 0o755)
    except OSError:
        pass
    print("installed %s -> %s" % (release.get("tag_name"), out))
    if not on_path(target_dir):
        print("note: %s is not on PATH, add it to use '%s' directly" % (target_dir, name))


def cmd_list(args):
    repo = args.repo.strip().strip("/")
    osk, arch = os_key(), arch_key()
    release = get_release(repo, args.tag)
    assets = release.get("assets") or []
    best = pick_asset(assets, osk, arch) if assets else None
    print("%s  %s" % (repo, release.get("tag_name")))
    for a in sorted(assets, key=lambda a: -score(a["name"], osk, arch)):
        mark = "->" if best and a["name"] == best["name"] else "  "
        print("%s %-48s %8.1f MB" % (mark, a["name"], a.get("size", 0) / 1048576.0))
    if best:
        print("\nthis machine would install: %s" % best["name"])


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="ghbin",
        description="Install the latest release binary of any GitHub repo.")
    sub = p.add_subparsers(dest="cmd")
    i = sub.add_parser("install", help="download and install the best match for this machine")
    i.add_argument("repo", help="owner/repo, e.g. cli/cli")
    i.add_argument("--tag", help="install a specific release tag instead of the latest")
    i.add_argument("--bin", help="installed file name (default: the binary's own name in the release)")
    i.add_argument("--dir", default="~/.local/bin", help="install directory (default ~/.local/bin)")
    i.set_defaults(func=cmd_install)

    l = sub.add_parser("list", help="show the assets of a release and the best match")
    l.add_argument("repo")
    l.add_argument("--tag")
    l.set_defaults(func=cmd_list)

    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        p.print_help()
        return 2
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
