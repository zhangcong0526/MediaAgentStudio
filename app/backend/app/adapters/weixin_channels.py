from __future__ import annotations

import asyncio
from pathlib import Path

from app.adapters.publish_base import PublishResult

CHANNELS_HOME_URL = "https://channels.weixin.qq.com/platform"
CHANNELS_POST_URL = "https://channels.weixin.qq.com/platform/post/create"


async def _launch_persistent(pw, profile_dir: Path, headless: bool):
    profile_dir.mkdir(parents=True, exist_ok=True)
    # 优先复用本机已安装的 Google Chrome，避免在 C/D 盘重复下载数百 MB 浏览器内核
    # 使用最大化真实窗口（no_viewport=True）减少窄视口来回滚动与吸顶栏抖动
    launch_args = ["--disable-blink-features=AutomationControlled"]
    kwargs: dict = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "args": launch_args,
    }
    if headless:
        kwargs["viewport"] = {"width": 1360, "height": 860}
    else:
        launch_args.append("--start-maximized")
        kwargs["no_viewport"] = True
    try:
        return await pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:
        return await pw.chromium.launch_persistent_context(**kwargs)


async def _has_login_qr(page) -> bool:
    """使用合法的 Playwright .or_() 组合选择器检测扫码登录态（禁止混合 CSS/text= 逗号语法）。"""
    qr_locator = (
        page.locator("img.qrcode")
        .or_(page.locator(".login-qrcode"))
        .or_(page.get_by_text("微信扫码登录"))
    )
    return (await qr_locator.count()) > 0


async def _collect_deep_text(page) -> str:
    """递归穿透主文档、所有 open Shadow DOM（微信 wujie-app 微前端）与同源 iframe，提取全部可见文本。"""
    try:
        return await page.evaluate(
            """() => {
                const chunks = [];
                const walk = (root) => {
                    if (!root) return;
                    if (root.innerText) chunks.push(root.innerText);
                    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
                    for (const el of all) {
                        if (el.shadowRoot) walk(el.shadowRoot);
                        if (el.tagName === 'IFRAME') {
                            try {
                                if (el.contentDocument) walk(el.contentDocument.body);
                            } catch (e) {}
                        }
                    }
                };
                walk(document.body);
                return chunks.join('\\n');
            }"""
        )
    except Exception:
        return ""


async def _is_uploading(page) -> bool:
    """精准检测微信视频号视频是否仍在上传/转码/封面生成中（穿透 Shadow DOM 与 iframe）。"""
    text = await _collect_deep_text(page)
    if any(k in text for k in ("取消上传", "生成中", "上传中", "转码中", "处理中")):
        return True
    # 若存在 0%~99% 进度数字，也视为仍在上传
    import re
    for m in re.finditer(r"(\d{1,3})\s*%", text):
        pct = int(m.group(1))
        if 0 <= pct < 100:
            return True
    return False


async def _is_upload_complete(page) -> bool:
    """确认视频已真正上传完毕（页面出现“删除”/“更换视频”/“重新上传”且不再处于上传/生成中）。"""
    if await _is_uploading(page):
        return False
    text = await _collect_deep_text(page)
    return any(k in text for k in ("更换视频", "重新上传", "删除"))


async def _is_submit_ready(page, mode: str) -> bool:
    """确认目标提交按钮已存在且非禁用态。"""
    btn = (
        page.locator("button:has-text('发表')").first
        if mode == "publish"
        else page.locator("button:has-text('保存草稿')").first
    )
    if (await btn.count()) == 0:
        return False
    try:
        if await btn.is_disabled():
            return False
        cls = (await btn.get_attribute("class")) or ""
        if "disabled" in cls.lower():
            return False
        return True
    except Exception:
        return False


async def _try_upload_cover(page, cover_path: Path | None) -> bool:
    """尽力上传生成的竖屏 cover.jpg 到视频号封面槽位；任一步未命中则温和跳过，不阻断视频发布。"""
    if not cover_path or not cover_path.exists():
        return False
    try:
        # 方式 1：页面上直接存在图片 file input
        img_input = page.locator("input[type='file'][accept*='image']").first
        if await img_input.count() > 0:
            await img_input.set_input_files(str(cover_path))
            await asyncio.sleep(1.5)
        else:
            # 方式 2：点击「编辑封面 / 更换封面 / 修改封面」弹窗后上传
            trigger = page.locator(
                "div:has-text('编辑封面'), div:has-text('更换封面'), button:has-text('编辑封面'), button:has-text('更换封面')"
            ).last
            if await trigger.count() == 0:
                return False
            await trigger.click()
            await asyncio.sleep(1.5)
            modal_input = page.locator("input[type='file'][accept*='image'], input[type='file']").last
            if await modal_input.count() == 0:
                return False
            await modal_input.set_input_files(str(cover_path))
            await asyncio.sleep(2.0)

        confirm = page.locator("button:has-text('确认'), button:has-text('确定'), button:has-text('完成')").last
        if await confirm.count() > 0 and await confirm.is_visible():
            await confirm.click()
            await asyncio.sleep(1.0)
        return True
    except Exception:
        return False


class WeixinChannelsAdapter:
    """微信视频号助手 (channels.weixin.qq.com) 反检测持久化发布适配器。"""

    async def open_login_browser(self, profile_dir: Path, timeout_sec: int = 180) -> bool:
        from patchright.async_api import async_playwright

        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=False)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(CHANNELS_HOME_URL, wait_until="domcontentloaded", timeout=30000)

                deadline = asyncio.get_event_loop().time() + timeout_sec
                while asyncio.get_event_loop().time() < deadline:
                    if page.is_closed():
                        return False
                    url = page.url
                    if "channels.weixin.qq.com/platform" in url and "login" not in url:
                        # 确认不在扫码页
                        if not await _has_login_qr(page):
                            await asyncio.sleep(1.5)
                            return True
                    await asyncio.sleep(2.0)
                return False
            finally:
                await ctx.close()

    async def check_login_status(self, profile_dir: Path) -> bool:
        from patchright.async_api import async_playwright

        if not profile_dir.exists():
            return False
        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=True)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(CHANNELS_POST_URL, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3.0)
                if "login" in page.url.lower():
                    return False
                return not await _has_login_qr(page)
            except Exception:
                return False
            finally:
                await ctx.close()

    async def publish_video(
        self,
        profile_dir: Path,
        video_path: Path,
        title: str,
        tags: list[str],
        cover_path: Path | None = None,
        mode: str = "draft",
    ) -> PublishResult:
        from patchright.async_api import async_playwright

        if not video_path.exists():
            raise FileNotFoundError(f"待发布视频不存在：{video_path}")

        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=False)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(CHANNELS_POST_URL, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3.0)

                if "login" in page.url.lower() or await _has_login_qr(page):
                    raise PermissionError("微信视频号登录态已过期，请在工作台「账号中心」点击重新扫码登录")

                # 1. 上传视频文件
                file_input = page.locator("input[type='file']").first
                await file_input.set_input_files(str(video_path))
                # 等待前端挂载上传进度与表单（至少等 5 秒，避免刚塞入文件就误判完成）
                await asyncio.sleep(5.0)

                # 2. 填写视频描述与话题标签（兼容微信 contenteditable 富文本，优先 insert_text）
                hash_tags = " ".join(f"#{t.strip().lstrip('#')}" for t in tags if t.strip())
                full_desc = f"{title.strip()} {hash_tags}".strip()[:950]
                editor = page.locator("div.input-editor, div[contenteditable='true']").first
                if await editor.count() > 0:
                    await editor.click()
                    try:
                        await page.keyboard.press("Control+A")
                        await page.keyboard.insert_text(full_desc)
                    except Exception:
                        await editor.fill(full_desc)

                # 3. 填写短标题（视频号特有 6-16 字短标题）
                short_title_input = page.locator(
                    "input[placeholder*='概括视频主要内容'], input[placeholder*='短标题']"
                ).first
                if await short_title_input.count() > 0:
                    await short_title_input.click()
                    await short_title_input.fill(title.strip()[:16])

                # 4. 严格等待视频上传 & 封面生成彻底完成（最多 360 秒，穿透 Shadow DOM / iframe）
                upload_finished = False
                for _ in range(180):
                    if page.is_closed():
                        raise RuntimeError("发布浏览器窗口被提前关闭，上传未完成")
                    complete = await _is_upload_complete(page)
                    ready = await _is_submit_ready(page, mode)
                    if complete and ready:
                        upload_finished = True
                        break
                    await asyncio.sleep(2.0)

                if not upload_finished:
                    raise TimeoutError("等待视频号上传/封面生成超时（360s），请检查网络或视频大小")

                # 4.5 尝试上传自定义竖屏封面 cover.jpg（失败不阻断视频发布）
                cover_ok = await _try_upload_cover(page, cover_path)

                # 5. 保存草稿或发表，并等待页面确认提交成功后再关闭浏览器
                if mode == "publish":
                    btn = page.locator("button:has-text('发表')").first
                    action_label = "已发表至微信视频号"
                else:
                    btn = page.locator("button:has-text('保存草稿')").first
                    action_label = "已保存至视频号草稿箱"
                if cover_ok:
                    action_label += "（含自定义封面）"

                await btn.scroll_into_view_if_needed()
                await btn.click()

                # 等待保存成功提示或页面离开创建页（最多 15 秒，避免点完立刻关窗丢请求）
                for _ in range(15):
                    await asyncio.sleep(1.0)
                    if page.is_closed():
                        break
                    if "/post/create" not in page.url:
                        break
                    toast = page.get_by_text("已保存").or_(page.get_by_text("发表成功")).or_(page.get_by_text("保存成功"))
                    if (await toast.count()) > 0:
                        break

                # 提交确认后统一停留 15s 便于人工核对封面/文案；若提前手动关窗则立刻结束
                for _ in range(15):
                    if page.is_closed():
                        break
                    await asyncio.sleep(1.0)

                return PublishResult(
                    ok=True,
                    platform="weixin_channels",
                    mode=mode,
                    detail=action_label,
                    url=page.url,
                )
            finally:
                await ctx.close()
