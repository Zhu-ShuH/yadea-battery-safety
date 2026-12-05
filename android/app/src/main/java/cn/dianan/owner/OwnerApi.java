package cn.dianan.owner;

import android.net.Uri;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URL;
import java.nio.charset.StandardCharsets;

final class OwnerApi {
    static final String DEFAULT_ORIGIN = "http://127.0.0.1:8787";
    final String origin;
    private final String token;
    private final boolean localHttp;

    OwnerApi(String address, String credential) throws Failure {
        try {
            URI uri = new URI(address.trim()).normalize();
            String host = uri.getHost();
            boolean https = "https".equalsIgnoreCase(uri.getScheme());
            boolean http = "http".equalsIgnoreCase(uri.getScheme());
            boolean loopback = "127.0.0.1".equals(host) || "[::1]".equals(host);
            if ((!https && !(http && loopback)) || host == null || uri.getRawUserInfo() != null ||
                    uri.getRawQuery() != null || uri.getRawFragment() != null ||
                    !(uri.getRawPath().isEmpty() || "/".equals(uri.getRawPath())) ||
                    uri.getPort() == 0 || uri.getPort() > 65535 || uri.getRawAuthority().endsWith(":")) {
                throw new Failure(0, "请输入 HTTPS 服务地址。本机调试可用 http://127.0.0.1:8787。");
            }
            origin = uri.getScheme() + "://" + uri.getRawAuthority();
            localHttp = http;
        } catch (URISyntaxException error) {
            throw new Failure(0, "服务地址格式有误。");
        }
        if (!credential.matches("[!-~]+")) throw new Failure(0, "请输入服务负责人提供的车主凭据。");
        token = credential;
    }

    JSONObject overview() throws IOException, JSONException {
        return request("GET", "/api/owner/overview");
    }

    JSONObject ticket(String id) throws IOException, JSONException {
        return request("GET", "/api/owner/tickets/" + Uri.encode(id));
    }

    JSONObject requestCheck(String eventId) throws IOException, JSONException {
        return request("POST", "/api/owner/events/" + Uri.encode(eventId) + "/request");
    }

    static final class Failure extends IOException {
        final int status;
        Failure(int status, String message) { super(message); this.status = status; }
    }

    private JSONObject request(String method, String path) throws IOException, JSONException {
        URL url = new URL(origin + path);
        HttpURLConnection connection = (HttpURLConnection) (localHttp
                ? url.openConnection(Proxy.NO_PROXY) : url.openConnection());
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(6500);
            connection.setReadTimeout(8500);
            connection.setUseCaches(false);
            connection.setRequestMethod(method);
            connection.setRequestProperty("Accept", "application/json");
            connection.setRequestProperty("Authorization", "Bearer " + token);
            int status = connection.getResponseCode();
            if (status == 401) throw new Failure(status, "车主凭据验证未通过，请重新输入。");
            if (status == 403 || status == 404) throw new Failure(status, "当前车主无权访问此记录，或记录已不存在。");
            if (status >= 300 && status < 400) throw new Failure(status, "服务地址发生重定向，请核对并直接输入最终地址。");
            if (status == 503) throw new Failure(status, "车主服务尚不可用，请联系服务负责人。");
            if (status < 200 || status >= 300) throw new Failure(status, "服务请求未完成（HTTP " + status + "），请刷新后重试。");
            try (InputStream in = connection.getInputStream(); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[4096];
                int count;
                while ((count = in.read(buffer)) != -1) {
                    if (Thread.currentThread().isInterrupted()) throw new IOException("请求已取消");
                    out.write(buffer, 0, count);
                }
                return new JSONObject(out.toString(StandardCharsets.UTF_8.name()));
            }
        } finally {
            connection.disconnect();
        }
    }
}
