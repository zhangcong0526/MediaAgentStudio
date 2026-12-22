from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.agents.radar import RadarAgent
from app.core.config import AppSettings
from app.core.log_bus import LogBus


def create_scheduler(settings: AppSettings, log_bus: LogBus) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()

    async def _periodic_radar_scan() -> None:
        try:
            agent = RadarAgent(settings=settings)
            res = await agent.scan_channels()
            if res["channels_scanned"] > 0:
                await log_bus.publish(
                    f"定时巡检完成：扫描 {res['channels_scanned']} 个频道，发现 {res['new_videos']} 条新热点",
                    stage="SCHEDULER",
                )
        except Exception as exc:
            await log_bus.publish(f"定时巡检异常：{exc}", stage="SCHEDULER", level="ERROR")

    scheduler.add_job(_periodic_radar_scan, "interval", hours=2, id="radar_scan", replace_existing=True)
    return scheduler
