"""Статическая копия сайта для виртуального хостинга: python -m sport.web.export <папка сайта>.
Страницы рендерит то же приложение; файлы пишутся поверх, чужие файлы в папке (.htaccess и т. п.) не трогаются."""
import os, re, shutil, sys
from pathlib import Path
from .. import store
from . import app as webapp

def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8"); os.replace(tmp, path)

def _rewrite_base(html: str, base: str) -> str:
    b = ("/" + base.strip("/")) if base and base.strip("/") else ""
    if not b:
        return html
    html = re.sub(r'(href|src)="/(?!/|")', rf'\1="{b}/', html)
    html = re.sub(r'(href|src)="/"', rf'\1="{b}/"', html)
    return html

def export(out_dir, base=""):
    from fastapi.testclient import TestClient
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    c = TestClient(webapp.app); n = 0
    def fix(html):
        day_links = re.sub(r'href="/\?day=(\d{4}-\d\d-\d\d)(#m[0-9]+)?"',
                           lambda m: f'href="/day/{m[1]}/{m[2] or ""}"', html)
        return _rewrite_base(day_links, base)

    pages = {"/": "index.html", "/bets": "bets/index.html", "/tactics": "tactics/index.html", "/status": "status/index.html",
             "/reports": "reports/index.html"}
    for d in store.list_days(): pages[f"/?day={d}"] = f"day/{d}/index.html"
    rd = store.root() / "reports"
    for p in (sorted(rd.glob("*.md")) if rd.exists() else []): pages[f"/reports/{p.stem}"] = f"reports/{p.stem}/index.html"
    for url, rel in pages.items():
        r = c.get(url)
        if r.status_code == 200: _write(out / rel, fix(r.text)); n += 1
    st = out / "static"; st.mkdir(exist_ok=True)
    for f in (webapp.HERE / "static").iterdir(): shutil.copy(f, st / f.name); n += 1
    if base and base.strip("/"):
        _write(out / ".nojekyll", "")
    return n

if __name__ == "__main__":
    base = os.environ.get("SITE_BASE", "")
    if "--base" in sys.argv:
        i = sys.argv.index("--base")
        base = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    print("файлов:", export(sys.argv[1], base=base))
