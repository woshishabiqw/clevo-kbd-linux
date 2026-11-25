# GitHub 推送指南

仓库已在 `/home/daikali407/文档/deepseek-harness/default-workspace/clevo-kbd-linux` 初始化好，只需登录并推送。

## 第一步：登录 GitHub

有两种方式，任选其一：

### 方式 A：Personal Access Token（推荐，无需安装额外工具）

1. 打开 https://github.com/settings/tokens
2. 点击 **Generate new token (classic)**
3. 勾选权限：**repo**（全部勾上），可设置过期时间
4. 生成后**复制 token**（只显示一次）

### 方式 B：安装 GitHub CLI

```bash
sudo apt install gh     # 可能需要 sudo 密码
gh auth login
```

按提示选择 `GitHub.com` → `HTTPS` → `Login with a web browser`，会给你一个验证码，在浏览器输入即可。

## 第二步：创建远程仓库

方式 A（网页）：打开 https://github.com/new
- Repository name: `clevo-kbd-linux`
- 不要勾选 README/License（本地已有）
- 点 Create repository

方式 B（CLI）：
```bash
gh repo create clevo-kbd-linux --public --source=. --remote=origin
```

## 第三步：推送

如果用方式 A（token）：

```bash
cd /home/daikali407/文档/deepseek-harness/default-workspace/clevo-kbd-linux

# 添加远程（用你的用户名和 token）
git remote add origin https://<你的用户名>:<你的TOKEN>@github.com/<你的用户名>/clevo-kbd-linux.git

# 推送
git push -u origin main
```

如果用方式 B（gh CLI，已配好凭据）：

```bash
cd /home/daikali407/文档/deepseek-harness/default-workspace/clevo-kbd-linux
git remote add origin https://github.com/<你的用户名>/clevo-kbd-linux.git
git push -u origin main
```

## 注意事项

1. **token 安全**：推送后可从远程 URL 移除 token：
   ```bash
   git remote set-url origin https://github.com/<用户名>/clevo-kbd-linux.git
   ```
2. **默认分支**：本地是 `master`（git init 默认），如果远程要求 `main`：
   ```bash
   git branch -M main
   git push -u origin main
   ```
3. **deb 包里的内核模块**绑定 7.0.0-44 内核，开源仓库里附的是「已验证可用」的二进制，源码在 `src/` 供其他内核重编译。

## 我已经帮你做好的

- ✅ git 仓库已初始化，有一次初始提交
- ✅ 用户信息已配置（daikali407）
- ✅ README、逆向文档、LICENSE、源码、deb 包都已入库
- ✅ .gitignore 已设置

你只需要：登录 → 建仓库 → push 三条命令。
