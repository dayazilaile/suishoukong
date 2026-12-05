# 随手控

通过自己的电脑端和手机端，在可互访的局域网中控制 Windows 窗口、文档翻页和音乐。连接时选择电脑，软件自动尝试可用地址。

## 下载与启动（v2.1.0）

[下载随手控最新版本](https://github.com/dayazilaile/suishoukong/releases/latest)

### Windows 电脑端

1. 下载 `Suishoukong-Windows-v2.1.0.zip`，选择“全部解压”。
2. 进入 `Suishoukong-v2.1.0` 文件夹，双击 `Suishoukong.exe`。
3. 点击“启动随手控”，窗口中会显示 8 位配对码。端口默认 8765。
4. 手机安装随手控安卓客户端，搜索并选择电脑，输入配对码即可控制。

电脑端包含 Python、窗口组件和依赖，保留 EXE 同目录的 `_internal` 文件夹。窗口标题显示“随手控 v2.1.0”。运行期间保持窗口开启。端口配置自动保存到 `%LOCALAPPDATA%\Suishoukong\desktop-settings.json`，重启服务会更换配对码。启动异常会弹窗提示，日志位于 `%LOCALAPPDATA%\Suishoukong\startup.log`。

点击“连接页面与二维码”可打开浏览器入口，也可查找局域网其他电脑。手机浏览器可以扫描电脑页面中的二维码连接。Windows 10 / 11 x64 桌面需要保持登录和解锁。

Windows 防火墙提示时允许随手控在**专用网络**通信。自动发现使用 UDP 5353（mDNS）及 UDP 48765，控制页面默认使用 TCP 8765。

### 源码入口

安装 Python 3.10+ 后执行 `python -m pip install -r requirements.txt`。运行 `python desktop.py` 打开启动窗口，运行 `python server.py` 使用命令行入口。命令行也支持 `--control --port 8766` 来查找并控制其他电脑。源码启动脚本 `start-windows.bat` 会优先打开同目录的独立 EXE。

## 手机端

### Android 6.0 或更新版本

安装 `Suishoukong-Android-v2.1.0.apk`，打开随手控。客户端同时通过 mDNS 和 UDP 查找电脑，对多个地址及现有网络进行可达性验证。点击电脑后自动选择成功的连接路径，输入电脑随手控窗口中的配对码即可控制。再次启动会尝试连接上次使用的电脑。

客户端使用手机现有的 Wi-Fi、以太网、USB 网络等连接。电脑可以通过网线接入，手机可以通过 Wi-Fi 接入。手机同时开启移动数据时，客户端会尝试将控制连接绑定到可达的局域网网络。

连接中断时，客户端会重新查找原电脑并尝试其他可用地址。切换到新地址后可能需要重新配对。操作超时时，翻页和媒体按键保留原始结果，不会自动重复发送。请确认实际结果后再操作。

若广播和 mDNS 受到限制，可通过“补充电脑地址”输入电脑 IP 和端口。成功连接的地址会保留，用于以后的自动探测。

此 APK 使用开发证书签名，可用于安装测试。分发正式版本时需要使用项目维护者保管的发布证书。

### 浏览器入口与 iPhone

电脑查找页会显示连接二维码，可用手机系统相机扫描后通过浏览器控制，也可直接打开 `http://电脑IP:8765`。二维码采用第一个检测到的非回环网络地址，多网卡时可通过安卓客户端自动验证其他地址，或使用页面列出的地址。

手机浏览器自身的局域网发现接口受到限制，第一次连接可通过二维码或地址进入。当前原生自动发现客户端为 Android，iPhone 可通过浏览器控制。

## 自动连接范围

- 多网卡及 IPv4、IPv6 地址识别。
- mDNS 服务发现与 UDP 多播、广播发现。
- 网线、Wi-Fi、手机热点、USB 网络共享产生的可达 IP 网络。
- 多地址自动验证、安卓端记忆设备与连接中断后的重新发现。
- 二维码、浏览器和电脑控制端作为连接入口。

热点和 USB 网络共享需在手机系统中开启，对应电脑网络驱动需正常工作。切换网卡后，电脑端会更新 mDNS 公告，并在后续扫描中返回当前地址。浏览器对带接口作用域的 IPv6 链路本地地址支持存在差异，安卓客户端会同时尝试其他已发现地址。

**网络互访是连接的前提。** 若有线网与无线网分属不同网段，且路由及防火墙允许访问，补充地址后可直接连接。mDNS 与广播的发现范围由网络设备决定。完全隔离的网络需先由网络管理员开放互访，或让设备接入同一个热点／USB 共享网络。

仅在可信私人网络使用，局域网 HTTP 连接未加密。配对码每次启动更新，连接有效期为 12 小时。重启服务撤销全部旧连接。服务保留配对限速、HttpOnly / SameSite Cookie、同源请求校验和固定操作白名单。

## 控制功能

- 窗口列表、点击激活、Alt+Tab、Alt+Shift+Tab。
- Page Up / Page Down 翻页，F5 开始放映，Esc 退出。
- 系统媒体上一曲、下一曲、播放／暂停、音量与静音。

翻页操作作用于被控电脑的当前窗口，实际行为由目标应用决定。媒体控制需要播放器支持系统媒体按键。Windows 可能限制前台窗口激活，界面会反馈失败，可尝试切换窗口按钮。普通权限服务受 Windows 权限隔离限制，管理员应用、UAC 安全桌面和锁屏需遵守系统访问权限。

## 开发与构建

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
node --check web/app.js
node --check web/devices.js
```

测试包含真实 UDP 发现、HTTP 身份验证、IPv4／IPv6 双栈，以及配对、权限和控制指令测试。真实 Windows 输入操作及安卓无线网络行为仍需要在设备上验收。

独立 Windows x64 包由 GitHub Actions 在 Windows 上构建并验证，使用 `python tools/package_windows.py --standalone` 打包。命令行运行环境便携包也可运行 `python tools/package_windows.py` 构建。脚本从 Python Software Foundation 的 NuGet 包提取运行环境并校验官方 SHA512，通过 pip 下载 Windows wheels 并检查 wheel RECORD 哈希。运行环境及依赖的许可证随包保留。

安卓包可在 Linux + Java 17 或更新版本环境运行 `python tools/build_android.py` 构建。脚本从 Google 官方仓库读取 SDK 校验值，校验下载的 Android SDK 平台和构建工具，并校验 Eclipse Java 编译器的官方 Maven 校验值。APK 构建后执行签名验证。开发证书位于忽略的 `.build-tools` 目录，请在后续更新时保留同一证书以便覆盖安装。
