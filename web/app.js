const $ = (selector) => document.querySelector(selector);
let connected = false;
let refreshing = false;
let actionPending = false;
let toastTimer;
let recoveryPending = false;
let selectedDocument = '';
let presentationRefreshing = false;
let filePath = '';
let fileOffset = 0;
let filesRefreshing = false;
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
    const error = new Error(result.error || '操作未完成，请重试。');
    error.status = response.status;
    throw error;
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
  await Promise.all([refreshWindows(), refreshPresentations(), refreshFiles()]);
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
      const row = document.createElement('div');
      row.className = 'window-row';
      row.append(button);
      if (/^(wpp|wps|powerpnt)\.exe$/i.test(item.process || '')) {
        for (const [direction, label] of [['previous', '上个文档'], ['next', '下个文档']]) {
          const tab = document.createElement('button');
          tab.className = 'window-tool';
          tab.textContent = label;
          tab.addEventListener('click', async () => {
            const result = await perform('/api/window/tab', {id: item.id, direction}, '已切换窗口内文档');
            if (result) selectedDocument = '';
          });
          row.append(tab);
        }
      }
      if (item.fingerprint) {
        const close = document.createElement('button');
        close.className = 'window-tool close-window';
        close.textContent = '关闭';
        close.setAttribute('aria-label', `关闭窗口 ${item.title}`);
        close.addEventListener('click', () => {
          if (confirm(`请求关闭“${item.title}”？应用可能会在电脑上提示保存。`)) {
            perform('/api/window/close', {id: item.id, fingerprint: item.fingerprint}, '已请求关闭窗口，请留意电脑上的保存提示');
          }
        });
        row.append(close);
      }
      list.append(row);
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
  const buttons = document.querySelectorAll('[data-action], .window-item, .window-tool, .file-open');
  let result = null;
  buttons.forEach(button => { button.disabled = true; });
  try {
    result = await api(path, data);
    notify(message);
  } catch (error) {
    notify(error.name === 'TimeoutError' ? '请求超时，请确认操作结果后再重试。' : error.message, true);
    if (error instanceof TypeError || error.name === 'TimeoutError') recoverConnection();
  } finally {
    actionPending = false;
    buttons.forEach(button => { button.disabled = false; });
  }
  setTimeout(() => { refreshWindows(); refreshPresentations(); }, 500);
  return result;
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
  button.addEventListener('click', () => {
    const action = button.dataset.action;
    const targeted = selectedDocument && ['page_previous', 'page_next', 'present_start', 'present_exit'].includes(action);
    perform(targeted ? '/api/presentation/action' : '/api/action',
      targeted ? {document: selectedDocument, action} : {action}, '操作已发送');
  });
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
setInterval(() => { if (!document.hidden) refreshPresentations(); }, 3000);


async function refreshPresentations() {
  if (!connected || presentationRefreshing || actionPending) return;
  presentationRefreshing = true;
  try {
    const result = await api('/api/presentations?' + new URLSearchParams({document: selectedDocument}));
    const picker = $('#presentation-select');
    const option = document.createElement('option');
    option.value = '';
    option.textContent = '当前活动窗口（通用翻页）';
    const options = [option];
    for (const document of result.documents) {
      const item = window.document.createElement('option');
      item.value = document.id;
      item.textContent = `${document.app} · ${document.name}`;
      options.push(item);
    }
    const documentsSignature = JSON.stringify(result.documents);
    if (picker.dataset.documents !== documentsSignature) {
      picker.replaceChildren(...options);
      picker.dataset.documents = documentsSignature;
    }
    if (!result.documents.some(item => item.id === selectedDocument)) selectedDocument = '';
    picker.value = selectedDocument;
    const state = result.selected;
    $('#presentation-mode').textContent = state ? '定向控制已选演示文稿' : '控制当前活动窗口中的幻灯片或文档';
    $('#action-target').textContent = state ? '演示操作作用于已选演示文稿' : '翻页与放映操作作用于被控电脑的当前窗口';
    const previews = $('#slide-previews');
    previews.hidden = !state;
    if (!state) {
      previews.replaceChildren();
      previews.dataset.signature = '';
      $('#presentation-info').textContent = result.documents.length
        ? '选择文稿可读取页码和前后页预览，并定向翻页。'
        : '未读取到演示文稿。请在电脑打开 PowerPoint 或 WPS 演示。窗口列表中的 WPS 文档切换和通用翻页仍可使用。';
      return;
    }
    $('#presentation-info').textContent = `${state.app} · ${state.current ? `第 ${state.current} / ${state.total} 页` : '当前页未读取'}${state.showing ? ' · 放映中' : ''}`;
    const labels = {previous: '上一页', current: '当前页', next: '下一页'};
    const signature = `${state.id}:${state.current}:${state.total}:${Math.floor(Date.now() / 15000)}`;
    if (previews.dataset.signature === signature) return;
    previews.dataset.signature = signature;
    previews.replaceChildren();
    for (const slide of state.slides) {
      const figure = document.createElement('figure');
      const caption = document.createElement('figcaption');
      caption.textContent = labels[slide.position] + (slide.index ? ` · ${slide.index}` : '');
      figure.append(caption);
      if (slide.index) {
        const image = document.createElement('img');
        image.alt = slide.title || `第 ${slide.index} 页`;
        image.src = '/api/slide.png?' + new URLSearchParams({document: state.id, slide: slide.index, revision: signature});
        image.addEventListener('error', () => {
          image.remove();
          const unavailable = document.createElement('p');
          unavailable.className = 'empty';
          unavailable.textContent = '预览暂不可用';
          figure.append(unavailable);
        });
        figure.append(image);
      } else {
        const empty = document.createElement('p');
        empty.className = 'empty';
        empty.textContent = '—';
        figure.append(empty);
      }
      previews.append(figure);
    }
  } catch (error) {
    $('#presentation-info').textContent = error.message;
  } finally { presentationRefreshing = false; }
}

$('#presentation-select').addEventListener('change', async (event) => {
  const id = event.target.value;
  if (!id) { selectedDocument = ''; await refreshPresentations(); return; }
  const result = await perform('/api/presentation/select', {document: id}, '已切换演示文稿');
  if (result) selectedDocument = id;
  await refreshPresentations();
});

async function refreshFiles() {
  if (!connected || filesRefreshing) return;
  filesRefreshing = true;
  $('#files-refresh').disabled = true;
  let retryRoot = false;
  try {
    const result = await api('/api/files?' + new URLSearchParams({path: filePath, offset: fileOffset}));
    const list = $('#file-list');
    list.replaceChildren();
    filePath = result.path;
    fileOffset = result.offset;
    $('#files-location').textContent = result.configured ? `${result.root} / ${result.path}` : '请先在被控电脑的随手控窗口中选择共享文件夹。';
    $('#files-parent').hidden = !filePath;
    $('#files-previous').hidden = fileOffset === 0;
    $('#files-next').hidden = fileOffset + result.entries.length >= result.total;
    $('#files-page').textContent = result.total ? `${fileOffset + 1}–${fileOffset + result.entries.length} / ${result.total}` : '';
    for (const file of result.entries) {
      const row = document.createElement('div');
      row.className = 'file-row';
      const name = document.createElement('span');
      name.textContent = `${file.directory ? '▱' : '▤'} ${file.name}`;
      const open = document.createElement('button');
      open.className = 'file-open';
      open.textContent = file.directory ? '进入' : '打开';
      open.addEventListener('click', async () => {
        if (file.directory) {
          filePath = file.path;
          fileOffset = 0;
          await refreshFiles();
        } else {
          await perform('/api/files/open', {path: file.path}, '已请求电脑打开文件');
        }
      });
      row.append(name, open);
      list.append(row);
    }
    if (result.configured && !result.entries.length) list.textContent = '此文件夹为空。';
  } catch (error) {
    if (error.status === 409 && filePath) { filePath = ''; fileOffset = 0; retryRoot = true; }
    else notify(error.message, true);
  } finally { filesRefreshing = false; $('#files-refresh').disabled = false; }
  if (retryRoot) await refreshFiles();
}
$('#files-refresh').addEventListener('click', refreshFiles);
$('#files-parent').addEventListener('click', () => { filePath = filePath.split('/').slice(0, -1).join('/'); fileOffset = 0; refreshFiles(); });
$('#files-previous').addEventListener('click', () => { fileOffset = Math.max(0, fileOffset - 100); refreshFiles(); });
$('#files-next').addEventListener('click', () => { fileOffset += 100; refreshFiles(); });
connect().catch(() => showPair());
