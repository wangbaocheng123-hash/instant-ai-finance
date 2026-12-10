"""Opt-in real HTTP/browser queue acceptance, with a synthetic executor only."""
from pathlib import Path
import os
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import sync_playwright
from mx_agent import collector_server
import test_collector_server as fixtures

IDS = [str(7678988051075051365 + i) for i in range(4)]
URLS = [f"https://www.douyin.com/video/{item}" for item in IDS]


def wait_for(predicate, seconds=5):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate(): return
        time.sleep(.03)
    raise AssertionError("queue state did not arrive")


def main():
    case = fixtures.CollectorServerTests(); case.setUp()
    runtime = server = None
    release = threading.Event()
    try:
        media = case.root / "media-private" / "fixture.mp4"
        media.parent.mkdir(); media.write_bytes(b"fixture")
        runtime, manager = case.runtime(configured=False, storage=fixtures.FakeStorage(media), outbox=fixtures.FakeOutbox())
        runtime.registry.creators[0].update(creator_sync_history_limit=0, creator_comment_collect_minutes=5)
        executions = []
        def execute(job):
            executions.append(job)
            if job["video_url"] == URLS[0] and len([j for j in executions if j["video_url"] == URLS[0]]) == 1:
                release.wait(20)
                return {"failure_code":"video_parse_timeout"}
            return {"local_video_id":1, "source_work_id":job["video_url"].rsplit("/",1)[-1]}
        manager.execute_video_job = execute
        server = collector_server.create_http_server(runtime, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start(); runtime.start()
        evidence = Path(tempfile.mkdtemp(prefix="collector-queue-ui-"))
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=os.environ.get("COLLECTOR_TEST_BROWSER_PATH") or None)
            context = browser.new_context(viewport={"width":1440,"height":1100}, service_workers="block")
            page = context.new_page(); errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/collector/")
            page.locator("#runButton").click()
            assert page.locator("#settingsCommentMinutes").input_value() == "5"
            image_link = "https://www.iesdouyin.com/share/note/7716811877876165350/"
            page.locator("#settingsVideoUrl").fill(f"{URLS[0]}\n{image_link}")
            page.get_by_text("已识别 2 条作品链接", exact=False).wait_for()
            assert page.locator("#runSingleVideoButton").is_enabled()
            assert runtime.jobs.snapshot()["jobs"] == []
            page.locator("#settingsVideoUrl").fill(URLS[0]+"\nhttps://localhost/private")
            page.locator('#singleVideoPreview[data-error="true"]').wait_for()
            assert page.locator("#runSingleVideoButton").is_disabled()
            assert runtime.jobs.snapshot()["jobs"] == []
            page.locator("#settingsVideoUrl").fill("\n".join(URLS[:3]))
            page.locator("#singleVideoPreview").filter(has_text="已识别 3 条").wait_for()
            page.once("dialog", lambda dialog: dialog.dismiss()); page.locator("#runSingleVideoButton").click()
            assert runtime.jobs.snapshot()["jobs"] == []
            page.once("dialog", lambda dialog: dialog.accept()); page.locator("#runSingleVideoButton").click()
            page.locator("#settingsDialog").wait_for(state="hidden")
            wait_for(lambda: len(executions) == 1)
            assert page.locator("#runButton").is_enabled(), "busy link-only mode must still accept new tasks"
            page.locator("#runButton").click()
            page.locator("#settingsCommentMinutes").fill("0")
            page.locator("#settingsVideoUrl").fill(URLS[3])
            page.locator("#singleVideoPreview").filter(has_text="已识别 1 条").wait_for()
            assert page.locator("#forceCommentsButton").is_disabled()
            page.once("dialog", lambda dialog: dialog.accept()); page.locator("#runSingleVideoButton").click()
            page.locator("#settingsDialog").wait_for(state="hidden")
            rows = runtime.jobs.snapshot()["jobs"]
            cancelled_id = next(row["id"] for row in rows if row["source_work_id"] == IDS[1])
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator(f'[data-job-id="{cancelled_id}"][data-job-action="cancel"]').click()
            wait_for(lambda: next(row for row in runtime.jobs.snapshot()["jobs"] if row["id"]==cancelled_id)["state"]=="cancelled")
            release.set()
            wait_for(lambda: not any(row["state"] in {"queued","running"} for row in runtime.jobs.snapshot()["jobs"]))
            page.locator("#refreshButton").click()
            page.get_by_text("未取得可下载的视频地址。", exact=False).first.wait_for()
            first_id = next(row["id"] for row in runtime.jobs.snapshot()["jobs"] if row["source_work_id"] == IDS[0])
            page.screenshot(path=str(evidence/"desktop.png"), full_page=True)
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator(f'[data-job-id="{first_id}"][data-job-action="retry"]').click()
            wait_for(lambda: next(row for row in runtime.jobs.snapshot()["jobs"] if row["id"]==first_id)["state"]=="succeeded")
            assert executions[-1]["options"]["comment_collect_minutes"] == 5, "retry retains original five-minute budget"
            fourth = next(job for job in executions if job["video_url"] == URLS[3])
            assert fourth["options"]["videos_only"] is True
            page.locator("#refreshButton").click()
            download = page.locator("#jobList [data-redownload-url]").first
            count = len(runtime.jobs.snapshot()["jobs"])
            page.once("dialog", lambda dialog: dialog.dismiss()); download.click()
            assert len(runtime.jobs.snapshot()["jobs"]) == count
            page.once("dialog", lambda dialog: dialog.accept()); download.click()
            wait_for(lambda: any(job["options"]["redownload"] for job in executions))
            page.locator("#refreshButton").click()
            for width in (390,320):
                page.set_viewport_size({"width":width,"height":844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=str(evidence/f"mobile-{width}.png"), full_page=True)
            page.reload()
            page.locator("#jobList .job-row").first.wait_for()
            assert not errors, errors
            context.close(); browser.close()
        print("PASS: real HTTP and durable queue; batch preview/invalid/cancel, enqueue during running, FIFO/failure continuation, cancellation, retry preserves original budget, 0 skips comments, explicit re-download/cancel, reload, 1440/390/320px, no page errors")
        print(evidence)
    finally:
        release.set()
        if server: server.shutdown(); server.server_close()
        if runtime: runtime.close()
        case.tearDown()


if __name__ == "__main__": main()
