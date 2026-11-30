# ghbin

> 一条命令，把 GitHub 上任意仓库的「最新 release 二进制」装进 PATH。

## 它解决的痛点

装一个命令行工具的官方姿势通常是这样的：

1. 打开 `github.com/owner/repo/releases/latest`
2. 肉眼在 40 个 asset 里找自己那一个：`tool_1.4.2_linux_arm64.tar.gz`？`...musl...`？`.deb` 还是 `.tar.gz`？
3. 点下载、解压、`chmod +x`、`mv` 到 `/usr/local/bin`
4. 下次想升级，再来一遍，并且不确定自己当初装的是哪个版本

写 CI 也一样烦：每个项目都要手写一段 `curl ... | jq ... | grep ...` 去猜 asset 名。
GitHub 没有提供任何"按平台下载最新版"的稳定接口。

**ghbin 就是那一层薄封装**：给它 `owner/repo`，它替你选 asset、下载、解包、找可执行文件、装到 PATH。再跑一次就是升级。

## 安装

单文件脚本，只用 Python 3.8+ 标准库，无第三方依赖：

```bash
curl -fsSL https://raw.githubusercontent.com/jiang114514s/ghbin/main/ghbin.py -o ~/.local/bin/ghbin
chmod +x ~/.local/bin/ghbin
```

（也可以 `git clone` 后 `ln -s "$PWD/ghbin/ghbin.py" ~/.local/bin/ghbin`。）

Windows 放哪里都行，建议建个 `%USERPROFILE%\bin` 并加进 `PATH`，然后：

```powershell
python ghbin.py install cli/cli --dir "$env:USERPROFILE\bin"
```

## 用法

```bash
# 装最新版（首选姿势）
ghbin install cli/cli
# release  v2.106.0  (cli/cli)
# asset    gh_2.106.0_windows_amd64.zip  14.6 MB
# installed v2.106.0 -> /home/me/.local/bin/gh

# 先看看它会挑哪个 asset，不下载
ghbin list BurntSushi/ripgrep

# 指定版本 / 指定安装名 / 指定目录
ghbin install sharkdp/bat --tag v0.24.0 --bin bat --dir /usr/local/bin
```

| 参数 | 作用 |
| --- | --- |
| `repo` | `owner/repo`，必填 |
| `--tag` | 装指定 tag，默认取 `/releases/latest` |
| `--bin` | 安装后的文件名，默认用 release 里那个可执行文件的真名（`cli/cli` → `gh`） |
| `--dir` | 安装目录，默认 `~/.local/bin` |

想提高 API 限额（未认证 60 次/小时，认证 5000 次/小时）：

```bash
export GITHUB_TOKEN=ghp_xxx   # 只读 public repo 权限即可
```

## 它怎么选 asset

不用你写正则，它给每个 asset 打分：

- 命中当前系统关键词（`linux` / `darwin, macos, osx` / `windows, win32, mingw`）：**+6**，命中别的系统：**−6**
- 命中当前架构（`x86_64, amd64, x64` / `aarch64, arm64` / `armv7` / `i686`）：**+4**，命中别的架构：**−4**
- 是压缩包（`.tar.gz` / `.zip` / `.tar.xz`）：**+1**
- 一律排除：`sha256 / checksum / .sig / .asc / .json / .deb / .rpm / .msi / .pkg / .dmg / .apk / .snap / Source code` 等

同分时取名字更短的那个，然后按后缀解包（tar.gz / tar.xz / zip / gz 直读），在解压树里找文件名等于目标的那个文件；找不到就退回到「最大的可执行文件」。全程在临时目录完成，装完即清理。

## 它不做什么

刻意不做这些，以免从 200 行膨胀成 2000 行：

- **不校验 checksum**（各仓库的 `.sha256` 格式五花八门）。需要强校验就用 `gh attestation verify` 或官方安装器。
- **不处理私仓**：资产走 `browser_download_url`，私仓请用 `gh release download`。
- **不管包管理器**：有 brew / apt / scoop 包的项目，优先用它们。
- **不做并发、不做缓存、不做配置**：没有配置文件，没有 state 目录，重跑即升级。

## License

MIT
