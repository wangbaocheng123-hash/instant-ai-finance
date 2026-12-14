const state = {
  dashboard: null,
  works: [],
  selectedCreatorId: "",
  worksKey: "",
  worksRequest: null,
  detailRequest: null,
  refreshRequest: null,
  refreshTimer: null,
  form: null,
  actionPending: false,
  jobActions: new Set(),
  pendingSubmissions: new Map(),
};

try { state.selectedCreatorId = localStorage.getItem("collector.selectedCreatorId") || ""; } catch {}

const $ = (selector) => document.querySelector(selector);
const APP_PREFIX = window.location.pathname.startsWith("/collector") ? "/collector" : "";
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

function appUrl(path) {
  const value = String(path || "");
  if (!APP_PREFIX || !value.startsWith("/")) return value;
  if (value === APP_PREFIX || value.startsWith(`${APP_PREFIX}/`)) return value;
  return `${APP_PREFIX}${value}`;
}

async function api(path, {signal, ...options} = {}) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), options.method === "POST" ? 15000 : 10000);
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, {once: true});
  if (signal?.aborted) abort();
  try {
    const response = await fetch(appUrl(path), {
      ...options,
      cache: "no-store",
      redirect: "manual",
      signal: controller.signal,
      headers: options.method === "POST" ? {"Content-Type": "application/json"} : {},
    });
    if (response.type === "opaqueredirect" || response.status === 401) {
      throw Object.assign(new Error("登录已过期，请重新登录。"), {loginRequired: true});
    }
    const isJson = response.headers.get("content-type")?.includes("application/json");
    const payload = isJson ? await response.json() : null;
    if (!response.ok || !payload) {
      throw Object.assign(new Error(payload?.error || "暂时无法连接北京采集器，请稍后重试。"), {status: response.status});
    }
    return payload;
  } catch (error) {
    if (signal?.aborted || error.loginRequired || error.status) throw error;
    if (controller.signal.aborted) throw new Error("连接北京采集器超时，请重试。");
    throw new Error(navigator.onLine ? "暂时无法连接北京采集服务，请重试。" : "当前已离线，请联网后重试。");
  } finally {
    window.clearTimeout(timeout);
    signal?.removeEventListener("abort", abort);
  }
}

function formatDate(value) {
  if (!value) return "时间未知";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value).slice(0, 19);
  return dateFormat.format(parsed);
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

function showConnection(message = "", error = false, loginRequired = false) {
  $("#connectionStatus").hidden = !message;
  $("#connectionStatus").className = `status-line${error ? " error" : ""}`;
  $("#connectionMessage").textContent = message;
  $("#loginAgain").hidden = !loginRequired;
}

function showAction(message, style = "") {
  const feedback = $("#actionFeedback");
  feedback.hidden = !message;
  feedback.textContent = message;
  feedback.className = `status-line ${style}`;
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
  $("#modeBadge").textContent = status.automatic_collection ? "含自动跟踪" : "仅手动采集";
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
  try { localStorage.setItem("collector.selectedCreatorId", state.selectedCreatorId); } catch {}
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
      ? "可粘贴多个抖音视频或图文链接，作品统一归入大杂烩。"
      : `${creator.name}已采集作品展示；查看不会打开抖音浏览器。`)
    : "点击加号新增第一个博主。";
  $("#settingsButton").disabled = !creator;
  const count = Number(creator?.history_limit ?? 1);
  $("#runButton").textContent = linkOnly || count === 0 ? "粘贴链接抓取" : `抓取最近 ${count} 条`;
  $("#queueLinksButton").hidden = linkOnly || count === 0;
  $("#queueLinksButton").disabled = !creator;
}

function renderSyncStatus() {
  const creator = currentCreator();
  const line = $("#syncStatus");
  const trackingLine = $("#trackingStatus");
  const tracking = creator?.tracking;
  trackingLine.hidden = !tracking?.enabled;
  if (tracking?.enabled) {
    const windowText = creator.comments_enabled
      ? `发布后 ${tracking.comment_window_hours} 小时内追评，前 24 小时每 ${tracking.young_comment_minutes} 分钟，之后每 ${tracking.mature_comment_minutes} 分钟`
      : "自动评论已暂停";
    const next = tracking.next_scan_at ? `。下次预计 ${formatDate(tracking.next_scan_at)}` : "";
    const error = tracking.last_scan_error ? "。上次自动检查有异常，下轮继续" : "";
    trackingLine.textContent = `每 ${tracking.video_interval_minutes} 分钟检查新作品。${windowText}${next}${error}。`;
  }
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
  const needsProfile = !linkOnly && Number(creator.history_limit ?? 1) > 0;
  button.disabled = state.actionPending || (needsProfile && (busy || !creator.profile_configured));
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
  } else if (tracking?.enabled) {
    line.textContent = "自动跟踪已启用。也可随时粘贴指定视频链接。";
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
    preview.append(element("span", "preview-placeholder", "播放视频"));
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
    if (work.primary_asset?.mime_type?.startsWith("video/")) openMedia.classList.add("video-action");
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
      const imageWork = work.primary_asset?.type === "image";
      retry.dataset.retryUrl = work.source_url || `https://www.douyin.com/${imageWork ? "note" : "video"}/${work.source_work_id}`;
      actions.append(retry);
      if (!imageWork) {
        const redownload = element("button", "text-button", "重新下载视频");
        redownload.type = "button";
        redownload.dataset.redownloadUrl = retry.dataset.retryUrl;
        actions.append(redownload);
      }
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
  const labels = {queued: "排队等待", running: "处理中", succeeded: "采集完成", partial: "作品已保存，部分步骤失败", failed: "采集失败", cancelled: "已取消"};
  if (!jobs.length) list.append(element("div", "empty", "当前作品库还没有链接任务。可在上方粘贴多条链接加入队列。"));
  for (const job of jobs) {
    const row = element("article", "job-row");
    const work = state.works.find((item) => item.source_work_id === job.source_work_id);
    row.append(element("strong", "job-title", work?.title || (job.source_work_id ? `作品 ${job.source_work_id}` : job.video_url)));
    row.append(element("div", `job-status ${["failed", "partial"].includes(job.state) ? "transfer-error" : ""}`, labels[job.state] || job.state));
    row.append(element("small", "", `${formatDate(job.queued_at)} · ${job.videos_only ? "只下载媒体" : `评论最多 ${job.comment_collect_minutes} 分钟`} · 已执行 ${job.attempts} 次`));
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
    const imageWork = work?.primary_asset?.type === "image" || /^https:\/\/www\.douyin\.com\/(note|article)\//.test(job.video_url);
    if (!imageWork && ["succeeded", "failed", "partial"].includes(job.state)) {
      const download = element("button", "compact", "重新下载视频");
      download.type = "button";
      download.dataset.redownloadUrl = work?.source_url || job.video_url;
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

function loadWorks({force = false} = {}) {
  const creator = currentCreator();
  if (!creator) return;
  const {id, sync} = creator;
  const counts = state.dashboard.counts;
  const key = JSON.stringify([id, counts?.works, counts?.comments, sync?.last_finished_at]);
  if ((!force && state.worksKey === key) || state.worksRequest?.id === id) return;
  state.worksRequest?.controller.abort();
  const request = {id, controller: new AbortController()};
  state.worksRequest = request;
  api(`/api/collector/works?limit=200&creator_id=${encodeURIComponent(id)}`, {signal: request.controller.signal})
    .then((result) => {
      if (state.worksRequest !== request || state.selectedCreatorId !== id) return;
      state.works = result.works || [];
      state.worksKey = key;
      renderWorks();
      renderJobs();
    })
    .catch((error) => {
      if (state.worksRequest === request && !state.worksKey) {
        $("#worksList").replaceChildren(element("div", "empty", `${error.message} 可点顶部“刷新”。`));
      }
    })
    .finally(() => {
      if (state.worksRequest === request) state.worksRequest = null;
    });
}

function scheduleRefresh() {
  window.clearTimeout(state.refreshTimer);
  if (document.hidden) return;
  const collection = state.dashboard?.collection_jobs?.counts;
  const active = collection?.queued || collection?.running
    || state.dashboard?.creators?.some((creator) => creator.sync?.busy || creator.sync?.queued);
  state.refreshTimer = window.setTimeout(() => {
    if (document.querySelector("dialog[open]") || state.actionPending) {
      scheduleRefresh();
      return;
    }
    refresh();
  }, active ? 4500 : 25000);
}

function refresh({manual = false} = {}) {
  if (state.refreshRequest) return state.refreshRequest;
  window.clearTimeout(state.refreshTimer);
  if (!state.dashboard || manual) showConnection("正在连接北京采集器…");
  const slowHint = window.setTimeout(() => {
    if (!state.dashboard || manual) showConnection("连接较慢，正在等待采集器响应…");
  }, 2400);
  state.refreshRequest = api("/api/collector/dashboard")
    .then((dashboard) => {
      state.dashboard = dashboard;
      showConnection();
      renderSummary();
      renderCreators();
      renderJobs();
      renderTransfers();
      loadWorks({force: manual});
      if (manual) showToast("采集端已刷新");
    })
    .catch((error) => {
      showConnection(error.message, true, error.loginRequired);
      if (!state.dashboard) {
        $("#serviceState").textContent = "连接待恢复";
        $("#syncStatus").textContent = "等待连接。可点顶部“刷新”重试。";
      }
    })
    .finally(() => {
      window.clearTimeout(slowHint);
      state.refreshRequest = null;
      scheduleRefresh();
    });
  return state.refreshRequest;
}

function refreshAfterAction() {
  if (state.refreshRequest) state.refreshRequest.then(() => refresh());
  else refresh();
}

function selectCreator(creatorId) {
  if (state.selectedCreatorId === creatorId) return;
  state.selectedCreatorId = creatorId;
  state.works = [];
  state.worksKey = "";
  $("#visibleWorksCount").textContent = "—";
  $("#worksList").replaceChildren(element("div", "empty", "正在读取作品…"));
  showAction("");
  renderCreators();
  renderJobs();
  loadWorks();
}

function settingsPayload(form) {
  const values = {
    comments_enabled: $("#settingsCommentsEnabled").checked,
    comment_limit: Number($("#settingsCommentLimit").value),
    comment_collect_minutes: Number($("#settingsCommentMinutes").value),
  };
  if (form.profileReady && !form.linksOnly) {
    values.name = $("#settingsName").value.trim();
    values.profile_url = $("#settingsProfileUrl").value.trim();
    values.history_limit = Number($("#settingsHistoryLimit").value);
    const interval = $("#settingsTrackingInterval");
    if (!interval.disabled) values.automatic_video_interval_minutes = Number(interval.value);
  }
  return values;
}

function openSettings({links = false} = {}) {
  const creator = currentCreator();
  const dialog = $("#settingsDialog");
  if (!creator || dialog.open || state.actionPending) return;
  const linkOnly = isLinkOnly(creator);
  const form = {
    creator,
    linksOnly: links || linkOnly,
    profileReady: false,
    target: null,
    sending: false,
    profileRequest: new AbortController(),
  };
  state.form = form;
  const settings = creator;
  $("#settingsName").value = settings.name || "";
  $("#settingsProfileUrl").value = "";
  $("#settingsHistoryLimit").value = String(settings.history_limit ?? 1);
  $("#settingsCommentsEnabled").checked = Boolean(settings.comments_enabled);
  $("#settingsCommentLimit").value = String(settings.comment_limit || 5000);
  $("#settingsCommentMinutes").value = String(settings.comment_collect_minutes ?? 3);
  $("#settingsTrackingInterval").disabled = true;
  $("#settingsTrackingIntervalField").hidden = true;
  $("#profileSettingsFields").hidden = form.linksOnly;
  $("#bulkSettingsCard").hidden = form.linksOnly;
  $("#profileSettingsStatus").hidden = form.linksOnly;
  $("#profileSettingsStatus").textContent = "正在读取博主主页和数量设置…";
  $("#settingsEyebrow").textContent = linkOnly ? "固定链接作品库" : "当前博主独立配置";
  $("#settingsTitle").textContent = form.linksOnly ? `${creator.name} · 粘贴链接` : "采集设置";
  $("#singleVideoTitle").textContent = "粘贴视频或图文链接";
  $("#singleVideoHelp").textContent = linkOnly
    ? "链接可以来自任何博主；每批最多20条，下载后统一传到即时 AI 的“大杂烩”。"
    : "粘贴抖音链接或分享文案，每批最多20条，逐条加入当前博主的队列。";
  $("#singleVideoLabel").textContent = linkOnly ? "任意博主的作品链接（可多条）" : "这位博主的作品链接（可多条）";
  $("#commentsOptionLabel").textContent = linkOnly
    ? "同时抓取公开评论（不绑定主页，不把评论者误判为固定博主）"
    : "同时抓取作品评论、作者点赞和作者回复";
  $("#settingsNote").textContent = linkOnly
    ? "识别不会开始采集；确认后按顺序处理填写的链接，沿用本次评论设置。"
    : creator.tracking?.enabled
      ? "这里的数量、条数上限和时长用于手动采集。自动跟踪按作品库上方的周期运行，也受评论开关控制。"
      : "指定作品沿用评论设置。抓取前会再次确认。";
  $("#saveSettingsButton").textContent = linkOnly ? "保存评论设置" : "保存设置";
  $("#settingsVideoUrl").value = "";
  form.saved = settingsPayload(form);
  setSettingsFeedback("");
  previewLinks();
  dialog.showModal();
  if (form.linksOnly) $("#settingsVideoUrl").focus();
  else loadProfileSettings(form);
}

async function loadProfileSettings(form) {
  try {
    const settings = await api(`/api/collector/creators/${encodeURIComponent(form.creator.id)}/settings`, {
      signal: form.profileRequest.signal,
    });
    if (state.form !== form) return;
    $("#settingsName").value = settings.name || "";
    $("#settingsProfileUrl").value = settings.profile_url || "";
    $("#settingsHistoryLimit").value = String(settings.history_limit ?? 1);
    const interval = $("#settingsTrackingInterval");
    interval.disabled = !settings.automatic_tracking;
    $("#settingsTrackingIntervalField").hidden = interval.disabled;
    interval.value = String(settings.automatic_video_interval_minutes ?? 10);
    form.profileReady = true;
    form.saved = {...form.saved, name: settings.name, profile_url: settings.profile_url, history_limit: settings.history_limit};
    if (!interval.disabled) form.saved.automatic_video_interval_minutes = Number(interval.value);
    $("#profileSettingsStatus").hidden = true;
  } catch (error) {
    if (state.form === form && !form.profileRequest.signal.aborted) {
      $("#profileSettingsStatus").textContent = `${error.message} 可继续粘贴链接。`;
      if (error.loginRequired) showConnection(error.message, true, true);
    }
  } finally {
    if (state.form === form) updateSingleVideoControls();
  }
}

async function saveChangedSettings(form, values) {
  const changes = Object.fromEntries(Object.entries(values).filter(([key, value]) => value !== form.saved[key]));
  if (!Object.keys(changes).length) return;
  setSettingsFeedback("正在保存采集设置…");
  const saved = await api(`/api/collector/creators/${encodeURIComponent(form.creator.id)}/settings`, {
    method: "POST", body: JSON.stringify(changes),
  });
  form.saved = {...form.saved, ...values};
  const creator = state.dashboard.creators.find(({id}) => id === form.creator.id);
  if (creator) {
    const {name, history_limit, comments_enabled, comment_limit, comment_collect_minutes} = saved;
    Object.assign(creator, {name, history_limit, comments_enabled, comment_limit, comment_collect_minutes});
    creator.profile_configured = Boolean(saved.profile_url);
    if (creator.tracking?.enabled && saved.automatic_video_interval_minutes !== undefined) {
      creator.tracking.video_interval_minutes = saved.automatic_video_interval_minutes;
    }
    renderCreators();
  }
}

async function runSelected() {
  const creator = currentCreator();
  if (!creator || state.actionPending) return;
  const count = Number(creator.history_limit ?? 1);
  if (isLinkOnly(creator) || count === 0) {
    openSettings({links: true});
    return;
  }
  if (!window.confirm(`确认抓取“${creator.name}”最近 ${count} 条作品吗？`)) return;
  state.actionPending = true;
  renderSyncStatus();
  showAction("正在提交采集任务…", "busy");
  try {
    await api("/api/collector/run-once", {method: "POST", body: JSON.stringify({creator_id: creator.id})});
    showAction("已提交手动采集任务。");
    refreshAfterAction();
  } catch (error) {
    actionError(error);
  } finally {
    state.actionPending = false;
    renderSyncStatus();
  }
}

function setSettingsFeedback(message, error = false) {
  const feedback = $("#settingsFeedback");
  feedback.textContent = message;
  feedback.hidden = !message;
  feedback.dataset.error = String(error);
}

function updateSingleVideoControls() {
  const form = state.form;
  if (!form) return;
  const {sending, linksOnly, profileReady, target} = form;
  const hasInput = Boolean($("#settingsVideoUrl").value.trim());
  const total = target?.count || 0;
  const commentsEnabled = $("#settingsCommentsEnabled").checked;
  const canCollect = hasInput ? total > 0 : !linksOnly && profileReady && Number($("#settingsHistoryLimit").value) > 0;
  $("#settingsVideoUrl").disabled = sending;
  $("#settingsName").disabled = $("#settingsProfileUrl").disabled = $("#settingsHistoryLimit").disabled = sending || linksOnly || !profileReady;
  $("#settingsCommentsEnabled").disabled = sending;
  $("#settingsCommentLimit").disabled = $("#settingsCommentMinutes").disabled = sending || !commentsEnabled;
  $("#saveSettingsButton").disabled = sending || (!linksOnly && !profileReady);
  $("#runSingleVideoButton").disabled = sending || !total;
  $("#saveAndRunButton").disabled = sending || !canCollect;
  $("#saveAndRunButton").textContent = isLinkOnly(form.creator) ? "加入大杂烩队列"
    : hasInput ? (total > 1 ? `保存并排队 ${total} 条作品` : "保存并抓取这条作品") : "保存并抓取";
  if (sending) $("#saveAndRunButton").textContent = "处理中…";
  $("#runSingleVideoButton").textContent = sending ? "处理中…" : (total > 1 ? `加入队列（${total} 条）` : "抓取这条作品");
  $("#forceCommentsButton").disabled = sending || !canCollect || !commentsEnabled || Number($("#settingsCommentMinutes").value) === 0;
  $("#forceCommentsButton").textContent = hasInput ? "补抓这条作品的评论" : "补抓当前可见评论";
  for (const button of $("#settingsDialog").querySelectorAll("[data-close-dialog]")) button.disabled = sending;
}

function linkCount(input) {
  const links = input.replace(/\\_/g, "_").match(/https?:\/\/[^\s<>"，。！？（）()\[\]{}]+/g) || [];
  if (!links.length) throw new Error("未找到抖音作品链接，请重新复制。");
  if (links.length > 20) throw new Error("每批最多20条链接，请分批加入。");
  const works = new Set();
  for (const [index, raw] of links.entries()) {
    try {
      if (raw.length > 4096 || raw.includes("\\")) throw new Error();
      const url = new URL(raw.replace(/[.,;；！!？?）]+$/, ""));
      const host = url.hostname;
      const path = url.pathname.replace(/\/+$/, "");
      if (url.username || url.password || !["", "80", "443"].includes(url.port)) throw new Error();
      if (host === "v.douyin.com" && /^\/[A-Za-z0-9_-]{1,128}$/.test(path)) {
        works.add(`short:${path}`);
        continue;
      }
      let workKind = "video";
      let workId;
      if (host === "douyin.com" || host === "www.douyin.com") {
        const match = path.match(/^\/(video|note|article)\/(\d{15,22})$/);
        workKind = match?.[1] || workKind;
        workId = match?.[2] || url.searchParams.get("modal_id");
      } else if (host === "www.iesdouyin.com") {
        const match = path.match(/^\/share\/(video|note|article)\/(\d{15,22})$/);
        workKind = match?.[1] || workKind;
        workId = match?.[2];
      }
      if (!/^\d{15,22}$/.test(workId || "")) throw new Error();
      works.add(`${workKind}/${workId}`);
    } catch {
      throw new Error(`第 ${index + 1} 个链接无效，请粘贴抖音视频或图文链接。`);
    }
  }
  return works.size;
}

function previewLinks() {
  const form = state.form;
  if (!form) return;
  const input = $("#settingsVideoUrl").value.trim();
  const preview = $("#singleVideoPreview");
  form.target = null;
  preview.dataset.error = "false";
  preview.textContent = "可粘贴多条链接，确认后逐条加入队列。";
  if (input) {
    try {
      const count = linkCount(input);
      form.target = {input, count};
      preview.textContent = `已识别 ${count} 条作品链接，将归入“${form.creator.name}”。`;
    } catch (error) {
      preview.textContent = error.message;
      preview.dataset.error = "true";
    }
  }
  updateSingleVideoControls();
}

async function submitLinks(payload, settings = null) {
  // A retry after a lost response uses the same receipt ID, even if the job
  // already finished on Beijing.
  const key = JSON.stringify([payload, settings]);
  let requestId = state.pendingSubmissions.get(key);
  if (!requestId) {
    requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
    if (state.pendingSubmissions.size >= 20) state.pendingSubmissions.delete(state.pendingSubmissions.keys().next().value);
    state.pendingSubmissions.set(key, requestId);
  }
  try {
    const result = await api("/api/collector/jobs", {
      method: "POST", body: JSON.stringify({...payload, request_id: requestId}),
    });
    state.pendingSubmissions.delete(key);
    return result.added ? `已加入队列 ${result.added} 条${result.duplicates ? `，${result.duplicates} 条已在队列中` : ""}。`
      : "这些链接已在队列中。";
  } catch (error) {
    if (error.status >= 400 && error.status < 500) state.pendingSubmissions.delete(key);
    if (!error.loginRequired && (!error.status || error.status >= 500)) {
      error.message = "暂未收到提交回执。可再次点抓取核对同一批任务。";
    }
    throw error;
  }
}

async function submitSettings({collect = false, forceComments = false} = {}) {
  const form = state.form;
  if (!form || form.sending || !$("#settingsDialog").open || !$("#settingsForm").reportValidity()) return;
  const {creator, target} = form;
  const values = settingsPayload(form);
  if (collect) {
    if ($("#settingsVideoUrl").value.trim() && !target) return;
    if (!target && (form.linksOnly || !form.profileReady || values.history_limit === 0)) return;
    const action = target ? `将 ${target.count} 条作品加入“${creator.name}”队列`
      : `${forceComments ? "补抓评论" : "采集作品"}：“${creator.name}”最近 ${values.history_limit} 条`;
    if (!window.confirm(`确认${action}？`)) return;
  }
  form.sending = true;
  updateSingleVideoControls();
  setSettingsFeedback(collect ? "正在提交采集任务…" : "正在保存采集设置…");
  try {
    await saveChangedSettings(form, values);
    let message = "采集设置已保存。";
    if (collect) {
      setSettingsFeedback("正在提交采集任务…");
      if (target) {
        message = await submitLinks({creator_id: creator.id, text: target.input, force_comments: forceComments}, values);
      } else {
        await api("/api/collector/run-once", {
          method: "POST", body: JSON.stringify({creator_id: creator.id, force_comments: forceComments}),
        });
        message = "已提交手动采集任务。";
      }
    }
    $("#settingsDialog").close();
    showAction(message);
    showToast(message);
    refreshAfterAction();
  } catch (error) {
    setSettingsFeedback(error.message, true);
    if (error.loginRequired) showConnection(error.message, true, true);
  } finally {
    form.sending = false;
    if (state.form === form) updateSingleVideoControls();
  }
}

async function openWork(workId) {
  const dialog = $("#workDialog");
  if (dialog.open) return;
  const request = new AbortController();
  state.detailRequest = request;
  $("#detailTitle").textContent = "正在读取…";
  $("#detailBody").replaceChildren();
  dialog.showModal();
  try {
    const detail = await api(`/api/collector/works/${workId}`, {signal: request.signal});
    if (state.detailRequest !== request || !dialog.open) return;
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
      if (["creator_reply", "author_reply", "author_comment"].includes(comment.kind)) {
        top.append(element("span", "state-chip good", comment.kind === "author_comment" ? "作者评论" : "作者回复"));
      }
      if (comment.author_liked) top.append(element("span", "state-chip warn", "作者点赞"));
      if (comment.risk_level && comment.risk_level !== "normal") top.append(element("span", "state-chip bad", comment.risk_level));
      row.append(top, element("p", "", comment.text), element("small", "", `赞 ${comment.like_count || 0} · 回复 ${comment.reply_count || 0} · ${formatDate(comment.published_at || comment.captured_at)}`));
      commentList.append(row);
    }
    body.append(commentList);
  } catch (error) {
    if (state.detailRequest !== request || !dialog.open) return;
    $("#detailTitle").textContent = "读取失败";
    $("#detailBody").append(element("div", "empty", error.message));
  }
}

function actionError(error) {
  showAction(error.message, "error");
  if (error.loginRequired) showConnection(error.message, true, true);
}

async function enqueueExisting(url, redownload = false) {
  const creator = currentCreator();
  if (!creator || !url || state.actionPending) return;
  const message = redownload
    ? `确认重新下载这条视频并归入“${creator.name}”吗？\n会重新获取视频并使用已保存的评论设置；新文件验证成功前保留原文件。`
    : `确认重试这条作品并归入“${creator.name}”吗？\n复用已保存的媒体，使用已保存的评论设置继续处理。`;
  if (!window.confirm(message)) return;
  state.actionPending = true;
  renderSyncStatus();
  showAction("正在提交采集任务…", "busy");
  try {
    const status = await submitLinks({creator_id: creator.id, text: url, redownload});
    showAction(status);
    showToast(status);
    refreshAfterAction();
  } finally {
    state.actionPending = false;
    renderSyncStatus();
  }
}

$("#refreshButton").addEventListener("click", () => refresh({manual: true}));
$("#creatorTabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-creator-id]");
  if (tab) selectCreator(tab.dataset.creatorId);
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
    showToast("博主已新增；当前仍是手动待命状态");
    refreshAfterAction();
  } catch (error) {
    showToast(error.message);
  }
});
$("#settingsButton").addEventListener("click", () => openSettings());
$("#queueLinksButton").addEventListener("click", () => openSettings({links: true}));
$("#retryLastButton").addEventListener("click", () => enqueueExisting(currentCreator()?.sync?.retry_video_url).catch(actionError));
$("#redownloadLastButton").addEventListener("click", () => enqueueExisting(currentCreator()?.sync?.retry_video_url, true).catch(actionError));
$("#jobList").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-job-action], [data-redownload-url]");
  if (!button || state.actionPending) return;
  button.disabled = true;
  try {
    if (button.dataset.redownloadUrl) {
      await enqueueExisting(button.dataset.redownloadUrl, true);
    } else {
      const action = button.dataset.jobAction;
      const id = button.dataset.jobId;
      if (state.jobActions.has(id)) return;
      if (!window.confirm(action === "retry" ? "确认重试此任务吗？会复用已保存的视频及本任务原来的评论设置。" : "确认取消这条等待任务吗？")) return;
      state.jobActions.add(id);
      showAction("正在提交任务操作…", "busy");
      try {
        await api(`/api/collector/jobs/${id}/${action}`, {method: "POST", body: "{}"});
        const message = action === "retry" ? "已重新排队。" : "已取消等待。";
        showAction(message);
        showToast(message);
        refreshAfterAction();
      } finally {
        state.jobActions.delete(id);
      }
    }
  } catch (error) {
    actionError(error);
  } finally {
    button.disabled = false;
  }
});
$("#settingsCommentsEnabled").addEventListener("change", updateSingleVideoControls);
$("#settingsHistoryLimit").addEventListener("input", updateSingleVideoControls);
$("#settingsCommentMinutes").addEventListener("input", updateSingleVideoControls);
$("#settingsVideoUrl").addEventListener("input", () => {
  setSettingsFeedback("");
  previewLinks();
});
$("#runSingleVideoButton").addEventListener("click", () => submitSettings({collect: true}));
$("#settingsForm").addEventListener("submit", (event) => {
  event.preventDefault();
  submitSettings();
});
$("#saveAndRunButton").addEventListener("click", () => submitSettings({collect: true}));
$("#forceCommentsButton").addEventListener("click", () => submitSettings({collect: true, forceComments: true}));
$("#runButton").addEventListener("click", runSelected);
$("#retryButton").addEventListener("click", async () => {
  const button = $("#retryButton");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const result = await api("/api/collector/transfers/retry", { method: "POST", body: "{}" });
    showToast(`已补入发送队列 ${result.enqueued || 0} 条，提前重试 ${result.expedited || 0} 条${result.export_failed ? `；仍有 ${result.export_failed} 条打包失败，稍后重试` : ""}`);
    refreshAfterAction();
  } catch (error) {
    showToast(error.message);
  } finally {
    button.disabled = false;
  }
});
$("#worksList").addEventListener("click", (event) => {
  const retry = event.target.closest("[data-retry-url], [data-redownload-url]");
  if (retry) {
    enqueueExisting(retry.dataset.retryUrl || retry.dataset.redownloadUrl, Boolean(retry.dataset.redownloadUrl)).catch(actionError);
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
    if (event.target === dialog && !(dialog.id === "settingsDialog" && state.form?.sending)) dialog.close();
  });
}
$("#settingsDialog").addEventListener("cancel", (event) => {
  if (state.form?.sending) event.preventDefault();
});
$("#settingsDialog").addEventListener("close", () => {
  if ($("#settingsDialog").open) return;
  state.form?.profileRequest.abort();
  state.form = null;
});
$("#workDialog").addEventListener("close", () => {
  if ($("#workDialog").open) return;
  state.detailRequest?.abort();
  state.detailRequest = null;
  $("#detailBody").replaceChildren();
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register(appUrl("/service-worker.js")).catch(() => {});
  }, {once: true});
}

if (APP_PREFIX) {
  $("#suiteHomeLink").hidden = false;
  $("#modelDownloaderLink").hidden = false;
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) window.clearTimeout(state.refreshTimer);
  else if (!document.querySelector("dialog[open]")) refresh();
  else scheduleRefresh();
});
window.addEventListener("online", () => refresh());
window.addEventListener("pageshow", (event) => { if (event.persisted) refresh(); });
refresh();
