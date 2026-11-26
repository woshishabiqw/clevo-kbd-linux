# 推送到 GitHub

仓库已在 `~/神州Z7T-TA7NS键盘驱动` 初始化（git 已提交），按下面两步即可开源。

## 一、登录 GitHub（二选一）

### 方式 A：GitHub CLI（推荐）

```bash
sudo apt install gh
gh auth login
# 选择：GitHub.com → HTTPS → Login with a web browser
# 按提示在浏览器输入验证码即可
```

### 方式 B：Personal Access Token

1. 打开 https://github.com/settings/tokens → **Generate new token (classic)**
2. 勾选 `repo` 权限，生成后复制（只显示一次）
3. 推送时用 token 作为密码

## 二、创建仓库并推送

### 用 gh CLI

```bash
cd ~/神州Z7T-TA7NS键盘驱动
gh repo create clevo-kbd-linux --public --source=. --remote=origin --push
```

### 用手动方式

1. 网页 https://github.com/new 创建空仓库 `clevo-kbd-linux`（不要勾 README/License）
2. 然后：

```bash
cd ~/神州Z7T-TA7NS键盘驱动

git remote add origin https://github.com/<用户名>/clevo-kbd-linux.git
git branch -M main
git push -u origin main
```

用 token 时把 URL 换成：

```
https://<用户名>:<TOKEN>@github.com/<用户名>/clevo-kbd-linux.git
```

推送后可去掉 URL 里的 token：

```bash
git remote set-url origin https://github.com/<用户名>/clevo-kbd-linux.git
```

## 三、推送后建议

- 在仓库 **Releases** 上传 `clevo-kbd-control_5.7-1_amd64.deb`（GitHub 会按 tag 保存）
- 仓库 Description 填：
  `Linux keyboard backlight / RGB / Fn hotkeys for Clevo NH5x (Shenzhou Z7T-TA7NS)`
- Topics 建议：`linux` `clevo` `hasee` `shenzhou` `keyboard-backlight` `acpi` `wmi` `kernel-module` `gtk`

## 四、仓库内容说明

```
.
├── README.md                    项目说明
├── LICENSE                      MIT（用户态工具）
├── LICENSE-GPL-2.0              GPL-2.0（内核模块）
├── build-deb.sh                 一键构建 deb
├── clevo-kbd-daemon.py          守护进程（Fn/亮度/颜色/省电）
├── kbdctl.py                    命令行工具
├── clevo-kbd-gui                Rust GUI 预编译二进制
├── gui-rs/                      Rust GUI 源码
├── src/                         内核模块源码
│   ├── acpi_call.c
│   ├── clevo_wmi_keys.c
│   └── Makefile
├── docs/
│   ├── HARDWARE.md              硬件实测与颜色标定
│   └── reverse-engineering.md   DSDT / 官方 exe 逆向记录
└── *.desktop / *.service        桌面与 systemd 集成
```
