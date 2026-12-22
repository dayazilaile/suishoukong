const $ = (selector) => document.querySelector(selector);
let connected = false;
let refreshing = false;
let actionPending = false;
let toastTimer;
let recoveryPending = false;
let recoveryTimer;
let connectionEpoch = 0;
let healthPending = false;
let healthFailures = 0;
let transportHealthy = false;
let inputAllowed = false;
let selectedDocument = "";
let presentationRefreshing = false;
let filePath = "";
let fileOffset = 0;
let filesRefreshing = false;
function syncControls() {
  for (const button of document.querySelectorAll(
    "[data-action], .window-item, .window-tool, .file-open, [data-input]",
  )) {
    button.disabled =
      !connected ||
      !transportHealthy ||
      actionPending ||
      (button.hasAttribute("data-input") && !inputAllowed);
  }
  $("#touchpad").setAttribute(
    "aria-disabled",
    String(!connected || !transportHealthy || !inputAllowed),
  );
}

function recoverConnection() {
  if (!connected) return;
  healthFailures++;
  transportHealthy = false;
  $("#connection-text").textContent = "恢复连接中";
  $("#connection").classList.remove("connected");
  $("#recovery-banner").hidden = false;
  $("#recovery-message").textContent =
    "正在检查网络，控制操作不会自动重发。恢复后可继续操作。";
  syncControls();
  if (
    healthFailures >= 2 &&
    !recoveryPending &&
    navigator.userAgent.includes("Suishoukong/2")
  ) {
    recoveryPending = true;
    recoveryTimer = setTimeout(
      () => location.assign("/devices?reconnect=1"),
      2500,
    );
  }
}

async function healthCheck() {
  if (!connected || healthPending || document.hidden) return;
  healthPending = true;
  const epoch = connectionEpoch;
  const start = performance.now();
  try {
    const state = await api("/api/status", undefined, 2500);
    if (epoch !== connectionEpoch || !connected) return;
    const recovered = !transportHealthy;
    transportHealthy = true;
    healthFailures = 0;
    clearTimeout(recoveryTimer);
    recoveryPending = false;
    inputAllowed = state.allow_input === true;
    $("#input-note").textContent = inputAllowed
      ? "单指移动，轻点左键，双指上下滚动。先在电脑选择要输入的位置。"
      : "电脑端已关闭触控板与键盘权限，可在电脑连接设置中开启。";
    $("#connection").classList.add("connected");
    $("#connection-text").textContent = "已连接";
    $("#latency").textContent =
      `${Math.round(performance.now() - start)} ms · 最近检测`;
    $("#recovery-banner").hidden = true;
    syncControls();
    if (recovered) {
      refreshWindows();
      refreshPresentations();
      refreshFiles();
    }
  } catch (error) {
    if (error.status !== 401 && epoch === connectionEpoch) recoverConnection();
  } finally {
    healthPending = false;
  }
}

function notify(message, error = false) {
  clearTimeout(toastTimer);
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("error-toast", error);
  toast.hidden = false;
  toastTimer = setTimeout(
    () => {
      toast.hidden = true;
    },
    error ? 6000 : 1800,
  );
}

function showPair() {
  connectionEpoch++;
  connected = false;
  transportHealthy = false;
  clearTimeout(recoveryTimer);
  recoveryPending = false;
  healthFailures = 0;
  $("#recovery-banner").hidden = true;
  syncControls();
  $("#pair-screen").hidden = false;
  $("#remote-screen").hidden = true;
  $("#connection").classList.remove("connected");
  $("#connection-text").textContent = "等待配对";
  $("#code").value = "";
}

async function api(path, data, timeout = 8000) {
  const epoch = connectionEpoch;
  const { response, data: result } = await RemoteTransport.json(
    path,
    {
      method: data === undefined ? "GET" : "POST",
      headers:
        data === undefined
          ? {}
          : { "Content-Type": "application/json", "X-Remote-Request": "1" },
      body: data === undefined ? undefined : JSON.stringify(data),
    },
    timeout,
  );
  if (!response.ok) {
    if (response.status === 401 && epoch === connectionEpoch) showPair();
    const error = new Error(result.error || "操作未完成，请重试。");
    error.status = response.status;
    throw error;
  }
  return result;
}

async function connect() {
  connectionEpoch++;
  const status = await api("/api/status");
  connected = true;
  transportHealthy = true;
  inputAllowed = status.allow_input === true;
  $("#input-note").textContent = inputAllowed
    ? "单指移动，轻点左键，双指上下滚动。先在电脑选择要输入的位置。"
    : "电脑端已关闭触控板与键盘权限，可在电脑连接设置中开启。";
  $("#protocol-badge").textContent =
    location.protocol === "https:" ? "HTTPS 加密直连" : "局域网直连";
  $("#computer-name").textContent = status.computer;
  $("#connection-text").textContent = "已连接";
  $("#connection").classList.add("connected");
  $("#pair-screen").hidden = true;
  $("#remote-screen").hidden = false;
  syncControls();
  await Promise.all([refreshWindows(), refreshPresentations(), refreshFiles()]);
  healthCheck();
}

async function refreshWindows() {
  if (refreshing || !connected || actionPending) return;
  refreshing = true;
  $("#refresh").disabled = true;
  try {
    const result = await api("/api/windows");
    const list = $("#window-list");
    list.replaceChildren();
    $("#window-count").textContent = `${result.windows.length} 个`;
    for (const item of result.windows) {
      const button = document.createElement("button");
      button.className = "window-item";
      const glyph = document.createElement("span");
      glyph.className = "window-glyph";
      glyph.textContent = "▣";
      glyph.setAttribute("aria-hidden", "true");
      const title = document.createElement("span");
      title.className = "window-title";
      title.textContent = item.title;
      button.title = item.title;
      const indicator = document.createElement(item.active ? "small" : "span");
      indicator.className = "window-arrow";
      indicator.textContent = item.active ? "当前窗口" : "↗";
      button.append(glyph, title, indicator);
      button.addEventListener("click", () =>
        perform("/api/activate", { id: item.id }, "已请求切换窗口"),
      );
      const row = document.createElement("div");
      row.className = "window-row";
      row.dataset.search =
        `${item.title} ${item.process || ""}`.toLocaleLowerCase();
      row.append(button);
      if (/^(wpp|wps|powerpnt)\.exe$/i.test(item.process || "")) {
        for (const [direction, label] of [
          ["previous", "上个文档"],
          ["next", "下个文档"],
        ]) {
          const tab = document.createElement("button");
          tab.className = "window-tool";
          tab.textContent = label;
          tab.addEventListener("click", async () => {
            const result = await perform(
              "/api/window/tab",
              { id: item.id, direction },
              "已切换窗口内文档",
            );
            if (result) selectedDocument = "";
          });
          row.append(tab);
        }
      }
      if (item.fingerprint) {
        for (const [state, label] of [
          ["minimize", "最小化"],
          [
            item.maximized ? "restore" : "maximize",
            item.maximized ? "恢复大小" : "最大化",
          ],
        ]) {
          const tool = document.createElement("button");
          tool.className = "window-tool";
          tool.textContent = label;
          tool.addEventListener("click", () =>
            perform(
              "/api/window/state",
              { id: item.id, fingerprint: item.fingerprint, state },
              "已更新窗口状态",
            ),
          );
          row.append(tool);
        }
        const close = document.createElement("button");
        close.className = "window-tool close-window";
        close.textContent = "关闭";
        close.setAttribute("aria-label", `关闭窗口 ${item.title}`);
        close.addEventListener("click", () => {
          if (
            confirm(`请求关闭“${item.title}”？应用可能会在电脑上提示保存。`)
          ) {
            perform(
              "/api/window/close",
              { id: item.id, fingerprint: item.fingerprint },
              "已请求关闭窗口，请留意电脑上的保存提示",
            );
          }
        });
        row.append(close);
      }
      list.append(row);
    }
    if (!result.windows.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "暂无可切换的窗口。在被控电脑打开一个应用后刷新。";
      list.append(empty);
    }
    filterRows("window");
    syncControls();
  } catch (error) {
    if (connected) {
      $("#connection-text").textContent = "连接异常";
      $("#connection").classList.remove("connected");
      notify(
        error.message === "Failed to fetch"
          ? "连接中断，请检查电脑服务和网络。"
          : error.message,
        true,
      );
      if (error instanceof TypeError || error.name === "TimeoutError")
        recoverConnection();
    }
  } finally {
    refreshing = false;
    $("#refresh").disabled = false;
  }
}

async function perform(path, data, message) {
  if (actionPending) return;
  if (!connected || !transportHealthy) {
    notify("请先恢复连接后操作。", true);
    return null;
  }
  actionPending = true;
  const buttons = document.querySelectorAll(
    "[data-action], .window-item, .window-tool, .file-open, [data-input]",
  );
  let result = null;
  buttons.forEach((button) => {
    button.disabled = true;
  });
  try {
    result = await api(path, data);
    notify(message);
  } catch (error) {
    notify(
      error.name === "TimeoutError"
        ? "请求超时，请确认操作结果后再重试。"
        : error.message,
      true,
    );
    if (error instanceof TypeError || error.name === "TimeoutError")
      recoverConnection();
  } finally {
    actionPending = false;
    syncControls();
  }
  setTimeout(() => {
    refreshWindows();
    refreshPresentations();
  }, 500);
  return result;
}

$("#pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#pair-error").textContent = "";
  $("#pair-button").disabled = true;
  try {
    await api("/api/pair", { code: $("#code").value.trim() });
    await connect();
  } catch (error) {
    $("#pair-error").textContent =
      error.message === "Failed to fetch"
        ? "无法连接电脑，请检查网络与服务。"
        : error.message;
  } finally {
    $("#pair-button").disabled = false;
  }
});

for (const button of document.querySelectorAll("[data-action]")) {
  button.addEventListener("click", () => {
    const action = button.dataset.action;
    const targeted =
      selectedDocument &&
      ["page_previous", "page_next", "present_start", "present_exit"].includes(
        action,
      );
    perform(
      targeted ? "/api/presentation/action" : "/api/action",
      targeted ? { document: selectedDocument, action } : { action },
      "操作已发送",
    );
  });
}
$("#refresh").addEventListener("click", refreshWindows);
$("#disconnect").addEventListener("click", async () => {
  try {
    await api("/api/logout", {});
    showPair();
  } catch (error) {
    notify(error.message, true);
  }
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    healthCheck();
    refreshWindows();
  }
});
window.addEventListener("online", healthCheck);
window.addEventListener("offline", () => {
  if (connected) recoverConnection();
});
$("#retry-connection").addEventListener("click", healthCheck);
setInterval(healthCheck, 4000);
setInterval(() => {
  if (!document.hidden) refreshWindows();
}, 10000);
setInterval(() => {
  if (!document.hidden) refreshPresentations();
}, 3000);

async function refreshPresentations() {
  if (!connected || presentationRefreshing || actionPending) return;
  presentationRefreshing = true;
  try {
    const result = await api(
      "/api/presentations?" +
        new URLSearchParams({ document: selectedDocument }),
    );
    const picker = $("#presentation-select");
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "当前活动窗口（通用翻页）";
    const options = [option];
    for (const document of result.documents) {
      const item = window.document.createElement("option");
      item.value = document.id;
      item.textContent = `${document.app} · ${document.name}`;
      options.push(item);
    }
    const documentsSignature = JSON.stringify(result.documents);
    if (picker.dataset.documents !== documentsSignature) {
      picker.replaceChildren(...options);
      picker.dataset.documents = documentsSignature;
    }
    if (!result.documents.some((item) => item.id === selectedDocument))
      selectedDocument = "";
    picker.value = selectedDocument;
    const state = result.selected;
    $("#presentation-mode").textContent = state
      ? "定向控制已选演示文稿"
      : "控制当前活动窗口中的幻灯片或文档";
    $("#action-target").textContent = state
      ? "演示操作作用于已选演示文稿"
      : "翻页与放映操作作用于被控电脑的当前窗口";
    const previews = $("#slide-previews");
    previews.hidden = !state;
    if (!state) {
      previews.replaceChildren();
      previews.dataset.signature = "";
      $("#presentation-info").textContent = result.documents.length
        ? "选择文稿可读取页码和前后页预览，并定向翻页。"
        : "未读取到演示文稿。请在电脑打开 PowerPoint 或 WPS 演示。窗口列表中的 WPS 文档切换和通用翻页仍可使用。";
      return;
    }
    $("#presentation-info").textContent =
      `${state.app} · ${state.current ? `第 ${state.current} / ${state.total} 页` : "当前页未读取"}${state.showing ? " · 放映中" : ""}`;
    const labels = { previous: "上一页", current: "当前页", next: "下一页" };
    const signature = `${state.id}:${state.current}:${state.total}:${Math.floor(Date.now() / 15000)}`;
    if (previews.dataset.signature === signature) return;
    previews.dataset.signature = signature;
    previews.replaceChildren();
    for (const slide of state.slides) {
      const figure = document.createElement("figure");
      const caption = document.createElement("figcaption");
      caption.textContent =
        labels[slide.position] + (slide.index ? ` · ${slide.index}` : "");
      figure.append(caption);
      if (slide.index) {
        const image = document.createElement("img");
        image.alt = slide.title || `第 ${slide.index} 页`;
        image.src =
          "/api/slide.png?" +
          new URLSearchParams({
            document: state.id,
            slide: slide.index,
            revision: signature,
          });
        image.addEventListener("error", () => {
          image.remove();
          const unavailable = document.createElement("p");
          unavailable.className = "empty";
          unavailable.textContent = "预览暂不可用";
          figure.append(unavailable);
        });
        figure.append(image);
      } else {
        const empty = document.createElement("p");
        empty.className = "empty";
        empty.textContent = "—";
        figure.append(empty);
      }
      previews.append(figure);
    }
  } catch (error) {
    $("#presentation-info").textContent = error.message;
  } finally {
    presentationRefreshing = false;
  }
}

$("#presentation-select").addEventListener("change", async (event) => {
  const id = event.target.value;
  if (!id) {
    selectedDocument = "";
    await refreshPresentations();
    return;
  }
  const result = await perform(
    "/api/presentation/select",
    { document: id },
    "已切换演示文稿",
  );
  if (result) selectedDocument = id;
  await refreshPresentations();
});

async function refreshFiles() {
  if (!connected || filesRefreshing) return;
  filesRefreshing = true;
  $("#files-refresh").disabled = true;
  let retryRoot = false;
  try {
    const result = await api(
      "/api/files?" +
        new URLSearchParams({ path: filePath, offset: fileOffset }),
    );
    const list = $("#file-list");
    list.replaceChildren();
    filePath = result.path;
    fileOffset = result.offset;
    $("#files-location").textContent = result.configured
      ? `${result.root} / ${result.path}`
      : "请先在被控电脑的随手控窗口中选择共享文件夹。";
    $("#files-parent").hidden = !filePath;
    $("#files-previous").hidden = fileOffset === 0;
    $("#files-next").hidden =
      fileOffset + result.entries.length >= result.total;
    $("#files-page").textContent = result.total
      ? `${fileOffset + 1}–${fileOffset + result.entries.length} / ${result.total}`
      : "";
    for (const file of result.entries) {
      const row = document.createElement("div");
      row.className = "file-row";
      row.dataset.search = file.name.toLocaleLowerCase();
      const name = document.createElement("span");
      name.textContent = `${file.directory ? "▱" : "▤"} ${file.name}`;
      const open = document.createElement("button");
      open.className = "file-open";
      open.textContent = file.directory ? "进入" : "打开";
      open.addEventListener("click", async () => {
        if (file.directory) {
          filePath = file.path;
          fileOffset = 0;
          await refreshFiles();
        } else {
          await perform(
            "/api/files/open",
            { path: file.path },
            "已请求电脑打开文件",
          );
        }
      });
      row.append(name, open);
      list.append(row);
    }
    if (result.configured && !result.entries.length)
      list.textContent = "此文件夹为空。";
    filterRows("file");
    syncControls();
  } catch (error) {
    if (error.status === 409 && filePath) {
      filePath = "";
      fileOffset = 0;
      retryRoot = true;
    } else notify(error.message, true);
  } finally {
    filesRefreshing = false;
    $("#files-refresh").disabled = false;
  }
  if (retryRoot) await refreshFiles();
}
$("#files-refresh").addEventListener("click", refreshFiles);
$("#files-parent").addEventListener("click", () => {
  filePath = filePath.split("/").slice(0, -1).join("/");
  fileOffset = 0;
  refreshFiles();
});
$("#files-previous").addEventListener("click", () => {
  fileOffset = Math.max(0, fileOffset - 100);
  refreshFiles();
});
$("#files-next").addEventListener("click", () => {
  fileOffset += 100;
  refreshFiles();
});
fetch("/.well-known/suishoukong")
  .then((response) => response.json())
  .then((info) => {
    if (info.name)
      $("#pair-computer").textContent =
        `${info.name} · 输入电脑窗口中的 8 位配对码`;
  })
  .catch(() => {});
connect().catch((error) => {
  showPair();
  if (error.status !== 401)
    $("#pair-error").textContent = "暂时无法连接电脑，请检查服务与网络。";
});

function filterRows(kind) {
  const query = $(`#${kind}-search`).value.trim().toLocaleLowerCase();
  const rows = document.querySelectorAll(
    kind === "window" ? ".window-row" : ".file-row",
  );
  let matched = 0;
  for (const row of rows) {
    row.hidden = !row.dataset.search.includes(query);
    if (!row.hidden) matched++;
  }
  $(`#${kind}-filter-empty`).hidden = !rows.length || matched > 0;
}
$("#window-search").addEventListener("input", () => filterRows("window"));
$("#file-search").addEventListener("input", () => filterRows("file"));

for (const anchor of document.querySelectorAll(".workspace-nav a")) {
  anchor.addEventListener("click", () => {
    document
      .querySelectorAll(".workspace-nav a")
      .forEach((item) => item.classList.toggle("selected", item === anchor));
  });
}
if (typeof IntersectionObserver === "function") {
  const observer = new IntersectionObserver(
    (entries) => {
      const current = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (current)
        document
          .querySelectorAll(".workspace-nav a")
          .forEach((item) =>
            item.classList.toggle(
              "selected",
              item.hash === "#" + current.target.id,
            ),
          );
    },
    { rootMargin: "-5% 0px -35% 0px", threshold: [0.1, 0.4, 0.7] },
  );
  document
    .querySelectorAll(".dashboard>.panel")
    .forEach((panel) => observer.observe(panel));
}

for (const button of document.querySelectorAll(
  "[data-click], [data-scroll], [data-key]",
)) {
  button.addEventListener("click", () => {
    const data = button.dataset.click
      ? { kind: "click", button: button.dataset.click }
      : button.dataset.scroll
        ? { kind: "scroll", steps: Number(button.dataset.scroll) }
        : { kind: "key", key: button.dataset.key };
    perform("/api/input", data, "已发送");
  });
}
$("#remote-text").addEventListener("input", () => {
  $("#text-count").textContent = `${$("#remote-text").value.length} / 2000`;
});
$("#text-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("#remote-text").value;
  if (!text || !inputAllowed) return;
  const result = await perform(
    "/api/input",
    { kind: "text", text },
    "文字已发送，未自动按回车",
  );
  if (result && $("#remote-text").value === text) {
    $("#remote-text").value = "";
    $("#text-count").textContent = "0 / 2000";
  }
});

const touchpad = $("#touchpad");
const pointers = new Map();
let deltaX = 0,
  deltaY = 0,
  wheel = 0,
  pointerRequest = false,
  gestureMultiple = false;
let gestureStart = 0,
  gestureTravel = 0,
  pointerTimer;
function centroid() {
  const values = [...pointers.values()];
  return {
    x: values.reduce((n, p) => n + p.x, 0) / values.length,
    y: values.reduce((n, p) => n + p.y, 0) / values.length,
  };
}
async function flushPointer() {
  clearTimeout(pointerTimer);
  if (pointerRequest) return;
  if (!connected || !transportHealthy || !inputAllowed) {
    deltaX = deltaY = wheel = 0;
    return;
  }
  let data;
  if (Math.abs(wheel) >= 35) {
    const steps = Math.max(-12, Math.min(12, Math.trunc(-wheel / 35)));
    wheel += steps * 35;
    data = { kind: "scroll", steps };
  } else if (Math.abs(deltaX) >= 1 || Math.abs(deltaY) >= 1) {
    const dx = Math.max(-500, Math.min(500, Math.trunc(deltaX)));
    const dy = Math.max(-500, Math.min(500, Math.trunc(deltaY)));
    deltaX -= dx;
    deltaY -= dy;
    data = { kind: "move", dx, dy };
  } else return;
  pointerRequest = true;
  try {
    await api("/api/input", data, 2500);
  } catch (error) {
    deltaX = deltaY = wheel = 0;
    notify(error.status ? error.message : "触控板连接异常，本次移动不会重发。", true);
    if (error instanceof TypeError || error.name === "TimeoutError")
      recoverConnection();
  } finally {
    pointerRequest = false;
    if (deltaX || deltaY || Math.abs(wheel) >= 35)
      pointerTimer = setTimeout(flushPointer, 40);
  }
}
touchpad.addEventListener("contextmenu", (event) => event.preventDefault());
touchpad.addEventListener("pointerdown", (event) => {
  if (!connected || !transportHealthy || !inputAllowed) return;
  event.preventDefault();
  touchpad.setPointerCapture(event.pointerId);
  if (!pointers.size) {
    gestureStart = performance.now();
    gestureTravel = 0;
    gestureMultiple = false;
  }
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  if (pointers.size > 1) {
    gestureMultiple = true;
    deltaX = deltaY = 0;
  }
});
touchpad.addEventListener("pointermove", (event) => {
  if (!pointers.has(event.pointerId)) return;
  const previous = centroid();
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  const current = centroid();
  gestureTravel +=
    Math.abs(current.x - previous.x) + Math.abs(current.y - previous.y);
  if (pointers.size > 1) wheel += current.y - previous.y;
  else if (!gestureMultiple) {
    deltaX += (current.x - previous.x) * 1.4;
    deltaY += (current.y - previous.y) * 1.4;
  }
  deltaX = Math.max(-1000, Math.min(1000, deltaX));
  deltaY = Math.max(-1000, Math.min(1000, deltaY));
  if (!pointerRequest) {
    clearTimeout(pointerTimer);
    pointerTimer = setTimeout(flushPointer, 40);
  }
});
function finishPointer(event) {
  if (!pointers.has(event.pointerId)) return;
  pointers.delete(event.pointerId);
  if (!pointers.size) {
    if (
      event.type === "pointerup" &&
      !gestureMultiple &&
      gestureTravel < 8 &&
      performance.now() - gestureStart < 250
    ) {
      perform("/api/input", { kind: "click", button: "left" }, "已点击");
    }
    if (gestureMultiple && Math.abs(wheel) < 35) wheel = 0;
    flushPointer();
  }
}
touchpad.addEventListener("pointerup", finishPointer);
touchpad.addEventListener("pointercancel", finishPointer);
document.addEventListener("focusin", (event) => {
  if (event.target.matches("input, textarea"))
    document.body.classList.add("editing");
});
document.addEventListener("focusout", () => {
  setTimeout(
    () =>
      document.body.classList.toggle(
        "editing",
        Boolean(
          document.activeElement &&
            document.activeElement.matches("input, textarea"),
        ),
      ),
    0,
  );
});
