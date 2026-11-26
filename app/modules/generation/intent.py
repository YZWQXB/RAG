"""查询意图预判：把闲聊挡在检索之前。

## 为什么需要

知识库助手收到"你是谁""讲个笑话"这类与资料无关的输入时，如果照常走
检索→生成，要么烧一次 LLM 调用得到一个拒答，要么被拒答阈值漏过去给出
跑题回答。在检索之前做一次轻量分类，闲聊直接礼貌拒绝，省 token 也省延迟。

## 设计

- fail-open：分类 LLM 超时/异常/输出不可辨一律按 "kb" 放行——
  误放行一条闲聊最多浪费一次检索，误拦截一个真问题才是事故。
- 门控：超短输入（一个字/语气词）与超长输入不做 LLM 分类，
  前者直接放行，后者视为自带上下文的专业问题。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.logging import get_logger
from app.providers.llm.base import LLMProvider

log = get_logger("intent")

CLASSIFY_SYSTEM_PROMPT = """你是企业知识库助手的意图分类器。判断用户输入是否适合由企业知识库回答。
- 与企业制度、文档内容、业务知识相关的提问：回答 kb
- 闲聊、身份询问、 jokes、与知识库无关的请求：回答 chitchat
只输出 kb 或 chitchat 一个词，不要解释。"""

MAX_CLASSIFY_CHARS = 200
MIN_CLASSIFY_CHARS = 2

_KB_TOKEN = re.compile(r"\bkb\b", re.IGNORECASE)
_CHIT_TOKEN = re.compile(r"\bchitchat\b", re.IGNORECASE)


@dataclass(frozen=True)
class IntentResult:
    label: str  # "kb" | "chitchat"
    used_llm: bool


def _looks_like_chitchat_pattern(query: str) -> bool:
    """免 LLM 的廉价启发式：明确打招呼/身份询问直接判闲聊。"""
    q = query.strip()
    return bool(re.fullmatch(r"(你好|您好|hi|hello|嗨|哈喽)[!！。~\s]*", q, re.IGNORECASE))


def _parse_label(raw: str) -> str | None:
    text = raw.strip().lower()
    # 分类器偶尔会输出解释文字，取先出现的有效词
    kb = _KB_TOKEN.search(text)
    chit = _CHIT_TOKEN.search(text)
    if kb and (not chit or kb.start() < chit.start()):
        return "kb"
    if chit:
        return "chitchat"
    return None


async def classify_query(
    query: str,
    *,
    llm: LLMProvider,
    history: list[dict] | None = None,
) -> IntentResult:
    """判定查询意图。任何异常都按 "kb" 放行（fail-open）。

    history：最近的对话轮次。带上下文分类才能正确处理"那病假呢"这类
    承接前文的短追问——单独看像闲聊，结合历史是正经问题。
    """
    text = query.strip()
    if len(text) < MIN_CLASSIFY_CHARS:
        return IntentResult(label="kb", used_llm=False)
    if len(text) > MAX_CLASSIFY_CHARS:
        return IntentResult(label="kb", used_llm=False)
    if _looks_like_chitchat_pattern(text):
        return IntentResult(label="chitchat", used_llm=False)

    messages: list[dict] = [{"role": "system", "content": CLASSIFY_SYSTEM_PROMPT}]
    # 历史只带最近 2 轮（4 条）：分类只需要"上文说了什么"，不需要全文
    for item in (history or [])[-4:]:
        role = item.get("role")
        content = (item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": content[:200]})
    messages.append({"role": "user", "content": text})
    try:
        parts: list[str] = []
        async for delta in llm.stream(messages):
            if delta.text:
                parts.append(delta.text)
        label = _parse_label("".join(parts))
    except Exception as exc:  # fail-open：分类失败不能挡住真问题
        log.warning("intent_classify_failed", error=type(exc).__name__)
        return IntentResult(label="kb", used_llm=False)

    if label is None:
        log.info("intent_unparseable", raw_len=len("".join(parts)))
        return IntentResult(label="kb", used_llm=False)
    return IntentResult(label=label, used_llm=True)
