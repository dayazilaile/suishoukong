const $ = (selector) => document.querySelector(selector);
let connected = false;
let refreshing = false;
let actionPending = false;
let toastTimer;
let recoveryPending = false;
function recoverConnection() {
  if (connected && !recoveryPending && navigator.userAgent.includes('Suishoukong/2')) {
    recoveryPending = true;
    setTimeout(() => location.assign('/devices?reconnect=1'), 1000);
  }
}

function notify(message, error = false) {
  clearTimeout(toastTimer);
  const toast = $('#toast');
  toast.textContent = message;
  toast.classList.toggle('error-toast', error);
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 6000 : 1800);
}

function showPair() {
  connected = false;
  $('#pair-screen').hidden = false;
  $('#remote-screen').hidden = true;
  $('#connection').classList.remove('connected');
  $('#connection-text').textContent = '等待配对';
  $('#code').value = '';
}

async function api(path, data) {
  const response = await fetch(path, {
    method: data === undefined ? 'GET' : 'POST',
    headers: data === undefined ? {} : {'Content-Type': 'application/json', 'X-Remote-Request': '1'},
    body: data === undefined ? undefined : JSON.stringify(data),
    signal: AbortSignal.timeout(8000),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401) showPair();
    throw new Error(result.error || '操作未完成，请重试。');
  }
  return result;
}

async function connect() {
  const status = await api('/api/status');
  connected = true;
  $('#computer-name').textContent = status.computer;
  $('#connection-text').textContent = '已连接';
  $('#connection').classList.add('connected');
  $('#pair-screen').hidden = true;
  $('#remote-screen').hidden = false;
  await refreshWindows();
}

async function refreshWindows() {
  if (refreshing || !connected || actionPending) return;
  refreshing = true;
  $('#refresh').disabled = true;
  try {
    const result = await api('/api/windows');
    const list = $('#window-list');
    list.replaceChildren();
    for (const item of result.windows) {
      const button = document.createElement('button');
      button.className = 'window-item';
      const glyph = document.createElement('span');
      glyph.className = 'window-glyph';
      glyph.textContent = '▣';
      glyph.setAttribute('aria-hidden', 'true');
      const title = document.createElement('span');
      title.className = 'window-title';
      title.textContent = item.title;
      button.title = item.title;
      const indicator = document.createElement(item.active ? 'small' : 'span');
      indicator.className = 'window-arrow';
      indicator.textContent = item.active ? '当前窗口' : '↗';
      button.append(glyph, title, indicator);
      button.addEventListener('click', () => perform('/api/activate', {id: item.id}, '已请求切换窗口'));
      list.append(button);
    }
    if (!result.windows.length) {
      const empty = document.createElement('p');
      empty.className = 'empty';
      empty.textContent = '暂无可切换的窗口。在被控电脑打开一个应用后刷新。';
      list.append(empty);
    }
    $('#connection-text').textContent = '已连接';
    $('#connection').classList.add('connected');
  } catch (error) {
    if (connected) {
      $('#connection-text').textContent = '连接异常';
      $('#connection').classList.remove('connected');
      notify(error.message === 'Failed to fetch' ? '连接中断，请检查电脑服务和网络。' : error.message, true);
      if (error instanceof TypeError || error.name === 'TimeoutError') recoverConnection();
    }
  } finally {
    refreshing = false;
    $('#refresh').disabled = false;
  }
}

async function perform(path, data, message) {
  if (actionPending) return;
  actionPending = true;
  const buttons = document.querySelectorAll('[data-action], .window-item');
  buttons.forEach(button => { button.disabled = true; });
  try {
    await api(path, data);
    notify(message);
  } catch (error) {
    notify(error.name === 'TimeoutError' ? '请求超时，请确认操作结果后再重试。' : error.message, true);
    if (error instanceof TypeError || error.name === 'TimeoutError') recoverConnection();
  } finally {
    actionPending = false;
    buttons.forEach(button => { button.disabled = false; });
  }
  setTimeout(refreshWindows, 500);
}

$('#pair-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('#pair-error').textContent = '';
  $('#pair-button').disabled = true;
  try {
    await api('/api/pair', {code: $('#code').value.trim()});
    await connect();
  } catch (error) {
    $('#pair-error').textContent = error.message === 'Failed to fetch' ? '无法连接电脑，请检查网络与服务。' : error.message;
  } finally {
    $('#pair-button').disabled = false;
  }
});

for (const button of document.querySelectorAll('[data-action]')) {
  button.addEventListener('click', () => perform('/api/action', {action: button.dataset.action}, '按键已发送'));
}
$('#refresh').addEventListener('click', refreshWindows);
$('#disconnect').addEventListener('click', async () => {
  try {
    await api('/api/logout', {});
    showPair();
  } catch (error) { notify(error.message, true); }
});
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshWindows(); });
setInterval(() => { if (!document.hidden) refreshWindows(); }, 10000);
connect().catch(() => showPair());
