"""Check the mobile UI while real local HTTP responses are delayed or lost."""
from pathlib import Path
import os
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import expect, sync_playwright
from mx_agent import collector_server
from test_collector_server import CollectorServerTests, FakeStorage, FakeOutbox


LINKS = (
    "抖音分享文案 https://v.douyin.com/Fixture_Link/ 复制此链接\n"
    "https://www.douyin.com/video/7000000000000000001"
)


def check_slow_connections(browser, origin, runtime):
    context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
    page = context.new_page()
    errors, requests, dashboard, work_lists, submissions = [], [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))
    page.route("**/api/collector/dashboard", lambda route: dashboard.append(route))
    page.route("**/api/collector/works?*", lambda route: work_lists.append(route))
    page.route("**/api/collector/jobs", lambda route: submissions.append(route))
    page.goto(origin + "/collector/", wait_until="domcontentloaded")
    expect(page.locator("#connectionMessage")).to_contain_text("正在连接")
    expect(page.locator("#connectionMessage")).to_contain_text("连接较慢", timeout=3500)
    assert len(dashboard) == 1
    page.locator("#refreshButton").click(click_count=3)
    assert len(dashboard) == 1, "repeat taps must share the pending dashboard read"
    dashboard[0].continue_()
    expect(page.locator("#runButton")).to_be_enabled()
    page.locator("#runButton").click()
    expect(page.locator("#settingsDialog")).to_be_visible(timeout=800)
    expect(page.locator("#settingsVideoUrl")).to_be_focused()
    assert len(work_lists) == 1, "slow works request should be independent of the paste dialog"
    page.locator("#settingsVideoUrl").fill(LINKS)
    expect(page.locator("#singleVideoPreview")).to_contain_text("已识别 2 条", timeout=500)
    assert not any("/settings" in url or "/preview-links" in url for url in requests)
    assert runtime.jobs.snapshot()["jobs"] == []

    dialogs = []
    page.on("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.accept()))
    submit = page.locator("#runSingleVideoButton")
    submit.click()
    expect(page.locator("#settingsFeedback")).to_contain_text("正在提交", timeout=800)
    expect(submit).to_be_disabled()
    for _ in range(4):
        submit.evaluate("button => button.click()")
    assert len(dialogs) == 1
    assert len(submissions) == 1

    # Beijing persists the first request, but the browser never receives its response.
    first = submissions[0]
    first_body = first.request.post_data_json
    first_receipt = first.fetch()
    assert first_receipt.status == 202
    assert first_receipt.json()["added"] == 2
    first.abort("connectionreset")
    expect(page.locator("#settingsFeedback")).to_contain_text("暂未收到提交回执")
    expect(page.locator("#settingsVideoUrl")).to_have_value(LINKS)
    expect(submit).to_be_enabled()
    submit.click()
    expect(page.locator("#settingsFeedback")).to_contain_text("正在提交", timeout=800)
    assert len(submissions) == 2
    assert submissions[1].request.post_data_json == first_body
    submissions[1].continue_()
    expect(page.locator("#settingsDialog")).to_be_hidden()
    expect(page.locator("#actionFeedback")).to_contain_text("已加入队列 2 条")
    assert len(runtime.jobs.snapshot()["jobs"]) == 2

    # Queue status and acknowledgment can render while the work list is still waiting.
    page.unroute("**/api/collector/dashboard")
    for route in dashboard[1:]:
        route.continue_()
    work_lists[0].continue_()
    expect(page.locator("#worksList .work-card").first).to_be_visible()
    assert not any("/assets/" in url for url in requests)
    page.locator("#worksList .media-button").first.click()
    expect(page.locator("#workDialog video")).to_be_visible()
    assert not errors, errors
    context.close()


def check_warm_offline_open(browser, origin):
    context = browser.new_context(viewport={"width": 320, "height": 844})
    page = context.new_page()
    page.goto(origin + "/collector/", wait_until="domcontentloaded")
    page.evaluate("""() => new Promise((resolve, reject) => {
      const serviceWorker = navigator.serviceWorker;
      if (serviceWorker.controller) { resolve(); return; }
      const timeout = setTimeout(() => reject(new Error("Page shell did not install")), 5000);
      serviceWorker.addEventListener("controllerchange", () => {
        clearTimeout(timeout);
        resolve();
      }, {once: true});
    })""")
    expect(page.locator("#libraryTitle")).to_contain_text("贵族之路")
    cache_paths = page.evaluate("""async () => {
      const name = (await caches.keys()).find((key) => key.startsWith("north-pole-collector-shell-"));
      const cache = await caches.open(name);
      return (await cache.keys()).map((request) => new URL(request.url).pathname);
    }""")
    assert set(cache_paths) == {"/collector/", "/collector/styles.css", "/collector/app.js"}
    context.set_offline(True)
    page.reload(wait_until="domcontentloaded", timeout=4000)
    expect(page.locator("h1")).to_have_text("博主采集端")
    expect(page.locator("#connectionMessage")).to_contain_text("已离线")
    expect(page.locator("#creatorTabs .creator-tab")).to_have_count(0)
    expect(page.locator("#runButton")).to_be_disabled()
    context.set_offline(False)
    expect(page.locator("#runButton")).to_be_enabled(timeout=4000)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    context.close()


def main():
    case = CollectorServerTests()
    case.setUp()
    runtime = server = None
    try:
        video = case.root / "media-private" / "fixture.mp4"
        video.parent.mkdir()
        video.write_bytes(b"fixture media")
        runtime, _ = case.runtime(configured=False, storage=FakeStorage(video), outbox=FakeOutbox())
        runtime.registry.creators[0].update(creator_sync_history_limit=0, creator_comment_collect_minutes=5)
        server = collector_server.create_http_server(runtime, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        runtime.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, executable_path=os.environ.get("COLLECTOR_TEST_BROWSER_PATH") or None,
            )
            check_slow_connections(browser, origin, runtime)
            check_warm_offline_open(browser, origin)
            browser.close()
        print("PASS: slow dashboard and work list, local paste, one POST, lost receipt replay, on-demand video, cached shell and offline recovery")
    finally:
        if server:
            server.shutdown()
            server.server_close()
        if runtime:
            runtime.close()
        case.tearDown()


if __name__ == "__main__":
    main()
