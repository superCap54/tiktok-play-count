# TikTok 播放量采集工具

这是一个 PyQt6 桌面程序，用于批量采集 TikTok 博主公开主页信息和第一页作品数据。程序使用 Playwright 专用浏览器 profile，不使用系统默认浏览器。

## 安装依赖

```powershell
python -m pip install -r requirements.txt
python -m playwright install chromium
```

如果 `python -m playwright install chromium` 下载很慢，可以先安装 Microsoft Edge 或 Google Chrome。程序会优先尝试 Playwright Chromium，失败后再尝试本机 Edge/Chrome 通道。

## 启动程序

```powershell
python main.py
```

采集结果会自动保存到软件同目录下，爬完后会询问是否打开导出文件所在文件夹：

```text
tiktok_results.xlsx
```

## 导出 Excel

导出的 `tiktok_results.xlsx` 包含两个 tab：

1. `作品明细`
   - 用户名
   - 作品链接
   - 播放量
   - 点赞数
   - 评论数
   - 收藏数
   - 作品名称
   - 发布时间

2. `账号信息`
   - 用户名
   - 主页链接
   - 粉丝数量
   - 点赞数量
   - 作品数量
   - 状态
   - 错误信息
   - 采集时间

## 第一次登录 TikTok

1. 打开程序后点击 `打开登录浏览器`。
2. 在弹出的 Playwright 浏览器中手动登录 TikTok。
3. 登录完成后关闭浏览器，返回程序点击 `检测登录状态`。

程序不会保存、读取或展示你的 TikTok 账号密码。登录状态由浏览器自己保存。

## browser_profile 的作用

`browser_profile/` 文件夹会创建在软件同一目录下，用于保存 TikTok cookie、浏览器缓存和登录状态。只要 TikTok 登录没有过期，下次启动程序就不需要重新登录。

## Excel 模板

点击 `生成 Excel 模板` 会生成 `.xlsx` 文件，字段包括：

- `profile_url`
- `notes`

用户只需要填写 `profile_url`，每行一个 TikTok 博主主页链接，例如：

```text
https://www.tiktok.com/@kingbach
```

## 采集逻辑

程序会打开博主主页并监听 TikTok 页面自然请求产生的 `/api/post/item_list/` 响应。不会手动伪造 `msToken`、`X-Bogus`、`X-Gnarly`，不会绕过验证码或登录限制。

如果没有捕获到接口，程序会 fallback 到页面 DOM，尽量读取第一页公开视频播放量。

## 常见问题

- 登录过期：点击 `打开登录浏览器` 重新登录。
- 出现验证码：需要用户在浏览器里手动完成验证，程序不会绕过验证码。
- 没有捕获到接口：可能页面未加载完整、网络异常、账号无公开视频，或 TikTok 改了页面结构。
- 数据为空：请确认当前 IP、账号登录状态和目标主页在浏览器里可以正常看到视频。
