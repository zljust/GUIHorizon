package io.guihorizon.client;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.os.Bundle;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.View;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Only explicit button presses can send a task or query its progress. */
public final class MainActivity extends Activity implements View.OnClickListener {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private EditText pair, task;
    private TextView count, title, detail;
    private Button submit, demo, refresh;
    private ScrollView scroll;
    private AlertDialog confirmation;
    private TaskClient.State current;
    private boolean busy;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setContentView(R.layout.main);
        scroll = findViewById(R.id.scroll);
        pair = findViewById(R.id.pair_code);
        task = findViewById(R.id.task_text);
        count = findViewById(R.id.count);
        title = findViewById(R.id.progress_title);
        detail = findViewById(R.id.progress_body);
        submit = findViewById(R.id.submit);
        demo = findViewById(R.id.demo);
        refresh = findViewById(R.id.refresh);
        submit.setOnClickListener(this);
        demo.setOnClickListener(this);
        refresh.setOnClickListener(this);
        count.setText("0 / 512");
        task.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int length, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int length) {}
            public void afterTextChanged(Editable s) {
                count.setText(Character.codePointCount(s, 0, s.length()) + " / 512");
            }
        });
        receive(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        receive(intent);
    }

    private void receive(Intent intent) {
        if (!Intent.ACTION_SEND.equals(intent.getAction()) || !"text/plain".equals(intent.getType())) return;
        setIntent(new Intent(Intent.ACTION_MAIN));
        if (busy || (current != null && current.active())) {
            notifyUser("请先在电脑上核对当前任务，再刷新进度。");
            return;
        }
        if (confirmation != null) confirmation.dismiss();
        String text = null;
        try {
            CharSequence shared = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
            if (shared != null && shared.length() <= 1024) text = shared.toString();
        } catch (RuntimeException ignored) {
            // Reject malformed intent extras. Never open shared files or content URIs.
        }
        if (text == null || text.codePointCount(0, text.length()) > 512) {
            notifyUser("仅支持不超过 512 字的纯文本。");
            return;
        }
        task.setText(text);
        notifyUser("已填入分享内容，请核对后手动提交。");
    }

    @Override public void onClick(View view) {
        if (busy) return;
        if (view == demo) {
            task.setText(R.string.demo_text);
            return;
        }
        final String code = pair.getText().toString();
        if (!TaskClient.validCode(code)) {
            pair.setError("请输入 12 位配对码，仅限 0–9 和 A–F");
            pair.requestFocus();
            return;
        }
        if (view == refresh && current != null) {
            request(code, null, current.id);
            return;
        }
        if (view != submit || (current != null && current.active())) return;
        String original = task.getText().toString();
        final String text = original.trim();
        if (text.isEmpty() || text.codePointCount(0, text.length()) > 512
                || original.matches("(?s).*[\\p{Cc}\\p{Cf}\\p{Cs}\\p{Zl}\\p{Zp}].*")) {
            task.setError("请输入 1–512 字的单行任务，删除换行和不可见控制符");
            task.requestFocus();
            return;
        }
        boolean synthetic = text.equals(getString(R.string.demo_text));
        String hint = synthetic ? "仅在电脑的 demo 模式运行，不会操作手机。"
                : "提交后请切换到目标页面，回到电脑确认开始，并逐步审核操作。";
        confirmation = new AlertDialog.Builder(this)
                .setTitle("核对任务")
                .setMessage(text + "\n\n" + hint)
                .setNegativeButton("取消", null)
                .setPositiveButton("确认提交", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        if (!busy) request(code, text, null);
                    }
                }).create();
        confirmation.show();
        confirmation.getButton(DialogInterface.BUTTON_POSITIVE).setFilterTouchesWhenObscured(true);
    }

    private void request(final String code, final String text, final String id) {
        busy = true;
        controls();
        ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                .hideSoftInputFromWindow(task.getWindowToken(), 0);
        progress(id == null ? "正在提交" : "正在刷新", "正在连接电脑上的服务…");
        worker.execute(new Runnable() {
            public void run() {
                try {
                    TaskClient.State state = id == null
                            ? TaskClient.submit(code, text) : TaskClient.read(code, id);
                    boolean expectedDemo = (id == null ? text.equals(getString(R.string.demo_text))
                            : current.mode.equals("demo"));
                    if (expectedDemo != state.mode.equals("demo")) finishRequest(null, 0);
                    else finishRequest(state, 0);
                } catch (TaskClient.Rejected e) {
                    finishRequest(null, e.status);
                } catch (Exception ignored) {
                    finishRequest(null, 0);
                }
            }
        });
    }

    private void finishRequest(final TaskClient.State state, final int error) {
        runOnUiThread(new Runnable() {
            public void run() {
                if (isFinishing() || isDestroyed()) return;
                busy = false;
                if (state == null) {
                    if (error == 404) current = null;
                    if (error == 401) pair.setText("");
                    progress("请求未完成", errorText(error));
                } else {
                    current = state;
                    showState(state);
                }
                controls();
            }
        });
    }

    private void controls() {
        boolean editable = !busy && (current == null || !current.active());
        pair.setEnabled(!busy);
        task.setEnabled(editable);
        demo.setEnabled(editable);
        submit.setEnabled(editable);
        submit.setAlpha(editable ? 1f : 0.45f);
        refresh.setVisibility(current == null ? View.GONE : View.VISIBLE);
        refresh.setEnabled(!busy);
    }

    private void showState(TaskClient.State state) {
        boolean synthetic = state.mode.equals("demo");
        String steps = " · " + state.steps + " 步";
        if (state.active()) {
            if (synthetic) {
                progress("演示已提交", "在合成页面上运行。点击“刷新进度”查看结果。");
            } else if (state.status.equals("pending")) {
                progress("等待电脑确认", "请切换到目标页面，再回电脑输入 START 开始，逐步审核每项操作。");
            } else {
                progress("正在执行" + steps, "请保持目标页面可见，继续在电脑审核。切回本页可能令当前操作失效。");
            }
        } else if (state.status.equals("declined")) {
            progress("已拒绝" + steps, "电脑端已停止本次请求，请核对已执行的操作。");
        } else if (state.status.equals("failed")) {
            progress("任务中止" + steps, "请检查电脑端提示和当前页面，确认实际结果后再决定是否重试。");
        } else if (synthetic && "verified".equals(state.reason)) {
            progress("演示已完成" + steps, "已在合成页面验证结果，没有操作手机。");
        } else {
            progress("执行已结束" + steps, "请在目标页面核对实际结果。模型停止不代表目标已经达成。");
        }
    }

    private static String errorText(int status) {
        switch (status) {
            case 400: return "请核对任务和电脑模式。demo 模式仅接受内置演示任务，设备模式仅接受其他任务。";
            case 401: return "配对码无效。请重新输入当前电脑显示的配对码。";
            case 404: return "未找到这条任务。请先在电脑上核对任务状态。";
            case 409: return "电脑正处理其他任务，请在当前任务结束后再提交。";
            case 429: return "尝试次数过多，请稍后重试。";
            default: return "请检查电脑服务与 ADB 端口转发。提交结果可能未知，请先在电脑核对，避免重复提交。";
        }
    }

    private void progress(String label, String message) {
        title.setText(label);
        detail.setText(message);
        scroll.post(new Runnable() {
            public void run() { scroll.fullScroll(View.FOCUS_DOWN); }
        });
    }

    private void notifyUser(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    @Override protected void onDestroy() {
        if (confirmation != null) confirmation.dismiss();
        worker.shutdownNow();
        super.onDestroy();
    }
}
