const status = document.querySelector('#scan-status');
const scanButton = document.querySelector('#scan');
const localBrowser = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
function connectUrl(value) {
  const target = new URL(value);
  if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password) throw new Error('电脑地址无效。');
  location.assign(target.href);
}
async function scan() {
  scanButton.disabled = true;
  status.textContent = '正在查找可连接的电脑…';
  try {
    const response = await fetch('/api/discover', {signal: AbortSignal.timeout(12000)});
    if (!response.ok) throw new Error('查找失败，请稍后重试。');
    const {devices} = await response.json();
    const list = document.querySelector('#devices');
    list.replaceChildren();
    for (const device of devices) {
      const candidates = device.urls.filter(value => localBrowser || (!value.includes('127.0.0.1') && !value.includes('[::1]')));
      if (!candidates.length) continue;
      if (localBrowser) candidates.sort((a, b) => Number(!a.startsWith('http://127.')) - Number(!b.startsWith('http://127.')));
      const button = document.createElement('button');
      button.className = 'window-item';
      button.textContent = `${device.name} ↗`;
      button.addEventListener('click', () => {
        connectUrl(candidates[0]);
      });
      list.append(button);
    }
    status.textContent = devices.length ? `找到 ${devices.length} 台电脑，点击连接后输入配对码。` : '暂未找到电脑。确认被控端已启动，并允许专用网络中的防火墙通信。';
  } catch (error) {
    status.textContent = error.message;
  } finally { scanButton.disabled = false; }
}
scanButton.addEventListener('click', scan);
if (!localBrowser) {
  document.querySelector('#direct-address').disabled = true;
  document.querySelector('#direct-button').disabled = true;
  document.querySelector('#direct-status').textContent = '手机请在安卓客户端补充地址；浏览器也可直接在地址栏输入电脑地址。';
}
document.querySelector('#direct-form').addEventListener('submit', async event => {
  event.preventDefault();
  const output = document.querySelector('#direct-status');
  const button = document.querySelector('#direct-button');
  button.disabled = true;
  output.textContent = '正在检测电脑地址…';
  try {
    const response = await fetch('/api/connect', {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Remote-Request': '1'},
      body: JSON.stringify({url: document.querySelector('#direct-address').value}), signal: AbortSignal.timeout(7000),
    });
    const result = await response.json();
    output.textContent = result.message || result.error || '检测未完成。';
    if (response.ok && result.ok) connectUrl(result.url);
  } catch (error) { output.textContent = '检测失败或超时。请检查地址、服务和网络互访权限。'; }
  finally { button.disabled = false; }
});
fetch('/api/addresses').then(response => response.json()).then(data => {
  if (!data.controllable) {
    document.querySelector('.share-panel').hidden = true;
    document.querySelector('header .nav-link').hidden = true;
    return;
  }
  const container = document.querySelector('#addresses');
  const selector = document.querySelector('#qr-address');
  for (const url of data.urls) {
    if (url.includes('127.0.0.1') || url.includes('[::1]')) continue;
    const link = document.createElement('a');
    link.className = 'address-link';
    link.href = url;
    link.textContent = url;
    container.append(link);
    const option = document.createElement('option');
    option.value = url;
    option.textContent = url;
    selector.append(option);
  }
  selector.addEventListener('change', () => {
    document.querySelector('#connect-qr').src = '/connect.svg?address=' + encodeURIComponent(selector.value);
  });
}).catch(() => {});
fetch('/api/connections').then(response => response.json()).then(data => {
  const report = document.querySelector('#connection-report');
  report.replaceChildren();
  for (const item of data.adapters || []) {
    const line = document.createElement('p');
    line.textContent = `${item.interface} · ${item.scope}：${item.url}`;
    report.append(line);
  }
  const bluetooth = document.createElement('p');
  bluetooth.textContent = '蓝牙：' + data.bluetooth;
  report.append(bluetooth);
  for (const note of data.notes || []) {
    const line = document.createElement('p');
    line.textContent = note;
    report.append(line);
  }
}).catch(() => { document.querySelector('#connection-report').textContent = '网络信息读取失败，请在电脑端打开“连接设置与诊断”。'; });
scan();
