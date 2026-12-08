const state = {
  dashboard: null,
  works: [],
  selectedCreatorId: localStorage.getItem("collector.selectedCreatorId") || "",
  selectedSettings: null,
  monitoring: false,
  singleVideo: null,
  videoLookupVersion: 0,
  videoLookupTimer: null,
  videoLookupController: null,
  singleVideoSubmitting: false,
};

const $ = (selector) => document.querySelector(selector);
const APP_PREFIX = window.location.pathname.startsWith("/collector") ? "/collector" : "";

function appUrl(path) {
  const value = String(path || "");
  if (!APP_PREFIX || !value.startsWith("/")) return value;
  if (value === APP_PREFIX || value.startsWith(`${APP_PREFIX}/`)) return value;
  return `${APP_PREFIX}${value}`;
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(appUrl(path), {
      cache: "no-store",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new Error(
      navigator.onLine
        ? "无法连接北京采集服务。当前页面可能来自离线缓存，请检查采集器域名或 DNS 后重新打开。"
        : "手机当前没有网络；页面来自离线缓存，联网后请重新打开。",
    );
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `请求失败（${response.status}）`);
  return payload;
}

function formatDate(value) {
  if (!value) return "时间未知";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value).slice(0, 19);
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function formatBytes(value) {
  const size = Number(value || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`;
  return `${(size / 1024 ** 3).toFixed(1)} GB`;
}

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== "") node.textContent = String(text);
  return node;
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.hidden = false;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => { toast.hidden = true; }, 3600);
}

function currentCreator() {
  return (state.dashboard?.creators || []).find((item) => item.id === state.selectedCreatorId)
    || state.dashboard?.creators?.[0]
    || null;
}

function isLinkOnly(creator = currentCreator()) {
  return Boolean(creator?.link_only || creator?.collection_kind === "link_only");
}

function pendingTransfers(counts) {
  return ["pending", "manifest_accepted", "media_uploading", "finalizing", "retry_wait"]
    .reduce((total, name) => total + Number(counts?.[name] || 0), 0);
}

function renderSummary() {
  const dashboard = state.dashboard || {};
  const status = dashboard.status || {};
  $("#serviceState").textContent = status.service === "running" ? "正常待命" : "已停止";
  $("#worksCount").textContent = Number(dashboard.counts?.works || 0).toLocaleString("zh-CN");
  $("#commentsCount").textContent = Number(dashboard.counts?.comments || 0).toLocaleString("zh-CN");
  $("#pendingCount").textContent = pendingTransfers(dashboard.transfer_counts).toLocaleString("zh-CN");
}

function renderCreators() {
  const tabs = $("#creatorTabs");
  const creators = state.dashboard?.creators || [];
  const ids = creators.map((item) => item.id);
  if (!ids.includes(state.selectedCreatorId)) state.selectedCreatorId = ids[0] || "";
  localStorage.setItem("collector.selectedCreatorId", state.selectedCreatorId);
  tabs.replaceChildren();
  for (const creator of creators) {
    const tab = element("button", "creator-tab", creator.name);
    tab.type = "button";
    tab.role = "tab";
    tab.dataset.creatorId = creator.id;
    tab.setAttribute("aria-selected", String(creator.id === state.selectedCreatorId));
    if (creator.id === state.selectedCreatorId) tab.classList.add("active");
    if (creator.sync?.busy || creator.sync?.queued) {
      const indicator = element("span", "tab-indicator", "运行中");
      tab.append(indicator);
    }
    if (isLinkOnly(creator)) tab.append(element("span", "tab-kind", "链接作品库"));
    tabs.append(tab);
  }
  renderCreatorHeadline();
  renderSyncStatus();
}

function renderCreatorHeadline() {
  const creator = currentCreator();
  const linkOnly = isLinkOnly(creator);
  $("#libraryTitle").textContent = creator ? `${creator.name}作品库` : "尚未新增博主";
  $("#creatorDescription").textContent = creator
    ? (linkOnly
      ? "不绑定任何博主主页；可粘贴多条抖音视频链接排队，作品统一归入大杂烩。"
      : `${creator.name}已采集作品展示；查看不会打开抖音浏览器。`)
    : "点击加号新增第一个博主。";
  $("#settingsButton").disabled = !creator;
  const count = Number(creator?.history_limit ?? 1);
  $("#runButton").textContent = linkOnly || count === 0 ? "粘贴链接抓取" : `抓取最近 ${count} 条`;
  $("#queueLinksButton").hidden = linkOnly || count === 0;
}

function renderSyncStatus() {
  const creator = currentCreator();
  const line = $("#syncStatus");
  const button = $("#runButton");
  if (!creator) {
    line.textContent = "尚未配置博主。";
    line.className = "status-line error";
    button.disabled = true;
    return;
  }
  const sync = creator.sync || {};
  const busy = Boolean(sync.busy || sync.queued);
  const linkOnly = isLinkOnly(creator);
  button.disabled = (busy && !linkOnly && Number(creator.history_limit ?? 1) > 0)
    || (!linkOnly && !creator.profile_configured);
  $("#lastFailureActions").hidden = !sync.retry_video_url;
  line.className = `status-line${busy ? " busy" : (sync.has_error ? " error" : "")}`;
  if (!creator.profile_configured && !linkOnly) {
    line.textContent = `${creator.name} 尚未配置抖音主页，请先打开“设置”。`;
  } else if (busy) {
    line.textContent = `正在处理：${sync.message || "采集任务运行中"}`;
  } else if (sync.has_error) {
    line.textContent = sync.message || "上次采集未完成，可以重试或重新复制链接。";
  } else if (sync.content_ready_legacy_review) {
    line.textContent = sync.message || "历史发送记录需核对，详见传输状态。";
  } else if (sync.last_finished_at) {
    line.textContent = sync.comment_time_limits_reached
      ? `上次完成 ${formatDate(sync.last_finished_at)}；评论已按设定时长结束并保存，发送结果见下方。`
      : `上次采集完成 ${formatDate(sync.last_finished_at)}；发送结果见下方传输状态。`;
  } else if (sync.last_content_ready_at) {
    line.textContent = sync.message || "已交接发送队列，送达结果见下方传输状态。";
  } else if (linkOnly || Number(creator.history_limit ?? 1) === 0) {
    line.textContent = "当前等待指定链接；不会扫描任何博主主页，也不会定时采集。";
  } else {
    line.textContent = "当前没有采集任务。只有点击抓取按钮并确认后才会运行。";
  }
}

function mediaPreview(work) {
  const preview = element("div", "work-preview");
  const asset = work.primary_asset;
  if (asset?.mime_type?.startsWith("video/")) {
    const video = document.createElement("video");
    video.src = appUrl(asset.content_url);
    video.muted = true;
    video.playsInline = true;
    video.preload = "metadata";
    video.setAttribute("aria-label", `${work.title || "作品"}视频预览`);
    preview.append(video);
  } else if (asset?.mime_type?.startsWith("image/")) {
    const image = document.createElement("img");
    image.src = appUrl(asset.content_url);
    image.alt = work.title || "作品图片";
    image.loading = "lazy";
    preview.append(image);
  } else {
    preview.append(element("span", "preview-placeholder", "暂无预览"));
  }
  const type = asset?.mime_type?.startsWith("image/") ? "图文" : "视频";
  preview.append(element("span", "media-type", type));
  return preview;
}

function renderWorks() {
  const list = $("#worksList");
  list.replaceChildren();
  $("#visibleWorksCount").textContent = `${state.works.length} 条`;
  if (!state.works.length) {
    list.append(element(
      "div",
      "empty",
      isLinkOnly()
        ? "大杂烩还没有作品。点击上方“粘贴链接抓取”，可一次输入多条视频链接。"
        : "当前博主还没有已采集作品。可在上方设置抓取条数后手动启动。",
    ));
    return;
  }
  for (const work of state.works) {
    const card = element("article", "work-card");
    const openMedia = element("button", "media-button");
    openMedia.type = "button";
    openMedia.dataset.workId = String(work.id);
    openMedia.setAttribute("aria-label", `查看${work.title || "作品"}`);
    openMedia.append(mediaPreview(work));

    const body = element("div", "work-card-body");
    body.append(element("div", "work-date", formatDate(work.published_at || work.discovered_at)));
    body.append(element("h3", "work-title", work.title || "未命名作品"));
    if (work.description && work.description !== work.title) {
      body.append(element("p", "work-description", work.description));
    }
    const stats = element("div", "work-stats");
    stats.append(
      element("span", "", `评论 ${Number(work.comment_count || 0).toLocaleString("zh-CN")}`),
      element("span", "", `媒体 ${work.asset_count || 0}`),
      element("span", "", work.status || "已入库"),
    );
    const actions = element("div", "work-actions");
    const detailButton = element("button", "text-button", "查看作品与评论");
    detailButton.type = "button";
    detailButton.dataset.workId = String(work.id);
    actions.append(detailButton);
    if (/^\d{15,22}$/.test(work.source_work_id || "")) {
      const retry = element("button", "text-button", "重试采集");
      retry.type = "button";
      retry.dataset.retryUrl = `https://www.douyin.com/video/${work.source_work_id}`;
      const redownload = element("button", "text-button", "重新下载视频");
      redownload.type = "button";
      redownload.dataset.redownloadUrl = retry.dataset.retryUrl;
      actions.append(retry, redownload);
    }
    body.append(stats, actions);
    card.append(openMedia, body);
    list.append(card);
  }
}

function renderJobs() {
  const list = $("#jobList");
  list.replaceChildren();
  const all = state.dashboard?.collection_jobs?.jobs || [];
  const jobs = all.filter((job) => job.creator_id === state.selectedCreatorId);
  const waiting = jobs.filter((job) => job.state === "queued").length;
  const running = jobs.filter((job) => job.state === "running").length;
  $("#queueCount").textContent = `${waiting} 条等待 · ${running} 条处理中`;
  const labels = {queued: "排队等待", running: "处理中", succeeded: "采集完成", partial: "视频已保存，部分步骤失败", failed: "采集失败", cancelled: "已取消"};
  if (!jobs.length) list.append(element("div", "empty", "当前作品库还没有链接任务。可在上方粘贴多条链接加入队列。"));
  for (const job of jobs) {
    const row = element("article", "job-row");
    const work = state.works.find((item) => item.source_work_id === job.source_work_id);
    row.append(element("strong", "job-title", work?.title || (job.source_work_id ? `视频 ${job.source_work_id}` : job.video_url)));
    row.append(element("div", `job-status ${["failed", "partial"].includes(job.state) ? "transfer-error" : ""}`, labels[job.state] || job.state));
    row.append(element("small", "", `${formatDate(job.queued_at)} · ${job.videos_only ? "只下载视频" : `评论最多 ${job.comment_collect_minutes} 分钟`} · 已执行 ${job.attempts} 次`));
    if (job.message) row.append(element("p", "job-message", job.message));
    if (job.failure_code) row.append(element("small", "", `诊断代码：${job.failure_code}（已隐藏敏感信息）`));
    const actions = element("div", "work-actions");
    if (["failed", "partial", "cancelled"].includes(job.state)) {
      const retry = element("button", "compact", "重试任务");
      retry.type = "button";
      retry.dataset.jobId = job.id;
      retry.dataset.jobAction = "retry";
      actions.append(retry);
    }
    if (job.state === "queued") {
      const cancel = element("button", "compact", "取消等待");
      cancel.type = "button";
      cancel.dataset.jobId = job.id;
      cancel.dataset.jobAction = "cancel";
      actions.append(cancel);
    }
    if (["succeeded", "failed", "partial"].includes(job.state)) {
      const download = element("button", "compact", "重新下载视频");
      download.type = "button";
      download.dataset.redownloadUrl = job.source_work_id ? `https://www.douyin.com/video/${job.source_work_id}` : job.video_url;
      actions.append(download);
    }
    row.append(actions);
    list.append(row);
  }
}

function stateClass(name) {
  if (["delivered", "verified"].includes(name)) return "good";
  if (["legacy_review", "awaiting_export", "retry_wait", "pending", "manifest_accepted", "media_uploading", "finalizing"].includes(name)) return "warn";
  if (["dead_letter", "sender_error"].includes(name)) return "bad";
  return "";
}

function renderTransfers() {
  const counts = state.dashboard?.transfer_counts || {};
  const summary = $("#transferSummary");
  summary.replaceChildren();
  const labels = {
    awaiting_export: "待打包发送",
    legacy_review: "历史发送待核对",
    delivered: "已送达",
    pending: "待发送",
    retry_wait: "等待重试",
    dead_letter: "人工处理",
    manifest_accepted: "清单已接收",
    media_uploading: "媒体上传中",
    finalizing: "等待确认",
    superseded: "已被新版本替代",
  };
  for (const [name, label] of Object.entries(labels)) {
    const count = Number(counts[name] || 0);
    if (!count && name !== "delivered") continue;
    summary.append(element("span", `state-chip ${stateClass(name)}`, `${label} ${count}`));
  }
  const list = $("#transferList");
  list.replaceChildren();
  const transfers = state.dashboard?.recent_transfers || [];
  if (!transfers.length) {
    list.append(element("div", "empty", "暂无传输记录。"));
    return;
  }
  for (const item of transfers) {
    const row = element("div", "transfer-row");
    row.append(
      element("strong", "", `作品 ${item.source_work_id || "—"}`),
      element("span", "", `${labels[item.status] || item.status} · ${formatDate(item.updated_at)}`),
    );
    if (item.last_error_code) row.append(element("div", "transfer-error", `错误代码：${item.last_error_code}`));
    list.append(row);
  }
}

async function loadWorks() {
  if (!state.selectedCreatorId) {
    state.works = [];
    renderWorks();
    return;
  }
  const result = await api(`/api/collector/works?limit=200&creator_id=${encodeURIComponent(state.selectedCreatorId)}`);
  state.works = result.works || [];
  renderWorks();
}

async function refresh(options = {}) {
  const keepCreator = state.selectedCreatorId;
  state.dashboard = await api("/api/collector/dashboard");
  state.selectedCreatorId = keepCreator;
  renderSummary();
  renderCreators();
  await loadWorks();
  renderTransfers();
  renderJobs();
  if (!options.quiet) showToast("采集端已刷新");
}

async function selectCreator(creatorId) {
  state.selectedCreatorId = creatorId;
  localStorage.setItem("collector.selectedCreatorId", creatorId);
  renderCreators();
  await loadWorks();
  renderJobs();
}

function settingsPayload() {
  const linkOnly = isLinkOnly();
  return {
    name: linkOnly ? "大杂烩" : $("#settingsName").value.trim(),
    profile_url: linkOnly ? "" : $("#settingsProfileUrl").value.trim(),
    history_limit: linkOnly ? 1 : Number($("#settingsHistoryLimit").value),
    comments_enabled: $("#settingsCommentsEnabled").checked,
    comment_limit: Number($("#settingsCommentLimit").value),
    comment_collect_minutes: Number($("#settingsCommentMinutes").value),
  };
}

async function openSettings() {
  const creator = currentCreator();
  if (!creator) return;
  const settings = await api(`/api/collector/creators/${encodeURIComponent(creator.id)}/settings`);
  state.selectedSettings = settings;
  const linkOnly = isLinkOnly(creator) || settings.link_only;
  $("#settingsName").value = settings.name || "";
  $("#settingsProfileUrl").value = settings.profile_url || "";
  $("#settingsHistoryLimit").value = String(settings.history_limit ?? 1);
  $("#settingsCommentsEnabled").checked = Boolean(settings.comments_enabled);
  $("#settingsCommentLimit").value = String(settings.comment_limit || 5000);
  $("#settingsCommentMinutes").value = String(settings.comment_collect_minutes ?? 3);
  $("#profileSettingsFields").hidden = linkOnly;
  $("#bulkSettingsCard").hidden = linkOnly;
  $("#settingsName").disabled = linkOnly;
  $("#settingsProfileUrl").disabled = linkOnly;
  $("#settingsHistoryLimit").disabled = linkOnly;
  $("#settingsEyebrow").textContent = linkOnly ? "固定链接作品库" : "当前博主独立配置";
  $("#settingsTitle").textContent = linkOnly ? "大杂烩·指定链接" : "采集设置";
  $("#singleVideoTitle").textContent = "指定视频链接 · 支持批量";
  $("#singleVideoHelp").textContent = linkOnly
    ? "链接可以来自任何博主；每批最多20条，下载后统一传到即时 AI 的“大杂烩”。"
    : "粘贴一条或多条抖音视频链接/分享文案，每批最多20条，逐条加入当前博主的队列。";
  $("#singleVideoLabel").textContent = linkOnly ? "任意博主的视频链接（可多条）" : "这位博主的视频链接（可多条）";
  $("#commentsOptionLabel").textContent = linkOnly
    ? "同时抓取公开评论（不绑定主页，不把评论者误判为固定博主）"
    : "同时抓取作品评论、作者点赞和作者回复";
  $("#settingsNote").textContent = linkOnly
    ? "识别不会开始采集；确认后按顺序处理填写的链接，沿用本次评论设置。"
    : "指定视频沿用下方评论设置。保存设置不会开始采集；抓取前会再次确认。";
  $("#saveSettingsButton").textContent = linkOnly ? "保存评论设置" : "保存设置";
  state.videoLookupVersion += 1;
  window.clearTimeout(state.videoLookupTimer);
  state.videoLookupController?.abort();
  state.singleVideo = null;
  $("#settingsVideoUrl").value = "";
  $("#singleVideoPreview").textContent = linkOnly
    ? "可粘贴多条视频链接；识别不会启动采集，确认后排队。"
    : `链接将保存到“${creator.name}”。识别链接不会启动采集。`;
  $("#singleVideoPreview").dataset.error = "false";
  toggleCommentOptions();
  $("#settingsDialog").showModal();
}

async function saveSettings({ close = true } = {}) {
  const creator = currentCreator();
  if (!creator) throw new Error("请先选择博主");
  if (!$("#settingsForm").reportValidity()) throw new Error("请完整填写采集设置");
  const saved = await api(`/api/collector/creators/${encodeURIComponent(creator.id)}/settings`, {
    method: "POST",
    body: JSON.stringify(settingsPayload()),
  });
  state.selectedSettings = saved;
  if (close) $("#settingsDialog").close();
  await refresh({ quiet: true });
  showToast("设置已保存，不会自动采集");
  return saved;
}

async function runSelected({ forceComments = false } = {}) {
  const creator = currentCreator();
  if (!creator) return;
  const count = Number(creator.history_limit ?? state.selectedSettings?.history_limit ?? 1);
  if (isLinkOnly(creator) || count === 0) {
    await openSettings();
    return;
  }
  const action = forceComments
    ? `补抓“${creator.name}”最近 ${count} 条作品的当前可见评论`
    : `抓取“${creator.name}”最近 ${count} 条作品`;
  if (!window.confirm(`确认现在${action}吗？\n本次任务完成后会恢复等待，不会持续采集。`)) return;
  await api("/api/collector/run-once", {
    method: "POST",
    body: JSON.stringify({
      creator_id: creator.id,
      force_comments: Boolean(forceComments),
      videos_only: false,
    }),
  });
  showToast("已提交一次手动采集任务");
  await refresh({ quiet: true });
  monitorCollection();
}

function toggleCommentOptions() {
  const disabled = !$("#settingsCommentsEnabled").checked;
  $("#settingsCommentLimit").disabled = disabled;
  $("#settingsCommentMinutes").disabled = disabled;
  $("#forceCommentsButton").disabled = disabled;
  updateSingleVideoControls();
}

function updateSingleVideoControls() {
  const hasInput = Boolean($("#settingsVideoUrl").value.trim());
  const ready = Boolean(state.singleVideo) && hasInput;
  const pending = state.singleVideoSubmitting || (hasInput && !ready);
  const linkOnly = isLinkOnly();
  const total = state.singleVideo?.video_urls?.length || 0;
  const requiresLink = linkOnly || Number($("#settingsHistoryLimit").value) === 0;
  $("#settingsVideoUrl").disabled = state.singleVideoSubmitting;
  $("#runSingleVideoButton").disabled = !ready || state.singleVideoSubmitting;
  $("#saveAndRunButton").disabled = requiresLink ? !ready || state.singleVideoSubmitting : pending;
  $("#saveAndRunButton").textContent = linkOnly
    ? "加入大杂烩队列"
    : (hasInput ? (total > 1 ? `保存并排队 ${total} 条视频` : "保存并抓取这条视频") : (requiresLink ? "请先粘贴视频链接" : "保存并抓取"));
  $("#runSingleVideoButton").textContent = total > 1 ? `加入队列（${total}条）` : "抓取这条视频（可排队）";
  $("#forceCommentsButton").disabled = (requiresLink && !ready) || pending
    || !$("#settingsCommentsEnabled").checked || Number($("#settingsCommentMinutes").value) === 0;
  $("#forceCommentsButton").textContent = hasInput ? "补抓这条视频评论" : "补抓当前可见评论";
}

function scheduleVideoLookup() {
  const version = ++state.videoLookupVersion;
  const creator = currentCreator();
  const input = $("#settingsVideoUrl").value.trim();
  window.clearTimeout(state.videoLookupTimer);
  state.videoLookupController?.abort();
  state.singleVideo = null;
  $("#singleVideoPreview").dataset.error = "false";
  $("#singleVideoPreview").textContent = input
    ? "正在检查视频链接…"
    : (isLinkOnly(creator)
      ? "可粘贴多条视频链接；识别不会启动采集。"
      : "请确认链接属于当前博主。识别链接不会启动采集。");
  updateSingleVideoControls();
  if (!input || !creator) return;
  state.videoLookupTimer = window.setTimeout(async () => {
    const controller = new AbortController();
    state.videoLookupController = controller;
    try {
      const target = await api("/api/collector/preview-links", {
        method: "POST", signal: controller.signal,
        body: JSON.stringify({ creator_id: creator.id, text: input }),
      });
      if (version !== state.videoLookupVersion || currentCreator()?.id !== creator.id) return;
      state.singleVideo = { ...target, input };
      $("#singleVideoPreview").textContent = `已识别 ${target.video_urls.length} 条视频链接，将归入“${creator.name}”。确认后逐条排队；相同链接已合并，短链接在执行时解析。`;
    } catch (error) {
      if (version !== state.videoLookupVersion || error.name === "AbortError") return;
      $("#singleVideoPreview").textContent = error.message;
      $("#singleVideoPreview").dataset.error = "true";
    } finally {
      if (version === state.videoLookupVersion) updateSingleVideoControls();
    }
  }, 450);
}

async function runSingleVideo({ forceComments = false } = {}) {
  if (state.singleVideoSubmitting) return;
  const creator = currentCreator();
  const target = state.singleVideo;
  if (!creator || !target || target.creator_id !== creator.id || target.input !== $("#settingsVideoUrl").value.trim()) {
    throw new Error("请等待视频链接识别完成后再抓取。");
  }
  if (!$("#settingsForm").reportValidity()) return;
  const confirmation = `确认把 ${target.video_urls.length} 条视频链接加入“${creator.name}”队列吗？\n${isLinkOnly(creator) ? "可来自任意博主。" : "请确认这些是该博主的作品。"}逐条处理，只抓取填写的链接。`;
  if (!window.confirm(confirmation)) return;
  state.singleVideoSubmitting = true;
  updateSingleVideoControls();
  try {
    const saved = await saveSettings({ close: false });
    const result = await api("/api/collector/jobs", {
      method: "POST",
      body: JSON.stringify({
        creator_id: creator.id, text: target.video_urls.join("\n"),
        force_comments: Boolean(forceComments),
        videos_only: !saved.comments_enabled || saved.comment_collect_minutes === 0,
      }),
    });
    $("#settingsDialog").close();
    showToast(`已加入 ${result.added} 条，${result.duplicates} 条已在队列中；关闭页面仍会处理`);
    await refresh({ quiet: true });
    monitorCollection();
  } finally {
    state.singleVideoSubmitting = false;
    updateSingleVideoControls();
  }
}

async function openWork(workId) {
  const dialog = $("#workDialog");
  $("#detailTitle").textContent = "正在读取…";
  $("#detailBody").replaceChildren();
  dialog.showModal();
  try {
    const detail = await api(`/api/collector/works/${workId}`);
    const work = detail.work || {};
    $("#detailTitle").textContent = work.title || "未命名作品";
    const body = $("#detailBody");
    const asset = detail.assets?.find((item) => item.mime_type?.startsWith("video/"))
      || detail.assets?.find((item) => item.mime_type?.startsWith("image/"));
    if (asset?.mime_type?.startsWith("video/")) {
      const video = document.createElement("video");
      video.className = "detail-media";
      video.controls = true;
      video.preload = "metadata";
      video.playsInline = true;
      video.src = appUrl(asset.content_url);
      body.append(video);
    } else if (asset?.mime_type?.startsWith("image/")) {
      const image = document.createElement("img");
      image.className = "detail-media";
      image.src = appUrl(asset.content_url);
      image.alt = work.title || "作品图片";
      body.append(image);
    }
    const meta = element("div", "detail-meta");
    meta.append(
      element("span", "", work.creator || "未知博主"),
      element("span", "", formatDate(work.published_at || work.discovered_at)),
      element("span", "", `${work.comment_count || 0} 条评论`),
      element("span", "", `${detail.assets?.length || 0} 个媒体文件`),
      element("span", "", asset ? formatBytes(asset.size_bytes) : ""),
    );
    body.append(meta);
    if (work.description) body.append(element("p", "detail-description", work.description));
    body.append(element("h3", "comments-heading", `评论（${detail.comments?.length || 0}）`));
    const commentList = element("div", "comment-list");
    if (!detail.comments?.length) commentList.append(element("div", "empty", "这条作品暂时没有已采集评论。"));
    for (const comment of detail.comments || []) {
      const row = element("article", "comment");
      const top = element("div", "comment-topline");
      top.append(element("strong", "", comment.author || "匿名用户"));
      if (comment.kind === "creator_reply") top.append(element("span", "state-chip good", "作者回复"));
      if (comment.author_liked) top.append(element("span", "state-chip warn", "作者点赞"));
      if (comment.risk_level && comment.risk_level !== "normal") top.append(element("span", "state-chip bad", comment.risk_level));
      row.append(top, element("p", "", comment.text), element("small", "", `赞 ${comment.like_count || 0} · 回复 ${comment.reply_count || 0} · ${formatDate(comment.published_at || comment.captured_at)}`));
      commentList.append(row);
    }
    body.append(commentList);
  } catch (error) {
    $("#detailTitle").textContent = "读取失败";
    $("#detailBody").append(element("div", "empty", error.message));
  }
}

async function monitorCollection() {
  if (state.monitoring) return;
  state.monitoring = true;
  let seenBusy = true;
  try {
    for (let attempt = 0; attempt < 900; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 2000));
      await refresh({ quiet: true });
      const sync = currentCreator()?.sync || {};
      const queueCounts = state.dashboard?.collection_jobs?.counts || {};
      const active = Boolean(sync.busy || sync.queued || queueCounts.queued || queueCounts.running);
      seenBusy = seenBusy || active;
      if (seenBusy && !active) {
        showToast(Number(sync.content_ready_pending || 0) > Number(sync.content_ready_legacy_review || 0) ? "作品已保存，发送前处理等待重试" : sync.has_error ? "采集结束，请查看错误状态" : "本次采集已完成，送达结果见传输状态");
        break;
      }
    }
  } finally {
    state.monitoring = false;
  }
}

async function enqueueExisting(url, redownload = false) {
  const creator = currentCreator();
  if (!creator || !url) return;
  const message = redownload
    ? `确认重新下载这条视频并归入“${creator.name}”吗？\n会重新获取视频并使用已保存的评论设置；新文件验证成功前保留原文件。`
    : `确认重试这条视频并归入“${creator.name}”吗？\n复用已保存的视频，使用已保存的评论设置继续处理。`;
  if (!window.confirm(message)) return;
  const result = await api("/api/collector/jobs", {
    method: "POST", body: JSON.stringify({creator_id: creator.id, text: url, redownload}),
  });
  showToast(result.added ? "已加入队列，关闭页面后仍会执行" : "同一链接已在队列中，无需重复添加");
  await refresh({quiet: true});
  monitorCollection();
}

$("#refreshButton").addEventListener("click", () => refresh().catch((error) => showToast(error.message)));
$("#creatorTabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-creator-id]");
  if (tab) selectCreator(tab.dataset.creatorId).catch((error) => showToast(error.message));
});
$("#addCreatorButton").addEventListener("click", () => {
  $("#addCreatorForm").reset();
  $("#addCreatorDialog").showModal();
});
$("#addCreatorForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const created = await api("/api/collector/creators", {
      method: "POST",
      body: JSON.stringify({
        name: $("#newCreatorName").value.trim(),
        profile_url: $("#newCreatorProfileUrl").value.trim(),
      }),
    });
    state.selectedCreatorId = created.id;
    $("#addCreatorDialog").close();
    await refresh({ quiet: true });
    showToast("博主已新增；当前仍是手动待命状态");
  } catch (error) {
    showToast(error.message);
  }
});
$("#settingsButton").addEventListener("click", () => openSettings().catch((error) => showToast(error.message)));
$("#queueLinksButton").addEventListener("click", () => openSettings().then(() => $("#settingsVideoUrl").focus()).catch((error) => showToast(error.message)));
$("#retryLastButton").addEventListener("click", () => enqueueExisting(currentCreator()?.sync?.retry_video_url).catch((error) => showToast(error.message)));
$("#redownloadLastButton").addEventListener("click", () => enqueueExisting(currentCreator()?.sync?.retry_video_url, true).catch((error) => showToast(error.message)));
$("#jobList").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-job-action], [data-redownload-url]");
  if (!button) return;
  button.disabled = true;
  try {
    if (button.dataset.redownloadUrl) {
      await enqueueExisting(button.dataset.redownloadUrl, true);
    } else {
      const action = button.dataset.jobAction;
      if (!window.confirm(action === "retry" ? "确认重试此任务吗？会复用已保存的视频及本任务原来的评论设置。" : "确认取消这条等待任务吗？")) return;
      await api(`/api/collector/jobs/${button.dataset.jobId}/${action}`, {method: "POST", body: "{}"});
      await refresh({quiet: true});
      showToast(action === "retry" ? "已重新排队" : "已取消等待");
      if (action === "retry") monitorCollection();
    }
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
  }
});
$("#settingsCommentsEnabled").addEventListener("change", toggleCommentOptions);
$("#settingsHistoryLimit").addEventListener("input", updateSingleVideoControls);
$("#settingsCommentMinutes").addEventListener("input", updateSingleVideoControls);
$("#settingsVideoUrl").addEventListener("input", scheduleVideoLookup);
$("#runSingleVideoButton").addEventListener("click", () => runSingleVideo().catch((error) => showToast(error.message)));
$("#settingsForm").addEventListener("submit", (event) => {
  event.preventDefault();
  saveSettings().catch((error) => showToast(error.message));
});
$("#saveAndRunButton").addEventListener("click", async () => {
  try {
    if ($("#settingsVideoUrl").value.trim()) {
      await runSingleVideo();
      return;
    }
    await saveSettings({ close: true });
    await runSelected();
  } catch (error) {
    showToast(error.message);
  }
});
$("#forceCommentsButton").addEventListener("click", async () => {
  try {
    if ($("#settingsVideoUrl").value.trim()) {
      await runSingleVideo({ forceComments: true });
      return;
    }
    await saveSettings({ close: true });
    await runSelected({ forceComments: true });
  } catch (error) {
    showToast(error.message);
  }
});
$("#runButton").addEventListener("click", () => runSelected().catch((error) => showToast(error.message)));
$("#retryButton").addEventListener("click", async () => {
  try {
    const result = await api("/api/collector/transfers/retry", { method: "POST", body: "{}" });
    showToast(`已补入发送队列 ${result.enqueued || 0} 条，提前重试 ${result.expedited || 0} 条${result.export_failed ? `；仍有 ${result.export_failed} 条打包失败，稍后重试` : ""}`);
    window.setTimeout(() => refresh({ quiet: true }), 1200);
  } catch (error) {
    showToast(error.message);
  }
});
$("#worksList").addEventListener("click", (event) => {
  const retry = event.target.closest("[data-retry-url], [data-redownload-url]");
  if (retry) {
    enqueueExisting(retry.dataset.retryUrl || retry.dataset.redownloadUrl, Boolean(retry.dataset.redownloadUrl)).catch((error) => showToast(error.message));
    return;
  }
  const target = event.target.closest("[data-work-id]");
  if (target) openWork(target.dataset.workId);
});
$("#closeDialog").addEventListener("click", () => $("#workDialog").close());
document.addEventListener("click", (event) => {
  const closeButton = event.target.closest("[data-close-dialog]");
  if (closeButton) document.getElementById(closeButton.dataset.closeDialog)?.close();
});
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => navigator.serviceWorker.register(appUrl("/service-worker.js")).catch(() => {}));
}

if (APP_PREFIX) {
  $("#suiteHomeLink").hidden = false;
  $("#modelDownloaderLink").hidden = false;
}

refresh({ quiet: true }).catch((error) => {
  $("#serviceState").textContent = "连接失败";
  $("#syncStatus").textContent = `采集端读取失败：${error.message}`;
  $("#syncStatus").className = "status-line error";
});

// Reopening the page also follows server-side work already in the queue.
window.setInterval(() => {
  if (!document.hidden && !state.monitoring && !$("#settingsDialog").open && !$("#workDialog").open) {
    refresh({quiet: true}).catch(() => {});
  }
}, 8000);
