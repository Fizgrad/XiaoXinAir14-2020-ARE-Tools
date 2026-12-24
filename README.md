# 小新控制中心

联想小新 Air 14 2020 锐龙版（81YN）的硬件管理工具。

- **Debian / Linux 1.5.2**，原生 Python 3 + GTK 3，支持 **Wayland 和 X11**。
- **Windows：1.3.3**，原有 WPF 版本保留。

## Debian 13 安装

从 [Linux 1.5.2 发布页](https://github.com/Fizgrad/XiaoXinAir14-2020-ARE-Tools/releases/tag/linux-v1.5.2) 下载 `xiaoxin-tools_1.5.2_all.deb` 和 `SHA256SUMS`。如已打开旧版，请先退出，然后在下载目录运行以下命令。

```sh
sha256sum -c SHA256SUMS
sudo apt install ./xiaoxin-tools_1.5.2_all.deb
xiaoxin-tools
```

也可以从应用菜单启动 **小新控制中心**（XiaoXin Control Center）。界面语言跟随系统语言：中文环境完整显示中文（窗口标题、导航、按钮、图表、对话框、运行状态、错误提示以及 CLI 帮助和输出），英文及其他语言环境完整显示英文。应用菜单名称同样本地化：中文环境显示“小新控制中心”，英文环境显示“XiaoXin Control Center”。依赖由 APT 安装，不需要 .NET、Wine、pip 或额外的内核驱动。软件包使用 `Architecture: all`（Python 代码）；设备控制仍取决于 Lenovo 固件和内核接口。

从 1.5.0 起，软件包、命令与 Python 模块更名为 `xiaoxin-tools` / `xiaoxin_tools`；界面名称仍为“小新控制中心”。旧版 `fancontroller` 的设置、电池历史和登录启动项会在首次启动时自动迁移，安装新包时 APT 会移除旧包。

适配基线为 Debian 13、Linux 6.12、LENOVO 81YN、BIOS `DTCN27WW(V1.13)`。程序按实际内核接口探测能力；其他硬件可读取通用监控信息，但不保证具有联想设备控制功能。

### Linux 功能与差异

| 功能 | Debian / Linux 版本 |
|---|---|
| 原生桌面 | GTK 3，支持原生 Wayland 和 X11；关闭窗口即退出，无托盘依赖。 |
| 实时监控 | 每 2 秒更新 CPU、内存和 GPU 的利用率、CPU 平均频率和 GPU 核心频率。切换温度与频率曲线可查看最近 5 分钟的读数。卡片还显示温度、调频策略、内存和交换空间用量、GPU 功率等信息。悬停查看详细数据。风扇转速取决于内核支持。CPU 利用率需要两个采样点。 |
| 散热模式 | 通过节能、均衡、性能三个按钮直接选择模式；使用 `platform_profile` 应用设置并读取内核状态确认结果。 |
| 电池 | 电量、功率、容量、健康度、循环次数、电压、电池类型（如 Li-ion）和温度（如硬件提供）、养护充电；可选记录最近 30 天的电池 CSV 并导出。睡眠期间不采样，不推测睡眠放电。 |
| 设备设置 | 点击开关或按钮直接设置 Fn 锁、USB 持续供电、键盘背光；使用 `ideapad_laptop` 和 LED 接口。不提供 Windows 独立 AC / 电池 USB 开关或背光闲置策略。 |
| 自动场景 | 使用并排按钮选择电源场景模式；程序运行时根据电源和进程名切换散热模式，应用规则按顺序匹配。稳定 3 秒后切换、至少间隔 30 秒、手动操作优先 10 分钟。取消授权后需手动恢复自动切换。停用时保留当前模式。 |
| 硬件清单 | 独立选项卡，采用可展开／折叠的目录树：分类 → 设备 → 属性字段，避免把长信息堆在一行；支持搜索并自动展开匹配项，长文本悬停查看完整内容，可导出 JSON / HTML 报告。包含处理器、显卡、网络、存储、显示器、音频、蓝牙、USB 和 PCI；功能设备优先显示。CPU 显示型号、平均频率、调频策略、频率范围、驱动和负载；GPU 显示利用率、温度、功率、显存/GTT 和频率；网络显示状态、MAC、链路速率、Wi-Fi 信号与驱动；NVMe 显示型号、容量、固件、状态、温度、传输与 PCIe 链路；USB 显示版本、速率、厂商和驱动；PCI 设备显示友好厂商名、设备类别和驱动状态，主机桥、ISA 桥、IOMMU 等平台内部设备标记为“无需驱动”，功能设备显示驱动及 PCIe 链路速度。 |
| 健康检查 | 独立选项卡，检查电池容量、当前温度和根文件系统空间，分别显示正常、需关注和暂无数据。未执行需要管理员权限的 SMART 自检，磁盘健康如实显示暂无数据。 |
| 登录启动 | 按用户保存 XDG Autostart 桌面入口，适用于 Wayland / X11。默认不启用自动场景或历史记录。 |
| 除尘 | **暂不支持**。本机 `fan_mode` 返回 `133`，不属于 Linux 文档定义的 `0/1/2/4`；不沿用 Windows 指令，不尝试写入未知风扇模式。 |
| 功耗预设 / EC | Windows 的 EnergyDrv、WinRing0、RyzenAdj 功耗预设和直接 EC 访问未移植。Linux 版本使用内核散热策略，不提供手动 PWM、直接 EC 写入或悬浮窗。 |

主窗口以普通用户运行，读取设备无需提权。每次启动后首次修改硬件设置时，通过 Polkit 请求一次管理员授权；后续 GUI 操作通过私有管道复用受限助手，关闭程序即结束授权会话，下次启动需重新授权。助手只接受固定控件及有效枚举值，不接受任意路径、命令或 EC 地址，不创建常驻服务或持久授权规则。安装和首次启动不会修改设备设置。若桌面没有 Polkit 认证代理，请安装并启动当前桌面的认证代理。

配置保存于 `${XDG_CONFIG_HOME:-~/.config}/xiaoxin-tools/settings.json`，历史保存于 `${XDG_DATA_HOME:-~/.local/share}/xiaoxin-tools/history/`，自启动入口为 `${XDG_CONFIG_HOME:-~/.config}/autostart/xiaoxin-tools.desktop`。卸载软件包保留这些用户数据；如需停止登录启动，先在设置中关闭它。

### CPU 和 GPU 频率

从 1.5.2 起，**仪表盘 → 实时监控** 的 CPU、GPU 卡片将当前频率（MHz）显示在利用率旁。选择下方的 **频率** 可查看最近 5 分钟的曲线。

- **设备** 同时显示 CPU 平均频率、GPU 核心频率和 GPU 显存频率。
- **CPU 核心** 分别显示各物理核心的频率，上方显示当前可用核心的最高频率和平均频率。悬停在图例上可突出显示对应曲线。
- 温度和频率每 2 秒一起更新，切换视图时保留历史。临时读数缺失时曲线留空。

CPU 平均频率优先使用 AMD APU 报告的有效物理核心读数，缺少逐核频率时依次尝试 `/proc/cpuinfo`、[CPUFreq](https://docs.kernel.org/admin-guide/pm/cpufreq.html) 的 `scaling_cur_freq`。硬件清单中的频率范围由 CPUFreq 驱动提供，实际加速频率可能更高。GPU 优先使用 `pp_dpm_sclk` 和 `pp_dpm_mclk` 中带星号的当前档位，缺失时读取同一块显卡的 [AMDGPU hwmon](https://docs.kernel.org/gpu/amdgpu/thermal.html) 频率。GPU 核心频率还可从 `gpu_metrics` v2.2 读取。

运行 `xiaoxin-tools --status` 可查看当前频率。JSON 和 HTML 报告在 `metrics` 中包含 `cpu_mhz`、`cpu_core_mhz`、`gpu_sclk_mhz` 和 `gpu_mclk_mhz`。逐核数组按下方的核心编号排列，单个缺失值为 `null`，无法确认核心映射时数组为空。

### CPU 逐核温度

从 1.5.1 起，在 **仪表盘 → 实时监控 → 温度** 选择 **CPU 核心**，可查看各物理核心最近 5 分钟的曲线。图表上方显示本次采样中最热的核心及其温度、有效核心的平均温度。悬停在图例上可高亮对应曲线并查看温度、频率和功耗。切回 **设备** 可查看原有的 `CPU (Tctl)`、GPU、硬盘等传感器。两个视图每 2 秒同步采样。

CPU 卡片优先显示 [`k10temp` 的 `Tctl`](https://docs.kernel.org/hwmon/k10temp.html#description)，这是处理器用于散热控制的读数，可能与当前各核心温度的最大值不同。悬停在卡片的温度行可对照这些读数。

在小新 Air 14 2020 锐龙版的 Ryzen 5 4600U 上实测可读取 6 个物理核心。程序自动查找 `amdgpu` 的 [`gpu_metrics`](https://docs.kernel.org/gpu/amdgpu/thermal.html#gpu-metrics) v2.2，结合频率、功耗和系统提供的物理核心数识别有效位置，按顺序从 0 编号。只读采样无需管理员权限。接口缺失、格式不支持或无法确认核心数量时，保留原有 `hwmon` 监控。临时缺失的读数在曲线上留空。

`xiaoxin-tools --status` 可直接查看逐核数据。JSON 和 HTML 报告中，`metrics.temperatures` 里 `kind` 为 `cpu_core` 的条目包含 `core`、`celsius`、`clock_mhz` 和 `power_w`，不可用的频率或功耗为 `null`。

### 命令行与源码运行

```sh
xiaoxin-tools --status
xiaoxin-tools --json
xiaoxin-tools --export report.json
xiaoxin-tools --export report.html
xiaoxin-tools --set profile balanced
xiaoxin-tools --set conservation 1
```

支持的设置名为 `profile`、`conservation`、`usb_charging`、`fn_lock` 和 `keyboard_backlight`；有效值可在 `--json` 的 `controls.*.choices` 中查看。命令行帮助、状态输出、错误提示及 HTML 报告标题也会跟随系统语言显示中文或英文。命令行状态和报告导出也适用于没有图形桌面的环境；每次命令行修改单独请求 Polkit 授权，不复用 GUI 授权会话。

源码运行（需要 `python3-gi`、`python3-cairo`、`python3-gi-cairo`、`gir1.2-gtk-3.0`；源码模式读取可用，设备修改需要先安装软件包）：

```sh
PYTHONPATH=linux /usr/bin/python3 -m xiaoxin_tools
# 强制原生 Wayland，不通过 Xwayland：
GDK_BACKEND=wayland PYTHONPATH=linux /usr/bin/python3 -m xiaoxin_tools
```

### 构建与发布 .deb

```sh
PYTHONPATH=linux /usr/bin/python3 -m unittest discover -s linux/tests -v
sh tools/build-deb.sh
```

构建需要 Python 3、`dpkg-deb`、`xz-utils`、Git 和基本命令行工具，无需 root 或网络。输出位于 `dist/xiaoxin-tools_1.5.2_all.deb` 和 `dist/SHA256SUMS`。构建使用 `SOURCE_DATE_EPOCH`（默认最后一次 Git 提交时间）。从无 Git 元数据的源码压缩包构建时，需显式设置此变量。相同源码及构建环境可复现字节相同的软件包。

`.github/workflows/debian.yml` 在 Debian 13 容器运行单元测试、重复构建校验、安装校验和 Weston 无头 **Wayland** 窗口测试。推送 `linux-v1.5.2` 标签后自动创建 Linux Release 并上传 `.deb` 和校验文件。Linux 标签与原有 Windows `v*` 标签分开。

Linux 接口依据：[ideapad-laptop ABI](https://github.com/torvalds/linux/blob/v6.12/Documentation/ABI/testing/sysfs-platform-ideapad-laptop)、[platform_profile ABI](https://github.com/torvalds/linux/blob/v6.12/Documentation/ABI/testing/sysfs-platform_profile)、[GTK Wayland 支持](https://docs.gtk.org/gtk3/wayland.html)。

## Windows 1.3.3 功能

| 功能 | 内容 |
|---|---|
| 硬件检测 | 查看整机、系统、CPU、主板与 BIOS、内存、显卡、硬盘、电池、显示器、网络、音频、USB 和蓝牙设备；支持分类和搜索。处理器分类下只读显示固件当前温度墙（RyzenAdj `--info`），不写入。 |
| 健康检查 | 检查设备错误、存储健康、SMART 故障预测、磁盘空间与电池容量，分别显示正常、需关注和暂无数据；可导出 HTML 或 JSON 报告。 |
| 实时监控 | 显示 CPU／GPU 温度、功耗、频率、利用率与电池功率，支持趋势曲线、自定义行顺序和悬浮窗。 |
| 散热与除尘 | 切换节能、智能散热、性能三种 Fn+Q 模式；单次除尘约 11 秒，可随时取消。 |
| 电池管理 | 切换正常／养护充电模式，显示健康度、容量和循环次数；保存放电与睡眠记录，支持导出历史 CSV。 |
| 自动场景 | 根据插电／电池状态和运行中的应用切换 Fn+Q，支持应用优先级、切换间隔、手动优先和恢复自动切换。 |
| 设备设置 | 管理 Fn 锁、USB 持续供电、键盘背光与闲置熄灭策略。 |
| 功耗预设 | 安静办公、均衡、持续负载三档预设，只调整短时／持续功耗上限并显示实际值，支持恢复调整前参数；温度保护由固件负责，不写入温度墙。Fn+Q 等固件行为覆盖预设时只提示、不自动重写，可一键“重新应用上次预设”；固件自身的限值会记录下来，上次运行遗留的预设不会被误当成恢复基准。 |
| 启动与关闭 | 设置登录 Windows 时启动、自启动时应用的功耗预设，以及关闭窗口时隐藏到托盘或直接退出。自启动显示主窗口。 |
| 操作反馈 | 高亮当前模式，显示开关状态与更新时间；区分未保存修改，保留操作进度、结果和最近操作记录。 |
| EC 工具 | 读取 EC 数据、设置双快照并对比差异。 |

## Windows 安装与使用

从 [Windows Release](https://github.com/Fizgrad/XiaoXinAir14-2020-ARE-Tools/releases/tag/v1.3.3) 下载 `FanController-v1.3.3-win-x64-Setup.exe`，按向导安装。安装版包含 .NET 运行时、RyzenAdj 和配套组件，支持开始菜单、可选桌面快捷方式及 Windows 卸载。

也可下载便携压缩包，完整解压后运行 `FanController.exe`；便携版需要 [.NET 8 Desktop Runtime（x64）](https://dotnet.microsoft.com/zh-cn/download/dotnet/8.0)。

程序界面包含仪表盘、散热与除尘、小新控制中心、硬件检测、EC 工具和设置。硬件检测报告在本地导出，应用配置与电池历史保存在 `%APPDATA%\FanController`。
