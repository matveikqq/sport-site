"""Запуск Chromium для чтения Winline."""
from contextlib import contextmanager

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

@contextmanager
def open_browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        br = pw.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        try:
            ctx = br.new_context(locale="ru-RU", timezone_id="Europe/Moscow", viewport={"width": 1440, "height": 2000}, user_agent=UA)
            page = ctx.new_page(); page.set_default_timeout(20000)
            yield page
        finally:
            br.close()
