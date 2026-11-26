from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class ChatIn(BaseModel):
    # kb_ids 允许为空：闲聊（打招呼）不需要选库，意图预判会先拦截。
    # 空列表 + 非闲聊问题会在服务层被权限检查拒绝（没有可访问的知识库）。
    kb_ids: list[uuid.UUID] = Field(default_factory=list)
    query: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None
