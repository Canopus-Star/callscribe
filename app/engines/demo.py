"""离线演示引擎 DemoEngine（DESIGN §7.4，确定性算法，逐字遵循）。"""

from __future__ import annotations

import hashlib
from typing import Callable

from .base import (
    AppSettings,
    EngineStatus,
    RawSegment,
    TranscribeRequest,
    TranscribeResult,
)

AGENT_LINES: tuple[str, ...] = (
    "您好，很高兴为您服务，请问有什么可以帮您？",
    "好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。",
    "您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。",
    "根据系统显示，您本月有一笔三十八元的增值服务费用。",
    "这项业务需要您本人确认后才能办理，我这边可以帮您登记回访。",
    "建议您先检查一下宽带设备的指示灯状态，我稍后为您安排远程检测。",
    "如果您方便的话，请您提供一下订单编号，我帮您查询退款进度。",
    "退款一般会在三到五个工作日内原路退回到您的支付账户，请您留意到账通知。",
    "我这边已经帮您提交了优惠续费申请，预计两小时内生效。",
    "非常抱歉给您带来不便，我会把您的情况反馈给相关部门进行处理。",
    "请问您还需要办理停机保号业务吗？我这边可以马上为您操作。",
    "好的，已经为您预约了明天上午的维修师傅上门，请您保持电话畅通。",
    "另外提醒您，请勿向任何人透露短信验证码和密码。",
    "感谢您的来电，若还有其他问题可以随时拨打客服热线，祝您生活愉快。",
    "您可以通过订单页面查看退款进度，我这边也会同步跟进处理结果。",
    "请您稍等片刻，我正在为您查询最新的优惠活动详情。",
)

CUSTOMER_LINES: tuple[str, ...] = (
    "你好，我想咨询一下这个月的账单为什么比平时多了三十多块。",
    "我上个月明明已经取消了这个套餐，怎么还在扣费？",
    "我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。",
    "那你们什么时候能帮我处理好？我已经等了两天了。",
    "好的，那麻烦你帮我查一下订单编号，我这边报给你。",
    "我之前的退款申请提交了一周，到现在还没有到账。",
    "这个优惠续费的活动我可以参加吗？需要怎么确认？",
    "我同意办理停机保号，需要提供什么资料？",
    "能不能帮我预约一个上门维修的时间？最好明天上午。",
    "你们这个扣费确实不太合理，我希望尽快给我一个处理结果。",
    "好的，那我等你们的回访电话，谢谢。",
    "我还有一个问题，发票要怎么开？",
    "麻烦你帮我确认一下，退款是原路退回到银行卡吗？",
    "明白了，谢谢你这么耐心地帮我处理。",
    "我的手机刚刚收到了验证码，需要念给你听吗？",
    "请问这个优惠活动到什么时候结束？我想再考虑一下。",
)

MONO_LINES: tuple[str, ...] = (
    "您好，这里是客服中心，您的来电我们已经收到，正在为您转接人工坐席。",
    "本次通话将用于处理您的账单咨询，通话内容会被记录以便后续跟进。",
    "系统显示您本月账单金额为一百二十八元，其中包含三十八元的增值服务费用。",
    "您提到的宽带故障我们已经登记，维修人员会尽快与您联系预约上门时间。",
    "关于退款申请，我们已提交至财务部门处理，预计三到五个工作日到账。",
    "请您准备好订单编号和身份信息，以便我们核实后为您办理后续业务。",
    "优惠续费的活动需要在今天之内确认，逾期将恢复原价。",
    "如果需要办理停机保号，请稍后按照短信提示操作。",
    "感谢您的耐心等待，如果您还有其他问题，请随时联系我们。",
    "以上是本次通话的全部内容，祝您生活愉快。",
)

_DEMO_SEED_PREFIX = "callscribe-demo-v1"


def demo_seed(duration_ms: int, channels: int) -> int:
    """确定性种子（DESIGN §7.4）：sha256 前 8 字节大端整数。"""
    digest = hashlib.sha256(f"{_DEMO_SEED_PREFIX}:{duration_ms}:{channels}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


class DemoEngine:
    """离线演示引擎：不读取音频内容、不访问网络，仅由 (duration_ms, channels) 决定输出。"""

    name = "demo"

    def status(self, settings: AppSettings) -> EngineStatus:
        return EngineStatus(
            available=True,
            reason=None,
            message="离线演示引擎可用（生成演示数据，非真实语音识别结果）",
            hint=None,
        )

    def transcribe(
        self,
        req: TranscribeRequest,
        progress_cb: Callable[[int], None],
    ) -> TranscribeResult:
        info = req.audio_info
        duration_ms = int(info.duration_ms)
        channels = int(info.channels)
        seed = demo_seed(duration_ms, channels)
        dual = channels >= 2 or info.audio_mode == "dual"

        avg_turn_ms = 3200 + (seed % 1200)  # 3200..4399 ms
        n = max(1, min(40, round(duration_ms / avg_turn_ms)))
        n = min(n, max(1, duration_ms // 600))  # 极短音频时减少段数，保证每段至少约 0.6s

        segments: list[RawSegment] = []
        cursor_ms = 0
        for i in range(n):
            jitter = ((seed >> (i % 16)) % 801) - 400  # -400..+400 ms
            dur_i = max(1200, min(6000, avg_turn_ms + jitter))
            gap = 150 + ((seed >> ((i * 3) % 24)) % 301)  # 150..450 ms
            start_ms = cursor_ms
            end_ms = min(duration_ms, start_ms + dur_i)
            if i > 0 and end_ms - start_ms < 600:
                break  # 末尾剩余不足 600ms：并入上一段（即不再输出新段）

            if dual:
                channel = 0 if i % 2 == 0 else 1
                speaker_id = "spk0" if channel == 0 else "spk1"
                lines = AGENT_LINES if channel == 0 else CUSTOMER_LINES
                k = i // 2
            else:
                channel = 0
                speaker_id = "spk0"
                lines = MONO_LINES
                k = i
            offset = seed % len(lines)
            text = lines[(offset + k) % len(lines)]

            segments.append(
                RawSegment(
                    start=start_ms / 1000.0,
                    end=end_ms / 1000.0,
                    text=text,
                    channel=channel,
                    speaker_id=speaker_id,
                )
            )
            progress_cb(int(100 * (i + 1) / n))

            cursor_ms = end_ms + gap
            if cursor_ms >= duration_ms:
                break

        return TranscribeResult(engine="demo", language="zh", segments=segments, raw=None)
