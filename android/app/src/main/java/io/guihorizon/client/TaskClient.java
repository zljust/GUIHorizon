package io.guihorizon.client;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** The only network boundary. Neither an intent nor a reply can select a host. */
final class TaskClient {
    private static final String ENDPOINT = "http://127.0.0.1:8765/v1/tasks";

    static final class Rejected extends IOException {
        final int status;
        Rejected(int status) {
            this.status = status;
        }
    }

    static final class State {
        final String id, status, mode, reason;
        final int steps;

        State(JSONObject reply, String previous) throws JSONException, IOException {
            id = reply.getString("id");
            mode = reply.getString("mode");
            status = reply.getString("status");
            steps = previous == null ? 0 : reply.getInt("steps");
            reason = reply.isNull("reason") ? "" : reply.getString("reason");
            if (!validId(id) || !(mode.equals("demo") || mode.equals("device"))
                    || !status.matches("pending|running|completed|failed|declined")
                    || steps < 0 || (previous == null ? !status.equals("pending") : !previous.equals(id))) {
                throw new IOException();
            }
        }

        boolean active() {
            return status.equals("pending") || status.equals("running");
        }
    }

    static boolean validCode(String code) {
        return code.matches("[0-9A-F]{12}");
    }

    private static boolean validId(String id) {
        return id.matches("[a-f0-9]{32}");
    }

    static State submit(String code, String task) throws IOException, JSONException {
        byte[] body = new JSONObject().put("task", task).toString().getBytes(StandardCharsets.UTF_8);
        return request(code, null, body);
    }

    static State read(String code, String id) throws IOException, JSONException {
        if (!validId(id)) throw new IOException();
        return request(code, id, null);
    }

    private static State request(String code, String id, byte[] body) throws IOException, JSONException {
        if (!validCode(code)) throw new IOException();
        URL url = new URL(id == null ? ENDPOINT : ENDPOINT + "/" + id);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
        try {
            conn.setConnectTimeout(3500);
            conn.setReadTimeout(5000);
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setRequestProperty("Authorization", "Bearer " + code);
            conn.setRequestProperty("Cache-Control", "no-store");
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("Connection", "close");
            if (body != null) {
                conn.setRequestMethod("POST");
                conn.setRequestProperty("Content-Type", "application/json");
                conn.setDoOutput(true);
                conn.setFixedLengthStreamingMode(body.length);
                OutputStream out = conn.getOutputStream();
                try {
                    out.write(body);
                } finally {
                    out.close();
                }
            } else {
                conn.setRequestMethod("GET");
            }
            int status = conn.getResponseCode();
            if (status != (body == null ? 200 : 202)) throw new Rejected(status);
            ByteArrayOutputStream data = new ByteArrayOutputStream();
            InputStream stream = conn.getInputStream();
            try {
                byte[] chunk = new byte[1024];
                int count;
                while ((count = stream.read(chunk)) != -1) {
                    if (data.size() + count > 8192) throw new IOException();
                    data.write(chunk, 0, count);
                }
            } finally {
                stream.close();
            }
            return new State(new JSONObject(data.toString("UTF-8")), id);
        } finally {
            conn.disconnect();
        }
    }
}
