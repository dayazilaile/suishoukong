package cn.suishoukong.remote;

import java.net.IDN;
import java.net.URI;
import java.net.URLDecoder;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

/** Pure parser shared by manual input, camera results and Android app links. */
public final class EndpointAddress {
    public final String url;
    public final String deviceId;
    private EndpointAddress(String url, String deviceId) { this.url = url; this.deviceId = deviceId; }

    public static EndpointAddress parse(String input) throws Exception {
        String value = input.trim();
        if (value.length() == 0 || value.length() > 4096 || value.matches("(?s).*\\s.*")) throw new IllegalArgumentException("地址为空或含空白字符");
        String id = null;
        if (value.toLowerCase(java.util.Locale.ROOT).startsWith("suishoukong:")) {
            URI link = new URI(value);
            if (!"connect".equals(link.getRawAuthority()) || link.getUserInfo() != null || link.getFragment() != null
                    || (link.getPath() != null && !link.getPath().isEmpty() && !"/".equals(link.getPath()))) throw new IllegalArgumentException("连接码无效");
            Map<String, String> query = new HashMap<>();
            if (link.getRawQuery() == null) throw new IllegalArgumentException("连接码缺少地址");
            for (String part : link.getRawQuery().split("&", -1)) {
                String[] pair = part.split("=", 2);
                if (pair.length != 2) throw new IllegalArgumentException("参数无效");
                String key = URLDecoder.decode(pair[0], "UTF-8");
                if (query.put(key, URLDecoder.decode(pair[1], "UTF-8")) != null) throw new IllegalArgumentException("重复参数");
            }
            if (query.size() != 2 || !query.containsKey("address") || !query.containsKey("device")) throw new IllegalArgumentException("参数无效");
            id = UUID.fromString(query.get("device")).toString();
            if (!id.equalsIgnoreCase(query.get("device"))) throw new IllegalArgumentException("设备标识无效");
            value = query.get("address");
        }
        if (value.length() > 2048 || value.matches("(?s).*[\\s\\p{Cntrl}].*")) throw new IllegalArgumentException("地址过长或含空白字符");
        if (!value.contains("://")) {
            if (!value.startsWith("[") && value.indexOf(':') != value.lastIndexOf(':')) value = "[" + value + "]";
            value = "http://" + value;
        }
        URI uri = new URI(value);
        String scheme = uri.getScheme().toLowerCase(java.util.Locale.ROOT);
        if ((!scheme.equals("http") && !scheme.equals("https")) || uri.getRawUserInfo() != null
                || uri.getRawQuery() != null || uri.getRawFragment() != null
                || (uri.getPath() != null && !uri.getPath().isEmpty() && !"/".equals(uri.getPath()))) throw new IllegalArgumentException("只支持电脑 HTTP/HTTPS 地址");
        String authority = uri.getRawAuthority();
        if (authority == null || authority.contains("@")) throw new IllegalArgumentException("主机名无效");
        String host;
        int port = scheme.equals("https") ? 443 : 8765;
        if (authority.startsWith("[")) {
            int end = authority.indexOf(']');
            if (end < 0) throw new IllegalArgumentException("IPv6 地址需要方括号");
            host = authority.substring(1, end).replace("%25", "%");
            String raw = host.split("%", -1)[0];
            if (!raw.contains(":") || !raw.matches("[0-9a-fA-F:.]+")) throw new IllegalArgumentException("IPv6 地址无效");
            java.net.InetAddress numeric = java.net.InetAddress.getByName(raw);
            if (numeric.isLoopbackAddress() || numeric.isAnyLocalAddress() || numeric.isMulticastAddress()) throw new IllegalArgumentException("此地址不能用于远程电脑");
            if (host.contains("%") && (!numeric.isLinkLocalAddress() || !host.substring(host.indexOf('%') + 1).matches("[a-zA-Z0-9_.-]{1,64}"))) throw new IllegalArgumentException("IPv6 接口范围无效");
            host = "[" + host.replace("%", "%25") + "]";
            String tail = authority.substring(end + 1);
            if (!tail.isEmpty()) {
                if (!tail.startsWith(":")) throw new IllegalArgumentException("端口无效");
                port = parsePort(tail.substring(1));
            }
        } else {
            String[] parts = authority.split(":", -1);
            if (parts.length > 2) throw new IllegalArgumentException("IPv6 地址需要方括号");
            host = IDN.toASCII(parts[0]).toLowerCase(java.util.Locale.ROOT);
            if (host.endsWith(".")) host = host.substring(0, host.length() - 1);
            if (host.equals("localhost") || host.length() > 253) throw new IllegalArgumentException("主机名无效");
            for (String label : host.split("\\.", -1)) if (!label.matches("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")) throw new IllegalArgumentException("主机名无效");
            if (host.matches("[0-9.]+")) {
                String[] bytes = host.split("\\.", -1);
                if (bytes.length != 4) throw new IllegalArgumentException("IPv4 地址无效");
                for (String part : bytes) if (part.length() > 3 || Integer.parseInt(part) > 255) throw new IllegalArgumentException("IPv4 地址无效");
                java.net.InetAddress numeric = java.net.InetAddress.getByName(host);
                if (numeric.isLoopbackAddress() || numeric.isAnyLocalAddress() || numeric.isMulticastAddress()) throw new IllegalArgumentException("此地址不能用于远程电脑");
            }
            if (parts.length == 2) port = parsePort(parts[1]);
        }
        return new EndpointAddress(scheme + "://" + host + ":" + port, id);
    }

    private static int parsePort(String value) {
        if (!value.matches("[0-9]{1,5}")) throw new IllegalArgumentException("端口无效");
        int port = Integer.parseInt(value);
        if (port < 1 || port > 65535) throw new IllegalArgumentException("端口无效");
        return port;
    }
}
