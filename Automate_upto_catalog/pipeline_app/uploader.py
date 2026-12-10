"""
Upload a catalog CSV to the Knovia Cart chatbot UI with Playwright and wait
until it is activated.

Steps (same as a person would do):
  open the app -> "Upload catalog (CSV)" -> choose file -> "Upload and activate"
  -> wait for the success screen ("Start chatting") or an error
  -> confirm through /api/health that the new catalog is active.
"""

import json
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

DEFAULT_URL = "http://localhost:5173"
#: Page size without a window (headless): the same size for every saved screenshot.
HEADLESS_VIEWPORT = {"width": 1280, "height": 900}
#: Every file the pipeline saves, sends or receives starts with this.
FILE_PREFIX = "KNOVIA_CART_"


def upload_name(path: Path) -> str:
    """The name the chat app sees, e.g. KNOVIA_CART_ippodo-tea.csv."""
    return path.name if path.name.startswith(FILE_PREFIX) else f"{FILE_PREFIX}{path.name}"


def health(base_url):
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/api/health", timeout=10) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def upload_catalog(csv_path: Path, base_url=DEFAULT_URL, headless=True, skip_invalid=False,
                   timeout_s=900, screenshot_dir: Path = None, log=print):
    csv_path = Path(csv_path).resolve()
    result = {"ok": False, "message": "", "products": None, "screenshot": None}

    with sync_playwright() as p:
        # A shown window starts maximized and the page fills it (no_viewport), as in the
        # runner's chat step. A fixed 1280x900 page in a shown window was smaller than the
        # screen and, with Windows display scaling, ran below its bottom edge.
        browser = p.chromium.launch(headless=headless, args=[] if headless else ["--start-maximized"])
        if headless:
            page = browser.new_page(viewport=HEADLESS_VIEWPORT)
        else:
            page = browser.new_page(no_viewport=True)
        try:
            log(f"Opening {base_url}")
            page.goto(base_url, wait_until="domcontentloaded", timeout=60_000)

            page.get_by_role("button", name="Upload catalog (CSV)").click()
            dialog = page.get_by_role("dialog")
            dialog.wait_for(timeout=15_000)

            sent_as = upload_name(csv_path)
            log(f"Choosing file {csv_path.name} (sent as {sent_as})")
            dialog.locator("input[type=file]").set_input_files(
                {"name": sent_as, "mimeType": "text/csv", "buffer": csv_path.read_bytes()})

            upload_btn = dialog.get_by_role("button", name="Upload and activate")
            # the app checks the file in the browser first; the button enables if it passes
            deadline = time.time() + 60
            while not upload_btn.is_enabled():
                if time.time() > deadline:
                    raise RuntimeError("The app rejected the file: " +
                                       dialog.inner_text()[:600].replace("\n", " "))
                time.sleep(0.5)

            if skip_invalid:
                box = dialog.get_by_label("Skip rows with problems")
                if box.count() and not box.is_checked():
                    box.check()

            log("Clicking 'Upload and activate'")
            upload_btn.click()

            done = dialog.get_by_role("button", name="Start chatting")
            failed = dialog.get_by_role("alert")
            log("Waiting for the catalog to be validated, embedded and indexed…")
            done.or_(failed).first.wait_for(timeout=timeout_s * 1000)

            if failed.count() and failed.first.is_visible():
                msg = failed.first.inner_text().strip()
                retry = dialog.get_by_role("button", name="Skip invalid rows and upload")
                if skip_invalid and retry.count():
                    log("Some rows were invalid; retrying with them skipped")
                    retry.click()
                    done.or_(failed).first.wait_for(timeout=timeout_s * 1000)
                    if not done.count():
                        raise RuntimeError(failed.first.inner_text().strip())
                else:
                    raise RuntimeError(msg)

            summary = dialog.inner_text().strip()
            result["message"] = " ".join(summary.split())[:400]
            if screenshot_dir:
                shot = Path(screenshot_dir) / f"{FILE_PREFIX}upload_result.png"
                page.screenshot(path=str(shot))
                result["screenshot"] = str(shot)
            done.click()
        except PWTimeout as e:
            raise RuntimeError(f"Timed out waiting for the app: {e.message.splitlines()[0]}") from e
        finally:
            if screenshot_dir and not result["screenshot"]:
                try:
                    shot = Path(screenshot_dir) / f"{FILE_PREFIX}upload_error.png"
                    page.screenshot(path=str(shot))
                    result["screenshot"] = str(shot)
                except Exception:
                    pass
            browser.close()

    # confirm on the API that the catalog is active
    for _ in range(30):
        h = health(base_url)
        cat = (h or {}).get("catalog") or {}
        if cat.get("active"):
            result["products"] = cat.get("total_products")
            break
        time.sleep(2)
    result["ok"] = result["products"] is not None
    if not result["ok"]:
        result["message"] += " (could not confirm activation via /api/health)"
    log(f"Catalog active: {result['products']} products")
    return result
