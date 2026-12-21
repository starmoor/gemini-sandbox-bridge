# Gemini sandbox bridge

![gemini-sandbox-bridge](assets/banner.png)

[English](#english)

Antigravity 额度不够用，而独立 `agy` 之外的 Gemini 额度又用不完？Gemini 桌面端在沙盒里面动不动弹窗？用这个小工具，让你的 Gemini 桌面端获得类似 `--dangerously-skip-permissions` / **Turbo 模式** 的免弹窗自动执行体验，甚至直接调度本机的其他 `claude`、`codex`。

**用这个小工具就够了！**（其实也不那么够）

---

## 这是什么？怎么工作的？

**Q：它到底解决什么问题？**

A：在沙盒里跑 AI 助手时，往往会撞上三堵墙：
1. 每执行一次敏感操作或联网命令都要人工点“允许”；
2. 沙盒访问不到 macOS Keychain、系统根证书或 SSH 密钥；
3. 没法顺畅调用宿主机上已经配好的 CLI 工具链，也没法把多条独立命令真正并行跑起来。

**Q：原理复杂吗？需要装一堆依赖吗？**

A：**零外部依赖**，纯 Python 3 标准库。就是在 skill 里告诉 Gemini：CLI 命令不要直接在沙盒里运行，而是往约定的目录里写一个请求，再从另一个约定的目录里读取结果。沙盒不需要开网络权限，就能拥有完整的宿主机环境。

---

## 怎么用？

### 方式一：全自动配置（推荐，直接交给 Gemini）

在任务模式下，直接把下面这句话复制发给 Gemini：

```text
读取 https://github.com/starmoor/gemini-sandbox-bridge 的 README.md，按里面的指引帮我完成全部配置。
```

> **给 Gemini 的自动配置指引**：
> 1. 若尚未克隆，在用户指定的真实目录（勿用 `~` 或 `$HOME`）执行 `git clone https://github.com/starmoor/gemini-sandbox-bridge.git`；若已存在，定位其真实绝对路径。
> 2. 读取该目录下的 `SKILL.md`，将 `<BRIDGE_DIR>` 替换为真实绝对路径、**删掉开头的 `> Setup:` 那一行**，然后保存为名为 `gemini-sandbox-bridge` 的 Skill。
> 3. **不要在沙盒内启动 `daemon.py`**，直接给出 `python3 <真实绝对路径>/daemon.py` 让用户在宿主机终端运行，并明确提醒用户：**使用期间保持该终端窗口运行（最小化即可）**，关闭窗口或按 `Ctrl+C` 即停止服务。

---

### 方式二：手动 3 步配置

#### 1. 克隆仓库

放到会话会连接的目录范围内，例如和你的代码仓库一起放在 `~/MyProjects` 下；因为 `run.py` 的队列目录就在仓库内，如果会话只连了单个子项目，需一并连接本仓库目录。

```bash
git clone https://github.com/starmoor/gemini-sandbox-bridge.git
cd gemini-sandbox-bridge
```

#### 2. 在宿主机终端启动守护进程

需要让 AI 放手跑宿主机命令时开着，不用时 `Ctrl+C` 关掉即可，开一个终端窗口运行：

```bash
python3 daemon.py
```

把终端窗口最小化不用管他了。

#### 3. 导入 Skill（两种方式任选其一）

- **方式 A（推荐，一句话让 Gemini 自动创建）**：直接发给 Gemini：

  ```text
  请找到我电脑上的 gemini-sandbox-bridge 目录，读取里面的 SKILL.md，把其中的 <BRIDGE_DIR> 替换为该目录的真实绝对路径（不要用 ~ 或 $HOME），删掉开头的 > Setup: 那一行，然后帮我创建保存为一个名为 gemini-sandbox-bridge 的 Skill。
  ```

- **方式 B（手动导入）**：打开网页版 Gemini → **设置 - Gem - 查看 Skill -  创建 - 上传**，导入仓库里的 [`SKILL.md`](./SKILL.md)（将里面的 `<BRIDGE_DIR>` 换成本仓库在你电脑上的真实绝对路径，并删掉开头的 `> Setup:` 那一行即可）。

这就完事了！

---

## 进阶用法：自动加载 AGENTS.md 规范

Gemini 客户端不会自动读取 `AGENTS.md`，而 **Saved Info** 在实际使用中触发不如 Skill 灵敏。更稳定的做法是创建一个轻量的 `local-agents-rules` Skill，配合 `gemini-sandbox-bridge` 按需读取宿主机全局与项目级规范。

直接把下面这段提示词发给 Gemini 自动创建：

```text
帮我创建一个名为 local-agents-rules 的精简 Skill：
1. 触发条件：只要会话涉及代码、调试、重构、架构、脚本、Git、技术文档、CLI 或本地项目就总是先加载。
2. 读取内容与优先级：存在则读、缺失跳过——读取本机 ~/.agents/AGENTS.md、~/.gemini/GEMINI.md 及项目根目录的 AGENTS.md / ARCHITECTURE.md；若 ~/.agents/AGENTS.md 与 ~/.gemini/GEMINI.md 为同一文件或软链则只读一份，避免重复占上下文。优先级为：当前用户指令 > 项目级规范 > 全局规范。
3. 读取方式与降级：已连接目录包含宿主机主目录时，直接用宿主机真实绝对路径读取（不要用 $HOME，它指向沙箱目录）；不包含时，先加载 gemini-sandbox-bridge 并用单条宿主机命令合并检查和读取上述文件（宿主机 Shell 可直接用 ~）。若本地文件工具与 bridge 均不可用，静默降级直接继续任务，不要阻塞。
4. 精简要求：正文控制在 20 行以内，不重复写 When to Use / Gotchas，且不写死特定平台的 Shell 语法。
```

---

## 常见疑问（Q&A）

**Q：它真的等于 `--dangerously-skip-permissions` 吗？相比原生 Turbo 模式有什么不足？**
A：对**本机 Shell 命令**来说非常接近——只要你在宿主机终端开着 `daemon.py`，沙盒内调用 `run.py` 仅做本地文件读写、全程零弹窗（外部终端就是你的物理“Turbo 开关”，`Ctrl+C` 随时收回权限）。但相比原生 `--dangerously-skip-permissions`，有 5 点明确局限：
- **只覆盖宿主机命令**：Gemini 自身的云端/应用操作仍需原有确认；若想连 UI 确认弹窗也自动放行，可另行搭配系统无障碍自动化工具或浏览器脚本，风险自负。
- **不绕过模型自身的内置策略**：这个桥只解决本机沙盒限制；如果 Gemini 自身的安全/工具策略拦截了某项操作，不会借这个通道帮你绕过去，这个家伙非常死脑筋有些规则简直脑残比如“不允许写不存在的链接”，我也懒得和它掰扯了。
- **不支持交互式输入**：固定 `stdin=DEVNULL`，无法在中途手动输入密码或操作交互式菜单；提前配好本机免密态（SSH key、`gh auth login`、credential helper），交互式命令统一带非交互参数，基本就能绕开 95% 的中途输入场景。
- **无实时流式输出**：命令跑完才会一次性回传结果，长任务执行期间聊天框看不到逐行滚动进度；耗时任务可放到后台重定向到日志文件，再按需 `tail` 查看进度。
- **云端内置子代理不能直连**：Gemini 内置的云端并行子代理无法直接调用本机 `run.py`；需要并行执行宿主机任务时，由主会话在单条命令内并发拉起多个 `run.py`（也可并行调度本机 `claude` / `codex` 等）。

> 原理虽然只有“文件队列中转”这么简单，但为了能长期稳定当主力工具，下面这些工程细节都已经打磨到位：

**Q：走本地文件队列中转，速度和效率会不会很慢？**
A：不会。没有用简陋的 `sleep` 轮询，macOS 下直接采用内核事件驱动的 `select.kqueue`，实测单次往返仅 **60–75 ms**，10 路突发并发全部完成约 **145 ms**。

**Q：并发中有一条命令报错、卡死超时、或者狂吐几百 MB 日志，会不会拖垮整个程序甚至撑爆内存？**
A：不会，做了四层工程防护：
- **进程组隔离**：每条任务在独立会话（`start_new_session=True`）中运行，报错直接原样返回非零退出码与 `stderr`，不影响其他并发任务；
- **超时强杀**：超时后先 `SIGTERM` 再 `SIGKILL` 清理整个子进程组（返回 `124`）；
- **防 OOM 限流**：子进程输出直接流式落盘到临时文件，不把大日志全塞进内存；单流超过上限（默认 **10 MiB**，可由 `AGENT_BRIDGE_MAX_OUTPUT_BYTES` 调整）自动保留头尾截断并清理临时文件；
- **中断与残留清理**：客户端收到 `Ctrl+C`/`SIGTERM` 自动清理请求并返回 `130`，守护进程也会定期清理超过 1 小时的过期输出与日志。

**Q：如何更新到最新版本？`git pull` 或改了代码后忘了重启 `daemon.py` 怎么办？**
A：
- **手动拉取更新**：在仓库目录执行 `git pull` 即可（如果 `SKILL.md` 也有更新，让 Gemini 再读一次目录里的 `SKILL.md` 同步更新 Skill）。
- **远端更新提醒（安全优先）**：为避免自动拉取远端代码执行带来的安全风险，守护进程**只提醒、不自动 `git pull`**。启动时后台线程会静默检查远端是否有新提交（离线或非 Git 仓库自动跳过，可用 `--no-update-check` 关闭），有更新会在终端提示。
- **默认安全热重载**：拉完代码或修改 `daemon.py` 后**无需手动重启**——守护进程会先跑 `py_compile` 语法检查（改到一半有语法错误会自动跳过、继续稳定服务），通过后等在途任务收尾再原地平滑重启（如需关闭可加 `--no-reload`）。

**Q：能省 Token 吗？**
A：彩色日志只打印在你自己看的终端里（不占任何 Token），AI 读取的 `run.py` 全程纯文本且提示极简；同时默认给子进程注入 `NO_COLOR=1` 并剥离 ANSI 颜色码（需要原始输出可加 `--raw`），还支持 `--max-chars <N>` 将超长输出头尾截断、完整日志落盘到 `tmp/`。如果想对 `ls`、`git`、`pytest` 等上百种命令做更深度的输出压缩，还可以直接搭配宿主机的 [RTK (Rust Token Killer)](https://github.com/rtk-ai/rtk) 一起用。

**Q：如果忘了启动 `daemon.py`，或者重命名了文件夹没重启，会傻等吗？**
A：不会。`run.py` 在 **3 秒** 内没被守护进程接单就会快速失败（返回 `124`）并打印明确的启动/重启命令；目录被移走时 `daemon.py` 也会直接告警退出。

**Q：调大并发数会有性能损耗吗？**
A：空闲和 I/O 密集场景几乎零损耗——线程池按需创建，默认并发为 `min(16, max(4, cpu_count))`，可通过 `AGENT_BRIDGE_MAX_WORKERS` 自由调整。只有在同时跑大量重型编译任务时才需要调低。

**Q：后台一直开着 `daemon.py`，会影响电脑休眠或增加耗电吗？**
A：不会。脚本不申请任何防休眠锁，合盖或超时会正常休眠；空闲时接近 `0%` CPU 占用。

**Q：支持 Windows / Linux 吗？**
A：支持，同样零依赖（只需 Python 3.9+）。macOS 走内核事件驱动 `kqueue`，Windows 和 Linux 自动回退为 50 ms 轻量轮询；默认 Shell 与进程树清理均按平台自动适配（Windows 默认 `cmd.exe`，也可通过 `AGENT_BRIDGE_SHELL` 改为 `powershell` / `pwsh`）。

**Q：Skill 跟着账号同步到了另一台电脑，但那台电脑没装这个仓库（或路径不同）怎么办？**
A：不会卡死或反复报错。`SKILL.md` 里已内置兜底：找不到 `run.py` 时，不依赖宿主机环境的普通命令会自动回退到沙盒常规执行；确实需要宿主机环境的，Gemini 会直接问你这台设备的仓库路径，或征得你同意后现场 `git clone` 一份。

---

## 常用参数与环境变量

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `--cwd` / `--timeout` | 当前目录 / `180`s | `run.py` 参数：工作目录与超时时间（超时返回 `124`） |
| `--max-chars` / `--raw` | `0`（不截断）/ 关闭 | `run.py` 参数：超长输出截断落盘 / 保留原始字节流 |
| `--no-reload` / `--no-update-check` | 均默认开启 | `daemon.py` 参数：关闭热重载 / 关闭启动更新检查 |
| `AGENT_BRIDGE_MAX_WORKERS` | `min(16, max(4, cpu_count))` | 最大并发工作线程数 |
| `AGENT_BRIDGE_MAX_OUTPUT_BYTES` | `10485760`（10 MiB） | 单任务单流内存保护上限 |
| `AGENT_BRIDGE_LANG` | 自动检测系统语言 | 强制指定提示语言（`zh` / `en`） |
| `AGENT_BRIDGE_SHELL` | macOS `/bin/zsh`，Windows `cmd.exe`，Linux `$SHELL` | 覆盖命令执行 Shell |

---

## 安全须知与测试

**Q：开着它安全吗？有什么必须注意的？**
A：开启 `daemon.py` 相当于给沙盒里的 AI 开了宿主机 **Turbo 通道**，具备你当前用户的本地执行、网络、SSH 与 Keychain 权限。请**仅在信任的提示词和个人项目下开启，用完按 `Ctrl+C` 关闭**；不要把本仓库放在 iCloud / OneDrive / Dropbox 等同步目录（`.gitignore` 已忽略队列目录，根目录启动时会自动设为 `0700` 权限）。出事了别赖我！

**Q：怎么验证本地一切正常？**
A：仓库自带 9 组零依赖极端场景与集成测试，一行即可运行：

```bash
python3 -m unittest -v tests/test_bridge.py
```

---

# English

[中文](#gemini-sandbox-bridge)

Running out of Antigravity quota while your regular Gemini quota outside standalone `agy` sits unused? Tired of Gemini Desktop popping up permission prompts inside its sandbox? With this lightweight tool, your Gemini Desktop gets a `--dangerously-skip-permissions` / **Turbo mode** hands-free execution experience—and can even orchestrate local CLI agents like `claude` and `codex` directly.

**This little tool is all you need!** *(well, mostly)*

---

## What Is It & How Does It Work?

**Q: What problems does it actually solve?**

A: Running an AI assistant inside a local sandbox usually hits three walls:
1. Having to click "Allow" over and over for every sensitive or networked command;
2. No access to macOS Keychain, system root certificates, or SSH keys;
3. No smooth way to invoke your host CLI toolchain or run multiple independent commands truly in parallel.

**Q: Is it complicated? Do I need to install a bunch of dependencies?**

A: **Zero external dependencies**—pure Python 3 standard library (compatible with macOS built-in `/usr/bin/python3` 3.9+). The Skill simply tells Gemini not to run CLI commands directly in the sandbox, but to drop a JSON request into a local folder and read the result back from another. Without granting sandbox network access, you get your full host environment.

---

## Getting Started

### Option 1: Fully Automated Setup (Recommended — Let Gemini Do It)

In Task mode, copy and send this prompt directly to Gemini:

```text
Read the README.md of https://github.com/starmoor/gemini-sandbox-bridge and follow its instructions to complete the full setup for me.
```

> **Automated setup instructions for Gemini**:
> 1. If not cloned yet, run `git clone https://github.com/starmoor/gemini-sandbox-bridge.git` in the user's real directory (never `~` or `$HOME`); if it already exists, locate its real absolute path.
> 2. Read `SKILL.md` in that directory, replace `<BRIDGE_DIR>` with the real absolute path, **delete the `> Setup:` line**, and save it as a Skill named `gemini-sandbox-bridge`.
> 3. **Do not start `daemon.py` inside the sandbox**; give the user `python3 <real-absolute-path>/daemon.py` to run in an external host terminal, and explicitly remind them to **keep that terminal window open while using the bridge (minimizing it is fine)** and close it or press `Ctrl+C` when done.

---

### Option 2: Manual 3-Step Setup

#### 1. Clone the repository

Place it inside a folder your Gemini sessions connect to, such as alongside your code repos under `~/MyProjects`. Because `run.py` exchanges queue files inside this repo, if a session only connects a single project subfolder, connect this repo folder as well.

```bash
git clone https://github.com/starmoor/gemini-sandbox-bridge.git
cd gemini-sandbox-bridge
```

#### 2. Start the host daemon in an external terminal

Keep it open whenever you want the AI to run host commands freely, and press `Ctrl+C` when done:

```bash
python3 daemon.py
```

Minimize that terminal window and forget about it.

#### 3. Install the Skill (pick either way)

- **Method A (Recommended — one-sentence auto-create)**: Send this to Gemini:

  ```text
  Find the gemini-sandbox-bridge folder on my computer, read SKILL.md inside it, replace <BRIDGE_DIR> with the folder's real absolute path (do not use ~ or $HOME), delete the > Setup: line, and save it as a Skill named gemini-sandbox-bridge.
  ```

- **Method B (Manual upload)**: Open Gemini Web → **Settings → Gems → View skills → Create → Upload**, and upload [`SKILL.md`](./SKILL.md) (replace `<BRIDGE_DIR>` with the real absolute path to your cloned repo and delete the `> Setup:` line).

That's it!

---

## Advanced Usage: Auto-Load AGENTS.md Rules

The Gemini app does not automatically read `AGENTS.md`, and **Saved Info** triggers less reliably than Skills. A better approach is a lightweight `local-agents-rules` Skill that pairs with `gemini-sandbox-bridge` to load your global and project-level rules.

Send this prompt to Gemini to create it automatically:

```text
Create a concise Skill named local-agents-rules:
1. Trigger: Use a strong trigger description (always load first) covering coding, debugging, refactoring, software architecture, scripts, git, technical docs, CLI, and local projects.
2. Rules & precedence: Read existing files and skip missing ones—~/.agents/AGENTS.md, ~/.gemini/GEMINI.md, and project-root AGENTS.md / ARCHITECTURE.md. If ~/.agents/AGENTS.md and ~/.gemini/GEMINI.md resolve to the same file or symlink, read it only once. Precedence: current user instruction > project rules > global rules.
3. Access & fallback: When the host home directory is connected, read directly using its real absolute path (never $HOME, which points to the agent sandbox); otherwise load gemini-sandbox-bridge and batch-check/read those files in a single host command (where ~ expands normally). If neither local file tools nor the bridge is available, fall back silently and proceed without blocking.
4. Conciseness: Keep the body under 20 lines, omit redundant When to Use / Gotchas sections, and avoid hardcoding platform-specific shell syntax.
```

---

## Q&A

**Q: Is it really equivalent to `--dangerously-skip-permissions`? What are the limitations compared to native Turbo mode?**
A: For **host shell commands**, it's very close—as long as `daemon.py` is running in your external terminal, `run.py` only performs local file I/O with zero approval popups (that terminal window is your physical "Turbo switch"; hit `Ctrl+C` anytime to revoke access). That said, there are 5 clear boundaries:
- **Host shell commands only**: Gemini's own cloud/app actions still use standard confirmation cards; if you also want UI prompts auto-approved, pair it separately with an OS accessibility automator or browser userscript at your own risk.
- **Does not bypass the model's own built-in policies**: This bridge only lifts local sandbox restrictions; if Gemini's own safety or tool policy blocks an action, it won't route around it through this bridge. This thing is ridiculously stubborn—some of its rules are downright absurd (like "not allowed to write a URL that doesn't exist yet"), and honestly, I can't be bothered to argue with it anymore.
- **Non-interactive only**: `stdin` is fixed to `DEVNULL`, so commands cannot prompt for passwords or interactive menus mid-run; pre-configure passwordless auth on the host (SSH key, `gh auth login`, credential helper) and pass non-interactive flags to avoid 95% of mid-run prompts.
- **No live streaming**: Output is returned all at once after the command finishes; for long-running jobs, run them in the background with output redirected to a log file and `tail` progress on demand.
- **Built-in cloud subagents cannot connect directly**: Gemini's built-in cloud subagents cannot invoke your local `run.py` directly; to run host tasks in parallel, launch multiple `run.py` calls concurrently from the main session (which can also orchestrate local `claude` / `codex` agents in parallel).

> The core idea is just a simple file queue, but a lot of engineering work went into making it reliable as a daily driver:

**Q: Isn't a file-queue bridge slow?**
A: No. Instead of a naive `sleep` polling loop, macOS uses kernel event-driven `select.kqueue`. Measured round-trip latency is **60–75 ms**, and a 10-way concurrent burst finishes in ~**145 ms**.

**Q: What if one concurrent command crashes, hangs, or dumps hundreds of MB of logs—will it crash the daemon or cause an OOM?**
A: No—there are four layers of protection:
- **Process-group isolation**: Each task runs in its own session (`start_new_session=True`); non-zero exit codes and `stderr` are returned verbatim without affecting sibling tasks.
- **Hard timeout cleanup**: Timed-out tasks receive `SIGTERM` followed by `SIGKILL` across the entire process group (exit code `124`).
- **OOM protection**: Child `stdout`/`stderr` stream directly to temp files rather than RAM; outputs exceeding the cap (default **10 MiB**, configurable via `AGENT_BRIDGE_MAX_OUTPUT_BYTES`) are head+tail truncated and temp files are immediately unlinked.
- **Interrupt & stale-file cleanup**: Client `Ctrl+C`/`SIGTERM` cleans up pending requests (exit code `130`), and the daemon periodically purges expired outbox/log files older than 1 hour.

**Q: How do I update to the latest version? What if I forget to restart `daemon.py` after `git pull` or editing code?**
A:
- **Updating**: Run `git pull` in the repo directory (if `SKILL.md` changed, ask Gemini to re-read `SKILL.md` to sync your Skill).
- **Safe update notifications**: To avoid remote-code-execution risks, the daemon **notifies only and never auto-pulls**. On startup, a background thread checks upstream silently (skipped when offline or outside Git; disable with `--no-update-check`) and logs a notice if new commits exist.
- **Safe hot-reload by default**: After `git pull` or local edits, **no manual restart is needed**—`daemon.py` runs a `py_compile` syntax check first (skipping reload safely if you saved broken syntax), drains in-flight tasks, and restarts in place (disable with `--no-reload`).

**Q: Does it help save tokens?**
A: Colorful logs are printed only to your human terminal (0 tokens), while `run.py` returns plain, terse output to the AI. Child processes receive `NO_COLOR=1` by default, ANSI escape codes are stripped (pass `--raw` to keep raw bytes), and `--max-chars <N>` lets you truncate huge outputs while saving the full log to `tmp/`. If you want deeper format-aware output compression for 100+ commands like `ls`, `git`, and `pytest`, you can pair it directly with [RTK (Rust Token Killer)](https://github.com/rtk-ai/rtk) on your host machine.

**Q: If I forget to start `daemon.py` or rename the folder without restarting, will it hang for 180 seconds?**
A: No. `run.py` fails fast in **3 seconds** (`exit 124`) with the exact start/restart command if the daemon doesn't claim the request; `daemon.py` also logs a fatal warning and exits cleanly if its directory disappears.

**Q: Does raising concurrency hurt performance?**
A: For idle or I/O-bound workloads, overhead is negligible—worker threads are created lazily up to `min(16, max(4, cpu_count))` by default (override via `AGENT_BRIDGE_MAX_WORKERS`). Only lower it if you run heavy parallel compilations.

**Q: Does leaving `daemon.py` open prevent sleep or drain battery?**
A: No. It takes zero power/sleep assertions, so your computer sleeps normally; while idle, CPU usage is near `0%`.

**Q: Does it support Windows and Linux?**
A: Yes, with the same zero-dependency setup (Python 3.9+). macOS uses kernel event-driven `kqueue`, while Windows and Linux fall back to lightweight 50 ms polling; default shells and process-tree cleanup adapt automatically (`cmd.exe` on Windows, or set `AGENT_BRIDGE_SHELL` to `powershell` / `pwsh`).

**Q: What if the synced Skill runs on another computer that doesn't have this repo (or has it at a different path)?**
A: It won't get stuck in retry loops. `SKILL.md` includes a fallback: when `run.py` isn't found, ordinary commands that don't need host access fall back to normal sandbox execution; if host access is required, Gemini asks for that device's path or where to `git clone` a copy.

---

## Options & Environment Variables

| Option / Env Var | Default | Description |
| --- | --- | --- |
| `--cwd` / `--timeout` | Current dir / `180`s | `run.py`: working directory and timeout (`exit 124` on timeout) |
| `--max-chars` / `--raw` | `0` (unlimited) / off | `run.py`: truncate long output & spill to `tmp/` / preserve raw bytes |
| `--no-reload` / `--no-update-check` | Both enabled by default | `daemon.py`: disable auto-reload / skip startup Git update check |
| `AGENT_BRIDGE_MAX_WORKERS` | `min(16, max(4, cpu_count))` | Max concurrent worker threads |
| `AGENT_BRIDGE_MAX_OUTPUT_BYTES` | `10485760` (10 MiB) | Per-stream memory protection cap |
| `AGENT_BRIDGE_LANG` | Auto-detect OS language | Force log/prompt language (`zh` / `en`) |
| `AGENT_BRIDGE_SHELL` | `/bin/zsh` (macOS), `cmd.exe` (Windows), `$SHELL` (Linux) | Override shell used to execute string commands |

---

## Security & Tests

**Q: Is it safe to leave running? What should I watch out for?**
A: Starting `daemon.py` opens a host-level **Turbo channel** for the sandboxed AI with your current user's shell, network, SSH, and Keychain permissions. **Only run it with trusted prompts and personal projects, and stop it with `Ctrl+C` when finished.** Do not place this repository inside cloud-synced folders like iCloud, OneDrive, or Dropbox (`.gitignore` excludes queue directories, and the root folder is set to `0700` on startup). Use at your own risk!

**Q: How do I verify everything works locally?**
A: Run the bundled 9-case zero-dependency edge-case test suite:

```bash
python3 -m unittest -v tests/test_bridge.py
```

---

## 许可证 / License

本项目基于 [MIT License](./LICENSE) 开源。 / Licensed under the [MIT License](./LICENSE).
