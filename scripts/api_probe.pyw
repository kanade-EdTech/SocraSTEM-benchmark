"""Local connection check and three-track pilot for OpenAI-compatible endpoints."""

import argparse
import asyncio
import json
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from tkinter import messagebox, ttk

import httpx

from socrastem.core.config import Defaults, Endpoint, ModelsConfig, load_config
from socrastem.core.llm_client import OpenAICompatibleClient
from socrastem.core.pilot import run_pilot, session_key
from socrastem.core.storage import lock_output
from socrastem.judge.trajectory import InvalidAssessmentError
from socrastem.llm.ledger import LimitReached, accounting, request_cap, requests_used, sample
from socrastem.llm.openai_compatible import desktop_judge
from socrastem.llm.retry import event_sink, record_event
from socrastem.models.conversation import PersonaType, TrackType

ROOT = Path(__file__).resolve().parents[1]
DEEPSEEK_URL = "https://api.deepseek.com/v1"
TARGET = "SocraSTEM/DeepSeek/api.deepseek.com"


def credential_panel(panel: ttk.Frame, url: ttk.Entry, key: ttk.Entry) -> None:
    try:
        import pywintypes
        import win32cred
    except ImportError:
        ttk.Label(panel, text="仅临时输入。保存功能需要 Windows 和 pywin32。").grid(sticky="w")
        return

    remember = tk.BooleanVar(panel)
    visible = tk.BooleanVar(panel)
    notice = tk.StringVar(panel, value="仅保存在当前 Windows 用户的凭据管理器。")
    bar = ttk.Frame(panel)
    bar.grid(sticky="ew", pady=8)

    def save() -> None:
        token = key.get().strip()
        if url.get() != DEEPSEEK_URL or not remember.get():
            notice.set("请使用 DeepSeek 官方地址并勾选「记住 API Key」。")
            return
        if not token or not token.isascii() or any(c.isspace() for c in token):
            notice.set("请填写有效的 API Key。")
            return
        try:
            win32cred.CredWrite(
                {
                    "Type": win32cred.CRED_TYPE_GENERIC,
                    "TargetName": TARGET,
                    "UserName": "DeepSeek",
                    "CredentialBlob": token,
                    "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                },
                0,
            )
        except pywintypes.error:
            notice.set("保存失败，请检查 Windows 凭据管理器。")
            return
        visible.set(False)
        key.configure(show="*")
        notice.set("已保存，下次打开评测窗口将自动填入。")

    def forget() -> None:
        if not messagebox.askyesno(
            "删除密钥", "删除 SocraSTEM 保存的 DeepSeek 密钥？", parent=panel
        ):
            return
        try:
            win32cred.CredDelete(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                notice.set("删除失败，请检查 Windows 凭据管理器。")
                return
        key.delete(0, tk.END)
        remember.set(False)
        notice.set("本地凭据已清除。")

    def clear_key(*_: str) -> None:
        key.delete(0, tk.END)
        remember.set(False)
        notice.set("接口已更改，请重新输入对应密钥。")

    address = tk.StringVar(panel, value=url.get())
    url.configure(textvariable=address)
    address.trace_add("write", clear_key)
    url.address_variable = address
    ttk.Checkbutton(bar, text="记住 API Key", variable=remember).pack(side="left")
    ttk.Checkbutton(
        bar,
        text="显示",
        variable=visible,
        command=lambda: key.configure(show="" if visible.get() else "*"),
    ).pack(side="left")
    ttk.Button(bar, text="保存密钥", command=save).pack(side="left", padx=6)
    ttk.Button(bar, text="删除已保存密钥", command=forget).pack(side="left")
    ttk.Label(panel, textvariable=notice, foreground="#175383").grid(sticky="w")
    try:
        saved = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        key.insert(0, saved["CredentialBlob"].decode("utf-16-le"))
        notice.set("已自动填入本地密钥。修改后请勾选并点击保存。")
    except pywintypes.error as exc:
        if exc.winerror != 1168:
            notice.set("无法读取已保存密钥，可手动输入。")


def endpoint_for(url: str, model: str, reasoning: bool) -> Endpoint:
    address = httpx.URL(url.strip().rstrip("/").removesuffix("/chat/completions"))
    if not address.host or address.userinfo or address.query or address.fragment:
        raise ValueError
    if address.scheme != "https" and not (
        address.scheme == "http" and address.host in {"127.0.0.1", "localhost", "::1"}
    ):
        raise ValueError
    config = load_config(ROOT / "configs/models.yaml", ModelsConfig)
    return Endpoint(
        id=model.strip(),
        base_url=str(address),
        api_key_env=config.targets[0].api_key_env,
        max_tokens_field="max_completion_tokens" if reasoning else "max_tokens",
        temperature=None,
    )


def message(error: Exception) -> str:
    while isinstance(error, ExceptionGroup):
        error = error.exceptions[0]
    if isinstance(error, LimitReached):
        return "请求额度已用完，已保存完成的样本。"
    if isinstance(error, InvalidAssessmentError):
        return "裁判纠错后仍有待复核样本。已保留有效评分，详见 judge_progress.jsonl。"
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        hint = {
            400: "请检查模型名称和参数模式。",
            401: "请检查密钥和服务商是否匹配。",
            403: "请检查密钥权限。",
            404: "请检查接口地址和模型名称。",
            429: "请检查额度或稍后再试。",
        }.get(code, "服务端未接受请求。")
        return f"HTTP {code}  {hint}"
    if isinstance(error, (httpx.TimeoutException, TimeoutError)):
        return "请求超时，请检查网络或稍后再试。"
    if isinstance(error, httpx.HTTPError):
        return "连接失败，请检查网络、代理或证书。"
    return "未完成，请检查模型输出格式或运行配置。"


def request(
    endpoint: Endpoint,
    key: str,
    results: Queue[tuple[bool, str]],
    output: Path,
    limit: int,
    pilot: bool,
    minimum_used: int = 0,
) -> None:
    log = output / "requests.jsonl"
    try:
        output.mkdir(parents=True, exist_ok=True)
        used = requests_used(log)
        if used < minimum_used:
            raise ValueError("Request ledger rolled back")
    except (ValueError, OSError):
        results.put((True, "无法核对请求记录，已停止，未发送请求。"))
        return
    stage = "正在连接"
    started = monotonic()

    def write_event(event: str, fields: dict[str, str | int]) -> None:
        nonlocal used
        if event == "reserved":
            used = int(fields["request"])
            progress(stage)
        if event == "judge_attempt":
            progress(f"评分 {fields['strategy']} · 第 {fields['attempt']} 次")
        entry = {
            "time": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "elapsed_ms": int((monotonic() - started) * 1000),
            "event": event,
            "stage": stage,
            "used": used,
            "remaining": max(0, limit - used),
            **fields,
        }
        with (output / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def progress(text: str) -> None:
        nonlocal stage
        stage = text
        results.put((False, f"{stage} · 剩余 {limit - used} 次"))

    async def execute() -> str:
        if pilot:
            await run_pilot(
                ROOT,
                output,
                endpoint,
                endpoint,
                endpoint,
                1,
                list(TrackType),
                PersonaType.NOVICE,
                progress,
            )
            return "三轨评测完成，已生成 report.html 和 report.md。"
        with lock_output(output), accounting(output, output.name), sample(None, "probe"):
            async with httpx.AsyncClient(follow_redirects=False) as http:
                client = OpenAICompatibleClient(
                    http, endpoint, Defaults(retry_attempts=1, max_tokens=256, timeout_seconds=45)
                )
                response = await client.complete(
                    [{"role": "user", "content": "Reply only with OK."}]
                )
        return f"连接成功，耗时 {response.latency_ms / 1000:.2f} 秒。"

    handle = request_cap.set(limit)
    events = event_sink.set(write_event)
    mode = desktop_judge.set(pilot)
    try:
        record_event("started")
        with session_key(endpoint.api_key_env, key):
            status = asyncio.run(execute())
        record_event("completed")
    except Exception as exc:  # noqa: BLE001 - always notify the GUI when its worker stops
        status = message(exc)
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        try:
            record_event("stopped", error=type(exc).__name__, detail=status)
        except OSError:
            status = "日志写入失败，已停止。请检查输出目录。"
    finally:
        desktop_judge.reset(mode)
        event_sink.reset(events)
        request_cap.reset(handle)
    results.put((True, f"{status} 剩余 {limit - used} 次"))


def pilot_options(args: list[str] | None = None) -> tuple[Path, int, int]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "limit", type=int, nargs="?", help="Total request cap including prior calls"
    )
    parser.add_argument("--resume", type=Path, help="Existing pilot output directory")
    parser.add_argument("--max-new", type=int, help="Additional request ceiling for this window")
    options = parser.parse_args(args)
    if options.max_new is not None and (not options.resume or options.max_new < 1):
        parser.error("--max-new requires --resume and a positive count")
    if options.limit is not None and options.limit < 1:
        parser.error("limit must be positive")
    if options.resume is None:
        output = ROOT / "runs" / datetime.now().strftime("pilot_%Y%m%d_%H%M%S_%f")
        return output, options.limit or 67, 0
    if options.limit is None:
        parser.error("resume requires the original total request limit")
    output = options.resume.resolve()
    log = output / "requests.jsonl"
    if not (output / "run.json").is_file() or not log.is_file():
        parser.error("resume requires run.json and requests.jsonl")
    used = requests_used(log)
    if not used or used > options.limit:
        parser.error("request count inconsistent with pilot limit")
    cap = min(options.limit, used + options.max_new) if options.max_new else options.limit
    return output, cap, used


def main() -> None:
    if sys.argv[1:] == ["--keys-only"]:
        show_window(ROOT, 0, 0)
        return
    output, limit, used = pilot_options()
    with lock_output(output / ".window"):
        show_window(output, limit, used)


def show_window(output: Path, limit: int, used: int) -> None:
    root = tk.Tk()
    root.title(
        "SocraSTEM · DeepSeek 密钥管理"
        if not limit
        else "SocraSTEM · 续跑与日志"
        if used
        else "SocraSTEM · 三轨评测"
    )
    root.option_add("*Font", "{Microsoft YaHei UI} 10")
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    ttk.Label(
        panel,
        text="DeepSeek · 密钥管理" if not limit else "DeepSeek · 三轨评测",
        font=("Microsoft YaHei UI", 16, "bold"),
    ).grid(sticky="w")

    def field(title: str, value: str = "", *, secret: bool = False) -> ttk.Entry:
        ttk.Label(panel, text=title).grid(sticky="w", pady=(12, 4))
        entry = ttk.Entry(panel, width=52, show="*" if secret else "", exportselection=False)
        entry.insert(0, value)
        entry.grid(sticky="ew", ipady=4)
        return entry

    url = field("接口地址 · 仅向你信任的服务商发送密钥", DEEPSEEK_URL)
    model = field("模型名称", "deepseek-v4-flash")
    key = field("API Key · 默认仅本次窗口使用", secret=True)
    credential_panel(panel, url, key)
    if not limit:
        url.state(["readonly"])
        model.state(["readonly"])
        ttk.Label(panel, text="仅管理本地凭据，不发送 API 请求。").grid(sticky="w", pady=12)
        ttk.Button(panel, text="关闭", command=root.destroy).grid(sticky="e")
        root.attributes("-topmost", True)
        root.after(500, lambda: root.attributes("-topmost", False))
        key.focus_force()
        root.mainloop()
        return
    reasoning = tk.BooleanVar()
    option = ttk.Checkbutton(
        panel, text="使用 max_completion_tokens 参数（部分推理模型）", variable=reasoning
    )
    option.grid(sticky="w", pady=(12, 6))
    ttk.Label(panel, text="开发集第 1 题 · novice · 6 条轨迹 · 同模型担任教师、学生和裁判").grid(
        sticky="w"
    )
    ttk.Label(
        panel, text=f"最多再请求 {limit - used} 次，含纠错。按实际用量计费。日志见 events.jsonl"
    ).grid(sticky="w")
    ttk.Label(panel, text=f"保存到 {output}", wraplength=460).grid(sticky="w")
    status = tk.StringVar(
        value=f"剩余 {limit - used} 次。输入密钥后开始评测，运行期间请保持窗口打开。"
    )
    ttk.Label(panel, textvariable=status, foreground="#175383", wraplength=460).grid(
        sticky="w", pady=14
    )
    results: Queue[tuple[bool, str]] = Queue()
    worker: Thread | None = None
    changed = monotonic()
    current = ""

    def poll() -> None:
        nonlocal changed, current
        done = False
        while not done:
            try:
                done, current = results.get_nowait()
                changed = monotonic()
            except Empty:
                if worker and not worker.is_alive() and results.empty():
                    current = "后台任务已退出，请查看 events.jsonl。"
                    done = True
                break
        if not done:
            status.set(f"{current} · 已等待 {int(monotonic() - changed)} 秒")
            root.after(250, poll)
            return
        status.set(current)
        for widget in controls:
            widget.state(["!disabled"])

    def start(pilot: bool = False) -> None:
        nonlocal worker, changed, current
        token = key.get().strip()
        if not token or not token.isascii() or any(c.isspace() for c in token):
            status.set("请填写有效的 API Key。")
            return
        try:
            if any(token in field.get() for field in (url, model)):
                raise ValueError
            endpoint = endpoint_for(url.get(), model.get(), reasoning.get())
        except (ValueError, httpx.InvalidURL, OSError):
            status.set("请检查 HTTPS 接口地址、模型名称和项目配置。")
            return
        for widget in controls:
            widget.state(["disabled"])
        current = "正在核对进度…" if pilot else "正在测试连接…"
        changed = monotonic()
        status.set(current)
        worker = Thread(
            target=request, args=(endpoint, token, results, output, limit, pilot, used), daemon=True
        )
        worker.start()
        root.after(100, poll)

    actions = ttk.Frame(panel)
    actions.grid(sticky="ew")
    launch = ttk.Button(
        actions, text="继续三轨评测" if used else "开始三轨评测", command=lambda: start(True)
    )
    launch.pack(side="right", ipadx=12, ipady=4, padx=6)
    button = ttk.Button(actions, text="测试连接", command=start)
    if not used:
        button.pack(side="right", ipadx=12, ipady=4)
    ttk.Button(actions, text="关闭", command=root.destroy).pack(side="left", ipady=4)
    controls = (url, model, key, option, button, launch)
    root.update_idletasks()
    root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
    root.lift()
    root.attributes("-topmost", True)
    root.after(500, lambda: root.attributes("-topmost", False))
    key.focus_force()
    root.mainloop()


if __name__ == "__main__":
    main()
