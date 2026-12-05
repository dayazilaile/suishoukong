const status = document.querySelector('#scan-status');
const scanButton = document.querySelector('#scan');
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
      const localBrowser = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
      const candidates = device.urls.filter(value => localBrowser || (!value.includes('127.0.0.1') && !value.includes('[::1]')));
      if (!candidates.length) continue;
      if (localBrowser) candidates.sort((a, b) => Number(!a.startsWith('http://127.')) - Number(!b.startsWith('http://127.')));
      const button = document.createElement('button');
      button.className = 'window-item';
      button.textContent = `${device.name} ↗`;
      button.addEventListener('click', () => {
        const url = new URL(candidates[0]);
        if (url.protocol === 'http:' && (/^\d+\.\d+\.\d+\.\d+$/.test(url.hostname) || /^\[[0-9a-f:]+\]$/i.test(url.hostname))) location.assign(url.href);
      });
      list.append(button);
    }
    status.textContent = devices.length ? `找到 ${devices.length} 台电脑，点击连接后输入配对码。` : '暂未找到电脑。确认被控端已启动，并允许专用网络中的防火墙通信。';
  } catch (error) {
    status.textContent = error.message;
  } finally { scanButton.disabled = false; }
}
scanButton.addEventListener('click', scan);
fetch('/api/addresses').then(response => response.json()).then(data => {
  if (!data.controllable) {
    document.querySelector('.share-panel').hidden = true;
    document.querySelector('header .nav-link').hidden = true;
    return;
  }
  const container = document.querySelector('#addresses');
  for (const url of data.urls) {
    if (url.includes('127.0.0.1') || url.includes('[::1]')) continue;
    const link = document.createElement('a');
    link.className = 'address-link';
    link.href = url;
    link.textContent = url;
    container.append(link);
  }
}).catch(() => {});
scan();
