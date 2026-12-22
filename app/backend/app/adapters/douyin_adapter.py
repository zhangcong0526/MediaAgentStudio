from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.adapters.publish_base import PublishResult
from app.adapters.weixin_channels import _collect_deep_text, _launch_persistent

logger = logging.getLogger(__name__)

DOUYIN_HOME_URL = "https://creator.douyin.com/"
DOUYIN_UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"


async def _is_douyin_logged_in(page) -> bool:
    url = (page.url or "").lower()
    if "creator-micro/" in url and "login" not in url:
        return True
    text = await _collect_deep_text(page)
    return any(k in text for k in ("发布视频", "内容管理", "数据中心", "创作者服务中心"))


async def _is_douyin_uploading(page) -> bool:
    text = await _collect_deep_text(page)
    return any(k in text for k in ("上传中", "取消上传", "正在上传", "处理中", "转码中"))


async def _try_upload_douyin_cover(page, cover_path: Path | None) -> bool:
    """尽力上传生成的竖屏 cover.jpg 到抖音作品封面槽位；双路匹配 + 显式日志，不静默吞错。"""
    if not cover_path or not cover_path.exists():
        return False
    try:
        # 路径 1：页面上已存在图片 file input，直接注入
        direct_input = page.locator("input[type='file'][accept*='image']").last
        if await direct_input.count() > 0:
            await direct_input.set_input_files(str(cover_path), timeout=5000)
            await asyncio.sleep(1.5)
            await _confirm_cover_modal(page)
            return True

        # 路径 2：先点「选择封面 / 编辑封面 / 设置封面 / 上传封面」打开弹窗再上传
        trigger = None
        for label in ("选择封面", "编辑封面", "设置封面", "上传封面", "竖封面"):
            cand = page.get_by_text(label, exact=False).first
            if await cand.count() > 0 and await cand.is_visible():
                trigger = cand
                break
        if trigger is None:
            logger.warning("抖音封面上传跳过：未在页面找到封面入口按钮")
            return False

        await trigger.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
        await trigger.click(timeout=3000)
        await asyncio.sleep(1.2)

        img_input = page.locator("input[type='file'][accept*='image']").last
        if await img_input.count() == 0:
            upload_tab = page.get_by_text("上传封面", exact=False).first
            if await upload_tab.count() > 0 and await upload_tab.is_visible():
                try:
                    async with page.expect_file_chooser(timeout=4000) as fc_info:
                        await upload_tab.click(timeout=3000)
                    fc = await fc_info.value
                    await fc.set_files(str(cover_path))
                    await asyncio.sleep(1.5)
                    await _confirm_cover_modal(page)
                    return True
                except Exception:
                    await asyncio.sleep(0.8)
            img_input = page.locator("input[type='file'][accept*='image']").last

        if await img_input.count() == 0:
            logger.warning("抖音封面上传跳过：打开弹窗后未找到图片 file input")
            return False

        await img_input.set_input_files(str(cover_path), timeout=5000)
        await asyncio.sleep(1.5)
        await _confirm_cover_modal(page)
        return True
    except Exception as exc:
        logger.warning("抖音自定义封面上传失败：%s", exc)
        return False


async def _confirm_cover_modal(page) -> None:
    for ok_label in ("完成", "确定", "确认"):
        confirm = page.get_by_role("button", name=ok_label, exact=True).last
        if await confirm.count() > 0 and await confirm.is_visible():
            await confirm.click(timeout=3000)
            await asyncio.sleep(0.8)
            break


class DouyinAdapter:
    """抖音创作者服务平台 (creator.douyin.com) 反检测持久化登录与自动发布适配器。"""

    async def open_login_browser(self, profile_dir: Path, timeout_sec: int = 240) -> bool:
        from patchright.async_api import async_playwright

        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=False)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(DOUYIN_HOME_URL, wait_until="domcontentloaded", timeout=30000)

                deadline = asyncio.get_event_loop().time() + timeout_sec
                while asyncio.get_event_loop().time() < deadline:
                    if page.is_closed():
                        return False
                    if await _is_douyin_logged_in(page):
                        await asyncio.sleep(2.0)
                        return True
                    await asyncio.sleep(2.0)
                return False
            finally:
                try:
                    await ctx.close()
                except Exception:
                    pass

    async def check_login_status(self, profile_dir: Path) -> bool:
        from patchright.async_api import async_playwright

        if not profile_dir.exists():
            return False
        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=True)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(DOUYIN_UPLOAD_URL, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3.5)
                return await _is_douyin_logged_in(page)
            except Exception:
                return False
            finally:
                try:
                    await ctx.close()
                except Exception:
                    pass

    async def publish_video(
        self,
        profile_dir: Path,
        video_path: Path,
        title: str,
        tags: list[str],
        cover_path: Path | None = None,
        mode: str = "draft",
        headless: bool = True,
    ) -> PublishResult:
        from patchright.async_api import async_playwright

        if not video_path.exists():
            raise FileNotFoundError(f"待发布视频不存在：{video_path}")

        async with async_playwright() as pw:
            ctx = await _launch_persistent(pw, profile_dir, headless=headless)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(DOUYIN_UPLOAD_URL, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3.5)

                # 禁用浏览器滚动锚点与过渡动画，防止右侧「发文助手 · 快速检测」动态重绘引发整页上下抖动
                try:
                    await page.add_style_tag(
                        content=(
                            "html, body, * { "
                            "overflow-anchor: none !important; "
                            "scroll-behavior: auto !important; "
                            "transition-duration: 0s !important; "
                            "}"
                        )
                    )
                except Exception:
                    pass

                if not await _is_douyin_logged_in(page):
                    raise PermissionError("抖音登录态已过期，请在工作台「账号矩阵」点击重新扫码登录")

                # 1. 上传视频
                file_input = page.locator("input[type='file']").first
                await file_input.set_input_files(str(video_path))
                await asyncio.sleep(5.0)

                # 2. 填写标题
                title_input = page.locator(
                    "input[placeholder*='填写作品标题'], input[placeholder*='标题']"
                ).first
                if await title_input.count() > 0:
                    await title_input.click()
                    await title_input.fill(title.strip()[:30])

                # 3. 填写简介与话题标签
                hash_tags = " ".join(f"#{t.strip().lstrip('#')}" for t in tags if t.strip())
                desc_text = f"{title.strip()} {hash_tags}".strip()[:950]
                editor = page.locator("div.zone-container, div[contenteditable='true']").first
                if await editor.count() > 0:
                    await editor.click()
                    try:
                        await page.keyboard.insert_text(desc_text)
                    except Exception:
                        await editor.fill(desc_text)

                # 4. 严格等待视频上传完成（最多 360 秒）
                upload_finished = False
                for _ in range(180):
                    if page.is_closed():
                        raise RuntimeError("抖音发布浏览器窗口被提前关闭，上传未完成")
                    if not await _is_douyin_uploading(page):
                        deep_txt = await _collect_deep_text(page)
                        if any(k in deep_txt for k in ("重新上传", "更换视频", "预览")):
                            upload_finished = True
                            break
                    await asyncio.sleep(2.0)

                if not upload_finished:
                    raise TimeoutError("等待抖音视频上传完成超时（360s）")

                # 4.5 尝试上传自定义竖屏封面 cover.jpg（失败不阻断视频发布）
                cover_ok = await _try_upload_douyin_cover(page, cover_path)

                # 5. 保存草稿或发表（优先精确匹配按钮角色，避免误触顶部「发布视频」导航）
                if mode == "publish":
                    btn = page.get_by_role("button", name="发布", exact=True).last
                    if await btn.count() == 0:
                        btn = page.locator("button:has-text('发布')").last
                    action_label = "已后台静默发布至抖音"
                else:
                    btn = page.get_by_role("button", name="暂存离开", exact=True).first
                    if await btn.count() == 0:
                        btn = page.locator("button:has-text('暂存离开')").first
                    action_label = "已后台静默保存至抖音草稿箱"
                if cover_ok:
                    action_label += "（含自定义封面）"
                elif cover_path and cover_path.exists():
                    action_label += "（自定义封面未自动命中，当前为默认帧）"

                if await btn.count() > 0:
                    # 一次瞬时居中定位，避免 scroll_into_view_if_needed 与抖音动态吸顶栏反复拉扯抖动
                    await btn.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
                    await btn.click(timeout=5000)
                    # 提交后静默等待请求落盘（无头模式只需 5s；可见模式停留 15s 或手动关窗）
                    wait_secs = 5 if headless else 15
                    for _ in range(wait_secs):
                        if page.is_closed():
                            break
                        await asyncio.sleep(1.0)
                else:
                    action_label = "未定位到抖音提交按钮，建议使用「打开目录 + 复制文案」手动上传"

                return PublishResult(
                    ok=True,
                    platform="douyin",
                    mode=mode,
                    detail=action_label,
                    url=page.url,
                )
            finally:
                try:
                    await ctx.close()
                except Exception:
                    pass
