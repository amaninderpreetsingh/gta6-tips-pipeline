"""Publish the site: build web/, ship the real data/tips.json, generate per-tip share pages,
sync the build into the public Pages checkout site/ and push it.

publish(log) returns True when the site is live and current (pushed, or nothing changed),
False when anything failed. Before the sync step a failure leaves site/ untouched.
"""
import json, os, re, shutil, subprocess
from pathlib import Path

import tips_store

HOME = Path(__file__).resolve().parent
# launchd's PATH is minimal; npm/node live in Homebrew.
PATH = os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", os.environ.get("PATH", "")])
ID_RE = re.compile(r"^t-[0-9a-f]{8}$")
KEEP = {".git", "CNAME"}  # never deleted from site/
REQUIRED = ("index.html", "spoilers/index.html", "tips.json", "manifest.webmanifest", "og.png",
            "icons/icon-192.png", "icons/icon-512.png", "icons/apple-touch-icon.png")


def _env():
    return {**os.environ, "PATH": PATH}


def _tail(r):
    return ((r.stderr or "") + (r.stdout or "")).strip()[-500:]


def _run(cmd, log, what, timeout=600, **kw):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_env(), **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"site: {what} failed: {e}")
        return False
    if r.returncode != 0:
        log(f"site: {what} failed ({r.returncode}): {_tail(r)}")
        return False
    return True


def build(web, log):
    """npm ci (only when node_modules is missing) + npm run build. Returns web/dist or None."""
    npm = shutil.which("npm", path=PATH) or "npm"
    if not (web / "node_modules").is_dir() and not _run([npm, "--prefix", str(web), "ci"], log, "npm ci"):
        return None
    if not _run([npm, "--prefix", str(web), "run", "build"], log, "build"):
        return None
    return web / "dist"


def load_tips(path, log):
    """The real tips store as raw text, or None when missing/invalid (the fixture never ships)."""
    if not path.is_file():
        log(f"site: {path} missing — nothing published")
        return None
    try:
        text = path.read_text(encoding="utf-8")
        store = tips_store.load(path)
        if tips_store.normalize_store(json.loads(text)) != store:  # ship exactly the bytes that were validated
            raise ValueError("changed while reading")
        if not store["tips"]:
            raise ValueError("no tips")
        bad = [t["id"] for t in store["tips"] if not isinstance(t["id"], str) or not ID_RE.fullmatch(t["id"])]
        if bad:
            raise ValueError(f"bad ids {bad[:3]}")
    except (OSError, ValueError, TypeError, RecursionError) as e:  # JSONDecodeError is a ValueError
        log(f"site: {path} invalid ({e}) — nothing published")
        return None
    return text


def sync(dist, site):
    """Replace everything in site/ except KEEP with dist/, and ensure .nojekyll."""
    for p in site.iterdir():
        if p.name in KEEP:
            continue
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()
    shutil.copytree(dist, site, dirs_exist_ok=True)
    (site / ".nojekyll").touch()


def _unpushed(git):
    """True when HEAD is not on origin/main (e.g. the last push failed), or that can't be told."""
    try:
        r = subprocess.run(git + ["rev-list", "--count", "origin/main..HEAD"], capture_output=True, text=True,
                           env=_env(), timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return r.returncode != 0 or r.stdout.strip() != "0"


def publish(log=print, *, root=None, site=None, data=None, build=build):
    root = Path(root or HOME)
    site = Path(site or root / "site")
    data = Path(data or root / "data" / "tips.json")
    web = root / "web"

    if not (site / ".git").exists():
        log(f"site: {site} is not a git checkout — nothing published")
        return False
    tips_text = load_tips(data, log)
    if tips_text is None:
        return False
    dist = build(web, log)
    if not dist:
        return False
    dist = Path(dist)
    tip_ids = [t["id"] for t in json.loads(tips_text)["tips"]]
    tips_count = len(tip_ids)
    (dist / "tips.json").write_text(tips_text, encoding="utf-8")
    node = shutil.which("node", path=PATH) or "node"
    if not _run([node, str(web / "scripts" / "share-pages.mjs"), str(dist), str(dist / "tips.json")],
                log, "share pages", timeout=120):
        return False
    no_page = [i for i in tip_ids if not (dist / "t" / i / "index.html").is_file()]
    if no_page:
        log(f"site: share pages missing for {no_page[:3]} — nothing published")
        return False
    missing = [rel for rel in REQUIRED if not (dist / rel).is_file()]
    if missing:
        log(f"site: build output missing {missing} — nothing published")
        return False

    try:
        sync(dist, site)
    except OSError as e:
        log(f"site: sync failed: {e}")
        return False
    git = ["git", "-C", str(site)]
    if not _run(git + ["add", "-A"], log, "git add", timeout=120):
        return False
    if subprocess.run(git + ["diff", "--cached", "--quiet"], env=_env()).returncode == 0:
        if not _unpushed(git):
            log("site: no changes")
            return True
        log("site: no changes, pushing an earlier unpushed commit")
    elif not _run(git + ["commit", "-qm", f"Update tips {tips_store.iso()}"], log, "git commit", timeout=120):
        return False
    if not _run(git + ["push", "-q", "origin", "HEAD:main"], log, "push", timeout=120):
        return False
    log(f"site: pushed ({tips_count} tips)")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if publish() else 1)
