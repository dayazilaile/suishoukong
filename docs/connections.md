# 直连兼容说明与验证范围

本次实现依据公开官方接口，独立编写代码，没有复制同类项目的实现。用户明确选择继续只做直连，不加入中继。

## 查阅的资料

- [KDE Connect 蓝牙连接提供者](https://github.com/KDE/kdeconnect-kde/blob/master/core/backends/bluetooth/bluetoothlinkprovider.cpp)：了解网络连接之外的独立蓝牙通道及后端可用性处理。
- [Android 官方 BluetoothChat 示例](https://github.com/android/connectivity-samples/blob/main/BluetoothChat/Application/src/main/java/com/example/android/bluetoothchat/BluetoothChatService.java)：确认安全 RFCOMM、服务 UUID 和连接关闭方式。随手控只枚举系统已配对设备，不做无线查询。
- [Microsoft：Bluetooth and bind](https://github.com/MicrosoftDocs/win32/blob/docs/desktop-src/Bluetooth/bluetooth-and-bind.md)：Windows RFCOMM 自动分配服务通道、getsockname 和 SDP 注册要求。
- [Microsoft：Bluetooth and WSASetService](https://github.com/MicrosoftDocs/win32/blob/docs/desktop-src/Bluetooth/bluetooth-and-wsasetservice.md)：使用 NS_BTH 注册/删除简单 SDP 服务。
- [CPython socket 实现](https://github.com/python/cpython/blob/3.12/Modules/socketmodule.c)：确认 Windows AF_BLUETOOTH/BTPROTO_RFCOMM 地址和通道参数格式。
- [Windows 蓝牙头文件对应定义](https://github.com/mingw-w64/mingw-w64/blob/master/mingw-w64-headers/include/ws2bth.h)：核对 SOCKADDR_BTH 的单字节对齐及认证/加密选项。

本次通过上述项目的 GitHub 原始文件读取资料。部分官方文档网站及 Unified Remote 网站被开发环境的网络策略阻止，未把无法读取的页面当成已完成调研。

## 实现边界

Wi-Fi、以太网、热点、USB 共享、蓝牙 PAN 和现有 VPN 的 IP 连接由操作系统及网络提供，随手控发现并验证可用地址。不会创建 VPN，不要求安装第三方远控程序，不修改学校网络策略。

新增独立 RFCOMM 通道，Windows 原生 SDP 服务 UUID 为 `bc2aebd0-d23e-4df1-a7b6-f974112eb0c7`。Windows 强制蓝牙认证和加密，安卓使用安全 RFCOMM API。此通道仍需输入随手控配对码，复用相同限速和会话规则，不等同于“配对过蓝牙就永久授权遥控”。

蓝牙协议为有界 JSON 行。GET/POST 接口都有白名单，不支持任意 URL、Shell、文件路径执行或泛用 HTTP 代理。主机在进程内将请求交给原 API Handler，即使启用了 HTTPS，也不会创建明文 TCP 回环代理来降低服务安全性。蓝牙基础页不提供幻灯片图片或文件浏览。

HTTPS 使用标准库 SSLContext，最低 TLS 1.2，配置 PEM 证书链/私钥。手机保持系统证书和名称验证。没有实现证书签发服务，不自动允许不受信任证书。配置不能代替公网地址、路由和防火墙规则。

## 验证方法

- 原有 UDP 发现、IPv4/IPv6 双栈、配对和窗口/API 检查继续执行。
- 用实际 socket 流验证蓝牙 JSON 帧、未认证拒绝、正常配对/控制、会话撤销、限速、长度限制和停止后拒绝请求。它验证协议与共用认证，不代替无线硬件测试。
- 使用临时测试证书建立真实 HTTPS 连接，检查证书拒绝、HTTPS 同源校验与 Secure Cookie。
- Windows CI 验证 ctypes 结构布局、桌面设置、蓝牙启动失败时网络服务仍可用、原有功能和打包后启动。
- Android 使用 API 35 编译、最低 Android 6.0，APK 执行签名验证。
- 浏览器使用真实 HTTP 服务检查新连接页、地址检测、二维码选择与手机宽度布局。

学校有线与无线完全隔离、电脑没有无线/蓝牙硬件的用户环境，不能在云电脑上重现或改动。真实蓝牙芯片/驱动、热点/PAN 的厂商行为、Windows 防火墙及学校认证，需要在目标设备上验收。不要把这些条件写成已经在云端全部测试通过。

## v2.4.0 的连接与交互改进

新增安卓本地扫码、应用连接码、最近设备和 IPv6 UDP 发现。连接码为 `suishoukong://connect?address=...&device=...`，只传递地址及公开设备标识，不携带配对码或会话令牌。客户端验证预期设备 ID，随后仍使用原有配对认证。二维码读取采用 ZXing Core 3.5.3，下载校验固定 SHA256，许可证在 APK 的 `assets/licenses` 中。相机只在扫码页使用，画面不保存或上传；也可不授权相机，使用地址或连接码。

IPv6 UDP 使用链路本地组 `ff02::114` 和端口 48765，跳数限制为 1。它用于现有链路的发现，不提供跨隔离网络的路由。IPv4、IPv6 与 mDNS 各自回退；网卡变化会刷新地址及组播成员。候选验证采用有界并发和总体时限，避免不可达地址过多导致查找长时间阻塞。收到 UDP 回复后验证真实来源对应的 HTTP(S) 服务，不直接执行数据包内的任意操作。

安卓记住最多 12 台电脑、每台最多 4 个验证过的地址，重新连接时再次验证。网络变化触发去重后的查找或只读健康检查，最近记住的 HTTPS 设备不自动回退到 HTTP。旧 NSD 回调按查找代次过滤；连接失败路径短暂跳过，避免 WebView 反复打开同一失效地址。带接口范围的链路本地 IPv6 URL 仍取决于客户端支持，不能保证所有浏览器/WebView 可用。

控制台增加触控板、文字输入、固定快捷键、窗口最小化/最大化及搜索。HTTP 与蓝牙都沿用原配对、限速、会话和操作白名单。键鼠权限可在被控电脑关闭；文字最多 2000 字，鼠标位移与滚动有范围限制。输入不会自动附加回车。桌面忙时输入请求快速返回未执行，不长时间积压光标动作；会话撤销后，已等待桌面锁的操作也会再次检查授权。

断线健康检查只读，不会重发翻页、文字或鼠标操作。网页短暂断线保留控制页面，安卓需要切换连接路径时回到原设备查找。旧 WebView 不支持 `AbortSignal.timeout` 时使用可用的超时回退，仍需要支持控制页 JavaScript 的 Android System WebView。

补充验证覆盖：实际 IPv6 UDP + HTTP 回环发现、Unicode UTF-16/表情输入事件、输入权限与白名单、忙时拒绝及撤销等待中的输入、窗口状态身份检查、Java 连接码解析和真实二维码图片解码，以及浏览器实际配对/触控/双指滚动/文字/搜索/窗口与文件操作/断线恢复。桌面和手机尺寸界面使用真实 HTTP 服务与模拟桌面控制器验证，不等于在目标 Windows 应用、相机或无线硬件上完成真机验收。

可复用 Java/QR 测试命令：`python tools/check_android_core.py`。v2.4.0 保留 v2.3.0 的安卓签名，支持覆盖安装；v2.2.0 等更早的不同开发签名仍按历史签名迁移说明处理。
