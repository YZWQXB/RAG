from __future__ import annotations

import pytest

from app.modules.generation.intent import classify_query
from app.providers.llm.base import LLMDelta, LLMError, LLMProvider


class ScriptedLLM(LLMProvider):
    """按脚本返回固定文本的假 LLM，用于分类判定测试。"""

    def __init__(self, reply: str, *, fail: bool = False) -> None:
        self.reply = reply
        self.fail = fail

    async def stream(self, messages, **kwargs):
        if self.fail:
            raise LLMError("上游不可用")
        yield LLMDelta(text=self.reply, finish_reason="stop")


@pytest.mark.asyncio
async def test_chitchat_greeting_classified_as_chitchat():
    result = await classify_query("你好，你是谁呀", llm=ScriptedLLM("chitchat"))
    assert result.label == "chitchat"
    assert result.used_llm is True


@pytest.mark.asyncio
async def test_kb_question_classified_as_kb():
    result = await classify_query("年假有多少天，怎么申请", llm=ScriptedLLM("kb"))
    assert result.label == "kb"
    assert result.used_llm is True


@pytest.mark.asyncio
async def test_llm_failure_fails_open_to_kb():
    """分类 LLM 挂了必须放行——误放行闲聊代价小，误拦真问题是事故。"""
    result = await classify_query("年假有多少天", llm=ScriptedLLM("", fail=True))
    assert result.label == "kb"
    assert result.used_llm is False


@pytest.mark.asyncio
async def test_unparseable_reply_fails_open_to_kb():
    """分类器输出乱码（既无 kb 也无 chitchat）时同样放行。"""
    result = await classify_query("年假有多少天", llm=ScriptedLLM("我觉得这个问题很好"))
    assert result.label == "kb"
    assert result.used_llm is False


@pytest.mark.asyncio
async def test_greeting_skips_llm_via_pattern():
    """明确打招呼走免 LLM 的启发式，不消耗分类调用。"""
    llm = ScriptedLLM("kb")
    result = await classify_query("你好", llm=llm)
    assert result.label == "chitchat"
    assert result.used_llm is False


@pytest.mark.asyncio
async def test_overlong_input_skips_llm():
    """超长输入视为自带上下文的专业问题，跳过分类直接放行。"""
    llm = ScriptedLLM("chitchat")
    result = await classify_query("很" * 300, llm=llm)
    assert result.label == "kb"
    assert result.used_llm is False


@pytest.mark.asyncio
async def test_history_forwarded_to_classifier():
    """历史上下文要传给分类器：'继续'单独看是闲聊，带历史就是真问题。"""
    captured: list[list[dict]] = []

    class CapturingLLM(ScriptedLLM):
        async def stream(self, messages, **kwargs):
            captured.append(messages)
            yield LLMDelta(text="kb", finish_reason="stop")

    history = [
        {"role": "user", "content": "公司的年假制度是什么"},
        {"role": "assistant", "content": "员工每年享有 15 天带薪年假 [1]"},
    ]
    result = await classify_query("那病假呢", llm=CapturingLLM("kb"), history=history)
    assert result.label == "kb"
    # 分类请求里应包含对话历史，分类器才能知道"那病假呢"在问制度
    sent = captured[0]
    joined = " ".join(m["content"] for m in sent)
    assert "年假制度" in joined
    assert "病假" in joined
