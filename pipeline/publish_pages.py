"""Copy the built site to docs/ so GitHub Pages can serve it.

Usage: python -m pipeline.publish_pages   (after `python -m pipeline.run analysis`), then commit docs/ and push to main.
One-time setup on github.com: Settings > Pages > Build and deployment > Source "Deploy from a branch",
branch `main`, folder `/docs`. The site is then at https://<user>.github.io/<repo>/.
Everything in docs/ is PUBLIC, including collected listings and prices, even when the repository is private.
"""
import shutil
from pathlib import Path

SITE, DOCS = Path("output/site"), Path("docs")


def main():
    if not (SITE / "index.html").exists():
        raise SystemExit("output/site/ is missing: run `python -m pipeline.run analysis` first")
    if DOCS.exists():
        shutil.rmtree(DOCS)
    shutil.copytree(SITE, DOCS)
    (DOCS / ".nojekyll").write_text("")  # serve files as they are, no Jekyll processing
    size = sum(f.stat().st_size for f in DOCS.rglob("*") if f.is_file())
    print(f"copied the site to {DOCS}/ ({size // 1024} KB). Commit and push docs/ to main to update GitHub Pages.")


if __name__ == "__main__":
    main()
