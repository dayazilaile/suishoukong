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
