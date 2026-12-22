const $ = (selector) => document.querySelector(selector);
const status = $("#scan-status");
const scanButton = $("#scan");
const localBrowser = ["127.0.0.1", "localhost", "[::1]"].includes(
  location.hostname,
);
const historyKey = "suishoukong.recent.v1";
let identity;
function validUrl(value) {
  // WHATWG URL does not support scoped link-local IPv6, while native Android
  // connections may. Such addresses can still be shared as app connection codes.
  const scoped =
    /^(https?):\/\/\[([0-9a-f:]+)%25([a-z0-9_.-]+)\]:([0-9]{1,5})\/?$/i.exec(
      value,
    );
  if (scoped && Number(scoped[4]) > 0 && Number(scoped[4]) <= 65535)
    return value.replace(/\/$/, "");
  const target = new URL(value);
  if (
    !["http:", "https:"].includes(target.protocol) ||
    target.username ||
    target.password ||
    target.hash ||
    target.search ||
    !["", "/"].includes(target.pathname)
  )
    throw new Error("电脑地址无效。");
  return (
    target.protocol +
    "//" +
    target.hostname +
    ":" +
    (target.port || (target.protocol === "https:" ? 443 : 80))
  );
}
function appLink(url, id) {
  return (
    "suishoukong://connect?" +
    new URLSearchParams({ address: validUrl(url), device: id })
  );
}
function connectUrl(value) {
  if (value.includes("%25"))
    throw new Error(
      "此浏览器不支持带接口范围的 IPv6 地址。请用安卓客户端或其他地址连接。",
    );
  location.assign(validUrl(value) + "/");
}
function recent() {
  try {
    const entries = JSON.parse(localStorage.getItem(historyKey) || "[]");
    return Array.isArray(entries)
      ? entries
          .filter(
            (item) =>
              item && typeof item.id === "string" && Array.isArray(item.urls),
          )
          .slice(0, 12)
      : [];
  } catch (error) {
    return [];
  }
}
function remember(device, url) {
  const saved = recent();
  const old = saved.find((item) => item.id === device.id);
  const secure = url.startsWith("https:") || Boolean(old && old.secure);
  const urls = [...new Set([url, ...(old ? old.urls : [])])]
    .filter((value) => !secure || value.startsWith("https:"))
    .slice(0, 4);
  try {
    localStorage.setItem(
      historyKey,
      JSON.stringify(
        [
          { id: device.id, name: device.name || "电脑", urls, secure },
          ...saved.filter((item) => item.id !== device.id),
        ].slice(0, 12),
      ),
    );
  } catch (error) {
    /* Private-browsing/storage restrictions do not block a connection. */
  }
}
async function inspect(value) {
  const { response, data } = await RemoteTransport.json(
    "/api/connect",
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Remote-Request": "1" },
      body: JSON.stringify({ url: value }),
    },
    6500,
  );
  if (!response.ok) throw new Error(data.error || "检测未完成。");
  return data;
}
function renderHistory() {
  const saved = recent();
  $("#history-panel").hidden = !localBrowser || !saved.length;
  const container = $("#recent-devices");
  container.replaceChildren();
  for (const item of saved) {
    const row = document.createElement("div");
    row.className = "history-row";
    const button = document.createElement("button");
    button.textContent = `${item.name || "电脑"} · 检测并连接 ↗`;
    button.addEventListener("click", async () => {
      button.disabled = true;
      button.textContent = "正在验证保存的路径…";
      let pending = 0,
        selected = false;
      const candidates = item.urls
        .filter((url) => !item.secure || url.startsWith("https:"))
        .slice(0, 4);
      pending = candidates.length;
      if (!pending) {
        button.disabled = false;
        button.textContent = "没有可用的保存地址，请补充电脑地址。";
        return;
      }
      await Promise.all(
        candidates.map(async (url) => {
          try {
            const result = await inspect(appLink(url, item.id));
            if (result.ok && !selected) {
              connectUrl(result.url);
              selected = true;
              remember(result.device, result.url);
            }
          } catch (error) {
          } finally {
            pending--;
            if (!pending && !selected) {
              button.disabled = false;
              button.textContent = `${item.name || "电脑"} · 暂不可达，点击重试`;
            }
          }
        }),
      );
    });
    const forget = document.createElement("button");
    forget.className = "forget-device";
    forget.textContent = "移除";
    forget.setAttribute("aria-label", `移除 ${item.name || "电脑"} 的最近记录`);
    forget.addEventListener("click", () => {
      try {
        localStorage.setItem(
          historyKey,
          JSON.stringify(recent().filter((old) => old.id !== item.id)),
        );
      } catch (error) {}
      renderHistory();
    });
    row.append(button, forget);
    container.append(row);
  }
}
async function scan() {
  scanButton.disabled = true;
  status.textContent = "正在查找并验证电脑，通常需要几秒…";
  try {
    const { response, data } = await RemoteTransport.json(
      "/api/discover",
      {},
      10000,
    );
    if (!response.ok) throw new Error("查找失败，请稍后重试。");
    const list = $("#devices");
    list.replaceChildren();
    let visible = 0;
    for (const device of data.devices) {
      let candidates = device.urls.filter(
        (value) =>
          localBrowser ||
          (!value.includes("127.0.0.1") && !value.includes("[::1]")),
      );
      const old = recent().find((item) => item.id === device.id);
      if (old && old.secure)
        candidates = candidates.filter((url) => url.startsWith("https:"));
      if (!candidates.length) continue;
      visible++;
      const button = document.createElement("button");
      button.className = "device-card";
      const name = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = device.name;
      const detail = document.createElement("small");
      detail.textContent = `已验证 ${candidates.length} 条可达路径 · ${candidates.some((url) => url.startsWith("https:")) ? "HTTPS" : "HTTP"}`;
      name.append(title, detail);
      const arrow = document.createElement("span");
      arrow.className = "route-tag";
      arrow.textContent = "连接 ↗";
      button.append(name, arrow);
      button.addEventListener("click", () => {
        try {
          connectUrl(candidates[0]);
          remember(device, candidates[0]);
        } catch (error) {
          status.textContent = error.message;
        }
      });
      list.append(button);
    }
    status.textContent = visible
      ? `找到 ${visible} 台可连接电脑，点击后输入电脑配对码。`
      : "暂未发现电脑。可以扫码或补充地址，也可查看连接诊断。";
    if (!visible) {
      const empty = document.createElement("div");
      empty.className = "scan-empty";
      empty.textContent =
        "确认电脑随手控已经启动。自动发现受限时，手动地址仍可能可用。";
      list.append(empty);
    }
  } catch (error) {
    status.textContent = error.message;
  } finally {
    scanButton.disabled = false;
  }
}
scanButton.addEventListener("click", scan);
if (!localBrowser) {
  $("#direct-address").disabled = true;
  $("#direct-button").disabled = true;
  $("#direct-status").textContent =
    "手机请在安卓随手控中扫码或粘贴连接码；也可直接在浏览器地址栏输入电脑地址。";
}
$("#direct-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const output = $("#direct-status"),
    button = $("#direct-button");
  button.disabled = true;
  output.textContent = "正在检测地址与设备身份…";
  try {
    const result = await inspect($("#direct-address").value);
    output.textContent = result.message || result.error || "检测未完成。";
    if (result.ok) {
      remember(result.device, result.url);
      connectUrl(result.url);
    }
  } catch (error) {
    output.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
function updateQr() {
  if (!identity || !$("#qr-address").value) return;
  const url = $("#qr-address").value,
    mode = $("#qr-mode").value;
  const code = mode === "app" ? appLink(url, identity.id) : url;
  $("#connect-qr").src =
    "/connect.svg?" + new URLSearchParams({ address: url, mode });
  $("#connection-code").textContent = code;
  $("#open-in-app").href = appLink(url, identity.id);
  $("#open-in-app").hidden = !/Android/i.test(navigator.userAgent);
  $("#copy-status").textContent = "";
}
$("#qr-address").addEventListener("change", updateQr);
$("#qr-mode").addEventListener("change", updateQr);
$("#copy-connection").addEventListener("click", async () => {
  const value = $("#connection-code").textContent;
  if (!value) return;
  try {
    if (navigator.clipboard && window.isSecureContext)
      await navigator.clipboard.writeText(value);
    else {
      const input = document.createElement("textarea");
      input.value = value;
      input.setAttribute("readonly", "");
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.append(input);
      input.select();
      const copied = document.execCommand("copy");
      input.remove();
      if (!copied) throw new Error();
    }
    $("#copy-status").textContent =
      "已复制。在安卓随手控的“地址 / 连接码”中粘贴。";
  } catch (error) {
    $("#copy-status").textContent =
      "浏览器限制了自动复制，请长按或选中上方连接码复制。";
  }
});
RemoteTransport.json("/api/addresses")
  .then(({ data }) => {
    identity = data;
    if (!data.controllable) {
      $(".share-panel").hidden = true;
      $("#control-this").hidden = true;
      return;
    }
    for (const url of data.urls) {
      if (url.includes("127.0.0.1") || url.includes("[::1]")) continue;
      const link = document.createElement("a");
      link.className = "address-link";
      link.href = url;
      link.textContent = url;
      $("#addresses").append(link);
      const option = document.createElement("option");
      option.value = url;
      option.textContent = url;
      $("#qr-address").append(option);
    }
    updateQr();
  })
  .catch(() => {
    $("#copy-status").textContent = "读取地址失败，请确认电脑服务已启动。";
  });
RemoteTransport.json("/api/connections")
  .then(({ data }) => {
    const report = $("#connection-report");
    report.replaceChildren();
    for (const item of data.adapters || []) {
      const line = document.createElement("p");
      line.textContent = `${item.interface} · ${item.scope}：${item.url}`;
      report.append(line);
    }
    const bluetooth = document.createElement("p");
    bluetooth.textContent = "蓝牙：" + data.bluetooth;
    report.append(bluetooth);
    for (const note of data.notes || []) {
      const line = document.createElement("p");
      line.textContent = note;
      report.append(line);
    }
  })
  .catch(() => {
    $("#connection-report").textContent =
      "网络信息读取失败，请在电脑端打开“连接设置与诊断”。";
  });
renderHistory();
scan();
